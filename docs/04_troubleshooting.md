# Troubleshooting

Work through the pipeline in order: bag → ROS → MQTT → web backend → browser.

## Check container status

```bash
docker compose ps
docker compose logs -f <service>   # ros, mosquitto, webapp
```

All services should be `running` (and `mosquitto` `healthy`).

## No JSON on MQTT

```bash
docker exec -it mosquitto mosquitto_sub -t 'robot/ouster/imu' -C 1
```

If nothing appears:

- Check the `ros` container: `docker compose logs -f ros`. You should see
  `Opened database '/bag/outdoorScene1_ros2.db3'`, the `rosbag2_player` starting,
  and the bridge logging `Connected to MQTT broker`.
- If the bridge logs "MQTT connect failed", confirm `mosquitto` is healthy.

## The bridge keeps disconnecting ("oversize packet")

The full cloud frame is ~8 MB. The broker must allow packets that large — see
`max_packet_size` in `broker/mosquitto.conf` (set to 128 MB). If you tightened
it, the broker will log `disconnected: oversize packet` and the bridge will
reconnect in a loop. Raise `max_packet_size` and
`docker compose restart mosquitto`.

## The bag won't play

- `sqlite3 storage`: the image installs `ros-jazzy-rosbag2-storage-sqlite3`
  because the bag is sqlite3. Rebuild if you changed the Dockerfile:
  `docker compose up -d --build ros`.
- `bag not found`: confirm the mount. The bag directory (with `metadata.yaml`
  and the `.db3`) must be at the host path in `BAG_HOST_PATH` (default
  `../outdoorScene1_ros2`), mounted to `/bag`. Check with
  `docker exec -it ros ls -l /bag`.

## Web app shows nothing

- Open the browser devtools console. The frontend loads three.js and uPlot from
  a CDN; if you are offline those will fail — serve them locally or reconnect.
- Confirm the WebSocket connects: the top-bar dot should be green ("connected").
  `docker compose logs -f webapp` should show `[ws] client connected`.
- Confirm data is on MQTT (see above). If MQTT is empty, the problem is upstream
  in ROS, not the web app.
- The backend replays the last message per topic on connect, so a fresh page
  should show at least one cloud/frame immediately, then update live.

## Point cloud panel has a giant scrollbar / huge height

Fixed: the cloud view has a bounded (viewport-relative) height so the WebGL
canvas cannot feed back into the container height. If you edit the layout, keep
`.cloud-view` at an explicit height rather than `flex: 1` in an auto-sized grid
row.

## Port already in use

Ports 1883 and 8080 must be free on the host. Stop whatever is using them, or
change the host-side port mappings in `docker-compose.yml`.

## Rebuild after code changes

```bash
docker compose up -d --build ros      # bridge / launch / Dockerfile changes
docker compose up -d --build webapp   # backend / frontend changes
```
