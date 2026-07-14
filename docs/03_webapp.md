# Web app

The web app replaces Grafana. It is a small aiohttp backend plus a static
single-page frontend, and it renders **all** the bag data live — including the
full-resolution Ouster cloud that would not fit through Grafana.

```text
Mosquitto → webapp backend (MQTT sub) → WebSocket ×2 → browser (three.js + uPlot)
                                              ├─ /ws        JSON telemetry
                                              └─ /ws/cloud  binary point cloud
```

JSON telemetry and the ~8 MB point-cloud stream use **separate WebSocket
connections** so an in-flight cloud frame never blocks IMU updates.

## Backend

See [`webapp/server.py`](../webapp/server.py). It:

- Subscribes to `robot/#` on MQTT (`paho-mqtt`).
- Forwards each message to every connected browser:
  - scalar topics → `/ws` as JSON text `{"topic": ..., "data": {...}, "relay_ms": ...}`
  - `robot/ouster/points_raw` → `/ws/cloud` as the binary frame, **verbatim**
- Runs **independent writer tasks** per socket (JSON client + cloud client).
- Caches the latest payload per topic and **replays** it to each newly connected
  browser.
- Serves the static frontend at `/` and WebSockets at `/ws` and `/ws/cloud`.

Because the paho client runs on its own thread, the backend binds the running
asyncio loop on startup and hops onto it (`call_soon_threadsafe`) to broadcast.

## Frontend

See [`webapp/static/app.js`](../webapp/static/app.js). Libraries are loaded from
a CDN (three.js via an import map, uPlot via a script tag).

### Point cloud (three.js)

- On a binary WebSocket message it reads the header length, parses the header
  JSON, then creates zero-copy `Float32Array` views for each field column.
- Positions come from `x/y/z`; colours come from the selected channel mapped
  through a viridis colormap using the header's per-field `bounds`.
- A single `BufferGeometry` is reused; buffers only reallocate when the point
  count grows. `OrbitControls` gives drag-to-orbit / scroll-to-zoom, with the
  camera `up` set to `+Z` to match the ROS frame.
- Controls: **colour by** (any channel) and **point size**.

### Charts (uPlot)

Four rolling time-series charts (IMU linear acceleration, angular velocity,
orientation quaternion, and per-scan point-cloud channel means). Incoming
samples are appended to a fixed window and the charts redraw on
`requestAnimationFrame`, so a 100 Hz IMU stream stays smooth.

### Panels

- **RGB camera** — sets an `<img>` `src` to the base64 JPEG data-URI from
  `robot/rgb/image_raw`, plus resolution/encoding metadata.
- **Camera info** — resolution, distortion model, focal lengths and principal
  point derived from the `k_*` intrinsics.
- **Static transforms** — a table with one row per `/tf_static` transform.

## Colours

The UI uses a dark theme accented with the University of Padova palette
(rosso `#9B0014`, blu `#3B4364`, oro `#E4B745`, here brightened for a dark
background).

## Performance notes

- Each cloud frame is ~8 MB and arrives at ~5 Hz; a modern GPU renders 234k
  points comfortably, so the cost is transport, which is fine on localhost.
- `PLAY_RATE` on the `ros` service slows or speeds up the whole stream if you
  want a gentler or faster feed.
