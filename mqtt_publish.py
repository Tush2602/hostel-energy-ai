"""
mqtt_publish.py — send a control command to the hostel energy node (Stage 5 test).

Usage (from any machine with internet):
    pip install paho-mqtt

    python mqtt_publish.py UPDATE_LIMIT --value 2000
    python mqtt_publish.py UPDATE_LIMIT --value 50      # must also work (min clamp)
    python mqtt_publish.py UPDATE_LIMIT --value 9999    # must be IGNORED (> 3500 W clamp)
    python mqtt_publish.py TRIP_RELAY                   # shed the load NOW
    python mqtt_publish.py RESET_RELAY                  # restore the load

The node subscribes to hostel/room101/control on broker.hivemq.com and acts on:
  TRIP_RELAY   -> relay opens, buzzer solid, LCD shows "!! GRID SHED !!"
  RESET_RELAY  -> relay closes, buzzer off, LCD back to normal
  UPDATE_LIMIT -> change the overload limit (50..3500 W), prints GRID UPDATE

Verification without a USB cable:
  * UPDATE_LIMIT accepted -> LCD line 1 shows "Lim:2000 ..." a few seconds later;
    tray/charger behavior: the 600 W kettle no longer causes a soft warning.
  * TRIP_RELAY   -> relay audible click, kettle/bulb loses power, LCD shed screen,
    buzzer sounds; auto-restores after 30 s unless RESET_RELAY is sent first.
  * RESET_RELAY  -> click, load back, "normal" LCD.
  * Serial console (if USB attached) shows:
      [MQTT] GRID UPDATE: New Power Limit is 2000.0 W
      or
      [MQTT] COMMAND RECEIVED: Force Tripping Relay!
      or
      [MQTT] Ignored invalid UPDATE_LIMIT ...
"""
import argparse
import json
import sys

import paho.mqtt.client as mqtt

BROKER = "broker.hivemq.com"
PORT = 1883
TOPIC_CMD = "hostel/room101/control"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["UPDATE_LIMIT", "TRIP_RELAY", "RESET_RELAY"])
    ap.add_argument("--value", type=float, default=None,
                    help="power limit in W for UPDATE_LIMIT (50..3500)")
    args = ap.parse_args()

    payload = {"command": args.command}
    if args.command == "UPDATE_LIMIT":
        if args.value is None:
            ap.error("UPDATE_LIMIT needs --value, e.g. --value 2000")
        payload["value"] = args.value

    # paho-mqtt >= 2.0 preferred; fall back to 1.x construction
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        client = mqtt.Client()

    client.connect(BROKER, PORT, 60)
    info = client.publish(TOPIC_CMD, json.dumps(payload), qos=1)
    info.wait_for_publish(timeout=5)
    print(f"sent to {TOPIC_CMD}: {json.dumps(payload)}")
    client.disconnect()


if __name__ == "__main__":
    main()