"""Tests for replicate-weight standard errors (``spm_calculator.ce_replicates``).

Invariants, stated in the module docstring:

1. A replicate variance is nonnegative, zero when every replicate equals
   the full sample, unchanged by a common shift or by reordering the
   replicates, and scaled by ``1 / (1 - k) ** 2`` under Fay's ``k``.
2. Rubin's total variance is at least the mean within-implicate variance
   and at least ``(1 + 1/M)`` times the between-implicate variance; the
   fraction of missing information lies in [0, 1]; the degrees of freedom
   lie between zero and the complete-data value and never exceed Rubin's.
3. With every replicate weight equal to the full-sample weight, every
   replicate reproduces the full-sample thresholds exactly.
4. Each replicate's band means reproduce its thresholds.
5. Results are deterministic.

Differential tests hold the replicate path to the public stage functions,
with the replication's definitions and with BLS's written food, shelter and
utilities ones, and the statistics to independent reference implementations. Receipt tests
recompute every standard error from the replicates the receipt stores, for
the runs with either definition and for the two item-level runs.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import spm_calculator.ce_replicates as ce_replicates
from scripts import render_ce_replicate_tables as render
from spm_calculator.ce_bls_shares import (
    apply_bls_paper_definition,
    band_components,
)
from spm_calculator.ce_inkind_stage import (
    IN_KIND_COMPONENTS,
    add_in_kind,
    prepare_out_of_pocket,
    replicate_with_in_kind,
)
from spm_calculator.ce_replicates import (
    CE_FAY,
    IDENTITY_TOLERANCE,
    REPLICATE_WEIGHTS,
    REPLICATES,
    STRATA,
    Combined,
    _largest_identity_gap,
    check_standard_brr,
    combine_implicates,
    combine_replicated,
    replicate_estimates,
    replicate_variance,
    replicate_weight_matrix,
    reweight,
)
from spm_calculator.ce_threshold import TENURES
from spm_calculator.fcsuti_cpi import CPI_SERIES
from spm_calculator.published_thresholds import (
    get_published_thresholds,
    get_standard_errors,
)
from tests.test_ce_bls_shares import definition_frame
from tests.test_ce_inkind import (
    PROPERTY,
    ROOT,
    ce_frame,
    flat_cpi,
    in_kind_table,
    sha256,
)

CURRENT = ROOT / "spm_calculator/data/current"
RECEIPT = CURRENT / "ce_replicate_uncertainty_2019_2025.json"
REPLICATION_RECEIPT = CURRENT / "ce_inkind_replication_2019_2025.json"
COMPONENTS_RECEIPT = CURRENT / "ce_inkind_bls_components_2019_2025.json"
YEARS = tuple(str(year) for year in range(2019, 2026))
#: The runs with the replication's definitions, then with BLS's written food,
#: shelter and utilities ones, which the replication receipt does not hold.
BROAD_RUNS = ("package", "fcsuti")
DEFINITION_RUNS = ("package_bls_definition", "fcsuti_bls_definition")
RUNS = BROAD_RUNS + DEFINITION_RUNS
#: The item-level runs (scripts/compare_ce_inkind_bls_shares.py's
#: ``ITEM_RUNS``), which the components receipt also holds.
ITEM_LEVEL_RUNS = ("fcsuti_item_level", "package_item_level")
#: Every run the uncertainty receipt holds.
ALL_RUNS = RUNS + ITEM_LEVEL_RUNS
AMOUNTS = ("imputed_total", "rental_assistance_per_renter", "school_lunch")
PIPELINE = settings(
    max_examples=6,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
NU_COM = float(STRATA)

values = st.floats(-1e4, 1e4, allow_nan=False, allow_infinity=False)
variances = st.floats(0, 1e8, allow_nan=False, allow_infinity=False)


# ---------------------------------------------------------------------------
# Synthetic inputs
# ---------------------------------------------------------------------------


def half_sample_weights(frame: pd.DataFrame, seed: int, replicates: int):
    """Random half samples at about twice the full-sample weight.

    Each kept unit's factor varies, as the CE's adjusted replicate weights
    do, so a stage that read ``FINLWT21`` instead of the replicate weight
    would change the result.
    """
    rng = np.random.default_rng(seed)
    full = frame["FINLWT21"].to_numpy(dtype=float)
    halves = rng.integers(0, 2, (len(frame), replicates)).astype(bool)
    factors = rng.uniform(1.5, 2.5, (len(frame), replicates))
    return np.where(halves, factors * full[:, None], 0.0)


def trending_cpi():
    """CPI series that rise at different rates, so component weights matter."""
    return {
        sid: pd.Series(
            {
                year: 100.0 * (1 + 0.01 * (k + 1)) ** (year - 2014)
                for year in range(2014, 2027)
            }
        )
        for k, sid in enumerate(CPI_SERIES.values())
    }


def in_kind_tables(frame: pd.DataFrame, seed: int, implicates: int = 2):
    rng = np.random.default_rng(seed + 1)
    return [
        in_kind_table(
            frame["NEWID"],
            rng.uniform(0, 600, (len(frame), len(IN_KIND_COMPONENTS))),
        )
        for _ in range(implicates)
    ]


def rubin_reference(estimates, within, nu_com=NU_COM):
    """Rubin's rules and Barnard-Rubin df, written with numpy."""
    q = np.asarray(estimates, dtype=float)
    u = np.asarray(within, dtype=float)
    m = len(q)
    between = float(q.var(ddof=1))
    total = float(u.mean()) + (1 + 1 / m) * between
    fraction = (1 + 1 / m) * between / total if total > 0 else 0.0
    nu_obs = (nu_com + 1) / (nu_com + 3) * nu_com * (1 - fraction)
    if fraction**2 == 0:
        # nu_m is infinite, so nu_m * nu_obs / (nu_m + nu_obs) tends to nu_obs.
        return float(q.mean()), total, nu_obs
    nu_m = (m - 1) / fraction**2
    df = 0.0 if nu_obs == 0 else nu_m * nu_obs / (nu_m + nu_obs)
    return float(q.mean()), total, df


