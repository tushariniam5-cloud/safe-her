"""
In-process IP-based rate limiter for the login endpoint.

Tracks failed login attempts per remote IP address using a module-level dict.
State is local to the running process and resets on restart.  This is
sufficient for a single-process development server.  For multi-process
production deployments, replace this with a Redis-backed solution such as
flask-limiter with a Redis storage backend.

Limits:
- 5 failed attempts within a 15-minute sliding window triggers a lockout.
- Successful login clears the counter for that IP.
"""
import threading
import time
from collections import deque

_lock = threading.Lock()
# Maps ip_address -> deque of failure timestamps (seconds, float).
_failed: dict[str, deque] = {}

WINDOW_SECONDS = 15 * 60  # 15-minute window
MAX_ATTEMPTS = 5           # maximum failures before lockout


def record_failure(ip: str) -> None:
    """Record a failed login attempt for the given IP."""
    now = time.monotonic()
    with _lock:
        if ip not in _failed:
            _failed[ip] = deque()
        bucket = _failed[ip]
        bucket.append(now)
        _prune(bucket, now)


def record_success(ip: str) -> None:
    """Clear failure history after a successful login."""
    with _lock:
        _failed.pop(ip, None)


def is_blocked(ip: str) -> bool:
    """Return True if the IP has exceeded the allowed failure count."""
    now = time.monotonic()
    with _lock:
        bucket = _failed.get(ip)
        if bucket is None:
            return False
        _prune(bucket, now)
        return len(bucket) >= MAX_ATTEMPTS


def seconds_until_unblocked(ip: str) -> int:
    """Return the number of seconds until the oldest recorded failure expires."""
    now = time.monotonic()
    with _lock:
        bucket = _failed.get(ip)
        if not bucket:
            return 0
        oldest = bucket[0]
        remaining = int(WINDOW_SECONDS - (now - oldest)) + 1
        return max(remaining, 0)


def _prune(bucket: deque, now: float) -> None:
    """Remove timestamps older than the window (call while holding _lock)."""
    cutoff = now - WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
