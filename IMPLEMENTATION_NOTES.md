# MQTT relay command — implementation notes

## What changed and why
Before this change, a TRIP decision was only printed and written to `data/events.csv`; nothing was sent to the ESP32.
Now, when the monitor decides TRIP, it also publishes a command over MQTT, and the ESP32 (already subscribed) opens the relay.

| File | Change |
|---|---|
| `requirements.txt` | added `paho-mqtt>=2.0` |
| `pyproject.toml`, `uv.lock` | added `paho-mqtt>=2.0` (so `uv sync` installs it too — the team uses uv) |
| `config.py` | new block at the end: `MQTT_BROKER`, `MQTT_PORT`, `TOPIC_CMD`, `TOPIC_ACK`, `MQTT_ENABLED` |
| `monitor.py` | **A** optional `paho` import · **B** MQTT client started in `Monitor.__init__` (background thread via `loop_start()`) + 4 helpers (`_on_mqtt_connect`, `_on_mqtt_disconnect`, `_on_mqtt_ack`, `_command_relay`) · **C** `_send_trip()` calls `_command_relay("TRIP_RELAY", reason, power)` right after logging the TRIP |

Nothing else was touched: thresholds, Supabase reading, the AI models, the forecast and the dashboard are unchanged.

**Safety of the change**
- If `paho-mqtt` is not installed or the broker cannot be reached, the monitor runs exactly as before. It prints `[mqtt] not connected …` at start, and `relay NOT commanded` at each TRIP.
- MQTT runs on its own background thread. The only wait is `wait_for_publish(timeout=3)`, once per TRIP (and TRIPs are at most one per `TRIP_HOLD_SECONDS`).
- Works with paho-mqtt 2.x (preferred). The 1.x construction and callback forms are also accepted, through a fallback.

**Message sent** (topic `hostel/room101/control`, QoS 1):
```json
{"command": "TRIP_RELAY", "reason": "Instant overload: 1563 W > 1500 W", "power": 1563.3}
```
This matches the firmware contract `{"command":"TRIP_RELAY"}`; the extra `reason` / `power` keys are for logging and are ignored by the firmware's command check.
If the firmware publishes JSON like `{"room":"101","ack":"TRIP_RELAY","state":"OPEN","trips":1}` to `hostel/room101/ack`, it is printed as `[mqtt] ACK from room 101 …`.

## Demo sequence
Before the demo, set the node's own limit above the AI limits, so the **AI trips first and the trip is logged**
(publish to `hostel/room101/control`, e.g. from the HiveMQ web client or MQTT Explorer):
```json
{"command":"UPDATE_LIMIT","value":2000}
```
**With the real node (Supabase):** `uv run python app.py` → expect `[mqtt] connected — AI TRIP will be delivered to the room relay`.
Switch on a load above 1000 W for 30 s (or above 1500 W) → red TRIP block → `[mqtt] published TRIP_RELAY to hostel/room101/control` → the relay opens, buzzer, LCD shed screen → the relay comes back after 30 s (firmware auto-restore).

**Without hardware (CSV demo):**
Terminal 1 `uv run python simulate_live.py --history 7`, Terminal 2 `uv run python app.py --source csv`, then type `heater` + Enter in terminal 1.
If an ESP32 is online and subscribed, it will really trip from the simulated heater.

## Rollback
1. `monitor.py`: remove Edit A (the `import json` / optional `paho` import block), Edit B (the MQTT block at the end of `__init__` and the 4 helper methods), Edit C (the `self._command_relay(...)` line in `_send_trip`).
2. `config.py`: delete the `MQTT (ESP32 relay command channel)` block.
3. `requirements.txt`: delete `paho-mqtt>=2.0`; then `uv remove paho-mqtt`.

Quick switch-off without code changes: `MQTT_ENABLED = False` in `config.py`.

## Caveats
- **30 s auto-restore** in the firmware is for the demo only. For real use, remove it and require an explicit `RESET_RELAY`.
- **Trips made by the firmware's own backstop are not visible to Python** (they are not in `events.csv` or on the dashboard). That's why the node limit is set to 2000 W for demos (above).
- **`broker.hivemq.com` is public, with no authentication.** Anyone who knows the topic can publish `TRIP_RELAY` / `RESET_RELAY`. For real use: a private broker with username/password and TLS (port 8883).
- **Rotate the Supabase anon key** before any public showing; it is in `.env` (never committed).
- A trip from the simulator demo is sent to the real topic. If the ESP32 is online it will open the relay — set `MQTT_ENABLED = False` for a simulator-only demo.

## Verification done (sandbox)
- `pytest`: the repo has no tests (`collected 0 items`), so nothing to run.
- `python -c "import monitor"` without paho installed: OK (`_mqtt = None`).
- Online path (local MQTT broker + a fake ESP32 subscriber; config pointed at 127.0.0.1 for the test only): TRIP → `[mqtt] published TRIP_RELAY` → the subscriber received the JSON above → an ACK was printed. The TRIP row was in `events.csv` and the dashboard banner was active.
- Offline path (`broker.hivemq.com` not resolvable): the monitor started with `[mqtt] not connected (…)`, a TRIP still printed and logged with `relay NOT commanded`, and the dashboard returned HTTP 200, with no tracebacks.
- Not tested here: the real HiveMQ broker and the real ESP32 (no internet MQTT access from the sandbox).
