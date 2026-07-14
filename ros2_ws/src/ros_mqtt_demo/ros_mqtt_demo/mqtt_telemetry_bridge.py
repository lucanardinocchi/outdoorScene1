"""ROS 2 -> MQTT bridge for the outdoorScene1 Ouster + RGB bag.

Heavy work (point-cloud decode, JPEG encoding) runs on a thread pool so IMU
callbacks are never blocked by multi-megabyte sensor processing.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import paho.mqtt.client as mqtt
import rclpy
from rclpy.node import Node
from rclpy.qos import (
    DurabilityPolicy,
    HistoryPolicy,
    QoSProfile,
    ReliabilityPolicy,
    qos_profile_sensor_data,
)
from sensor_msgs.msg import CameraInfo, Image, Imu, PointCloud2
from tf2_msgs.msg import TFMessage

from ros_mqtt_demo import telemetry_extract as te


class MqttTelemetryBridge(Node):
    def __init__(self):
        super().__init__("mqtt_telemetry_bridge")

        self.declare_parameter("mqtt_host", "localhost")
        self.declare_parameter("mqtt_port", 1883)
        self.declare_parameter("mqtt_prefix", "robot")
        self.declare_parameter("mqtt_qos", 0)
        self.declare_parameter("jpeg_max_width", 640)
        self.declare_parameter("jpeg_quality", 60)
        self.declare_parameter("worker_threads", 2)

        self.mqtt_host = str(self.get_parameter("mqtt_host").value)
        self.mqtt_port = int(self.get_parameter("mqtt_port").value)
        self.prefix = str(self.get_parameter("mqtt_prefix").value).rstrip("/")
        self.qos = int(self.get_parameter("mqtt_qos").value)
        self.jpeg_max_width = int(self.get_parameter("jpeg_max_width").value)
        self.jpeg_quality = int(self.get_parameter("jpeg_quality").value)

        self.client = mqtt.Client(client_id="ros2-telemetry-bridge")
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.connect_async(self.mqtt_host, self.mqtt_port, keepalive=60)
        self.client.loop_start()

        self.cloud_client = mqtt.Client(client_id="ros2-telemetry-bridge-cloud")
        self.cloud_client.max_queued_messages_set(0)
        self.cloud_client.connect_async(self.mqtt_host, self.mqtt_port, keepalive=60)
        self.cloud_client.loop_start()

        n_workers = int(self.get_parameter("worker_threads").value)
        self._pool = ThreadPoolExecutor(max_workers=max(1, n_workers), thread_name_prefix="bridge")

        # Coalesce back-to-back point clouds: keep only the newest snap while
        # a decode is in flight so we never queue multiple 8 MB frames.
        self._points_lock = threading.Lock()
        self._points_pending = None
        self._points_inflight = False

        tf_qos = QoSProfile(
            depth=10,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            history=HistoryPolicy.KEEP_LAST,
        )

        self.create_subscription(Imu, "/ouster/imu", self.on_imu, qos_profile_sensor_data)
        self.create_subscription(PointCloud2, "/ouster/points", self.on_points, qos_profile_sensor_data)
        self.create_subscription(CameraInfo, "/rgb/camera_info", self.on_camera_info, qos_profile_sensor_data)
        self.create_subscription(Image, "/rgb/image_raw", self.on_image, qos_profile_sensor_data)
        self.create_subscription(TFMessage, "/tf_static", self.on_tf_static, tf_qos)

        self.get_logger().info(
            f"Bridge publishing to mqtt://{self.mqtt_host}:{self.mqtt_port} under {self.prefix}/#"
        )

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self.get_logger().info(f"Connected to MQTT broker at {self.mqtt_host}:{self.mqtt_port}")
        else:
            self.get_logger().warn(f"MQTT connect failed with code {rc}")

    def _on_disconnect(self, client, userdata, rc):
        if rc != 0:
            self.get_logger().warn(f"Unexpected MQTT disconnect (code {rc}); auto-reconnecting")

    def publish_json(self, suffix, payload, retain=False):
        payload["bridge_ms"] = int(time.time() * 1000)
        self.client.publish(
            f"{self.prefix}/{suffix}", json.dumps(payload), qos=self.qos, retain=retain
        )

    def publish_bytes(self, suffix, payload, retain=False):
        self.cloud_client.publish(f"{self.prefix}/{suffix}", payload, qos=self.qos, retain=retain)

    # ---- fast callbacks (ROS executor thread) --------------------------------
    def on_imu(self, msg):
        self.publish_json("ouster/imu", te.imu_payload(msg))

    def on_camera_info(self, msg):
        self.publish_json("rgb/camera_info", te.camera_info_payload(msg), retain=True)

    def on_tf_static(self, msg):
        for tf in te.tf_transform_payloads(msg):
            self.publish_json(f"tf_static/{tf['child_frame_id']}", tf, retain=True)

    def on_image(self, msg):
        snap = te.snapshot_image(msg)
        self._pool.submit(self._publish_image, snap)

    def on_points(self, msg):
        snap = te.snapshot_pointcloud(msg)
        with self._points_lock:
            self._points_pending = snap
            if self._points_inflight:
                return
            self._points_inflight = True
        self._pool.submit(self._drain_points)

    # ---- worker-thread publishers (paho publish is thread-safe) --------------
    def _publish_image(self, snap) -> None:
        try:
            payload = te.image_payload(snap, self.jpeg_max_width, self.jpeg_quality)
            payload["bridge_ms"] = int(time.time() * 1000)
            self.client.publish(
                f"{self.prefix}/rgb/image_raw",
                json.dumps(payload),
                qos=self.qos,
                retain=False,
            )
        except Exception as exc:
            self.get_logger().warn(f"image encode failed: {exc}")

    def _drain_points(self) -> None:
        try:
            while True:
                with self._points_lock:
                    snap = self._points_pending
                    self._points_pending = None
                    if snap is None:
                        self._points_inflight = False
                        return
                self._publish_points(snap)
        except Exception as exc:
            self.get_logger().warn(f"point cloud worker failed: {exc}")
            with self._points_lock:
                self._points_inflight = False

    def _publish_points(self, snap) -> None:
        bridge_ms = int(time.time() * 1000)
        meta, binary = te.pointcloud_payloads(snap, bridge_ms=bridge_ms)
        meta["bridge_ms"] = bridge_ms
        self.client.publish(
            f"{self.prefix}/ouster/points",
            json.dumps(meta),
            qos=self.qos,
            retain=False,
        )
        self.publish_bytes("ouster/points_raw", binary)

    def destroy_node(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
        for c in (self.client, self.cloud_client):
            c.loop_stop()
            c.disconnect()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = MqttTelemetryBridge()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
