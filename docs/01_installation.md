# Installation

Everything runs in Docker. The host only needs a Docker engine and Compose v2 —
no native ROS 2, Mosquitto, or Python web stack.

## Prerequisites

### Docker

Any of these works:

| Platform | Option |
| --- | --- |
| macOS | Docker Desktop, or Colima: `brew install colima docker docker-compose && colima start` |
| Windows | Docker Desktop |
| Linux | Docker Engine + `docker compose` plugin |

Verify:

```bash
docker version
docker compose version
```

### Ports

These host ports must be free:

| Port | Service |
| --- | --- |
| 8080 | Web dashboard |
| 1883 | MQTT broker (optional to expose; used internally by compose) |

### The recorded bag

This repository does **not** include the ~770 MB `outdoorScene1_ros2` bag.
You must have a local copy with:

```text
outdoorScene1_ros2/
├── metadata.yaml
└── outdoorScene1_ros2.db3
```

See [README § Setup](../README.md#setup) for the recommended directory layout.

### Network (first run + browser)

- **First `docker compose up --build`**: pulls base images from Docker Hub.
- **Browser**: loads three.js and uPlot from `unpkg.com`. If you are offline,
  the dashboard will not render until those CDN scripts load (see
  [Troubleshooting](04_troubleshooting.md)).

---

## Step-by-step setup

### Step 1 — Clone the repo

```bash
git clone https://github.com/lucanardinocchi/outdoorScene1.git
cd outdoorScene1
```

### Step 2 — Place the bag

**Default (recommended):** sibling directory next to the clone:

```text
parent/
├── outdoorScene1/          ← repo root (cwd)
└── outdoorScene1_ros2/     ← bag
    ├── metadata.yaml
    └── outdoorScene1_ros2.db3
```

**Pre-flight check** (run from the repo root):

```bash
test -f ../outdoorScene1_ros2/metadata.yaml \
  && test -f ../outdoorScene1_ros2/outdoorScene1_ros2.db3 \
  && echo "bag OK" || echo "bag MISSING — fix path before continuing"
```

### Step 3 — Configure `.env` (only if the bag is not at `../outdoorScene1_ros2`)

```bash
cp .env.example .env
```

Edit `BAG_HOST_PATH` in `.env`:

```bash
# Relative path (from repo root):
BAG_HOST_PATH=../outdoorScene1_ros2

# Absolute path example (macOS):
BAG_HOST_PATH=/Users/you/Desktop/outdoorScene1_ros2
```

Paths can be relative to the directory containing `docker-compose.yml` or
absolute. The directory is mounted read-only to `/bag` in the `ros` container.

Verify the mount will resolve:

```bash
# Replace with your BAG_HOST_PATH if you changed it:
ls -lh "${BAG_HOST_PATH:-../outdoorScene1_ros2}/"
```

### Step 4 — Build and start

```bash
docker compose up -d --build
```

First build compiles the ROS 2 workspace inside the `ros` image. Expect several
minutes.

### Step 5 — Verify services

```bash
docker compose ps
```

All three services should be `running`. `mosquitto` should show `healthy`.

If `ros` is restarting, check logs immediately:

```bash
docker compose logs ros
```

Common causes: bag path wrong, missing `.db3`, or sqlite3 plugin issue (rebuild:
`docker compose up -d --build ros`).

### Step 6 — Verify MQTT telemetry

```bash
# Should print one JSON IMU message within ~10 s:
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/imu' -C 1 -W 10
```

If this times out, the problem is upstream of the web app — see
[Troubleshooting](04_troubleshooting.md).

Confirm bag playback in ROS logs:

```bash
docker compose logs ros 2>&1 | grep -E "Opened database|Connected to MQTT"
```

Expected:

```text
Opened database '/bag/outdoorScene1_ros2.db3' ...
Connected to MQTT broker
```

### Step 7 — Open the dashboard

<http://localhost:8080>

- Top-right status: green dot + `connected` (both WebSockets open).
- Point cloud, camera, and IMU panels populate within a few seconds.
- Header latency cards show millisecond values once data arrives.

### Step 8 — Stop

```bash
docker compose down          # stop containers
docker compose down -v       # also remove mosquitto volumes
```

---

## Playback options

Set on the `ros` service in [`docker-compose.yml`](../docker-compose.yml):

| Variable | Default | Effect |
| --- | --- | --- |
| `PLAY_LOOP` | `"true"` | Append `--loop` to `ros2 bag play` |
| `PLAY_RATE` | `"1.0"` | Speed multiplier (`0.5` = half speed) |
| `BAG_PATH` | `/bag` | Path inside the container (usually leave as-is) |

After editing, apply with:

```bash
docker compose up -d ros
```

---

## Rebuild after code changes

```bash
docker compose up -d --build ros      # bridge, launch file, ROS Dockerfile
docker compose up -d --build webapp     # server.py, static frontend
docker compose up -d --build            # everything
```

---

## Running natively (advanced)

For Ubuntu 24.04 + ROS 2 Jazzy without Docker on the ROS side:

```bash
sudo apt update
sudo apt install -y python3-colcon-common-extensions python3-paho-mqtt \
    python3-numpy python3-pil ros-jazzy-rosbag2-storage-sqlite3 \
    mosquitto mosquitto-clients

source /opt/ros/jazzy/setup.bash
cd ros2_ws
colcon build --symlink-install
source install/setup.bash
```

**Terminal A** — bridge + bag (adjust `BAG_PATH`):

```bash
export BAG_PATH=/path/to/outdoorScene1_ros2
export PLAY_LOOP=true
export PLAY_RATE=1.0
ros2 launch ros_mqtt_demo play_bag.launch.py mqtt_host:=localhost
```

**Terminal B** — Mosquitto (use [`broker/mosquitto.conf`](../broker/mosquitto.conf)
or ensure `max_packet_size` ≥ 8 MB).

**Terminal C** — web backend:

```bash
pip install -r webapp/requirements.txt
MQTT_HOST=localhost python webapp/server.py
```

Open <http://localhost:8080>.

For **live ROS** (no bag playback), run only the bridge node — see
[Bridge design § Live ROS](02_bridge_design.md#live-ros-no-bag-playback).
