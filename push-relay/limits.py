"""Bounded, thread-safe, in-memory token buckets."""

import ipaddress
import logging
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Optional

DEFAULT_MAX_KEYS = 10_000
_NAT64 = ipaddress.IPv6Network('64:ff9b::/96')

logger = logging.getLogger('push_relay')


@dataclass(frozen=True)
class Rate:
    count: int
    period_s: int
    burst: int

    def __post_init__(self):
        if self.count < 1 or self.period_s < 1 or self.burst < 1:
            raise ValueError('rate count, period and burst must be positive')


def source_keys(remote_addr: Optional[str]) -> tuple[str, Optional[str]]:
    """The IPv4 address or IPv6 /64 a single host can rotate within, and for IPv6 its /48."""
    try:
        ip = ipaddress.ip_address(remote_addr or '')
    except ValueError:
        logger.debug('unparsable remote address')
        return 'unknown', None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    elif ip.version == 6 and ip in _NAT64:
        ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip.version == 4:
        return str(ip), None
    return (
        str(ipaddress.IPv6Network((ip, 64), strict=False)),
        str(ipaddress.IPv6Network((ip, 48), strict=False)),
    )


class Limiter:
    """One token bucket per key, at most `max_keys` of them.

    Past the bound, every bucket that has fully refilled is dropped first: it carries
    no state. Only if none has does the least recently used key go.
    """

    def __init__(
        self,
        rate: Rate,
        max_keys: int = DEFAULT_MAX_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._per_s = rate.count / rate.period_s
        self._burst = float(rate.burst)
        self._max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()
        # No bucket is full before this time, so eviction can skip the sweep until then.
        self._next_full = math.inf

    def _full_at(self, tokens: float, stamp: float) -> float:
        return stamp + (self._burst - tokens) / self._per_s

    def take(self, key: str) -> int:
        """Spend one token. Returns 0 if allowed, else whole seconds to wait."""
        with self._lock:
            # Read under the lock so a stale stamp never makes elapsed time negative.
            now = self._clock()
            tokens, stamp = self._buckets.pop(key, (self._burst, now))
            tokens = min(self._burst, tokens + (now - stamp) * self._per_s)
            allowed = tokens >= 1
            if allowed:
                tokens -= 1
            self._buckets[key] = (tokens, now)
            self._next_full = min(self._next_full, self._full_at(tokens, now))
            if len(self._buckets) > self._max_keys:
                self._evict(now)
        return 0 if allowed else max(1, math.ceil((1 - tokens) / self._per_s))

    def wait(self, key: str) -> int:
        """take() without spending: 0 if a token is there, else whole seconds until one is."""
        with self._lock:
            now = self._clock()
            tokens, stamp = self._buckets.get(key, (self._burst, now))
            tokens = min(self._burst, tokens + (now - stamp) * self._per_s)
        return 0 if tokens >= 1 else max(1, math.ceil((1 - tokens) / self._per_s))

    def refund(self, key: str) -> None:
        """Give back one token spent by take(), e.g. for a send the provider did not accept."""
        with self._lock:
            now = self._clock()
            tokens, stamp = self._buckets.pop(key, (self._burst, now))
            tokens = min(self._burst, tokens + (now - stamp) * self._per_s + 1)
            self._buckets[key] = (tokens, now)
            self._next_full = min(self._next_full, self._full_at(tokens, now))

    def _evict(self, now: float) -> None:
        if now >= self._next_full:
            for key in [k for k, (t, s) in self._buckets.items() if self._full_at(t, s) <= now]:
                del self._buckets[key]
            self._next_full = min((self._full_at(t, s) for t, s in self._buckets.values()), default=math.inf)
        while len(self._buckets) > self._max_keys:
            self._buckets.popitem(last=False)

    def __len__(self) -> int:
        with self._lock:
            return len(self._buckets)

    def __contains__(self, key: str) -> bool:
        with self._lock:
            return key in self._buckets


class Holds:
    """Keys a provider asked us to stop sending to, each until its own time; at most `max_keys`."""

    def __init__(self, max_keys: int = DEFAULT_MAX_KEYS, clock: Callable[[], float] = time.monotonic):
        self._max_keys, self._clock = max_keys, clock
        self._lock = threading.Lock()
        self._until: OrderedDict[str, float] = OrderedDict()

    def hold(self, key: str, seconds: int) -> None:
        with self._lock:
            now = self._clock()
            self._until.pop(key, None)
            self._until[key] = now + seconds
            for old in [k for k, until in self._until.items() if until <= now]:
                del self._until[old]
            while len(self._until) > self._max_keys:
                self._until.popitem(last=False)

    def wait(self, key: str) -> int:
        """0 if `key` is not held, else whole seconds left."""
        with self._lock:
            left = self._until.get(key, 0.0) - self._clock()
            if left <= 0:
                self._until.pop(key, None)
                return 0
        return max(1, math.ceil(left))

    def __len__(self) -> int:
        with self._lock:
            return len(self._until)
