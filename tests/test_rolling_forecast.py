"""The offline forecast consumer keeps all selected-year inputs together."""

import copy
import hashlib
import json
import pickle
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from spm_calculator import SPMUnit, forecast_copy
from spm_calculator.policyengine_adapter import PolicyEngineSPMProvider
from spm_calculator.release import TENURES, canonical_bytes
from spm_calculator.rolling_forecast import (
    SPMForecast,
    forecast_digest,
    load_forecast,
)


def example_document():
    years = {}
    for year, base, share, index in (
        (2024, 100, 0.4, 1.5),
        (2025, 110, 0.4, 1.6),
        (2026, 120, 0.5, 1.8),
    ):
        years[str(year)] = {
            "thresholds": dict.fromkeys(TENURES, base),
            "housing_shares": dict.fromkeys(TENURES, share),
            "rent_indices": {"A": index, "B": 0.8},
            "geography_by_area": {
                code: {
                    "status": "published_anchor"
                    if year == 2024
                    else "modeled",
                    "anchor_status": "published_anchor",
                    "official_published_area": True,
                    "source_ids": ["source"],
                }
                for code in ("A", "B")
            },
            "national_status": "published" if year <= 2025 else "forecast",
            "geography_status": (
                "published_anchor" if year == 2024 else "modeled"
            ),
            "housing_share_status": (
                "published_anchor" if year == 2024 else "modeled"
            ),
            "ce_window": {
                "start": f"{year - 5}Q2",
                "end": f"{year}Q1",
                "observed_quarters": 20 if year <= 2025 else 16,
                "projected_quarters": 0 if year <= 2025 else 4,
            },
            "acs_window": {
                "start": year - 5,
                "end": year - 1,
                "observed_years": 5 if year <= 2025 else 4,
                "projected_years": 0 if year <= 2025 else 1,
            },
            "median_diagnostics": {"A": {"thin_support": True}},
        }
    trend = copy.deepcopy(years)
    trend["2026"]["thresholds"] = dict.fromkeys(TENURES, 130)
    trend["2026"]["housing_shares"] = dict.fromkeys(TENURES, 0.6)
    document = {
        "schema_version": 2,
        "method": "rolling_ce_acs_v1",
        "units": "USD/year",
        "reference_family": {"adults": 2, "children": 2},
        "forecast_id": "synthetic-forecast",
        "information_date": "2026-09-09",
        "created_on": "2026-09-09",
        "base_release_sha256": "a" * 64,
        "default_scenario": "ce_trend",
        "areas": {
            "A": {"name": "Area A", "area_type": "msa"},
            "B": {"name": "Area B", "area_type": "state_nonmetro"},
        },
        "county_assignments": {
            "county_vintage": "2020",
            "boundary_vintage": "2013-02-28",
            "assignment_method": "research_county_assignment",
            "maps": {"current": {"01001": "A", "01003": "B"}},
            "year_maps": {str(y): "current" for y in (2024, 2025, 2026)},
        },
        "sources": [
            {
                "id": "source",
                "url": "https://example.org/source",
                "sha256": "b" * 64,
                "available_on": "2026-09-09",
            }
        ],
        "assumptions": {"note": "Synthetic unit-test inputs"},
        "validation": {
            "ce": {"status": "complete"},
            "acs": {"status": "complete"},
        },
        "scenarios": {
            "zero_real": {
                "label": "No real spending growth",
                "real_growth_rate": 0.0,
                "years": years,
            },
            "ce_trend": {
                "label": "CE real-spending trend",
                "real_growth_rate": 0.01,
                "shrinkage": 0.5,
                "years": trend,
            },
        },
    }
    document["assumption_sha256"] = hashlib.sha256(
        canonical_bytes(document["assumptions"])
    ).hexdigest()
    document["county_assignments"]["sha256"] = hashlib.sha256(
        canonical_bytes(document["county_assignments"])
    ).hexdigest()
    document["content_sha256"] = forecast_digest(document)
    return document


