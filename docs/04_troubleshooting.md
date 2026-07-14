# Troubleshooting

Work through the pipeline in order: **bag mount → ROS playback → MQTT → web
backend → browser**.

## Quick checklist

Run from the repo root:

```bash
# 1. Bag files exist on the host
ls -lh "${BAG_HOST_PATH:-../outdoorScene1_ros2}/"

# 2. Containers running
docker compose ps

# 3. MQTT has data
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/imu' -C 1 -W 10

# 4. Bag mounted inside ros container
docker exec -it ros ls -lh /bag/
```

---

## Container status

```bash
docker compose ps
docker compose logs -f ros
docker compose logs -f mosquitto
docker compose logs -f webapp
```

| Service | Expected |
| --- | --- |
| `mosquitto` | `running (healthy)` |
| `webapp` | `running` |
| `ros` | `running` (not restart-looping) |

---

## Bag not found / empty dashboard

**Symptoms:** `ros` logs show file-not-found, or MQTT has no messages, or the
web app connects but all panels stay empty.

**Checks:**

1. Host path — verify `.env` / default:

```bash
cat .env 2>/dev/null || echo "using default BAG_HOST_PATH=../outdoorScene1_ros2"
ls -lh "${BAG_HOST_PATH:-../outdoorScene1_ros2}/"
```

2. Container mount:

```bash
docker exec -it ros ls -lh /bag/
```

You should see `metadata.yaml` and `outdoorScene1_ros2.db3`.

3. Fix `BAG_HOST_PATH` in `.env`, then recreate the `ros` container:

```bash
docker compose up -d ros
```

**Note:** This repo does not include the bag. If you cloned from GitHub without
obtaining `outdoorScene1_ros2` separately, the stack cannot play anything.

---

## No JSON on MQTT

```bash
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/imu' -C 1 -W 10
```

If nothing appears:

- **`ros` logs** — look for `Opened database` and `Connected to MQTT broker`:

```bash
docker compose logs ros 2>&1 | tail -30
```

- **Bridge not connected** — if you see repeated MQTT connect failures, confirm
  `mosquitto` is healthy: `docker compose ps mosquitto`.
- **Bag not playing** — if the database opened but no messages flow, check for
  rosbag2 errors in `docker compose logs ros`.

---

## Bridge disconnects ("oversize packet")

The full cloud frame is ~8 MB. Mosquitto must accept large packets — see
`max_packet_size 134217728` (128 MB) in
[`broker/mosquitto.conf`](../broker/mosquitto.conf).

If you lowered this, the broker logs `disconnected: oversize packet` and the
bridge reconnects in a loop. Restore the limit and restart:

```bash
docker compose restart mosquitto
```

---

## sqlite3 storage / bag won't open

The bag uses rosbag2 sqlite3 storage. The ROS image installs
`ros-jazzy-rosbag2-storage-sqlite3`. If you changed `docker/ros.Dockerfile`,
rebuild:

```bash
docker compose up -d --build ros
```

---

## Web app shows "connecting…" or no data

### Both WebSockets required

The UI shows `connected` only when **`/ws` and `/ws/cloud`** are both open.
Check webapp logs:

```bash
docker compose logs -f webapp
```

### CDN / offline

The frontend loads three.js and uPlot from `unpkg.com`. Open browser devtools
→ Console. Failed CDN loads prevent rendering. Connect to the internet or vendor
the libraries locally (see [Web app § Performance](03_webapp.md#performance-notes)).

### Upstream empty

If MQTT has no data (see above), the web app cannot show anything regardless of
WebSocket status. The backend replays cached payloads on connect, so once MQTT
flows, a page refresh should populate all panels.

### Port conflict

Port 8080 must be free. Change the host mapping in `docker-compose.yml` if
needed:

```yaml
ports:
  - "9090:8080"   # then open http://localhost:9090
```

---

## Latency numbers look wrong

The HUD shows `browser_now − bridge_ms`:

- **LiDAR** includes point-cloud decode in the bridge thread pool plus ~8 MB
  WebSocket transfer — expect higher values than IMU.
- **IMU** is a small JSON frame — typically lower.
- Values are **not** sensor-to-display latency; they measure from bridge MQTT
  publish to browser WebSocket receive.

Compare streams relative to each other, not against an absolute "zero".

---

## Point cloud stutters or IMU freezes

This was caused by head-of-line blocking on a single WebSocket and synchronous
decode in the ROS callback — both are fixed in the current codebase (dual
WebSockets + thread pool). If you see regressions:

- Confirm you are running the latest built images:
  `docker compose up -d --build`.
- Check browser devtools → Network → WS: `/ws` should carry steady JSON while
  `/ws/cloud` carries large binary frames.

---

## Port already in use

| Port | Service |
| --- | --- |
| 1883 | Mosquitto |
| 8080 | Web app |

Find and stop the conflicting process, or change port mappings in
`docker-compose.yml`.

---

## Rebuild after code changes

```bash
docker compose up -d --build ros      # bridge / launch / ROS Dockerfile
docker compose up -d --build webapp   # server.py / static/
docker compose up -d --build          # all services
```
