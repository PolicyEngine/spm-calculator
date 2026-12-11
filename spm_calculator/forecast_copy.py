"""Pickle and copy support for ``SPMForecast``.

``SPMForecast`` keeps its indexes in ``MappingProxyType`` objects, which
``pickle`` and ``copy.deepcopy`` refuse. The class lives in
``rolling_forecast.py``, whose bytes are part of the canonical forecast's
``code_sha256``. Editing that file would reseal the forecast and change the
``content_sha256`` that installed configurations pin, so the support is
registered here with ``copyreg`` instead.

Importing this module registers ``SPMForecast``. ``PolicyEngineSPMProvider``
imports it once it has accepted a forecast, and registers that forecast's
exact class, so a PolicyEngine system holding a provider pickles and
deep-copies. Other callers can import this module, or call ``register`` for a
subclass, before pickling a bare forecast.

A pickle carries the forecast's class, content hash and canonical JSON, and
rebuilds it with ``from_dict``, which recomputes and checks the hash. Within
one process, copies and unpickled forecasts reuse a live instance of the same
class only when its canonical JSON matches the payload byte for byte. The
forecast is immutable, so sharing it is safe and avoids re-parsing a large
document on every deep copy.
"""

from __future__ import annotations

import copyreg
import json
import threading
import weakref

from .release import _hash
from .rolling_forecast import SPMForecast

_LIVE: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
# Serialises cache updates and rebuilds, so concurrent misses for one
# forecast parse its document once.
_LOCK = threading.RLock()


def _matching_live(key, canonical_json):
    live = _LIVE.get(key)
    if live is not None and (
        canonical_json is live._json or canonical_json == live._json
    ):
        return live
    return None


def _restore(cls, content_sha256, canonical_json):
    if not (isinstance(cls, type) and issubclass(cls, SPMForecast)):
        raise TypeError(
            "A pickled SPM forecast must name an SPMForecast class"
        )
    key = (cls, _hash(content_sha256, "content_sha256"))
    live = _matching_live(key, canonical_json)
    if live is not None:
        return live
    with _LOCK:
        live = _matching_live(key, canonical_json)
        if live is not None:
            return live
        forecast = cls.from_dict(
            json.loads(canonical_json), expected_sha256=content_sha256
        )
        _LIVE.setdefault(key, forecast)
        return forecast


def _reduce(forecast):
    cls = type(forecast)
    with _LOCK:
        _LIVE.setdefault((cls, forecast.content_sha256), forecast)
    return _restore, (cls, forecast.content_sha256, forecast._json)


def register(cls):
    """Let ``pickle`` and ``copy`` handle forecasts of exactly ``cls``."""
    if not (isinstance(cls, type) and issubclass(cls, SPMForecast)):
        raise TypeError("register takes SPMForecast or a subclass")
    with _LOCK:
        if cls not in copyreg.dispatch_table:
            copyreg.pickle(cls, _reduce)


register(SPMForecast)
