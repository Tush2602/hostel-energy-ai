"""
app.py - START THE LIVE SYSTEM:
    python app.py                    real setup: reads the Supabase table (keys in .env)
    python app.py --source csv       demo mode: reads data/live_data.csv (use with simulate_live.py)
Then open  http://127.0.0.1:8000

It starts the monitor (reads new readings, trips, alerts, forecasts) in the background
and serves the dashboard. The dashboard asks /api/state every 2 seconds for fresh numbers.
"""
import argparse
import hmac
import logging
import math
import threading
import time
import webbrowser

from flask import Flask, jsonify, request, send_from_directory

import billing
import config
from monitor import Monitor

app = Flask(__name__, static_folder=None)
logging.getLogger("werkzeug").setLevel(logging.ERROR)      # keep the console for alerts / trips only
monitor = None                                             # created in __main__ (needs the --source choice)


@app.route("/")
def index():
    return send_from_directory("dashboard", "index.html")


@app.route("/<path:name>")
def files(name):
    return send_from_directory("dashboard", name)


def no_nan(x):
    """Blank readings (NaN) are not allowed in JSON -> send them as null (empty) instead."""
    if isinstance(x, dict):
        return {k: no_nan(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [no_nan(v) for v in x]
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return x


@app.route("/api/state")
def state():
    return jsonify(no_nan(monitor.get_state()))


@app.route("/api/billing/settings", methods=["POST"])
def billing_settings():
    """Manager changes the free allowance / rate. The dashboard has no user accounts, so this needs the
    MANAGER_PIN from .env (checked here on the server - hiding the form would not protect anything).
    JSON only: a browser cannot send a cross-site JSON request to this server without a CORS preflight,
    which Flask does not approve, so other web pages cannot change the settings."""
    enabled, note = billing.web_editing()
    if not enabled:
        return jsonify({"ok": False, "error": note}), 403
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        return jsonify({"ok": False, "error": "Request from another site refused"}), 403
    body = request.get_json(silent=True) if request.is_json else None
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Send JSON"}), 400
    pin = str(body.get("pin", ""))
    if not hmac.compare_digest(pin.encode(), config.MANAGER_PIN.encode()):
        time.sleep(1)                                   # slows down guessing
        return jsonify({"ok": False, "error": "Wrong manager PIN"}), 403
    try:
        saved = billing.save_settings(body.get("allowance_kwh"), body.get("rate_per_kwh"))
    except billing.SettingsError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    if monitor is not None:
        with monitor.lock:
            monitor._cache = (None, None)                # show the new values on the next refresh
    print(f"[billing] settings changed from the dashboard: allowance {saved['allowance_kwh']:g} kWh/month, "
          f"rate Rs {saved['rate_per_kwh']:g}/kWh")
    return jsonify({"ok": True, "settings": saved})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["supabase", "csv"], default=config.DATA_SOURCE,
                    help="where the live readings come from (default from config.py)")
    ap.add_argument("--student-demo", action="store_true", help="start a separate, unauthenticated student demo server")
    ap.add_argument("--student-host", default="127.0.0.1", help="student demo bind address (0.0.0.0 exposes it on your network)")
    ap.add_argument("--student-port", type=int, default=5050)
    args = ap.parse_args()
    monitor = Monitor(args.source)
    print(f"Reading    : {monitor.reader.file}")
    print(f"AI models  : forecast {'OK' if monitor.forecaster else 'MISSING (run train.py)'}, "
          f"anomaly {'OK' if monitor.anomaly else 'MISSING (run train.py)'}")
    print(f"TRIP rules : > {config.TRIP_INSTANT_W} W instantly, or > {config.TRIP_SUSTAINED_W} W "
          f"for {config.TRIP_SUSTAINED_SECONDS} s")
    print(f"Billing    : {billing.web_editing()[1]}")
    stop = threading.Event()
    threading.Thread(target=monitor.run_forever, args=(stop,), daemon=True).start()
    if args.student_demo:
        from student_server import create_student_app
        student_app = create_student_app(monitor)
        print(f"Student DEMO: http://{args.student_host}:{args.student_port}/ (no login, simulation only)")
        threading.Thread(target=lambda: student_app.run(host=args.student_host, port=args.student_port, debug=False, threaded=True, use_reloader=False), daemon=True).start()
    url = f"http://127.0.0.1:{config.DASHBOARD_PORT}"
    print(f"Dashboard  : {url}   (Ctrl+C to stop)\n")
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=config.DASHBOARD_PORT, debug=False, threaded=True)
