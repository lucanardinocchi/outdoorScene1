# Bridge design

The pipeline is a chain of small, single-purpose pieces:

```text
ros2 bag play → mqtt_telemetry_bridge → Mosquitto → web backend → browser
```

## Why not `mqtt_client`?

[ika-rwth-aachen/mqtt_client](https://github.com/ika-rwth-aachen/mqtt_client)
forwards *serialized* ROS messages (binary blobs). That works for ROS-to-ROS
over MQTT, but a browser cannot decode those blobs without a ROS-aware library.
This bridge extracts the fields we need and emits web-friendly payloads: JSON
for scalars, a compact float32 frame for the cloud.

The legacy `mqtt_client` config at
[`mqtt_client/config/ros2_jazzy_topics.yaml`](../mqtt_client/config/ros2_jazzy_topics.yaml)
is kept for reference only and is **not** used by the Docker stack.

## The source: `ros2 bag play`

[`play_bag.launch.py`](../ros2_ws/src/ros_mqtt_demo/launch/play_bag.launch.py)
starts two processes:

1. `mqtt_telemetry_bridge` — subscribes to ROS topics, publishes MQTT
2. `ros2 bag play /bag [--loop] --rate <rate>` — starts after a 1 s delay so
   the bridge can subscribe (and catch latched `/tf_static`)

The bag is sqlite3 format; the ROS image installs
`ros-jazzy-rosbag2-storage-sqlite3`.

### Playback environment variables

Read from the container environment (set in [`docker-compose.yml`](../docker-compose.yml)):

| Env var | Default | Meaning |
| --- | --- | --- |
| `BAG_PATH` | `/bag` | Bag directory inside the container |
| `PLAY_RATE` | `1.0` | Playback speed multiplier |
| `PLAY_LOOP` | `true` | Loop when `true`, `1`, or `yes` |

Host-side bag location is controlled separately via `BAG_HOST_PATH` in `.env`
(mounts to `/bag`).

## The bridge node

See [`mqtt_telemetry_bridge.py`](../ros2_ws/src/ros_mqtt_demo/ros_mqtt_demo/mqtt_telemetry_bridge.py).

### Subscriptions

| ROS topic | Message type |
| --- | --- |
| `/ouster/imu` | `sensor_msgs/msg/Imu` |
| `/ouster/points` | `sensor_msgs/msg/PointCloud2` |
| `/rgb/camera_info` | `sensor_msgs/msg/CameraInfo` |
| `/rgb/image_raw` | `sensor_msgs/msg/Image` |
| `/tf_static` | `tf2_msgs/msg/TFMessage` |

### MQTT client

Uses `paho-mqtt` with `connect_async` + `loop_start`, so the node tolerates the
broker not being ready at startup.

### Field extraction

All decoding lives in the pure, ROS-free module
[`telemetry_extract.py`](../ros2_ws/src/ros_mqtt_demo/ros_mqtt_demo/telemetry_extract.py)
(unit-testable offline with `rosbags`).

### Thread pool and coalescing

Point-cloud decode (~234k points) and JPEG encoding run on a
`ThreadPoolExecutor` (default **2 workers**, parameter `worker_threads`) so IMU
callbacks are never blocked by multi-megabyte processing.

If a new `/ouster/points` message arrives while decode is in flight, pending
work is dropped and only the **latest** scan is processed (coalescing).

### Timestamps

Every JSON payload and the binary cloud header include `bridge_ms` (epoch
milliseconds), set immediately before MQTT publish. The browser uses this for
the latency HUD.

### Bridge parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| `mqtt_host` | `localhost` | Broker hostname |
| `mqtt_port` | `1883` | Broker port |
| `mqtt_prefix` | `robot` | Topic prefix |
| `jpeg_max_width` | `640` | Max JPEG preview width |
| `jpeg_quality` | `60` | JPEG quality (1–100) |
| `worker_threads` | `2` | Thread pool size for heavy work |

In Docker, `mqtt_host` and `mqtt_port` are injected by
[`ros-entrypoint.sh`](../docker/ros-entrypoint.sh) from `MQTT_HOST` /
`MQTT_PORT`.

### QoS

- **`/tf_static`** uses `transient_local` durability. The bridge subscribes with
  matching `TRANSIENT_LOCAL` + `RELIABLE` to receive transforms published before
  it subscribed.
- Other topics use `qos_profile_sensor_data` (best-effort), compatible with
  however `ros2 bag play` offers them.

## What is extracted

| Type | MQTT topic | Fields |
| --- | --- | --- |
| `Imu` | `robot/ouster/imu` | orientation xyzw; angular velocity xyz; linear acceleration xyz; all 3 covariance matrices (`*_cov_0..8`) |
| `CameraInfo` | `robot/rgb/camera_info` | width/height; distortion model; `d_*`, `k_*`, `r_*`, `p_*`; binning; ROI (retained) |
| `Image` | `robot/rgb/image_raw` | width/height/encoding/step/byte size + base64 JPEG preview |
| `TFMessage` | `robot/tf_static/<child>` | translation xyz + rotation xyzw per transform (retained) |
| `PointCloud2` | `robot/ouster/points` | dimensions, point/valid counts, field list, per-field min/max/mean |
| `PointCloud2` | `robot/ouster/points_raw` | full cloud (binary, see below) |

Fixed-size arrays (covariances, K/D/R/P) are exploded into indexed scalar keys.

## The full point cloud

Downsampling was ruled out — **all** valid points must be accessible. The cloud
is decoded once in the bridge (numpy, using the message's field offsets and
datatypes) and packed into a binary MQTT frame on `robot/ouster/points_raw`:

```text
[uint32 LE header_len][header JSON, space-padded to a 4-byte boundary]
[float32 x × N][float32 y × N][float32 z × N][float32 intensity × N] ... [t × N]
```

- `N` = valid (finite XYZ) points (~234k of 262,144).
- Every Ouster channel is preserved as float32.
- Header padding keeps float columns 4-byte aligned for zero-copy browser views.
- Broker `max_packet_size` is 128 MB ([`broker/mosquitto.conf`](../broker/mosquitto.conf));
  each frame is ~8 MB.

## Live ROS (no bag playback)

The bridge is a normal ROS 2 subscriber. To stream **live** sensors instead of
a recording:

1. Run Mosquitto and the webapp as usual (`docker compose up -d mosquitto webapp`).
2. Do **not** start the `ros` service, or stop it: `docker compose stop ros`.
3. On a machine that can reach the broker and publishes the same topic names/types,
   run the bridge without `play_bag.launch.py`:

```bash
ros2 run ros_mqtt_demo mqtt_telemetry_bridge \
  --ros-args -p mqtt_host:=<broker-host> -p mqtt_port:=1883
```

Requirements:

- Topic names and message types must match what the bridge expects (see table above).
- The bridge machine needs network access to both ROS publishers and the MQTT broker.
- For Docker-only broker: expose port 1883 and set `mqtt_host` to the host/IP
  reachable from the ROS machine.

`play_bag.launch.py` is the only bag-specific piece; the web pipeline is unchanged.

## Adding a new signal

1. Add extraction logic in `telemetry_extract.py`.
2. Publish from `mqtt_telemetry_bridge.py` on a new `robot/...` topic.
3. Handle the topic in `webapp/static/app.js` (`route()`) and/or add a UI panel.
4. Rebuild affected containers.
