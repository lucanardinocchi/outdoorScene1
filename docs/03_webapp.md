# Web app

A small **aiohttp** backend plus a static single-page frontend. It replaces
Grafana for this dataset because the full Ouster cloud (~8 MB/scan) must reach
the browser without downsampling.

```text
Mosquitto → webapp (MQTT sub) → WebSocket ×2 → browser (three.js + uPlot)
                                    ├─ /ws        JSON telemetry
                                    └─ /ws/cloud  binary point cloud
```

JSON telemetry and the large cloud stream use **separate WebSocket connections**
so an in-flight ~8 MB frame cannot head-of-line block IMU updates on the JSON
socket.

## Backend

See [`webapp/server.py`](../webapp/server.py).

### MQTT → WebSocket routing

| MQTT topic | WebSocket | Frame type |
| --- | --- | --- |
| `robot/ouster/points_raw` | `/ws/cloud` | Binary, verbatim |
| Everything else under `robot/#` | `/ws` | JSON text |

JSON frame shape:

```json
{"topic": "robot/ouster/imu", "data": { "...": "...", "bridge_ms": 1710000000123 }, "relay_ms": 1710000000456}
```

- `data.bridge_ms` — stamped by the ROS bridge before MQTT publish.
- `relay_ms` — stamped by the web backend when the MQTT message arrives (not
  shown in the UI, but available for debugging).

### Client model

Each connected browser gets two client objects:

- **`JsonClient`** — queued text sends on `/ws`
- **`CloudClient`** — coalesces to the latest binary frame on `/ws/cloud`
  (only the most recent cloud is sent if the socket is busy)

Both use independent async writer tasks so neither blocks the other.

### Cache / replay

The hub caches the latest payload per MQTT topic. On connect, each new client
receives cached JSON topics and the latest cloud frame immediately, so a fresh
page shows data before the next live update.

### Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `MQTT_HOST` | `localhost` | Broker hostname |
| `MQTT_PORT` | `1883` | Broker port |
| `MQTT_TOPIC` | `robot/#` | Subscribe filter |
| `CLOUD_TOPIC` | `robot/ouster/points_raw` | Binary cloud topic |
| `HTTP_PORT` | `8080` | HTTP listen port |

### Threading

The paho MQTT client runs on its own thread. Incoming messages hop onto the
asyncio loop via `call_soon_threadsafe` to broadcast to WebSocket clients.

---

## Frontend

See [`webapp/static/`](../webapp/static/):

| File | Role |
| --- | --- |
| `index.html` | Layout: header, LiDAR panel, right rail (camera + IMU), diagnostics drawer |
| `app.js` | WebSockets, three.js scene, uPlot charts, IMU live panels |
| `cloud-worker.js` | Off-main-thread point processing (positions + per-point alpha) |
| `style.css` | Light theme (Instrument Sans, soft surfaces) |

Libraries load from CDN: three.js 0.160 (import map), uPlot 1.6.30.

### Layout

```text
┌─────────────────────────────────────────────────────────────┐
│  Live · latency HUD (IMU / LiDAR / Camera) · Diagnostics    │
├──────────────────────────────┬──────────────────────────────┤
│  Point cloud (three.js)      │  RGB camera                  │
│  opacity field · point size  │  JPEG preview + metadata     │
│                              ├──────────────────────────────┤
│                              │  IMU live panels + sparklines│
└──────────────────────────────┴──────────────────────────────┘
  (Diagnostics drawer — slides open below header, hidden by default)
```

### WebSocket connections

[`app.js`](../webapp/static/app.js) opens both sockets on load:

- `${ws|wss}://${location.host}/ws` — JSON telemetry
- `${ws|wss}://${location.host}/ws/cloud` — binary clouds (`binaryType = arraybuffer`)

Status shows `connected` only when **both** are open. If either closes, both
reconnect after 800 ms.

### Point cloud rendering

1. Binary frame arrives on `/ws/cloud`.
2. Header JSON is parsed on the main thread; latency HUD updates immediately from
   `header.bridge_ms`.
3. Raw buffer is posted to **`cloud-worker.js`**, which builds:
   - `Float32Array` positions (x, y, z)
   - `Float32Array` alpha values from the selected opacity field (default:
     `intensity`), mapped to `[0.06, 1.0]`
4. Main thread applies buffers to a reused `BufferGeometry`.
5. Custom **`ShaderMaterial`** draws dark points (`#1c1917`) on a light canvas
   (`#f7f6f3`); fragment shader uses per-point alpha × circular falloff.

If a new frame arrives while the worker is busy, only the latest buffer is kept
(coalescing, same pattern as the backend cloud client).

**Controls** (point cloud header):

- **Opacity** dropdown — choose which cloud field drives point opacity
  (`intensity`, `reflectivity`, `range`, `z`, `ambient`, etc.).
- **Size** slider — point sprite size (0.8–4.0).

**Navigation:** OrbitControls — drag to orbit, scroll to zoom, camera up = +Z
(ROS frame).

### IMU panel (live)

On each `robot/ouster/imu` message:

- **Axis grids** — color-coded X/Y/Z/W cells for acceleration (m/s²), gyro
  (rad/s), and orientation quaternion.
- **Sparklines** — rolling uPlot mini-charts for accel and gyro (fixed time
  window, updated on `requestAnimationFrame`).

### RGB camera panel

Sets an `<img>` src to the base64 JPEG data-URI from `robot/rgb/image_raw`.
Shows resolution, encoding, and effective fps counter.

### Latency HUD

Three cards in the header: **IMU**, **LiDAR**, **Camera**.

```text
latency_ms = browser_wall_clock_ms − bridge_ms
```

- Measured on WebSocket receive (not paint time).
- LiDAR uses `bridge_ms` from the binary cloud header.
- IMU and camera use `data.bridge_ms` from JSON (fallback: `relay_ms`).
- Colour thresholds: green < 80 ms, amber < 250 ms, red ≥ 250 ms.
- No smoothing — shows the last sample only.

### Diagnostics drawer

Toggle with the **Diagnostics** button (top right). Contains uPlot **history**
charts with a **20 s sliding time window** — the x-axis advances as new samples
arrive and older data drops off, so chart width stays fixed:

| Chart | Source |
| --- | --- |
| Acceleration history | `robot/ouster/imu` linear acceleration |
| Gyro history | `robot/ouster/imu` angular velocity |
| Scan channels | `robot/ouster/points` per-scan means (intensity, reflectivity, ambient) |

Plus read-only panels:

- **Camera intrinsics** from `robot/rgb/camera_info`
- **Static transforms** table from `robot/tf_static/*`

---

## Performance notes

- Cloud frames are ~8 MB at ~5 Hz; localhost transport is fine. A modern GPU
  handles 234k points comfortably.
- Slowing or speeding the whole pipeline: set `PLAY_RATE` on the `ros` service.
- CDN dependency: three.js and uPlot must load for the dashboard to work. For
  air-gapped use, vendor those files locally and update `index.html`.

## Extending the UI

1. Add MQTT handling in `route()` in `app.js`.
2. Add DOM in `index.html` and styles in `style.css`.
3. Rebuild the webapp container: `docker compose up -d --build webapp`.