@st.composite
def implicate_sets(draw, smallest_variance=0.0):
    m = draw(st.integers(2, 8))
    estimates = draw(st.lists(values, min_size=m, max_size=m))
    within = draw(
        st.lists(
            st.floats(smallest_variance, 1e8),
            min_size=m,
            max_size=m,
        )
    )
    return estimates, within


# ---------------------------------------------------------------------------
# Invariant 1: replicate variances
# ---------------------------------------------------------------------------


@PROPERTY
@given(estimate=values, replicates=st.lists(values, min_size=1, max_size=60))
def test_replicate_variance_is_nonnegative_and_matches_numpy(
    estimate, replicates
):
    variance = replicate_variance(estimate, replicates)
    assert variance >= 0
    expected = float(np.mean((np.asarray(replicates) - estimate) ** 2))
    assert variance == pytest.approx(expected, rel=1e-9, abs=1e-12)


@PROPERTY
@given(estimate=values, count=st.integers(1, 60))
def test_replicates_equal_to_the_estimate_have_zero_variance(estimate, count):
    assert replicate_variance(estimate, [estimate] * count) == 0.0


@PROPERTY
@given(
    estimate=values,
    replicates=st.lists(values, min_size=1, max_size=60),
    shift=values,
    data=st.data(),
)
def test_replicate_variance_ignores_shift_and_order(
    estimate, replicates, shift, data
):
    variance = replicate_variance(estimate, replicates)
    shifted = replicate_variance(
        estimate + shift, [value + shift for value in replicates]
    )
    assert shifted == pytest.approx(variance, rel=1e-9, abs=1e-6)
    order = data.draw(st.permutations(replicates))
    assert replicate_variance(estimate, order) == variance


@PROPERTY
@given(
    estimate=values,
    replicates=st.lists(values, min_size=1, max_size=60),
    fay=st.floats(0, 0.9),
)
def test_fay_coefficient_scales_the_variance(estimate, replicates, fay):
    standard = replicate_variance(estimate, replicates)
    assert replicate_variance(estimate, replicates, fay) == pytest.approx(
        standard / (1 - fay) ** 2, rel=1e-12, abs=1e-300
    )


def test_ce_fay_weights_multiply_the_variance_by_four():
    replicates = [1.0, 3.0, -2.0, 5.0]
    assert replicate_variance(0.5, replicates, CE_FAY) == pytest.approx(
        4 * replicate_variance(0.5, replicates)
    )


@pytest.mark.parametrize("fay", (-0.1, 1.0, 1.5))
def test_fay_coefficient_outside_its_range_raises(fay):
    with pytest.raises(ValueError, match="Fay"):
        replicate_variance(0.0, [1.0], fay)


def test_replicate_variance_rejects_empty_and_nonfinite_input():
    with pytest.raises(ValueError, match="At least one"):
        replicate_variance(0.0, [])
    with pytest.raises(ValueError, match="finite"):
        replicate_variance(0.0, [math.nan])
    with pytest.raises(ValueError, match="finite"):
        replicate_variance(math.inf, [1.0])


# ---------------------------------------------------------------------------
# Invariant 2: Rubin's rules
# ---------------------------------------------------------------------------


