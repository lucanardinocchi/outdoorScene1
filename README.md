# outdoorScene1 · ROS 2 → MQTT → Web app

This repository streams a recorded ROS 2 bag (`outdoorScene1_ros2`, an **Ouster
lidar + RGB camera** outdoor recording) onto a live web dashboard. The whole
stack runs locally with Docker Compose — no native ROS 2 / Linux install
required.

Instead of forwarding *serialized* ROS messages, a small custom ROS 2 node
extracts **every field** of each recorded topic and publishes it on MQTT:
scalar fields as JSON, and the full-resolution point cloud as a compact binary
frame. A lightweight web backend relays MQTT to the browser over WebSocket, and
a single-page app renders everything live — including the **complete** Ouster
cloud (no downsampling).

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

> **Why a web app instead of Grafana?** Each Ouster scan is 64 × 4096 =
> 262,144 points (~234k valid) with 9 channels — about **8 MB per scan** once
> packed. Grafana's MQTT data source is live-only and only expands top-level
> JSON keys, so it cannot render the full cloud without downsampling. The goal
> here is that **all** bag data is accessible, so the visualisation layer is a
> custom web app that renders every point on the GPU.

## Quick start

**1. Get the recorded bag** (not included in this repo — ~770 MB):

Place the `outdoorScene1_ros2` directory (must contain `metadata.yaml` and
`outdoorScene1_ros2.db3`) next to this repo, or anywhere on disk.

**2. Run the stack:**

```bash
cp .env.example .env    # optional: change BAG_HOST_PATH if the bag moved
docker compose up -d --build
```

Then open the web app at <http://localhost:8080>. The dashboard connects
automatically and starts filling in within a couple of seconds:

- **Ouster point cloud** — full-resolution 3-D view (dark points on a light
  background; opacity encodes intensity). Drag to orbit, scroll to zoom.
- **RGB camera** — live JPEG preview (2048 × 1536 source).
- **IMU** — per-axis acceleration, gyro, and orientation with live sparklines.
- **Latency HUD** — bridge → browser receive time for IMU, LiDAR, and camera.
- **Diagnostics drawer** — history charts, camera intrinsics, static TF.

The bag **loops** by default (`PLAY_LOOP=true`, ~6.35 s per cycle). Stop with
`docker compose down`.

## The bag

`outdoorScene1_ros2` is a sqlite3 rosbag2 recording (~6.35 s, 735 messages):

| ROS 2 topic | Type | Msgs | Notes |
| --- | --- | --- | --- |
| `/ouster/imu` | `sensor_msgs/msg/Imu` | 636 | ~100 Hz, frame `os_imu` |
| `/ouster/points` | `sensor_msgs/msg/PointCloud2` | 32 | 64 × 4096, fields `x,y,z,intensity,t,reflectivity,ring,ambient,range` |
| `/rgb/camera_info` | `sensor_msgs/msg/CameraInfo` | 32 | 2048 × 1536, `rational_polynomial` |
| `/rgb/image_raw` | `sensor_msgs/msg/Image` | 32 | `bgra8`, 2048 × 1536 |
| `/tf_static` | `tf2_msgs/msg/TFMessage` | 3 | latched (transient_local) |

## Topic → MQTT mapping

The bridge subscribes to each recorded topic and republishes it under `robot/`,
mirroring the bag's structure. Every field is preserved.

| ROS 2 topic | MQTT topic | Payload |
| --- | --- | --- |
| `/ouster/imu` | `robot/ouster/imu` | JSON: orientation xyzw, angular velocity xyz, linear acceleration xyz, all 3 covariance matrices |
| `/ouster/points` | `robot/ouster/points` | JSON: dimensions, point/valid counts, field list, per-field min/max/mean stats |
| `/ouster/points` | `robot/ouster/points_raw` | **binary**: full cloud, every valid point, all channels as float32 (see below) |
| `/rgb/camera_info` | `robot/rgb/camera_info` | JSON: width/height, distortion model + D, K, R, P, binning, ROI (retained) |
| `/rgb/image_raw` | `robot/rgb/image_raw` | JSON: metadata + a base64 JPEG preview of the frame |
| `/tf_static` | `robot/tf_static/<child_frame>` | JSON: one retained message per transform |

