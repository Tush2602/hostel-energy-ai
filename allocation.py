"""Simulated temporary appliance allocations for the student demo page.
NO MQTT, NO relay command, NO change to the real trip limits in config.py.

Rooms 102-104 are dummy rooms: their limits and the hostel capacity below are example numbers.
Room 101 is the REAL room (PZEM + ESP32 + relay). Its limit is the real trip limit from config.py,
and a simulated "permission" cannot raise it. So if the appliance draws more than the real trip
limit, a request for Room 101 is refused with an explanation instead of pretending it is allowed.
"""
import os
import sqlite3
import time
from contextlib import closing

import config

DB = os.environ.get("ALLOCATION_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data",
                                                  "allocation_demo.sqlite3"))
# Example demonstration parameters for the DUMMY rooms / hostel, NOT electrical ratings.
CAPACITY_W = 2400
BASE_LOAD_W = 1200
NORMAL_LIMIT_W = 500
TEMP_LIMIT_W = 1100
APPLIANCE = "Kettle"
APPLIANCE_W = 600                # our measured kettle drew ~600 W on the real recorded day
DURATION_SECONDS = 120           # short expiry for the demo
REAL_ROOM = "101"
ROOMS = ("101", "102", "103", "104")


def real_limit_w():
    """The power Room 101 can draw for the whole kettle run without the monitor sending TRIP.
    The kettle runs longer than TRIP_SUSTAINED_SECONDS, so both trip rules apply."""
    return min(config.TRIP_INSTANT_W, config.TRIP_SUSTAINED_W)


def real_room_blocked():
    """None if the appliance fits under Room 101's real trip limit, else the reason it cannot be allowed."""
    limit = real_limit_w()
    if APPLIANCE_W > limit:
        return (f"Room 101 is a real room. Its trip limit in config.py is {limit:g} W, and a {APPLIANCE_W} W "
                f"{APPLIANCE.lower()} would trip it. This demo cannot raise the real limit, so the request is off "
                f"for Room 101. Try a dummy room.")
    return None


def connect():
    os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)
    c = sqlite3.connect(DB, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS reservations (room TEXT PRIMARY KEY, expires REAL NOT NULL)")
    return c


def _room(r, active):
    if r == REAL_ROOM:
        blocked = real_room_blocked()
        return {"id": r, "real_device_exists": True, "active": r in active, "expires_at": active.get(r),
                "limit_w": real_limit_w(), "limit_is_real": True,
                "trip_instant_w": config.TRIP_INSTANT_W, "trip_sustained_w": config.TRIP_SUSTAINED_W,
                "trip_sustained_s": config.TRIP_SUSTAINED_SECONDS,
                "can_request": blocked is None, "blocked_reason": blocked}
    return {"id": r, "real_device_exists": False, "active": r in active, "expires_at": active.get(r),
            "limit_w": TEMP_LIMIT_W if r in active else NORMAL_LIMIT_W, "limit_is_real": False,
            "normal_limit_w": NORMAL_LIMIT_W, "temp_limit_w": TEMP_LIMIT_W,
            "can_request": True, "blocked_reason": None}


def snapshot(c, now):
    rows = c.execute("SELECT room, expires FROM reservations WHERE expires > ?", (now,)).fetchall()
    active = {r["room"]: r["expires"] for r in rows}
    reserved = len(active) * APPLIANCE_W
    return {"mode": "simulation", "capacity_w": CAPACITY_W, "base_load_w": BASE_LOAD_W,
            "reserved_w": reserved, "available_w": max(0, CAPACITY_W - BASE_LOAD_W - reserved),
            "appliance": APPLIANCE, "appliance_w": APPLIANCE_W, "duration_seconds": DURATION_SECONDS,
            "server_time": now, "rooms": [_room(r, active) for r in ROOMS]}


def state():
    with closing(connect()) as c:
        return snapshot(c, time.time())


def request_permission(room):
    if room not in ROOMS:
        return False, "Unknown room."
    if room == REAL_ROOM and real_room_blocked():
        return False, real_room_blocked()
    with closing(connect()) as c:
        try:
            c.execute("BEGIN IMMEDIATE")              # one writer at a time -> no double booking
            now = time.time()
            c.execute("DELETE FROM reservations WHERE expires <= ?", (now,))
            s = snapshot(c, now)
            if any(r["id"] == room and r["active"] for r in s["rooms"]):
                c.rollback()
                return False, "This room already has an active request."
            if s["available_w"] < APPLIANCE_W:
                c.rollback()
                return False, "Not enough simulated capacity. Try again later."
            c.execute("INSERT INTO reservations(room, expires) VALUES (?, ?)", (room, now + DURATION_SECONDS))
            c.commit()
            if room == REAL_ROOM:
                return True, (f"Simulated permission granted. No device command was sent; the {APPLIANCE_W} W "
                              f"{APPLIANCE.lower()} is within Room 101's real {real_limit_w():g} W trip limit.")
            return True, "Simulated permission granted; no device command was sent."
        except Exception:
            c.rollback()
            raise


def cancel(room):
    if room not in ROOMS:
        return False, "Unknown room."
    with closing(connect()) as c:
        result = c.execute("DELETE FROM reservations WHERE room=? AND expires > ?", (room, time.time()))
        return (True, "Simulation cancelled.") if result.rowcount else (False, "No active request.")