@PROPERTY
@given(implicate_sets())
def test_rubin_total_bounds_and_degrees_of_freedom(case):
    estimates, within = case
    combined = combine_implicates(estimates, within)
    m = len(estimates)
    assert combined.total >= combined.within >= 0
    assert combined.total >= (1 + 1 / m) * combined.between
    assert 0 <= combined.fraction_missing <= 1
    assert 0 <= combined.df < NU_COM
    if combined.df_rubin is not None:
        assert combined.df <= combined.df_rubin * (1 + 1e-12)
    assert combined.standard_error == math.sqrt(combined.total)


@PROPERTY
@given(implicate_sets(smallest_variance=1e-6))
def test_rubin_matches_a_reference_implementation(case):
    # Zero within-variance cases sit in test_rubin_degenerate_cases: there
    # a last-bit difference in the mean moves the df between its limits.
    estimates, within = case
    combined = combine_implicates(estimates, within)
    estimate, total, df = rubin_reference(estimates, within)
    assert combined.estimate == pytest.approx(estimate, rel=1e-12, abs=1e-9)
    assert combined.total == pytest.approx(total, rel=1e-9, abs=1e-9)
    assert combined.df == pytest.approx(df, rel=1e-6, abs=1e-9)


@PROPERTY
@given(implicate_sets(), st.data())
def test_rubin_ignores_implicate_order(case, data):
    estimates, within = case
    order = data.draw(st.permutations(range(len(estimates))))
    combined = combine_implicates(estimates, within)
    reordered = combine_implicates(
        [estimates[i] for i in order], [within[i] for i in order]
    )
    assert reordered == combined


@PROPERTY
@given(estimate=values, within=st.lists(variances, min_size=2, max_size=8))
def test_equal_implicates_have_no_between_variance(estimate, within):
    combined = combine_implicates([estimate] * len(within), within)
    assert combined.between == 0
    assert combined.df_rubin is None
    assert combined.df == pytest.approx(NU_COM * (NU_COM + 1) / (NU_COM + 3))


def test_rubin_degenerate_cases():
    no_variance = combine_implicates([2.0, 2.0, 2.0], [0.0, 0.0, 0.0])
    assert no_variance.total == 0 and no_variance.fraction_missing == 0
    between_only = combine_implicates([1.0, 2.0, 3.0], [0.0, 0.0, 0.0])
    assert between_only.fraction_missing == 1
    assert between_only.df_rubin == 2
    assert between_only.df == 0
    # Hypothesis found this one: the fraction is positive, but its square
    # rounds to zero, so Rubin's df cannot be held as a float.
    tiny = combine_implicates([0.0, 6.09213877853091e-80], [0.0, 3543.0])
    assert 0 < tiny.fraction_missing < 1e-150
    assert tiny.df_rubin is None
    assert tiny.df == pytest.approx(NU_COM * (NU_COM + 1) / (NU_COM + 3))
    # Here the square is positive but subnormal, so (m - 1) / squared
    # overflows to inf; Rubin's df again cannot be held as a float.
    overflow = combine_implicates([0.0, 1e-78], [1.0, 1.0])
    assert 0 < overflow.fraction_missing**2 < 1e-300
    assert overflow.df_rubin is None
    assert overflow.df == pytest.approx(NU_COM * (NU_COM + 1) / (NU_COM + 3))
    with pytest.raises(ValueError, match="two or more"):
        combine_implicates([1.0], [1.0])
    with pytest.raises(ValueError, match="nonnegative"):
        combine_implicates([1.0, 2.0], [1.0, -1.0])


def test_combine_replicated_pools_each_implicates_replicate_variance():
    by_implicate = [[10.0, 11.0, 9.0, 12.0], [11.0, 10.0, 13.0, 11.0]]
    combined = combine_replicated(by_implicate)
    within = [replicate_variance(v[0], v[1:]) for v in by_implicate]
    assert combined == combine_implicates([10.0, 11.0], within)
    assert isinstance(combined, Combined)


# ---------------------------------------------------------------------------
# Replicate weights as CE PUMD stores them
# ---------------------------------------------------------------------------


