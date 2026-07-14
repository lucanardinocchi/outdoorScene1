# Bridge design

The pipeline is a chain of small, single-purpose pieces:

```text
ros2 bag play → mqtt_telemetry_bridge → Mosquitto → web backend → browser
```

## Why not `mqtt_client`?

[ika-rwth-aachen/mqtt_client](https://github.com/ika-rwth-aachen/mqtt_client)
forwards *serialized* ROS messages (binary blobs). That is ideal for
ROS-to-ROS communication over MQTT, but a browser cannot read those blobs
without a ROS-aware decoder. So the bridge here extracts the fields we want and
emits web-friendly payloads: JSON for scalars, a compact float32 frame for the
cloud. The legacy `mqtt_client` config is kept at
`mqtt_client/config/ros2_jazzy_topics.yaml` for reference only.

## The source: `ros2 bag play`

`play_bag.launch.py` starts the bridge and then `ros2 bag play /bag --loop`.
The bag is the outdoorScene1 Ouster + RGB recording (stored in sqlite3, so the
`ros-jazzy-rosbag2-storage-sqlite3` plugin is installed in the image). Playback
options are environment-driven on the `ros` service:

| Env var | Default | Meaning |
| --- | --- | --- |
| `BAG_PATH` | `/bag` | Bag directory inside the container |
| `PLAY_RATE` | `1.0` | Playback speed multiplier |
| `PLAY_LOOP` | `true` | Loop the recording |

## The bridge node

See [`mqtt_telemetry_bridge.py`](../ros2_ws/src/ros_mqtt_demo/ros_mqtt_demo/mqtt_telemetry_bridge.py).

- Subscribes to `/ouster/imu`, `/ouster/points`, `/rgb/camera_info`,
  `/rgb/image_raw`, `/tf_static`.
- Uses `paho-mqtt` with `connect_async` + `loop_start`, so it tolerates the
  broker not being ready yet at startup.
- Delegates all field extraction to the pure, ROS-free module
  [`telemetry_extract.py`](../ros2_ws/src/ros_mqtt_demo/ros_mqtt_demo/telemetry_extract.py),
  which is also unit-testable offline against a bag (via `rosbags`).
- **Point-cloud decode and JPEG encode run on a thread pool** (2 workers) so
  IMU callbacks are not blocked by ~8 MB cloud processing. If a new scan arrives
  while decode is in flight, only the latest scan is kept (coalescing).
- Stamps `bridge_ms` (epoch ms) on every payload immediately before MQTT publish;
  the browser uses this for end-to-end latency display.

### QoS

- **`/tf_static` is latched** (`transient_local`), so the bridge subscribes with
  a matching `TRANSIENT_LOCAL` + `RELIABLE` profile to receive the static
  transforms that were published before it subscribed.
- The other topics use best-effort sensor QoS, which is compatible whether
  `ros2 bag play` offers them reliably or best-effort.

## What is extracted (every field)

| Type | MQTT topic | Fields |
| --- | --- | --- |
| `Imu` | `robot/ouster/imu` | orientation xyzw; angular velocity xyz; linear acceleration xyz; all 3 covariance matrices (`*_cov_0..8`) |
| `CameraInfo` | `robot/rgb/camera_info` | width/height; distortion model; `d_*`, `k_*`, `r_*`, `p_*`; binning; ROI (retained) |
| `Image` | `robot/rgb/image_raw` | width/height/encoding/step/byte size + a base64 JPEG preview |
| `TFMessage` | `robot/tf_static/<child>` | translation xyz + rotation xyzw per transform (retained) |
| `PointCloud2` | `robot/ouster/points` | dimensions, point/valid counts, field list, per-field min/max/mean |
| `PointCloud2` | `robot/ouster/points_raw` | the full cloud (see below) |

Fixed-size arrays (covariances, K/D/R/P) are exploded into indexed scalar keys
so any client can read them directly.

## The full point cloud

Downsampling was ruled out — **all** points must be accessible. So the cloud is
decoded once in the bridge (numpy, using the message's own field offsets and
datatypes) and packed into a compact binary MQTT frame on
`robot/ouster/points_raw`:

```text
[uint32 LE header_len][header JSON, space-padded to a 4-byte boundary]
[float32 x × N][float32 y × N][float32 z × N][float32 intensity × N] ... [t × N]
```

- `N` = number of valid (finite XYZ) points (~234k of 262,144).
- Every Ouster channel is preserved as float32.
- The header is padded so the float columns start 4-byte aligned, letting the
  browser build `Float32Array` views with **no copy**.
- The broker's `max_packet_size` is raised (see `broker/mosquitto.conf`) because
  each frame is ~8 MB.

## Adding a new signal

1. Add the field to the relevant payload in `telemetry_extract.py`.
2. It appears automatically as a new JSON key (or float column) on that topic.
3. Consume it in `webapp/static/app.js` (a chart series, a panel field, or a
   new colour channel for the cloud).
