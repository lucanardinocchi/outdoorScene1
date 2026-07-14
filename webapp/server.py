"""Web backend: MQTT subscriber + WebSocket relay + static file server.

JSON telemetry and the large point-cloud binary stream use separate WebSocket
connections so an in-flight ~8 MB cloud frame can never head-of-line block IMU
updates on the JSON socket.
"""

import asyncio
import json
import os
import pathlib
import time

import paho.mqtt.client as mqtt
from aiohttp import WSMsgType, web

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_TOPIC = os.environ.get("MQTT_TOPIC", "robot/#")
CLOUD_TOPIC = os.environ.get("CLOUD_TOPIC", "robot/ouster/points_raw")
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8080"))

STATIC_DIR = pathlib.Path(__file__).parent / "static"


class JsonClient:
    def __init__(self, ws: web.WebSocketResponse):
        self.ws = ws
        self.q: asyncio.Queue[str | None] = asyncio.Queue()

    def put(self, text: str):
        self.q.put_nowait(text)

    def close(self):
        self.q.put_nowait(None)

    async def run(self):
        while True:
            text = await self.q.get()
            if text is None:
                break
            await self.ws.send_str(text)


class CloudClient:
    def __init__(self, ws: web.WebSocketResponse):
        self.ws = ws
        self.latest: bytes | None = None
        self.wake = asyncio.Event()
        self._closed = False

    def put(self, data: bytes):
        self.latest = data
        self.wake.set()

    def close(self):
        self._closed = True
        self.wake.set()

    async def run(self):
        while not self._closed:
            if self.latest is None:
                await self.wake.wait()
                self.wake.clear()
            data = self.latest
            if data is None:
                continue
            self.latest = None
            await self.ws.send_bytes(data)


class Hub:
    def __init__(self):
        self.loop = None
        self.json_clients: set[JsonClient] = set()
        self.cloud_clients: set[CloudClient] = set()
        self.latest_json: dict[str, str] = {}
        self.latest_cloud: bytes | None = None

    def add_json(self, client: JsonClient):
        self.json_clients.add(client)

    def remove_json(self, client: JsonClient):
        self.json_clients.discard(client)

    def add_cloud(self, client: CloudClient):
        self.cloud_clients.add(client)

    def remove_cloud(self, client: CloudClient):
        self.cloud_clients.discard(client)

    def prime_json(self, client: JsonClient):
        for text in self.latest_json.values():
            client.put(text)

    def prime_cloud(self, client: CloudClient):
        if self.latest_cloud is not None:
            client.put(self.latest_cloud)

    def on_mqtt_message(self, topic: str, raw: bytes):
        if self.loop is None:
            return
        if topic == CLOUD_TOPIC:
            self.latest_cloud = raw
            self.loop.call_soon_threadsafe(self._dispatch_cloud, raw)
        else:
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                return
            relay_ms = int(time.time() * 1000)
            text = json.dumps({"topic": topic, "data": data, "relay_ms": relay_ms})
            self.latest_json[topic] = text
            self.loop.call_soon_threadsafe(self._dispatch_json, text)

    def _dispatch_json(self, text: str):
        for client in self.json_clients:
            client.put(text)

    def _dispatch_cloud(self, data: bytes):
        for client in self.cloud_clients:
            client.put(data)


def start_mqtt(hub: Hub):
    client = mqtt.Client(client_id="webapp-relay")

    def on_connect(c, u, flags, rc):
        print(f"[mqtt] connected rc={rc}; subscribing {MQTT_TOPIC}", flush=True)
        c.subscribe(MQTT_TOPIC, qos=0)

    def on_message(c, u, msg):
        hub.on_mqtt_message(msg.topic, msg.payload)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_start()
    return client


async def ws_json_handler(request: web.Request):
    ws = web.WebSocketResponse(max_msg_size=4 * 1024 * 1024)
    await ws.prepare(request)
    hub: Hub = request.app["hub"]
    client = JsonClient(ws)
    hub.add_json(client)
    print(f"[ws/json] client connected ({len(hub.json_clients)} total)", flush=True)
    writer = asyncio.create_task(client.run())
    hub.prime_json(client)
    try:
        async for msg in ws:
            if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break
    finally:
        hub.remove_json(client)
        client.close()
        await asyncio.gather(writer, return_exceptions=True)
        print(f"[ws/json] client disconnected ({len(hub.json_clients)} total)", flush=True)
    return ws


async def ws_cloud_handler(request: web.Request):
    ws = web.WebSocketResponse(max_msg_size=64 * 1024 * 1024)
    await ws.prepare(request)
    hub: Hub = request.app["hub"]
    client = CloudClient(ws)
    hub.add_cloud(client)
    print(f"[ws/cloud] client connected ({len(hub.cloud_clients)} total)", flush=True)
    writer = asyncio.create_task(client.run())
    hub.prime_cloud(client)
    try:
        async for msg in ws:
            if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break
    finally:
        hub.remove_cloud(client)
        client.close()
        await asyncio.gather(writer, return_exceptions=True)
        print(f"[ws/cloud] client disconnected ({len(hub.cloud_clients)} total)", flush=True)
    return ws


async def index_handler(request: web.Request):
    return web.FileResponse(STATIC_DIR / "index.html")


async def _on_startup(app: web.Application):
    app["hub"].loop = asyncio.get_running_loop()
    app["mqtt"] = start_mqtt(app["hub"])


async def _on_cleanup(app: web.Application):
    mqtt_client = app.get("mqtt")
    if mqtt_client is not None:
        mqtt_client.loop_stop()
        mqtt_client.disconnect()


def build_app() -> web.Application:
    app = web.Application()
    app["hub"] = Hub()
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    app.router.add_get("/", index_handler)
    app.router.add_get("/ws", ws_json_handler)
    app.router.add_get("/ws/cloud", ws_cloud_handler)
    app.router.add_static("/static/", STATIC_DIR)
    return app


async def _main():
    runner = web.AppRunner(
        build_app(),
        max_line_size=65536,
        max_field_size=65536,
    )
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", HTTP_PORT)
    await site.start()
    print(f"serving on http://0.0.0.0:{HTTP_PORT}", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(_main())
