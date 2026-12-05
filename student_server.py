"""Separate student DEMO server. No physical-control commands, no authentication."""
import math
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory
import allocation


def clean(v):
    if isinstance(v, dict): return {k: clean(x) for k,x in v.items()}
    if isinstance(v, (list, tuple)): return [clean(x) for x in v]
    if isinstance(v, float) and not math.isfinite(v): return None
    return v


def student_billing(b):
    """Only what a student needs. Manager-only details (how/where settings are edited) are not sent."""
    if not b:
        return None
    st = b.get('settings') or {}
    return {'today': b.get('today'), 'month': b.get('month'), 'computed_at': b.get('computed_at'),
            'settings': {'allowance_kwh': st.get('allowance_kwh'), 'rate_per_kwh': st.get('rate_per_kwh'),
                         'configured': st.get('configured'), 'message': st.get('message')}}


def create_student_app(monitor=None):
    app = Flask(__name__, static_folder=None)

    @app.get('/')
    def page():
        return send_from_directory(Path(__file__).resolve().parent / 'student', 'index.html')

    @app.get('/api/student')
    def student_state():
        # This public demo endpoint exposes only Room 101 billing, not manager controls.
        if monitor is None:
            return jsonify(ready=False, message='Billing unavailable in standalone simulation.')
        try:
            s = monitor.get_state()
            if not s.get('ready'):
                return jsonify(ready=False, message='Waiting for Room 101 readings.')
            result = {'ready': True, 'billing': student_billing(s.get('billing')), 'online': s.get('online'),
                      'last_time': s.get('last_time')}
            response = jsonify(clean(result)); response.headers['Cache-Control'] = 'no-store'
            return response
        except Exception:
            app.logger.exception('Could not retrieve billing state')
            return jsonify(ready=False, message='Billing currently unavailable.'), 503

    @app.get('/api/allocation')
    def allocation_state():
        response = jsonify(allocation.state()); response.headers['Cache-Control'] = 'no-store'
        return response

    @app.post('/api/allocation/<room>/<action>')
    def allocation_change(room, action):
        origin = request.headers.get('Origin')
        if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
            return jsonify(message='Origin not permitted.'), 403
        if action == 'request': ok, message = allocation.request_permission(room)
        elif action == 'cancel': ok, message = allocation.cancel(room)
        else: return jsonify(message='Unknown action.'), 404
        return jsonify(message=message, state=allocation.state()), 200 if ok else 409

    return app

if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser(description='Student demo only; does not start monitor or MQTT')
    p.add_argument('--host', default='127.0.0.1'); p.add_argument('--port', type=int, default=5050)
    args=p.parse_args()
    print('SIMULATION ONLY: No hardware commands, no live billing, no authentication.')
    create_student_app().run(host=args.host, port=args.port, debug=False, threaded=True)