def test_county_assignment_is_an_area_lookup_with_explicit_provenance():
    projection = SPMForecast.from_dict(example_document())
    assignment = projection.resolve_county(2026, "01001")
    assert assignment["area_id"] == "A"
    assert assignment["kind"] == "metro"
    assert assignment["county_vintage"] == "2020"
    assert assignment["status"] == "research_assignment"
    assert projection.areas_for_year(2024)["A"]["status"] == "published_anchor"
    assert projection.areas_for_year(2026)["A"]["status"] == "modeled"
    for county in (1001, "1001", "99999", None):
        with pytest.raises(ValueError):
            projection.resolve_county(2026, county)
    with pytest.raises(ValueError, match="vintage"):
        projection.resolve_county(2026, "01001", county_vintage="2010")
    with pytest.raises(ValueError, match="no entry"):
        projection.resolve_county(2037, "01001")


def test_year_specific_area_universe_and_unanchored_status():
    document = example_document()
    document["areas"]["C"] = {
        "name": "Residual modeled",
        "area_type": "modeled_residual_metro",
    }
    for scenario in document["scenarios"].values():
        entry = scenario["years"]["2026"]
        entry["rent_indices"]["C"] = entry["rent_indices"].pop("B")
        entry["geography_by_area"].pop("B")
        entry["geography_by_area"]["C"] = {
            "status": "modeled_unanchored",
            "anchor_status": "modeled_unanchored",
            "official_published_area": False,
            "source_ids": ["source"],
        }
        entry["geography_status"] = "mixed"
    assignment = document["county_assignments"]
    assignment["maps"]["later"] = {"01001": "A", "01003": "C"}
    assignment["year_maps"]["2026"] = "later"
    assignment["sha256"] = hashlib.sha256(
        canonical_bytes({k: v for k, v in assignment.items() if k != "sha256"})
    ).hexdigest()
    document["content_sha256"] = forecast_digest(document)
    projection = SPMForecast.from_dict(document)
    assert set(projection.areas_for_year(2024)) == {"A", "B"}
    assert set(projection.areas_for_year(2026)) == {"A", "C"}
    assert projection.resolve_county(2024, "01003")["area_id"] == "B"
    assert projection.resolve_county(2026, "01003")["area_id"] == "C"
    result = projection.geography_factor(
        2026, "renter", kind="metro", geoid="C"
    )
    assert result["status"] == "modeled_unanchored"
    assert result["official_published_area"] is False
    with pytest.raises(ValueError, match="unavailable"):
        projection.geography_factor(2026, "renter", kind="metro", geoid="B")


class CustomForecast(SPMForecast):
    """A subclass a caller might pass to a provider."""


def other_document():
    document = example_document()
    document["forecast_id"] = "another-synthetic-forecast"
    document["content_sha256"] = forecast_digest(document)
    return document


def unit(year=2026, **kwargs):
    return SPMUnit(
        unit_id="family",
        num_adults=2,
        num_children=2,
        tenure="renter",
        year=year,
        geography_kind="metro",
        geography_id="A",
        **kwargs,
    )


def test_selected_year_and_scenario_change_all_inputs():
    projection = SPMForecast.from_dict(example_document())
    old = projection.calculate_unit(unit(2024))
    observed = projection.calculate_unit(unit(2025))
    zero = projection.calculate_unit(unit(), scenario="zero_real")
    trend = projection.calculate_unit(unit(), scenario="ce_trend")
    assert old["threshold"] == pytest.approx(120)
    assert observed["threshold"] == pytest.approx(136.4)
    assert zero["threshold"] == pytest.approx(168)
    assert trend["threshold"] == pytest.approx(192.4)
    assert trend["housing_portion"] == pytest.approx(140.4)
    assert observed["national_status"] == "published"
    assert observed["geography_status"] == "modeled"
    assert trend["provenance"]["geography"]["diagnostics"]["thin_support"]
    assert trend["provenance"]["ce_window"]["end"] == "2026Q1"


def test_resources_and_reference_family_scaling():
    projection = SPMForecast.from_dict(example_document())
    assert (
        projection.calculate_unit(unit(resources=192.4))["is_in_poverty"]
        is False
    )
    assert (
        projection.calculate_unit(unit(resources=190))["is_in_poverty"] is True
    )
    single = SPMUnit("single", 1, 0, "renter", 2026)
    result = projection.calculate_unit(single)
    assert result["geographic_factor"] == 1
    assert result["geography_status"] == "explicit_national"
    assert result["threshold"] == pytest.approx(
        130 * result["equivalence_factor"]
    )


