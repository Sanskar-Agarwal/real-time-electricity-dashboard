"""WSGI entry point: ``gunicorn --workers 1 --threads 8 nem_dashboard.dashboard.wsgi:server``.

The live state lives in process memory, so run a single worker and scale
with threads; each extra worker would hold its own MQTT subscription.
"""

from nem_dashboard.dashboard.app import build_app

app = build_app()
server = app.server
