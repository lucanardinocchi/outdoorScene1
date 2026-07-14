"""Play the outdoorScene1 rosbag and bridge it to MQTT.

Starts:
  - `ros2 bag play <bag> --loop`  : replays the recorded Ouster + RGB topics
  - mqtt_telemetry_bridge         : republishes every topic/field to MQTT

This is the default entrypoint of the `ros` container. The bag is mounted
read-only at /bag (see docker-compose.yml). Set PLAY_LOOP=false to play once.
"""

import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, TimerAction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _truthy(name, default="true"):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes")


def generate_launch_description():
    mqtt_host = LaunchConfiguration("mqtt_host")
    mqtt_port = LaunchConfiguration("mqtt_port")

    bag_path = os.environ.get("BAG_PATH", "/bag")
    play_rate = os.environ.get("PLAY_RATE", "1.0")

    bridge = Node(
        package="ros_mqtt_demo",
        executable="mqtt_telemetry_bridge",
        name="mqtt_telemetry_bridge",
        output="screen",
        parameters=[{"mqtt_host": mqtt_host, "mqtt_port": mqtt_port}],
    )

    play_cmd = ["ros2", "bag", "play", bag_path, "--rate", play_rate]
    if _truthy("PLAY_LOOP", "true"):
        play_cmd.append("--loop")
    play_bag = ExecuteProcess(cmd=play_cmd, output="screen")

    return LaunchDescription(
        [
            DeclareLaunchArgument("mqtt_host", default_value="mosquitto"),
            DeclareLaunchArgument("mqtt_port", default_value="1883"),
            bridge,
            # Give the bridge a moment to come up and subscribe (so it catches
            # the latched /tf_static at the start of playback).
            TimerAction(period=1.0, actions=[play_bag]),
        ]
    )
