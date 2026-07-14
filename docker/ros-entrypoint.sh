#!/usr/bin/env bash
set -e

source /opt/ros/jazzy/setup.bash
source /ros2_ws/install/setup.bash

# Forward environment configuration into launch arguments.
MQTT_HOST="${MQTT_HOST:-mosquitto}"
MQTT_PORT="${MQTT_PORT:-1883}"

# If the default launch command is used, inject the broker connection args.
# Bag playback options (BAG_PATH, PLAY_RATE, PLAY_LOOP) are read from the
# environment directly inside the launch file.
if [ "$1" = "ros2" ] && [ "$2" = "launch" ]; then
    exec "$@" \
        "mqtt_host:=${MQTT_HOST}" \
        "mqtt_port:=${MQTT_PORT}"
fi

exec "$@"