### Binary point-cloud frame

`robot/ouster/points_raw` carries the whole cloud without downsampling:

```text
[uint32 LE header_len][header JSON (padded to 4-byte boundary)]
[float32 field_0 × N][float32 field_1 × N] ...
```

The header lists `n` (valid points), the field order, per-field `bounds`, and
the scan dimensions. The web backend forwards this payload to the browser
verbatim; the browser builds `Float32Array` views over it (zero-copy) and feeds
them straight into a three.js `BufferGeometry`.

## Services

| Service | Image | Port | Role |
| --- | --- | --- | --- |
| `ros` | built from `docker/ros.Dockerfile` | – | plays the bag + runs the MQTT bridge |
| `mosquitto` | `eclipse-mosquitto:2` | 1883 | MQTT broker (large-packet limit raised for the cloud) |
| `webapp` | built from `webapp/Dockerfile` | 8080 | MQTT → dual WebSocket relay + static frontend |

The bag is mounted read-only into the `ros` container at `/bag` (host path from
`BAG_HOST_PATH`, default `../outdoorScene1_ros2`).

### Latency

Each JSON message carries a `bridge_ms` timestamp (epoch ms, set in the ROS
bridge immediately before MQTT publish). The browser displays:

```text
latency = now − bridge_ms
```

This measures **bridge publish → WebSocket receive**, not sensor capture time.
LiDAR includes decode + ~8 MB transfer; IMU is a small JSON frame. See
[Bridge design](docs/02_bridge_design.md) for threading and coalescing details.

## Repository layout

```text
.
├── docker-compose.yml            ros + mosquitto + webapp
├── .env.example                  BAG_HOST_PATH
├── broker/
│   └── mosquitto.conf            broker config (raised max_packet_size)
├── docker/
│   ├── ros.Dockerfile            ROS 2 Jazzy image (+ rosbag2 sqlite3, numpy, pillow)
│   └── ros-entrypoint.sh         sources ROS + injects MQTT args
├── ros2_ws/
│   └── src/ros_mqtt_demo/
│       ├── launch/play_bag.launch.py         play the bag on loop + bridge
│       └── ros_mqtt_demo/
│           ├── mqtt_telemetry_bridge.py      ROS 2 subscriptions → MQTT
│           └── telemetry_extract.py          pure per-message field extraction
├── webapp/
│   ├── Dockerfile
│   ├── requirements.txt          aiohttp + paho-mqtt
│   ├── server.py                 MQTT → /ws (JSON) + /ws/cloud (binary)
│   └── static/                   index.html, app.js, cloud-worker.js, style.css
├── mqtt_client/                  reference config for ika-rwth-aachen/mqtt_client (unused)
├── tools/
│   └── mqtt_print.py             subscribe + report MQTT message sizes
└── docs/
    ├── 01_installation.md
    ├── 02_bridge_design.md
    ├── 03_webapp.md
    └── 04_troubleshooting.md
```

## Verifying the pipeline

```bash
# 1. Watch the JSON telemetry (skip the big binary cloud topic)
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/imu' -C 1
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/points' -C 1

# 2. ROS side: bag playback + bridge logs
docker compose logs -f ros

# 3. Web backend: MQTT connect + WebSocket clients
docker compose logs -f webapp
```

## Documentation

1. [Installation](docs/01_installation.md)
2. [Bridge design](docs/02_bridge_design.md)
3. [Web app](docs/03_webapp.md)
4. [Troubleshooting](docs/04_troubleshooting.md)

## External references

- ROS 2 Jazzy documentation: <https://docs.ros.org/en/jazzy/>
- Eclipse Mosquitto: <https://mosquitto.org/>
- three.js: <https://threejs.org/>
- Ouster ROS driver (point-cloud field layout): <https://github.com/ouster-lidar/ouster-ros>
