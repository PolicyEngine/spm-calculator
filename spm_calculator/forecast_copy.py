"""Pickle and copy support for ``SPMForecast``.

``SPMForecast`` keeps its indexes in ``MappingProxyType`` objects, which
``pickle`` and ``copy.deepcopy`` refuse. The class lives in
``rolling_forecast.py``, whose bytes are part of the canonical forecast's
``code_sha256``. Editing that file would reseal the forecast and change the
``content_sha256`` that installed configurations pin, so the support is
registered here with ``copyreg`` instead.

Importing this module registers a reducer for exactly ``SPMForecast``,
unless one is already registered. ``PolicyEngineSPMProvider`` imports it once
it has accepted its arguments, so a PolicyEngine system holding a provider
pickles and deep-copies. Code that pickles a bare forecast without building a
provider imports this module first. Subclasses are not registered: a
subclass may carry state this reducer would drop, so it keeps its own
pickling.

A pickle carries the forecast's content hash and canonical JSON, and rebuilds
it with ``SPMForecast.from_dict``, which recomputes and checks the hash.
Within one process, a copy or an unpickled payload reuses the live forecast
last copied or loaded under that hash, but only when its canonical JSON
matches the payload byte for byte. The forecast is immutable, so sharing it
is safe and avoids re-parsing a large document on every deep copy.
"""

from __future__ import annotations

import copyreg
import json
import os
import threading
import weakref

from .release import _hash
from .rolling_forecast import SPMForecast

_LIVE: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
# Held only while rebuilding from a payload, so concurrent cold loads of a
# forecast parse it once. Copies of live forecasts never take it.
_REBUILD_LOCK = threading.Lock()


def _reset_after_fork():
    # A fork can copy the lock held by a thread that does not exist in the
    # child, so the child starts with a fresh one.
    global _REBUILD_LOCK
    _REBUILD_LOCK = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _matching_live(content_sha256, canonical_json):
    live = _LIVE.get(content_sha256)
    if live is not None and (
        canonical_json is live._json or canonical_json == live._json
    ):
        return live
    return None


def _restore(content_sha256, canonical_json):
    content_sha256 = _hash(content_sha256, "content_sha256")
    live = _matching_live(content_sha256, canonical_json)
    if live is not None:
        return live
    with _REBUILD_LOCK:
        live = _matching_live(content_sha256, canonical_json)
        if live is not None:
            return live
        forecast = SPMForecast.from_dict(
            json.loads(canonical_json), expected_sha256=content_sha256
        )
        _LIVE[content_sha256] = forecast
        return forecast


def _reduce(forecast):
    # Keep the forecast being copied as the live one, so a copy returns it.
    _LIVE[forecast.content_sha256] = forecast
    return _restore, (forecast.content_sha256, forecast._json)


if SPMForecast not in copyreg.dispatch_table:
    copyreg.pickle(SPMForecast, _reduce)
