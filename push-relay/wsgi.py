"""Gunicorn entry point: `gunicorn -w 1 --threads 8 wsgi:app`.

One worker: the rate limits and the FCM quota breaker live in this process's
memory, so more workers would multiply every limit.
"""

import logging
import os

from providers import build_senders
from relay import RelayConfig, create_app

logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')
# httpx logs every request URL at INFO; keep only its warnings.
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

app = create_app(RelayConfig.from_env(os.environ), build_senders(os.environ))