def pumd_weights(rows: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame(index=range(rows))
    for number, name in enumerate(REPLICATE_WEIGHTS):
        frame[name] = rng.uniform(100, 9000, rows)
    for row in range(rows):
        blank = rng.permutation(REPLICATES)[: REPLICATES // 2]
        for number in blank:
            frame.iat[row, number] = np.nan
    return frame


def test_blank_replicate_weights_read_as_zero():
    frame = pumd_weights(5, 0)
    as_text = frame.apply(
        lambda column: column.map(
            lambda v: "." if pd.isna(v) else repr(float(v))
        )
    )
    first_blank = int(np.flatnonzero(frame.iloc[0].isna().to_numpy())[0])
    as_text.iat[0, first_blank] = ""
    as_text.iat[1, first_blank] = (
        " . "
        if as_text.iat[1, first_blank] == "."
        else as_text.iat[1, first_blank]
    )
    numeric = replicate_weight_matrix(frame)
    assert np.array_equal(numeric, replicate_weight_matrix(as_text))
    assert np.array_equal(numeric, frame.fillna(0.0).to_numpy())
    check_standard_brr(numeric)


@pytest.mark.parametrize("bad", ("x", "-5", "inf"))
def test_unreadable_or_negative_replicate_weights_raise(bad):
    frame = pumd_weights(3, 1).astype(object)
    frame.iat[1, 2] = bad
    with pytest.raises(ValueError):
        replicate_weight_matrix(frame)


def test_missing_replicate_weight_columns_raise():
    frame = pumd_weights(2, 2).drop(columns=["WTREP17"])
    with pytest.raises(ValueError, match="WTREP17"):
        replicate_weight_matrix(frame)


def test_fay_weights_fail_the_standard_brr_check():
    every = np.full((3, REPLICATES), 500.0)
    with pytest.raises(ValueError, match="Fay"):
        check_standard_brr(every)
    uneven = replicate_weight_matrix(pumd_weights(3, 3))
    uneven[2, np.flatnonzero(uneven[2] == 0)[0]] = 10.0
    with pytest.raises(ValueError, match="23"):
        check_standard_brr(uneven)
    with pytest.raises(ValueError, match="44"):
        check_standard_brr(np.ones((2, 43)))


def test_reweight_drops_zero_weight_rows():
    frame = ce_frame(5, n=8)
    weights = np.array([0, 1, 2, 0, 3, 0, 4, 5], dtype=float)
    out = reweight(frame, weights)
    assert list(out["NEWID"]) == list(frame["NEWID"][weights > 0])
    assert list(out["FINLWT21"]) == [1, 2, 3, 4, 5]
    assert list(frame["FINLWT21"]) != list(out["FINLWT21"])


# ---------------------------------------------------------------------------
# Invariants 3-5: the replicate pipeline
# ---------------------------------------------------------------------------


@PIPELINE
@given(seed=st.integers(0, 10_000))
def test_full_sample_weights_reproduce_the_full_sample(seed):
    frame = ce_frame(seed, n=120)
    full = frame["FINLWT21"].to_numpy(dtype=float)
    estimates = replicate_estimates(
        frame,
        2024,
        in_kind_tables(frame, seed),
        weights=np.repeat(full[:, None], 3, axis=1),
        cpi_series=flat_cpi(),
    )
    assert all(r == estimates.without[0] for r in estimates.without)
    for runs, bands in zip(estimates.with_stage, estimates.bands):
        assert all(r == runs[0] for r in runs)
        assert all(b == bands[0] for b in bands)
    for tenure in TENURES:
        values = [r[tenure] for r in estimates.without]
        assert replicate_variance(values[0], values[1:]) == 0.0


@PIPELINE
@given(seed=st.integers(0, 10_000))
def test_replicates_match_the_public_stage_functions(seed):
    frame = ce_frame(seed, n=120)
    tables = in_kind_tables(frame, seed)
    weights = half_sample_weights(frame, seed, 3)
    cpi = trending_cpi()
    estimates = replicate_estimates(
        frame, 2024, tables, weights=weights, cpi_series=cpi
    )
    assert estimates.replicates == (1, 2, 3)
    assert estimates.identity_gap <= IDENTITY_TOLERANCE
    for position in range(4):
        sample = (
            frame
            if position == 0
            else reweight(frame, weights[:, position - 1])
        )
        run = prepare_out_of_pocket(sample, 2024, cpi_series=cpi)
        assert estimates.without[position] == run.result["thresholds"]
        for implicate, table in enumerate(tables):
            staged = replicate_with_in_kind(run, table)["thresholds"]
            assert estimates.with_stage[implicate][position] == staged
            frame_with, _ = add_in_kind(run.expenditures, table)
            band = band_components(frame_with)
            assert estimates.bands[implicate][position] == band
            for tenure in TENURES:
                assert band.threshold(tenure) == pytest.approx(
                    staged[tenure], rel=IDENTITY_TOLERANCE
                )


@PIPELINE
@given(seed=st.integers(0, 10_000))
def test_replicates_of_the_written_definitions_match_the_public_run(seed):
    """A window restricted to BLS's written food, shelter and utilities
    definitions, home equity included, runs through the replicates as the comparison script runs it
    through the public stage functions."""
    frame = apply_bls_paper_definition(definition_frame(seed, n=120))
    tables = in_kind_tables(frame, seed)
    weights = half_sample_weights(frame, seed, 2)
    cpi = trending_cpi()
    estimates = replicate_estimates(
        frame, 2024, tables, weights=weights, cpi_series=cpi
    )
    for position in range(3):
        sample = (
            frame
            if position == 0
            else reweight(frame, weights[:, position - 1])
        )
        run = prepare_out_of_pocket(sample, 2024, cpi_series=cpi)
        assert estimates.without[position] == run.result["thresholds"]
        for implicate, table in enumerate(tables):
            assert (
                estimates.with_stage[implicate][position]
                == replicate_with_in_kind(run, table)["thresholds"]
            )


def test_identity_guard_rejects_band_means_off_the_thresholds():
    frame = ce_frame(13, n=120)
    run = prepare_out_of_pocket(frame, 2024, cpi_series=flat_cpi())
    band = band_components(run.expenditures)
    thresholds = run.result["thresholds"]
    assert _largest_identity_gap(band, thresholds) <= IDENTITY_TOLERANCE
    for tenure in TENURES:
        shifted = {**thresholds, tenure: thresholds[tenure] * (1 + 1e-6)}
        with pytest.raises(RuntimeError, match=tenure):
            _largest_identity_gap(band, shifted)


@pytest.mark.parametrize("shifted_call", [1, 2])
def test_replicate_estimates_guard_both_runs(monkeypatch, shifted_call):
    """Thresholds off the band means raise, without the stage and with it.

    The full sample's first threshold call runs without the stage and its
    second with it.
    """
    estimate = ce_replicates.estimate_thresholds
    calls = []

    def off_the_band(expenditures, median_share):
        thresholds, diagnostics = estimate(expenditures, median_share)
        calls.append(len(calls) + 1)
        if calls[-1] == shifted_call:
            thresholds = {
                **thresholds,
                **{t: thresholds[t] * (1 + 1e-6) for t in TENURES},
            }
        return thresholds, diagnostics

    monkeypatch.setattr(ce_replicates, "estimate_thresholds", off_the_band)
    frame = ce_frame(13, n=120)
    with pytest.raises(RuntimeError, match="Band means give"):
        replicate_estimates(
            frame,
            2024,
            in_kind_tables(frame, 13, implicates=1),
            weights=half_sample_weights(frame, 13, 1),
            cpi_series=flat_cpi(),
        )
    assert calls[-1] == shifted_call


def test_replicate_estimates_are_deterministic():
    frame = ce_frame(11, n=120)
    tables = in_kind_tables(frame, 11)
    weights = half_sample_weights(frame, 11, 4)
    runs = [
        replicate_estimates(
            frame.copy(), 2024, tables, weights=weights, cpi_series=flat_cpi()
        )
        for _ in range(2)
    ]
    assert runs[0] == runs[1]


def test_replicate_subset_and_frame_columns():
    frame = ce_frame(12, n=120)
    weights = half_sample_weights(frame, 12, REPLICATES)
    with_columns = frame.copy()
    for number, name in enumerate(REPLICATE_WEIGHTS):
        with_columns[name] = np.where(
            weights[:, number] > 0, weights[:, number], np.nan
        )
    subset = replicate_estimates(
        with_columns, 2024, replicates=[2, 7], cpi_series=flat_cpi()
    )
    explicit = replicate_estimates(
        frame,
        2024,
        weights=weights,
        replicates=[2, 7],
        cpi_series=flat_cpi(),
    )
    assert subset == explicit
    assert subset.replicates == (2, 7) and subset.with_stage == ()
    with pytest.raises(ValueError, match="1..44"):
        replicate_estimates(frame, 2024, weights=weights, replicates=[45])
    with pytest.raises(ValueError, match="one row per"):
        replicate_estimates(frame, 2024, weights=weights[:-1])


# ---------------------------------------------------------------------------
# The committed receipt
# ---------------------------------------------------------------------------


def _reject_constant(name):
    raise ValueError(f"receipt holds {name}")


def committed_receipt() -> dict:
    return json.loads(RECEIPT.read_text(), parse_constant=_reject_constant)


def test_receipt_is_complete_and_current():
    receipt = committed_receipt()
    assert receipt["complete"] is True
    assert receipt["targets"] == [int(year) for year in YEARS]
    assert receipt["replicates_run"] == REPLICATES
    for path, digest in receipt["code_sha256"].items():
        assert sha256(ROOT / path) == digest, path
    inputs = receipt["inputs"]
    assert inputs["replication_receipt"]["sha256"] == sha256(
        REPLICATION_RECEIPT
    )
    assert inputs["components_receipt"]["sha256"] == sha256(COMPONENTS_RECEIPT)
    for name in ("cpi", "threshold_series", "internet_cpi"):
        assert sha256(ROOT / inputs[name]["path"]) == inputs[name]["sha256"]
    assert "spm_calculator/published_thresholds.py" in receipt["code_sha256"]
    assert inputs["internet_cpi"]["series_id"] == "CUUR0000SEEE03"
    method = receipt["method"]
    assert (method["replicates"], method["fay_coefficient"]) == (44, 0.0)
    assert method["complete_data_df"] == STRATA
    assert (
        "ridge-penalized weighted information matrix"
        in (method["held_fixed"][1])
    )


def test_receipt_checks_hold():
    checks = committed_receipt()["checks"]
    assert checks["standard_brr"]["quarters"] == 44
    assert checks["half_sample_patterns"]["distinct_patterns"] == 2 * STRATA
    assert (
        checks["threshold_identity_largest_relative_gap"]
        <= checks["threshold_identity_tolerance"]
        == IDENTITY_TOLERANCE
    )
    full = checks["full_sample"]
    assert full["with_home_internet_matches_replication_receipt"] is True
    assert (
        full["with_in_kind_largest_relative_gap"]
        <= full["with_in_kind_tolerance"]
    )
    assert full["amounts_largest_relative_gap"] <= full["amounts_tolerance"]
    assert checks["replicate_weight_sum_largest_relative_gap"] < 1e-6


def brr_check(block: dict, replicates: list[float]):
    assert len(replicates) == REPLICATES + 1
    assert block["estimate"] == replicates[0]
    squares = math.fsum((v - replicates[0]) ** 2 for v in replicates[1:])
    assert block["standard_error"] == pytest.approx(
        math.sqrt(squares / REPLICATES), rel=1e-12
    )
    assert block["df"] == STRATA


def rubin_check(block: dict, by_implicate: list[list[float]]):
    assert all(len(values) == REPLICATES + 1 for values in by_implicate)
    combined = combine_replicated(by_implicate).to_dict()
    for key, value in combined.items():
        if value is None:
            assert block[key] is None, key
        else:
            assert block[key] == pytest.approx(value, rel=1e-12), key
    assert block["by_implicate"] == [v[0] for v in by_implicate]


def full_sample_expected(run: str, year: str) -> dict:
    """The full-sample thresholds a run must reproduce: the replication
    receipt's for the runs with its definitions, and the components
    receipt's for the written-definition and item-level runs."""
    if run in DEFINITION_RUNS + ITEM_LEVEL_RUNS:
        components = json.loads(COMPONENTS_RECEIPT.read_text())
        record = components["runs"][run]["years"][year]
        return {
            "without_in_kind": record["without_in_kind"]["thresholds"],
            "with_in_kind_by_implicate": record["with_in_kind"][
                "thresholds_by_implicate"
            ],
        }
    expected = json.loads(REPLICATION_RECEIPT.read_text())["results"][year]
    return expected["fcsuti_deflated"] if run == "fcsuti" else expected


def test_receipt_holds_every_run():
    """The receipt holds the comparison script's four runs and its two
    item-level runs, each with its deflator, and checks the
    written-definition and item-level runs against the components
    receipt."""
    from scripts.compare_ce_inkind_bls_shares import ITEM_RUNS
    from scripts.compare_ce_inkind_bls_shares import RUNS as COMPARED
    from scripts.estimate_ce_replicate_uncertainty import (
        BROAD_RUNS as SCRIPT_BROAD_RUNS,
    )
    from scripts.estimate_ce_replicate_uncertainty import (
        ITEM_LEVEL_RUNS as SCRIPT_ITEM_LEVEL_RUNS,
    )
    from scripts.estimate_ce_replicate_uncertainty import (
        RUNS as SCRIPT_RUNS,
    )

    receipt = committed_receipt()
    assert SCRIPT_RUNS == COMPARED
    assert SCRIPT_BROAD_RUNS == BROAD_RUNS
    assert SCRIPT_ITEM_LEVEL_RUNS == ITEM_RUNS
    assert set(ITEM_RUNS) == set(ITEM_LEVEL_RUNS)
    assert tuple(receipt["runs"]) == tuple(sorted(ALL_RUNS))
    deflators = {
        **{run: deflator for run, (deflator, _) in SCRIPT_RUNS.items()},
        **{run: spec[0] for run, spec in ITEM_RUNS.items()},
    }
    for run in RUNS:
        assert SCRIPT_RUNS[run][1] == (run in DEFINITION_RUNS)
    for run in ALL_RUNS:
        assert receipt["runs"][run]["deflator"] == (
            "package composite CPI"
            if deflators[run] == "package"
            else "BLS's published FCSUti index"
        )
    items = receipt["checks"]["item_level_runs"]
    assert items["runs"] == list(ITEM_RUNS)
    assert items["with_home_internet_matches_components_receipt"] is True
    assert (
        items["with_in_kind_largest_relative_gap"]
        <= items["with_in_kind_tolerance"]
    )
    assert items["amounts_largest_relative_gap"] <= items["amounts_tolerance"]
    assert (
        items["threshold_identity_largest_relative_gap"]
        <= items["threshold_identity_tolerance"]
        == IDENTITY_TOLERANCE
    )
    assert (
        items["all_rules_off_largest_relative_gap_from_fcsuti"]
        <= items["all_rules_off_tolerance"]
    )
    checks = receipt["checks"]["bls_definition_runs"]
    assert checks["runs"] == list(DEFINITION_RUNS)
    assert checks["with_home_internet_matches_components_receipt"] is True
    assert (
        checks["with_in_kind_largest_relative_gap"]
        <= checks["with_in_kind_tolerance"]
    )
    assert (
        checks["amounts_largest_relative_gap"] <= checks["amounts_tolerance"]
    )
    assert (
        checks["threshold_identity_largest_relative_gap"]
        <= checks["threshold_identity_tolerance"]
        == IDENTITY_TOLERANCE
    )
    assert "home-equity" in receipt["method"]["bls_written_definitions"]


def test_receipt_standard_errors_recompute_from_its_replicates():
    receipt = committed_receipt()
    for run in ALL_RUNS:
        for year in YEARS:
            record = receipt["runs"][run]["years"][year]
            stored = record["replicates"]
            expected = full_sample_expected(run, year)
            for tenure in TENURES:
                without = stored["without_in_kind"][tenure]
                brr_check(record["without_in_kind"][tenure], without)
                assert without[0] == expected["without_in_kind"][tenure]
                with_stage = stored["with_in_kind"][tenure]
                assert len(with_stage) == len(
                    expected["with_in_kind_by_implicate"]
                )
                rubin_check(record["with_in_kind"][tenure], with_stage)
                for implicate, values in enumerate(with_stage):
                    assert values[0] == pytest.approx(
                        expected["with_in_kind_by_implicate"][implicate][
                            tenure
                        ],
                        rel=1e-12,
                    )
                lift = [
                    [100 * (w / o - 1) for w, o in zip(values, without)]
                    for values in with_stage
                ]
                rubin_check(record["in_kind_lift_percent"][tenure], lift)
            for name in AMOUNTS:
                rubin_check(record["amounts"][name], stored["amounts"][name])


def test_receipt_bls_comparison():
    receipt = committed_receipt()
    for run in ALL_RUNS:
        ratios = {"without_in_kind": [], "with_in_kind": []}
        for year in YEARS:
            record = receipt["runs"][run]["years"][year]
            errors = get_standard_errors(int(year))
            assert record["bls"]["standard_errors"] == errors
            assert record["bls"]["thresholds"] == get_published_thresholds(
                int(year)
            )
            for stage in ratios:
                for tenure in TENURES:
                    ratio = record["ratio_to_bls_standard_error"][stage][
                        tenure
                    ]
                    assert ratio == pytest.approx(
                        record[stage][tenure]["standard_error"]
                        / errors[tenure],
                        rel=1e-12,
                    )
                    ratios[stage].append(ratio)
        for stage, values in ratios.items():
            assert receipt["runs"][run]["ratio_to_bls_standard_error_range"][
                stage
            ] == [min(values), max(values)]


def growth(base, target):
    return 100 * (target / base - 1)


def test_receipt_growth_recomputes_from_its_replicates():
    receipt = committed_receipt()
    components = json.loads(COMPONENTS_RECEIPT.read_text())
    for run in ALL_RUNS:
        years = receipt["runs"][run]["years"]
        for span, block in receipt["runs"][run]["growth"].items():
            base, target = span.split("-")
            a, b = years[base]["replicates"], years[target]["replicates"]
            for tenure in TENURES:
                without = [
                    growth(x, y)
                    for x, y in zip(
                        a["without_in_kind"][tenure],
                        b["without_in_kind"][tenure],
                    )
                ]
                brr_check(block["without_in_kind"][tenure], without)
                with_stage = [
                    [growth(x, y) for x, y in zip(first, last)]
                    for first, last in zip(
                        a["with_in_kind"][tenure], b["with_in_kind"][tenure]
                    )
                ]
                rubin_check(block["with_in_kind"][tenure], with_stage)
                change = [
                    [g - h for g, h in zip(values, without)]
                    for values in with_stage
                ]
                rubin_check(block["stage_change_points"][tenure], change)
        assert sorted(receipt["runs"][run]["growth"]) == sorted(
            ["2022-2025"]
            + [f"{year - 1}-{year}" for year in range(2020, 2026)]
        )
        span = receipt["runs"][run]["growth"]["2022-2025"]
        recorded = components["runs"][run]["growth_2022_2025"]["by_tenure"]
        first = years["2022"]["replicates"]
        last = years["2025"]["replicates"]
        for tenure in TENURES:
            assert span["stage_change_points"][tenure][
                "from_mean_thresholds"
            ] == pytest.approx(
                recorded[tenure]["stage_change_points"], rel=1e-9
            )
            assert span["stage_change_points"][tenure][
                "by_implicate"
            ] == pytest.approx(
                recorded[tenure]["stage_change_by_implicate"], rel=1e-9
            )
            net = [
                [
                    growth(t0 - c0, t1 - c1)
                    for t0, c0, t1, c1 in zip(
                        first["with_in_kind"][tenure][m],
                        first["imputed_terms"][tenure][m],
                        last["with_in_kind"][tenure][m],
                        last["imputed_terms"][tenure][m],
                    )
                ]
                for m in range(len(first["with_in_kind"][tenure]))
            ]
            removed = span["growth_without_imputed_terms"][tenure]
            rubin_check(removed, net)
            # Removing a term also removes its part of 0.2 x FCSUti, so the
            # components receipt records this growth under Other spread.
            spread = recorded[tenure]["other_spread"]
            assert removed["from_mean_thresholds"] == pytest.approx(
                spread["growth_without_imputed_terms"], rel=1e-9
            )
            assert removed["by_implicate"] == pytest.approx(
                spread["growth_without_imputed_terms_by_implicate"],
                rel=1e-9,
            )
        rises = receipt["runs"][run]["amount_rise_2022_2025"]
        for name in AMOUNTS:
            first = years["2022"]["replicates"]["amounts"][name]
            last = years["2025"]["replicates"]["amounts"][name]
            rubin_check(
                rises[name],
                [[y - x for x, y in zip(p, q)] for p, q in zip(first, last)],
            )
            assert rises[name]["estimate"] == pytest.approx(
                components["runs"][run]["growth_2022_2025"][name]["rise"],
                rel=1e-9,
            )


def test_printed_growth_matches_the_estimate_its_error_covers():
    """The tables print growth of the mean thresholds beside the standard
    error of Rubin's mean of the implicates' growth. The page says the two
    differ by at most 0.01 points in every run."""
    receipt = committed_receipt()
    for run in ALL_RUNS:
        assert render.largest_growth_difference(receipt, run) <= 0.01, run


def test_receipt_reads_the_components_receipts_bundles():
    receipt = committed_receipt()
    components = json.loads(COMPONENTS_RECEIPT.read_text())
    assert (
        receipt["inputs"]["ce_bundles"] == components["inputs"]["ce_bundles"]
    )


def test_receipt_intervals_use_t_quantiles():
    stats = pytest.importorskip("scipy.stats")
    receipt = committed_receipt()
    block = receipt["runs"]["package"]["growth"]["2022-2025"]
    for tenure in TENURES:
        for key in ("without_in_kind", "with_in_kind", "stage_change_points"):
            entry = block[key][tenure]
            assert entry["t_975"] == pytest.approx(
                float(stats.t.ppf(0.975, entry["df"])), rel=1e-12
            )


def test_render_script_names_the_main_run():
    """The docs' main standard errors come from the comparison script's
    main run, and the item-level growth table holds both item-level
    runs."""
    from scripts.compare_ce_inkind_bls_shares import ITEM_RUNS, MAIN_RUN

    assert render.MAIN_RUN == MAIN_RUN
    assert set(render.ITEM_RUN_NAMES) == set(ITEM_RUNS)
    assert render.DEFINITION_RUN in render.DEFINITION_RUN_NAMES


def test_docs_page_holds_the_receipt_tables():
    page = (ROOT / "docs/ce-inkind-imputation.md").read_text()
    components = json.loads(COMPONENTS_RECEIPT.read_text())
    tables = render.render_tables(committed_receipt(), components)
    for name, table in tables.items():
        assert table in page, name
