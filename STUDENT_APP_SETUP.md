# Student phone page — setup and testing

A second, phone-friendly page for students. It runs next to the manager dashboard:

| What | Address | Who |
|---|---|---|
| Manager dashboard (unchanged) | `http://127.0.0.1:8000` | only the laptop running `app.py` |
| Student page | `http://<LAPTOP-IP>:5050` | phones on the same private Wi-Fi / hotspot |

## What is real and what is simulated
- **Real:** Room 101's energy and extra bill. They come from the same `billing.py` numbers as the manager dashboard,
  including the "partial data" / "no recent reading" warnings. Room 101's **trip limit** shown on the page is the
  real one from `config.py` (`TRIP_INSTANT_W`, `TRIP_SUSTAINED_W`).
- **Simulated:** temporary appliance permissions, the hostel capacity (2400 W, 1200 W base load), and Rooms 102–104.
  No MQTT message is sent, no relay is switched, and the real trip limits are never changed.
- **Room 101 and the kettle:** a simulated permission cannot raise the real trip limit. With the current
  `config.py` (300 W), a 600 W kettle would trip Room 101, so the page refuses the request for Room 101 and says why.
  If you raise the limits in `config.py` above 600 W, the request becomes possible (still simulation only).
- **No login.** Anyone who can open port 5050 can pick any room and see Room 101's bill. The page only shows the
  student billing numbers; it cannot change the allowance, rate or PIN (those stay on the manager dashboard).
  Use it on a private, trusted network only; never expose it to the internet.

## Files in this update
New: `allocation.py`, `student_server.py`, `student/index.html`, `tests/test_allocation.py`,
`tests/test_student_server.py`, `STUDENT_APP_SETUP.md`.
Replaced: `app.py` (adds the `--student-demo` options; nothing else changed), `.gitignore` (ignores the demo database).
**Not included on purpose:** `config.py`, `.env`, models and data — your own copies stay as they are
(including your `MQTT_ENABLED` and trip-limit settings).

## Run it
1. Run the tests: `uv run python -m pytest tests -q` → all should pass (55).
2. Make sure the allowance is set: `uv run python billing.py --show` (set it with `--allowance 30 --rate 7`).
3. Start everything:
   - real hardware: `uv run python app.py --student-demo --student-host 0.0.0.0`
   - demo without hardware (2 terminals): `uv run python simulate_live.py --history 7` and
     `uv run python app.py --source csv --student-demo --student-host 0.0.0.0`
     (set `MQTT_ENABLED = False` first for a simulator-only demo, so a simulated overload cannot trip the real relay)
4. On the laptop: `http://127.0.0.1:5050` (student page) and `http://127.0.0.1:8000` (manager dashboard).
5. On the phone (same Wi-Fi/hotspot): run `ipconfig` on the laptop, take the IPv4 address of the active connection,
   open `http://<that-address>:5050`. If it does not open, allow Python through Windows Firewall for **private**
   networks. College Wi-Fi often blocks phone↔laptop traffic; a phone hotspot usually works.

Student page alone, without the monitor (billing then says "unavailable"):
`uv run python student_server.py --host 0.0.0.0`

## What to check
- Room 101: real trip limit (300 W with the current config) and the red "would trip" message; button disabled.
- Room 101 billing matches the manager dashboard's "Today" and "This month" cards.
- Room 102: request → "2m 00s left", available 1200 → 600 W. Room 103: request → available 0 W.
  Room 104: button says "Not enough simulated capacity". Cancel one (or wait 2 min) → capacity comes back.
- Stop the CSV simulator for 2 minutes → the student page shows "NO RECENT READING" and a warning.

## Needed before real appliance control
Student login with room-level authorization, HTTPS, a private MQTT broker with TLS and passwords, device
acknowledgements, electrician-approved limits, a real hostel capacity meter, reservations that expire safely on the
ESP32 itself, and failing closed when data is missing. Physical protection remains the MCB/RCCB.
