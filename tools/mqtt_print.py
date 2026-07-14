#!/usr/bin/env python3

import argparse

import paho.mqtt.client as mqtt


def parse_args():
    parser = argparse.ArgumentParser(description="Print MQTT messages for bridge debugging.")
    parser.add_argument("--host", default="localhost", help="MQTT broker host")
    parser.add_argument("--port", default=1883, type=int, help="MQTT broker port")
    parser.add_argument("--topic", default="robot/#", help="MQTT topic filter")
    return parser.parse_args()


def main():
    args = parse_args()

    def on_connect(client, userdata, flags, rc):
        if rc != 0:
            print(f"MQTT connection failed with code {rc}")
            return
        client.subscribe(args.topic)
        print(f"Subscribed to {args.topic} on {args.host}:{args.port}")

    def on_message(client, userdata, message):
        print(f"{message.topic} -> {len(message.payload)} bytes")

    client = mqtt.Client()
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, keepalive=60)
    client.loop_forever()


if __name__ == "__main__":
    main()
