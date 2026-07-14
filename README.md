# outdoorScene1 · ROS 2 → MQTT → Web app

Stream a recorded ROS 2 bag (Ouster LiDAR + RGB camera + IMU) to a live web
dashboard. The stack runs entirely in Docker — no native ROS 2 install required
on the host.

A custom ROS 2 node extracts every field from each topic and publishes
web-friendly MQTT payloads (JSON for scalars, a compact binary frame for the
full point cloud). A small Python backend relays MQTT to the browser over two
WebSockets; the frontend renders the complete Ouster scan on the GPU with no
downsampling.

```text
ros2 bag play  ──►  mqtt_telemetry_bridge  ──►  Mosquitto (MQTT)
                                                     │
                                                     ▼
                                    web backend (MQTT sub + WebSocket ×2)
                                                     │
                                    ┌────────────────┴────────────────┐
                                    ▼                                 ▼
                           /ws  JSON telemetry              /ws/cloud  binary LiDAR
                                    │                                 │
                                    └────────────┬────────────────────┘
                                                 ▼
                              browser: point cloud + camera + IMU dashboard
```

> **Why a web app instead of Grafana?** Each Ouster scan is 64 × 4096 points
> (~234k valid) with 9 channels — about **8 MB per scan** once packed.
> Grafana's MQTT source cannot render the full cloud without downsampling.
> This project keeps **all** bag data accessible via a custom GPU renderer.

## Prerequisites

