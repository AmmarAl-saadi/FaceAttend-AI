import requests
import threading
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Global HTTP Session for all agent modules.
# Reuses the TCP socket to prevent freezing the single-threaded PHP built-in server on Windows.
session = requests.Session()

# Configure retries to handle brief API hiccups
retries = Retry(total=2, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
session.mount('http://', HTTPAdapter(max_retries=retries))
session.mount('https://', HTTPAdapter(max_retries=retries))

_lock = threading.Lock()

def get(*args, **kwargs):
    with _lock:
        return session.get(*args, **kwargs)

def post(*args, **kwargs):
    with _lock:
        return session.post(*args, **kwargs)