def test_forecast_is_immutable_and_accessors_return_copies():
    document = example_document()
    projection = SPMForecast.from_dict(document)
    document["scenarios"]["ce_trend"]["years"]["2026"]["thresholds"][
        "renter"
    ] = 1
    projection.entry(2026)["thresholds"]["renter"] = 2
    projection.to_dict()["scenarios"].clear()
    projection.calculate_unit(unit())["provenance"]["geography"][
        "diagnostics"
    ]["thin_support"] = False
    assert projection.entry(2026)["thresholds"]["renter"] == 130
    assert projection.calculate_unit(unit())["provenance"]["geography"][
        "diagnostics"
    ]["thin_support"]
    with pytest.raises(AttributeError):
        projection._json = b"changed"


@pytest.fixture
def no_live_forecasts(monkeypatch):
    # Unpickle as a fresh process would, with no live forecast to reuse.
    def clear():
        monkeypatch.setattr(
            forecast_copy, "_LIVE", type(forecast_copy._LIVE)()
        )

    return clear


def test_forecast_pickle_round_trip(no_live_forecasts):
    document = example_document()
    as_of = document["information_date"]
    projection = SPMForecast.from_dict(
        document, expected_sha256=document["content_sha256"], as_of=as_of
    )
    assert SPMForecast.from_dict(projection.to_dict()) == projection

    payload = pickle.dumps(projection)
    no_live_forecasts()
    restored = pickle.loads(payload)
    assert restored is not projection
    assert restored == projection
    assert restored.to_dict() == projection.to_dict()
    assert restored.forecast_id == projection.forecast_id
    assert restored.content_sha256 == projection.content_sha256
    assert restored.default_scenario == projection.default_scenario
    assert restored.years == projection.years

    year = 2026
    selection = {"scenario": "zero_real", "as_of": as_of}
    area = {"kind": "metro", "geoid": "A"}
    assert restored.entry(year, **selection) == projection.entry(
        year, **selection
    )
    assert restored.areas_for_year(
        year, **selection
    ) == projection.areas_for_year(year, **selection)
    assert restored.resolve_county(
        year, "01001", **selection
    ) == projection.resolve_county(year, "01001", **selection)
    assert restored.geography_factor(
        year, "renter", **area, **selection
    ) == projection.geography_factor(year, "renter", **area, **selection)

    threshold = projection.calculate_unit(unit(), **selection)["threshold"]
    for resources, is_in_poverty in (
        (None, None),
        (threshold - 1, True),
        (threshold, False),
    ):
        family = unit(resources=resources)
        result = restored.calculate_unit(family, **selection)
        assert result == projection.calculate_unit(family, **selection)
        assert result["is_in_poverty"] is is_in_poverty

    with pytest.raises(ValueError, match="information date"):
        restored.entry(year, as_of="2026-09-08")


def test_unpickling_verifies_the_content_hash(no_live_forecasts):
    projection = SPMForecast.from_dict(example_document())
    restore, (cls, digest, canonical_json) = forecast_copy._reduce(projection)
    assert cls is SPMForecast
    tampered = canonical_json.replace(b'"zero_real"', b'"zero_reak"', 1)
    assert tampered != canonical_json
    other = SPMForecast.from_dict(other_document())
    assert other.content_sha256 != digest

    # With the forecast live in the cache, a payload that differs from it
    # is rebuilt and checked, never answered from the cache.
    for warm in (True, False):
        if not warm:
            no_live_forecasts()
        with pytest.raises(ValueError, match="expected_sha256"):
            restore(SPMForecast, digest, other._json)
        with pytest.raises(ValueError, match="expected_sha256"):
            restore(SPMForecast, "0" * 64, canonical_json)
        with pytest.raises(ValueError):
            restore(SPMForecast, digest, tampered)
        for bad in (None, "", digest.upper()):
            with pytest.raises(ValueError, match="content_sha256"):
                restore(SPMForecast, bad, canonical_json)
        with pytest.raises(TypeError):
            restore(dict, digest, canonical_json)
    assert restore(SPMForecast, digest, canonical_json) == projection


def test_concurrent_cache_misses_rebuild_once(monkeypatch, no_live_forecasts):
    projection = SPMForecast.from_dict(example_document())
    restore, args = forecast_copy._reduce(projection)
    no_live_forecasts()
    calls = []
    from_dict = SPMForecast.from_dict.__func__

    def slow_from_dict(cls, document, **kwargs):
        calls.append(cls)
        time.sleep(0.05)
        return from_dict(cls, document, **kwargs)

    monkeypatch.setattr(SPMForecast, "from_dict", classmethod(slow_from_dict))
    barrier = threading.Barrier(4)
    results = []

    def worker():
        barrier.wait()
        results.append(restore(*args))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1
    assert len(results) == 4
    assert all(result is results[0] for result in results)
    assert results[0] is not projection
    assert results[0] == projection


