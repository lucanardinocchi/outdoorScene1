FROM ros:jazzy-ros-base

SHELL ["/bin/bash", "-c"]

# Runtime deps for the bridge:
#  - paho-mqtt : MQTT client
#  - numpy     : decode the PointCloud2 buffer
#  - pillow    : encode the camera frame to a JPEG preview
# rosbag2 (+ the sqlite3 storage plugin) is needed to *play* the recorded bag,
# which is stored in the sqlite3 format.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3-paho-mqtt \
        python3-numpy \
        python3-pil \
        ros-jazzy-rosbag2 \
        ros-jazzy-rosbag2-storage-sqlite3 \
        ros-jazzy-rosbag2-storage-mcap \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /ros2_ws

# Copy only the ROS package sources and build the workspace.
COPY ros2_ws/src ./src
RUN source /opt/ros/jazzy/setup.bash \
    && colcon build --symlink-install

COPY docker/ros-entrypoint.sh /ros-entrypoint.sh
RUN chmod +x /ros-entrypoint.sh

ENTRYPOINT ["/ros-entrypoint.sh"]
CMD ["ros2", "launch", "ros_mqtt_demo", "play_bag.launch.py"]
