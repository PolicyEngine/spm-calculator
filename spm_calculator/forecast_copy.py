"""Pickle and copy support for ``SPMForecast``.

``SPMForecast`` keeps its indexes in ``MappingProxyType`` objects, which
``pickle`` and ``copy.deepcopy`` refuse. The class lives in
``rolling_forecast.py``, whose bytes are part of the canonical forecast's
``code_sha256``. Editing that file would reseal the forecast and change the
``content_sha256`` that installed configurations pin, so the support is
registered here with ``copyreg`` instead.

Importing this module registers it. ``PolicyEngineSPMProvider`` imports it
when it is built, so a PolicyEngine system holding a provider pickles and
deep-copies; other callers can import it directly.

A pickle carries the forecast's canonical JSON and rebuilds it with
``SPMForecast.from_dict``, which verifies the content hash. Within one
process, copies and unpickled forecasts reuse the live instance with the same
content hash. The forecast is immutable, so sharing it is safe and avoids
re-parsing a large document on every deep copy.
"""

from __future__ import annotations

import copyreg
import json
import weakref

from .rolling_forecast import SPMForecast

_LIVE: weakref.WeakValueDictionary = weakref.WeakValueDictionary()


def _restore(content_sha256, canonical_json):
    forecast = _LIVE.get(content_sha256)
    if forecast is None:
        forecast = SPMForecast.from_dict(
            json.loads(canonical_json), expected_sha256=content_sha256
        )
        forecast = _LIVE.setdefault(content_sha256, forecast)
    return forecast


def _reduce(forecast):
    _LIVE.setdefault(forecast.content_sha256, forecast)
    return _restore, (forecast.content_sha256, forecast._json)


copyreg.pickle(SPMForecast, _reduce)