def test_unpickling_in_process_reuses_the_live_forecast():
    projection = SPMForecast.from_dict(example_document())
    assert pickle.loads(pickle.dumps(projection)) is projection


@pytest.mark.parametrize("make_copy", [copy.copy, copy.deepcopy])
def test_forecast_copy_reuses_immutable_instance(make_copy):
    projection = SPMForecast.from_dict(example_document())
    assert make_copy(projection) is projection


def test_deepcopy_container_reuses_forecast():
    projection = SPMForecast.from_dict(example_document())
    container = {"forecast": projection}
    copied = copy.deepcopy(container)
    assert copied is not container
    assert copied["forecast"] is projection


def test_provider_pickle_and_deepcopy_preserve_calculation():
    projection = SPMForecast.from_dict(example_document())
    provider = PolicyEngineSPMProvider(
        projection, scenario="zero_real", as_of="2026-09-09"
    )
    inputs = {
        "year": 2026,
        "adults": 2,
        "children": 2,
        "tenure": "renter",
        "county_fips": "01001",
    }
    result = provider.calculate_unit(**inputs)

    restored = pickle.loads(pickle.dumps(provider))
    copied = copy.deepcopy(provider)
    assert restored == copied == provider
    assert copied.forecast is projection
    assert (
        restored.provenance() == copied.provenance() == provider.provenance()
    )
    assert (
        restored.calculate_unit(**inputs)
        == copied.calculate_unit(**inputs)
        == result
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["scenarios"]["ce_trend"]["years"]["2026"][
            "rent_indices"
        ].pop("A"),
        lambda d: d["scenarios"]["ce_trend"]["years"]["2026"][
            "housing_shares"
        ].update(renter=1.1),
        lambda d: d["scenarios"]["ce_trend"]["years"]["2026"][
            "ce_window"
        ].update(end="2027Q1"),
        lambda d: d["scenarios"]["ce_trend"]["years"]["2026"][
            "acs_window"
        ].update(projected_years=2),
        lambda d: d["sources"][0].update(available_on="2026-09-10"),
        lambda d: d.update(units="USD/month"),
        lambda d: d["assumptions"].update(note="Changed assumptions"),
        lambda d: d["scenarios"]["ce_trend"].update(shrinkage=1),
        lambda d: d["scenarios"]["ce_trend"]["years"]["2026"].update(
            median_diagnostics=None
        ),
    ],
)
def test_invalid_contract_rejected_even_with_recomputed_digest(change):
    document = example_document()
    change(document)
    document["content_sha256"] = forecast_digest(document)
    with pytest.raises(ValueError):
        SPMForecast.from_dict(document)


def test_digest_and_information_date_enforced(tmp_path):
    document = example_document()
    with pytest.raises(ValueError, match="expected_sha256"):
        SPMForecast.from_dict(document, expected_sha256="f" * 64)
    with pytest.raises(ValueError, match="information date"):
        SPMForecast.from_dict(document, as_of="2025-12-31")
    document["forecast_id"] = "tampered"
    with pytest.raises(ValueError, match="hash mismatch"):
        SPMForecast.from_dict(document)
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema_version":1,"schema_version":1}')
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        load_forecast(path)


def test_missing_selection_never_falls_back():
    projection = SPMForecast.from_dict(example_document())
    with pytest.raises(ValueError, match="scenario"):
        projection.entry(2026, scenario="guess")
    with pytest.raises(ValueError, match="2027"):
        projection.entry(2027)
    with pytest.raises(ValueError, match="unavailable"):
        projection.calculate_unit(
            SPMUnit(
                "x",
                2,
                2,
                "renter",
                2026,
                geography_kind="metro",
                geography_id="missing",
            )
        )


