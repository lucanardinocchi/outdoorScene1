# Installation

Everything runs in Docker, so the host only needs a Docker engine and Docker
Compose v2. No native ROS 2, Mosquitto, or web tooling is required.

## 1. Install Docker + Compose

Any of these works:

- Docker Desktop (macOS / Windows / Linux)
- Colima (`brew install colima docker docker-compose`, then `colima start`)
- Docker Engine + `docker compose` plugin (Linux)

Verify:

```bash
docker version
docker compose version
```

## 2. Point at the bag (optional)

The recorded bag is mounted read-only into the `ros` container at `/bag`. By
default the stack expects it next to this repository
(`../outdoorScene1_ros2`). If it lives elsewhere:

```bash
cp .env.example .env
# edit BAG_HOST_PATH in .env to the absolute or relative host path of the bag
```

The bag directory must contain `metadata.yaml` and the `.db3` file.

## 3. Build and start

```bash
docker compose up -d --build
```

The first run pulls images and builds the ROS 2 workspace image, so it can take
several minutes. After that:

- Web app: <http://localhost:8080>
- MQTT broker: `localhost:1883`

## 4. Check it works

```bash
# JSON telemetry on MQTT (a single IMU sample)
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/imu' -C 1

# bag playback + bridge logs
docker compose logs -f ros

# web backend logs (MQTT connect + WebSocket clients)
docker compose logs -f webapp
```

Then open <http://localhost:8080>.

## 5. Stop / clean up

```bash
docker compose down        # stop containers
docker compose down -v     # also delete the broker volumes
```

---

## Running natively (advanced / optional)

If you have Ubuntu 24.04 + ROS 2 Jazzy and prefer to run the ROS side natively:

```bash
sudo apt update
sudo apt install -y python3-colcon-common-extensions python3-paho-mqtt \
    python3-numpy python3-pil ros-jazzy-rosbag2-storage-sqlite3 \
    mosquitto mosquitto-clients

source /opt/ros/jazzy/setup.bash
cd ros2_ws
colcon build --symlink-install
source install/setup.bash

# terminal A: bridge + bag playback (point BAG_PATH at the bag directory)
BAG_PATH=/path/to/outdoorScene1_ros2 \
  ros2 launch ros_mqtt_demo play_bag.launch.py mqtt_host:=localhost

# terminal B: the web backend
pip install -r webapp/requirements.txt
MQTT_HOST=localhost python webapp/server.py
```
