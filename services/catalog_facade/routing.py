"""Decides which version answers a search: the canary split."""
from __future__ import annotations

import hashlib
import os
import pathlib
import random
import threading
import time


class CanaryConfig:
    """Reads the v2 share (0-100) from a file mounted from the `search-canary`
    ConfigMap, re-reading it at most every `refresh_s` seconds, so
    `scripts/canary.sh set 25` takes effect without a restart."""

    def __init__(self, path: str | None, default_percent: float = 0.0, refresh_s: float = 5.0):
        self.path = pathlib.Path(path) if path else None
        self.default = default_percent
        self.refresh_s = refresh_s
        self._value = default_percent
        self._read_at = 0.0
        self._lock = threading.Lock()

    def percent(self) -> float:
        with self._lock:
            if time.monotonic() - self._read_at >= self.refresh_s:
                self._value = self._read()
                self._read_at = time.monotonic()
            return self._value

    def _read(self) -> float:
        if self.path and self.path.exists():
            try:
                return min(100.0, max(0.0, float(self.path.read_text().strip())))
            except ValueError:
                return self.default
        return self.default


def choose_version(percent: float, forced: str | None = None, user_id: str | None = None,
                   rng: random.Random | None = None) -> str:
    """forced ('v1'/'v2') wins; a user id gets a stable bucket so one shopper
    sees one version; otherwise a random draw."""
    if forced in ("v1", "v2"):
        return forced
    if percent <= 0:
        return "v1"
    if percent >= 100:
        return "v2"
    if user_id:
        bucket = int(hashlib.sha256(user_id.encode()).hexdigest()[:8], 16) % 10000 / 100.0
    else:
        bucket = (rng or random).random() * 100
    return "v2" if bucket < percent else "v1"


def from_env() -> CanaryConfig:
    return CanaryConfig(
        os.environ.get("CANARY_FILE", "/config/canary/v2_percent"),
        default_percent=float(os.environ.get("V2_PERCENT_DEFAULT", "0")),
    )
