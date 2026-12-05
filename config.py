"""
config.py - ALL settings of the project in one place.
Change values here; no other file needs to be edited.
Secret keys are NOT written here - they go in the .env file (see .env.example), which is never pushed to GitHub.
"""
import os

from dotenv import load_dotenv

load_dotenv()                            # reads SUPABASE_URL / SUPABASE_KEY from the .env file

# ---------------------------------------------------------------- where the live readings come from
DATA_SOURCE = "supabase"                 # "supabase" = hardware sends rows to Supabase (real setup)
                                         # "csv"      = local CSV file (simulate_live.py demo)
                                         # can also be chosen when starting:  python app.py --source csv
SUPABASE_URL = os.getenv("SUPABASE_URL", "")   # e.g. https://abcdxyz.supabase.co   (from .env)
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")   # the anon / publishable key        (from .env)
SUPABASE_TABLE = "pzem_logs"             # table the ESP32 code inserts into
HISTORY_DAYS = 8                         # at start, load this many past days (for forecasts + 7-day chart)

# ---------------------------------------------------------------- files
LIVE_CSV = "data/live_data.csv"          # used when DATA_SOURCE = "csv" (the simulator writes here)
                                         # (can also be a FOLDER: then the newest .csv inside is used)
RAW_REAL_LOG = "data/raw/pzem_logs_rows.csv"   # the real day we recorded (used for cleaning + testing)
CLEAN_REAL_DAY = "data/clean_real_day.csv"     # output of data_cleaning.py
TRAINING_DATA = "data/training_data.csv.gz"    # output of generate_data.py: our room, every 20 s
HOSTEL_HOURLY = "data/hostel_hourly.csv.gz"    # output of generate_data.py: hourly energy of 40 rooms
FORECAST_LOG = "data/forecasts.csv"      # every daily forecast is saved here (never changed later)
EVENT_LOG = "data/events.csv"            # every alert / trip is saved here

FORECAST_MODEL = "models/forecast_model.joblib"
ANOMALY_MODEL = "models/anomaly_model.joblib"
METRICS_FILE = "models/metrics.json"     # model scores, shown on the dashboard
REPORT_DIR = "reports"                   # training charts (PNG) for the project report

# ---------------------------------------------------------------- time
TIMEZONE = "Asia/Kolkata"                # all charts / days / hours are in Indian time
SAMPLE_SECONDS = 20                      # hardware writes one row about every 20 s
MAX_GAP_SECONDS = 60                     # longer silence = data missing (no energy is added for it)
NO_DATA_SECONDS = 90                     # no new row for this long -> dashboard shows "NO DATA"

# ---------------------------------------------------------------- college calendar (known in advance)
# Students study late during exams -> more energy at night. The forecast model uses this.
EXAM_PERIODS = [("2026-05-18", "2026-05-31"),     # end-sem (even semester)
                ("2026-09-21", "2026-10-04"),     # mid-sem
                ("2026-11-16", "2026-11-29")]     # end-sem (odd semester)  <- update for your college

# ---------------------------------------------------------------- safety rules (TRIP)
TRIP_INSTANT_W = 300                    # any single reading above this -> TRIP immediately
TRIP_SUSTAINED_W = 300                 # above this ...
TRIP_SUSTAINED_SECONDS = 30              # ... continuously for this long -> TRIP
TRIP_HOLD_SECONDS = 120                  # after a trip, do not send another trip for this long

# ---------------------------------------------------------------- other alerts
OVER_VOLTAGE_V = 253                     # 230 V + 10 %
UNDER_VOLTAGE_V = 195                    # 230 V - 15 %
ANOMALY_PROBABILITY = 0.5                # ML model: above this = "heating appliance detected"
ANOMALY_CONFIRM_READINGS = 2             # ... for this many readings in a row (avoids false alarms)
ALERT_END_SECONDS = 60                   # an alert ends only after its cause is gone for this long
BANNED_APPLIANCES = ["iron", "induction", "heater/rod"]   # not allowed in rooms -> ALERT
                                         # (kettle is detected and shown, but treated as allowed; add
                                         #  "kettle" here if your hostel bans it)

# ---------------------------------------------------------------- bill
RATE_PER_KWH = 7.0                       # Rs per unit (flat rate)

# ---------------------------------------------------------------- free allowance + extra bill (billing.py)
# The manager's saved values (dashboard form or `python billing.py --allowance 30 --rate 7`) are kept in
# BILLING_SETTINGS_FILE and win over these defaults. Until the manager saves, no extra bill is estimated.
FREE_ALLOWANCE_KWH = None                # monthly free kWh per room; None = "not set by the manager yet"
BILLING_SETTINGS_FILE = "data/billing_settings.json"
BILL_MIN_COVERAGE = 0.99                 # readings must cover >= 99 % of the period, else "partial data" warning
MANAGER_PIN = os.getenv("MANAGER_PIN", "")   # from .env; empty = settings cannot be changed from the dashboard

# ---------------------------------------------------------------- live loop / dashboard
POLL_SECONDS = 2                         # how often the CSV is checked for new rows
DASHBOARD_PORT = 8000

# ---------------------------------------------------------------- MQTT (ESP32 relay command channel)
MQTT_BROKER   = "broker.hivemq.com"
MQTT_PORT     = 1883
TOPIC_CMD     = "hostel/room101/control"   # the ESP32 subscribes here
TOPIC_ACK     = "hostel/room101/ack"       # optional; harmless if firmware never publishes
MQTT_ENABLED  = False