def test_explicit_adjustment_status_and_housing_boundary():
    projection = SPMForecast.from_dict(example_document())
    explicit = SPMUnit("x", 2, 2, "renter", 2026, geographic_adjustment=0.4)
    result = projection.calculate_unit(explicit)
    assert result["geography_status"] == "caller_supplied"
    assert result["bundled_geography_status"] == "modeled"
    assert result["housing_portion"] == pytest.approx(0)
    with pytest.raises(ValueError, match="negative housing portion"):
        projection.calculate_unit(
            SPMUnit("x", 2, 2, "renter", 2026, geographic_adjustment=0.39)
        )
    with pytest.raises(ValueError, match="unsupported"):
        projection.calculate_unit(
            SPMUnit(
                "x",
                2,
                2,
                "renter",
                2026,
                geography_kind="state",
                geography_id="06",
            )
        )


def test_consumer_runs_without_site_packages_or_network(tmp_path):
    path = tmp_path / "forecast.json"
    path.write_text(json.dumps(example_document()))
    code = """
import socket
def forbidden(*args, **kwargs):
    raise AssertionError('network forbidden')
socket.socket = forbidden
from spm_calculator import load_forecast, SPMUnit
p = load_forecast(sys.argv[1])
r = p.calculate_unit(SPMUnit('x',2,2,'renter',2026,geography_kind='metro',geography_id='A'))
assert abs(r['threshold'] - 192.4) < 1e-10
assert not any(m in sys.modules for m in ('numpy','pandas','policyengine','requests'))
"""
    subprocess.run(
        [sys.executable, "-S", "-c", "import sys\n" + code, str(path)],
        cwd=Path(__file__).parents[1],
        check=True,
        capture_output=True,
    )


def test_provider_with_a_forecast_subclass_pickles_and_copies(
    no_live_forecasts,
):
    projection = CustomForecast.from_dict(example_document())
    assert type(projection) is CustomForecast
    provider = PolicyEngineSPMProvider(projection)
    assert copy.deepcopy(provider).forecast is projection
    payload = pickle.dumps(provider)
    no_live_forecasts()
    restored = pickle.loads(payload)
    assert type(restored.forecast) is CustomForecast
    assert restored.forecast is not projection
    assert restored.forecast == projection
    assert restored.provenance() == provider.provenance()


def test_building_a_provider_registers_forecast_copy_support(tmp_path):
    # Importing the adapter changes no process-wide state; building a
    # provider, which PolicyEngine systems hold, registers the support. The
    # checks raise SystemExit rather than assert, so -O cannot skip them.
    document = tmp_path / "forecast.json"
    document.write_text(json.dumps(example_document()))
    payload = tmp_path / "provider.pickle"
    expected = tmp_path / "expected.json"
    write = """
import copy, copyreg, json, pickle, sys
from spm_calculator.rolling_forecast import SPMForecast
import spm_calculator.policyengine_adapter as adapter

def check(ok, message):
    if not ok:
        raise SystemExit(message)

check(SPMForecast not in copyreg.dispatch_table, "adapter import registered")
try:
    adapter.PolicyEngineSPMProvider(object())
except TypeError:
    pass
check(SPMForecast not in copyreg.dispatch_table, "rejected input registered")
forecast = SPMForecast.from_dict(json.loads(open(sys.argv[1]).read()))
provider = adapter.PolicyEngineSPMProvider(forecast, scenario="zero_real")
check(SPMForecast in copyreg.dispatch_table, "provider did not register")
check(copy.deepcopy(provider).forecast is forecast, "deepcopy rebuilt")
inputs = dict(year=2026, adults=2, children=2, tenure="renter",
              county_fips="01001")
open(sys.argv[2], "wb").write(pickle.dumps(provider))
open(sys.argv[3], "w").write(json.dumps({
    "sha": forecast.content_sha256,
    "result": provider.calculate_unit(**inputs),
    "inputs": inputs,
}))
"""
    read = """
import json, pickle, sys

def check(ok, message):
    if not ok:
        raise SystemExit(message)

provider = pickle.loads(open(sys.argv[1], "rb").read())
expected = json.loads(open(sys.argv[2]).read())
check(provider.forecast.content_sha256 == expected["sha"], "hash changed")
result = json.loads(json.dumps(provider.calculate_unit(**expected["inputs"])))
check(result == expected["result"], f"result changed: {result}")
"""
    root = Path(__file__).parents[1]
    for code, args in (
        (write, (document, payload, expected)),
        (read, (payload, expected)),
    ):
        result = subprocess.run(
            [sys.executable, "-c", code, *map(str, args)],
            cwd=root,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