| Requirement | Notes |
| --- | --- |
| Docker Engine + Compose v2 | Docker Desktop, Colima, or Linux Docker |
| ~2 GB free disk | Images + bag (~770 MB) |
| Ports **8080** and **1883** free | Web app and MQTT broker |
| Internet on first run | Pulls base images; browser loads three.js/uPlot from CDN |
| The recorded bag | **Not included in this repo** — see [Setup](#setup) |

Verify Docker:

```bash
docker version
docker compose version
```

## Setup

Follow these steps in order. Skipping the bag check is the most common cause of
an empty dashboard.

### 1. Clone this repository

```bash
git clone https://github.com/lucanardinocchi/outdoorScene1.git
cd outdoorScene1
```

### 2. Obtain the recorded bag

The sqlite3 rosbag2 dataset (`outdoorScene1_ros2`, ~770 MB) is **not stored
in this repository** (GitHub's 100 MB file limit). You need a local copy before
starting the stack.

The bag directory must contain **both**:

- `metadata.yaml`
- `outdoorScene1_ros2.db3`

**Recommended layout** — place the bag as a sibling of the cloned repo:

```text
~/projects/
├── outdoorScene1/              ← this repo (you are here)
└── outdoorScene1_ros2/         ← bag directory
    ├── metadata.yaml
    └── outdoorScene1_ros2.db3
```

This matches the default mount path (`../outdoorScene1_ros2`).

**Verify the bag before continuing:**

```bash
ls -lh ../outdoorScene1_ros2/
# expect: metadata.yaml  outdoorScene1_ros2.db3
```

If the bag lives elsewhere, you will point at it in step 3.

### 3. Configure the bag path (if needed)

```bash
cp .env.example .env
```

Edit `.env` only when the bag is **not** at `../outdoorScene1_ros2`:

```bash
# Relative to this repo:
BAG_HOST_PATH=../outdoorScene1_ros2

# Or absolute:
BAG_HOST_PATH=/Users/you/data/outdoorScene1_ros2
```

Docker Compose reads `.env` automatically and bind-mounts the host directory
read-only to `/bag` inside the `ros` container.

### 4. Build and start

```bash
docker compose up -d --build
```

The first run pulls images and builds the ROS 2 workspace — expect several
minutes. Subsequent starts are much faster.

Wait until all three services are up:

```bash
docker compose ps
```

| Service | Container | Expected state |
| --- | --- | --- |
| `mosquitto` | `mosquitto` | `running (healthy)` |
| `webapp` | `webapp` | `running` |
| `ros` | `ros` | `running` |

### 5. Confirm data is flowing

```bash
# One IMU sample on MQTT (should print within a few seconds):
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/imu' -C 1

# Bag opened and bridge connected:
docker compose logs ros | tail -20
```

Look for `Opened database '/bag/outdoorScene1_ros2.db3'` and
`Connected to MQTT broker` in the `ros` logs.

### 6. Open the dashboard

<http://localhost:8080>

The connection indicator (top right) should turn green (`connected`) within a
couple of seconds. Data appears as the ~6.35 s recording loops.

### 7. Stop

```bash
docker compose down
```

Add `-v` to also remove Mosquitto volumes: `docker compose down -v`.

## Configuration

Environment variables for the `ros` service are set in
[`docker-compose.yml`](docker-compose.yml). Edit that file and restart the
service to change them (`docker compose up -d ros`).

| Variable | Default | Where | Meaning |
| --- | --- | --- | --- |
| `BAG_HOST_PATH` | `../outdoorScene1_ros2` | `.env` | Host path to the bag directory |
| `BAG_PATH` | `/bag` | `docker-compose.yml` | Bag path **inside** the container |
| `PLAY_RATE` | `1.0` | `docker-compose.yml` | Playback speed multiplier |
| `PLAY_LOOP` | `true` | `docker-compose.yml` | Loop the recording (`false` = play once) |
| `MQTT_HOST` | `mosquitto` | `docker-compose.yml` | Broker hostname (compose network) |
| `HTTP_PORT` | `8080` | `docker-compose.yml` | Web app host port |

Example — play once at half speed, edit `docker-compose.yml` under `ros`:

```yaml
environment:
  PLAY_RATE: "0.5"
  PLAY_LOOP: "false"
```

Then: `docker compose up -d ros`.

## The dashboard

| Area | Source topic | What you see |
| --- | --- | --- |
| **Point cloud** (left) | `/ouster/points` | Full-resolution 3-D view. Dark points on a light background; per-point opacity encodes a chosen field (default: intensity). Drag to orbit, scroll to zoom, Z up. Controls: opacity field selector, point size slider. |
| **RGB camera** (right) | `/rgb/image_raw` | Live JPEG preview (2048 × 1536 source, downscaled for transport). |
| **IMU** (right) | `/ouster/imu` | Per-axis X/Y/Z/W cells for acceleration, gyro, and orientation quaternion, plus rolling sparklines. |
| **Latency HUD** (header) | all streams | Bridge → browser receive time (ms) for IMU, LiDAR, and camera. Green < 80 ms, amber < 250 ms, red otherwise. |
| **Diagnostics drawer** | various | uPlot history charts (accel, gyro, scan channel means), camera intrinsics, static TF table. Open via the **Diagnostics** button. |

The bag **loops** by default (~6.35 s per cycle, 735 messages total).

## The bag

| ROS 2 topic | Type | Msgs | Notes |
| --- | --- | --- | --- |
| `/ouster/imu` | `sensor_msgs/msg/Imu` | 636 | ~100 Hz, frame `os_imu` |
| `/ouster/points` | `sensor_msgs/msg/PointCloud2` | 32 | 64 × 4096, fields `x,y,z,intensity,t,reflectivity,ring,ambient,range` |
| `/rgb/camera_info` | `sensor_msgs/msg/CameraInfo` | 32 | 2048 × 1536, `rational_polynomial` |
| `/rgb/image_raw` | `sensor_msgs/msg/Image` | 32 | `bgra8`, 2048 × 1536 |
| `/tf_static` | `tf2_msgs/msg/TFMessage` | 3 | latched (`transient_local`) |

## Topic → MQTT mapping

| ROS 2 topic | MQTT topic | Payload |
| --- | --- | --- |
| `/ouster/imu` | `robot/ouster/imu` | JSON: orientation, angular velocity, linear acceleration, covariance matrices |
| `/ouster/points` | `robot/ouster/points` | JSON: dimensions, counts, field list, per-field min/max/mean stats |
| `/ouster/points` | `robot/ouster/points_raw` | **Binary**: full cloud, every valid point, all channels as float32 |
| `/rgb/camera_info` | `robot/rgb/camera_info` | JSON: intrinsics, distortion, ROI (retained) |
| `/rgb/image_raw` | `robot/rgb/image_raw` | JSON: metadata + base64 JPEG preview |
| `/tf_static` | `robot/tf_static/<child_frame>` | JSON: one retained message per transform |

### Binary point-cloud frame

```text
[uint32 LE header_len][header JSON (padded to 4-byte boundary)]
[float32 field_0 × N][float32 field_1 × N] ...
```

The header lists `n` (valid points), field order, per-field `bounds`, scan
dimensions, and `bridge_ms`. The web backend forwards this verbatim on
`/ws/cloud`; the browser builds zero-copy `Float32Array` views for three.js.

## Services

| Service | Image | Port | Role |
| --- | --- | --- | --- |
| `ros` | `docker/ros.Dockerfile` | – | Plays the bag + runs the MQTT bridge |
| `mosquitto` | `eclipse-mosquitto:2` | 1883 | MQTT broker (`max_packet_size` raised for ~8 MB frames) |
| `webapp` | `webapp/Dockerfile` | 8080 | MQTT → dual WebSocket relay + static frontend |

### Latency

Each payload includes `bridge_ms` (epoch ms, stamped in the ROS bridge
immediately before MQTT publish). The browser computes:

```text
latency = browser_wall_clock_ms − bridge_ms
```

This is **bridge publish → WebSocket receive**, not sensor capture time. LiDAR
latency includes decode and ~8 MB transfer; IMU is a small JSON frame. See
[Bridge design](docs/02_bridge_design.md) for threading details.

## Repository layout

```text
.
├── docker-compose.yml            ros + mosquitto + webapp
├── .env.example                  BAG_HOST_PATH template
├── broker/mosquitto.conf         broker config (128 MB max packet)
├── docker/
│   ├── ros.Dockerfile            ROS 2 Jazzy + bridge deps
│   └── ros-entrypoint.sh
├── ros2_ws/src/ros_mqtt_demo/
│   ├── launch/play_bag.launch.py
│   └── ros_mqtt_demo/
│       ├── mqtt_telemetry_bridge.py
│       └── telemetry_extract.py
├── webapp/
│   ├── server.py                 /ws + /ws/cloud
│   └── static/                   app.js, cloud-worker.js, index.html, style.css
├── tools/mqtt_print.py           debug: MQTT message sizes
└── docs/
    ├── 01_installation.md        detailed setup + native ROS option
    ├── 02_bridge_design.md
    ├── 03_webapp.md
    └── 04_troubleshooting.md
```

## Documentation

1. [Installation](docs/01_installation.md) — prerequisites, directory layout, verification
2. [Bridge design](docs/02_bridge_design.md) — extraction, threading, live ROS
3. [Web app](docs/03_webapp.md) — dual WebSocket, rendering, UI panels
4. [Troubleshooting](docs/04_troubleshooting.md) — pipeline debugging

## External references

- ROS 2 Jazzy: <https://docs.ros.org/en/jazzy/>
- Eclipse Mosquitto: <https://mosquitto.org/>
- three.js: <https://threejs.org/>
- Ouster ROS driver: <https://github.com/ouster-lidar/ouster-ros>
