"""BLS's published threshold components beside the replication's.

Invariants (stated in the PR and docs/ce-inkind-imputation.md):

1. ``band_mask`` selects the rows of ``estimate_thresholds``.
2. A unit's components sum to its FCSUti, and its shelter, utilities, LIHEAP
   and rental assistance to its SU.
3. ``BandComponents.threshold`` reproduces ``estimate_thresholds``, and the
   mean over implicates reproduces the mean threshold.
4. BLS's published shares, thresholds and tenure distribution satisfy
   T_h / 0.82 = C + SU_h + 0.2 F and F = C + sum_h P_h SU_h in every year.
5. Under either accounting, a threshold's terms sum to the threshold and
   ``level_gap`` terms sum to the difference between two thresholds. Under
   ``"other_separate"``, BLS's terms over its thresholds reproduce its
   published shares, with home internet taken as the tenure-invariant
   internet row less broadband.
6. Under either accounting, imputed and non-imputed shares of growth beyond
   inflation sum to one.
7. ``apply_bls_paper_definition`` lowers each unit's FCSUti by exactly the
   amounts it removes, takes both vacation-home utility summaries from
   owners and the rented one from renters, takes home-equity principal from
   owned-home principal and home-equity interest from shelter for every
   tenure, needs no column beyond those the comparison script loads, and
   changes nothing when applied twice.
8. ``read_home_equity`` returns the sum of each unit's MTBI records for the
   home-equity UCCs, with the summaries' signs, split between FMLI's last and
   this quarter by reference month, and stops unless the records for every
   UCC behind ``EMRTPNO`` and ``MRTINT`` reproduce those summaries.

The committed receipt must come from this code, reproduce its thresholds and
growth from its own band means, and supply every table on the docs page.
"""

import json
import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from hypothesis import given
from hypothesis import strategies as st

from scripts import render_ce_inkind_bls_tables as render
from scripts.replicate_ce_inkind import KEEP
from spm_calculator import ce_bls_shares, ce_threshold
from spm_calculator.ce_bls_shares import (
    ACCOUNTINGS,
    COMMODITIES,
    COMPONENTS,
    DEFINITION_COLUMNS,
    HOME_EQUITY_COLUMNS,
    HOME_EQUITY_INPUTS,
    IMPUTED,
    MTBI_TOLERANCE,
    OTHER,
    SHELTER_UTILITIES,
    TENURE_COMPONENTS,
    TENURES,
    BandComponents,
    apply_bls_paper_definition,
    band_components,
    band_definition_pieces,
    band_fixed_growth_effect,
    band_mask,
    bls_band_components,
    growth_percent,
    growth_without_imputed,
    imputed_share_beyond_inflation,
    level_gap,
    mean_components,
    read_home_equity,
    read_threshold_shares,
    removed_by_bls_paper_definition,
    separate_share_errors,
    shelter_pieces,
    unit_components,
)
from spm_calculator.ce_inkind_stage import add_in_kind, prepare_out_of_pocket
from spm_calculator.ce_internet import mtbi_member
from spm_calculator.ce_threshold import estimate_thresholds
from spm_calculator.equivalence_scale import REFERENCE_RAW_SCALE
from spm_calculator.published_thresholds import (
    get_published_thresholds,
    get_tenure_shares,
)
from tests.test_ce_inkind import (
    PROPERTY,
    ROOT,
    ce_frame,
    flat_cpi,
    in_kind_table,
    sha256,
)

YEARS = range(2019, 2026)
SHELTER_COLUMNS = ("OWNDWE", "RNTXRP", "RNTAPY", "OTHLOD")
#: (UTIL suffix, owned vacation homes, rented vacation homes).
VACATION_UTILITIES = (
    ("PQ", "UTILOWNP", "UTILRNTP"),
    ("CQ", "UTILOWNC", "UTILRNTC"),
)
CURRENT = ROOT / "spm_calculator/data/current"
RECEIPT = CURRENT / "ce_inkind_bls_components_2019_2025.json"
REPLICATION_RECEIPT = CURRENT / "ce_inkind_replication_2019_2025.json"
RUNS = (
    "package",
    "fcsuti",
    "package_bls_definition",
    "fcsuti_bls_definition",
)


def definition_frame(seed: int, n: int = 60) -> pd.DataFrame:
    """A CE frame whose shelter summary holds the FMLI pieces it should."""
    rng = np.random.default_rng(seed)
    frame = ce_frame(seed, n=n)
    for suffix in ("PQ", "CQ"):
        total = 0.0
        for stem, scale in zip(SHELTER_COLUMNS, (2000, 2000, 30, 400)):
            frame[f"{stem}{suffix}"] = rng.uniform(0, scale, n)
            total = total + frame[f"{stem}{suffix}"]
        frame[f"SHELT{suffix}"] = total
        frame[f"FDMAP{suffix}"] = rng.uniform(0, 40, n)
        frame[f"FDAWAY{suffix}"] = frame[f"FDMAP{suffix}"] + rng.uniform(
            0, 300, n
        )
        frame[f"FDHOME{suffix}"] = rng.uniform(0, 1000, n)
        frame[f"FOOD{suffix}"] = (
            frame[f"FDAWAY{suffix}"] + (frame[f"FDHOME{suffix}"])
        )
    frame["EMRTPNOP"] = rng.uniform(0, 500, n)
    frame["EMRTPNOC"] = rng.uniform(0, 500, n)
    frame["MRTPRNOP"] = rng.uniform(0, 50, n)
    frame["MRTPRNOC"] = rng.uniform(0, 50, n)
    for suffix, owned, rented in VACATION_UTILITIES:
        frame[owned] = rng.uniform(0, 60, n)
        frame[rented] = rng.uniform(0, 40, n)
        frame[f"UTIL{suffix}"] = (
            frame[f"UTIL{suffix}"] + frame[owned] + frame[rented]
        )
    # Home-equity principal sits inside EMRTPNO and its interest inside
    # OWNDWE, and so SHELT, as in FMLI.
    for suffix, principal, (prn, interest) in zip(
        ("PQ", "CQ"),
        ("EMRTPNOP", "EMRTPNOC"),
        zip(*HOME_EQUITY_COLUMNS.values()),
    ):
        frame[prn] = frame[principal] * rng.uniform(0, 0.5, n)
        frame[interest] = frame[f"OWNDWE{suffix}"] * rng.uniform(0, 0.3, n)
    return frame


def staged(seed: int, n: int = 60, *, scale: float = 500.0) -> pd.DataFrame:
    """A normalized frame with random in-kind amounts added."""
    raw = definition_frame(seed, n)
    run = prepare_out_of_pocket(raw, 2024, cpi_series=flat_cpi())
    rng = np.random.default_rng(seed + 1)
    amounts = rng.uniform(0, scale, (len(raw), len(IMPUTED)))
    frame, _ = add_in_kind(
        run.expenditures, in_kind_table(raw["NEWID"], amounts)
    )
    return frame


# ---------------------------------------------------------------------------
# Invariants 1-3: the band and its components
# ---------------------------------------------------------------------------


@PROPERTY
@given(
    seed=st.integers(0, 10_000),
    n=st.integers(1, 80),
    scale=st.floats(0, 3000),
)
def test_components_reproduce_the_estimator(seed, n, scale):
    """Invariants 1 and 3, including tiny samples and empty tenures."""
    frame = staged(seed, n, scale=scale)
    thresholds, estimation = estimate_thresholds(frame)
    mask = band_mask(frame["fcsuti_2a2c"], frame["ce_weight"])
    assert mask.sum() == estimation["band_rows"]
    band = frame.loc[mask]
    weights = band["ce_weight"]
    assert np.average(band["fcsuti_2a2c"], weights=weights) == pytest.approx(
        estimation["fcsuti_mean"], rel=1e-12
    )
    assert band["fcsuti_2a2c"].min() == estimation["band_fcsuti_min"]
    assert band["fcsuti_2a2c"].max() == estimation["band_fcsuti_max"]
    components = band_components(frame)
    assert components.fcsuti == pytest.approx(
        estimation["fcsuti_mean"], rel=1e-9
    )
    for tenure in TENURES:
        assert components.threshold(tenure) == pytest.approx(
            thresholds[tenure], rel=1e-9
        )


@PROPERTY
@given(seed=st.integers(0, 10_000))
def test_unit_components_sum_to_fcsuti_and_su(seed):
    """Invariant 2. unit_components raises when the sums fail, so a frame
    with a changed column has to fail too."""
    frame = staged(seed)
    units = unit_components(frame)
    np.testing.assert_allclose(
        units[list(COMPONENTS)].sum(axis=1), frame["fcsuti_2a2c"]
    )
    np.testing.assert_allclose(
        units[list(SHELTER_UTILITIES)].sum(axis=1), frame["su_2a2c"]
    )
    broken = frame.copy()
    broken["su_2a2c"] = broken["su_2a2c"] + 1.0
    with pytest.raises(ValueError, match="do not sum"):
        unit_components(broken)


def test_components_without_the_stage_hold_no_imputed_amounts():
    raw = definition_frame(3)
    run = prepare_out_of_pocket(raw, 2024, cpi_series=flat_cpi())
    components = band_components(run.expenditures)
    assert components.imputed_total == 0.0
    assert components.pooled["internet"] == 0.0
    for tenure in TENURES:
        assert components.threshold(tenure) == pytest.approx(
            run.result["thresholds"][tenure], rel=1e-9
        )


@PROPERTY
@given(seeds=st.lists(st.integers(0, 10_000), min_size=1, max_size=5))
def test_mean_components_reproduce_the_mean_threshold(seeds):
    """Invariant 3: thresholds are linear in the components."""
    items = [band_components(staged(seed)) for seed in seeds]
    mean = mean_components(items)
    for tenure in TENURES:
        assert mean.threshold(tenure) == pytest.approx(
            np.mean([item.threshold(tenure) for item in items]), rel=1e-12
        )
        assert mean.imputed_term(tenure) == pytest.approx(
            np.mean([item.imputed_term(tenure) for item in items]), rel=1e-12
        )
    with pytest.raises(ValueError):
        mean_components([])


@PROPERTY
@given(
    pooled=st.lists(
        st.floats(0, 40_000),
        min_size=len(COMPONENTS),
        max_size=len(COMPONENTS),
    ),
    tenure_values=st.lists(
        st.floats(0, 40_000),
        min_size=len(TENURES) * len(TENURE_COMPONENTS),
        max_size=len(TENURES) * len(TENURE_COMPONENTS),
    ),
)
def test_imputed_term_adds_imputed_pieces(pooled, tenure_values):
    """A threshold holds each commodity at 1.2 and each shelter or utility
    component at its tenure's mean plus a fifth of the pooled mean. Kept
    separate, the fifth of FCSUti forms its own term and broadband takes the
    tenure's mean."""
    pooled = dict(zip(COMPONENTS, pooled))
    values = iter(tenure_values)
    by_tenure = {
        t: {c: next(values) for c in TENURE_COMPONENTS} for t in TENURES
    }
    band = BandComponents(pooled, by_tenure, {t: 1 / 3 for t in TENURES})
    for tenure in TENURES:
        h = by_tenure[tenure]
        expected = 0.82 * (
            1.2 * sum(pooled[c] for c in COMMODITIES)
            + sum(h[c] + 0.2 * pooled[c] for c in SHELTER_UTILITIES)
        )
        assert band.threshold(tenure) == pytest.approx(expected, abs=1e-6)
        assert band.imputed_term(tenure) == pytest.approx(
            0.82
            * (
                1.2 * (pooled["nslp"] + pooled["wic"] + pooled["broadband"])
                + h["rental_assistance"]
                + 0.2 * pooled["rental_assistance"]
                + h["liheap"]
                + 0.2 * pooled["liheap"]
            ),
            abs=1e-6,
        )
        separate = band.threshold_terms(tenure, "other_separate")
        assert separate[OTHER] == pytest.approx(
            0.82 * 0.2 * sum(pooled.values()), abs=1e-6
        )
        assert sum(separate.values()) == pytest.approx(
            band.threshold(tenure), abs=1e-6
        )
        assert separate["internet"] + separate["broadband"] == pytest.approx(
            0.82 * (pooled["internet"] + pooled["broadband"]), abs=1e-6
        )
        assert band.imputed_term(tenure, "other_separate") == pytest.approx(
            0.82
            * (
                pooled["nslp"]
                + pooled["wic"]
                + h["broadband"]
                + h["rental_assistance"]
                + h["liheap"]
            ),
            abs=1e-6,
        )


# ---------------------------------------------------------------------------
# Invariant 4: BLS's published values
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("year", YEARS)
def test_published_values_satisfy_both_identities(year):
    """Each year's shares, thresholds and tenure distribution fit together."""
    band, checks = bls_band_components(
        read_threshold_shares()[year],
        get_published_thresholds(year),
        get_tenure_shares(year),
    )
    assert abs(checks["fcsuti_error_dollars"]) < 0.002
    for tenure in TENURES:
        assert abs(checks["threshold_error_dollars"][tenure]) < 0.002
        assert band.threshold(tenure) == pytest.approx(
            get_published_thresholds(year)[tenure], abs=0.002
        )
    assert max(checks["shared_component_spread_dollars"].values()) < 0.002
    assert sum(band.tenure_mix.values()) == pytest.approx(1.0, abs=1e-8)


def test_changing_mix_along_one_direction_breaks_identity():
    """Moving one point of the band from owners without mortgages to renters
    breaks identity (2) by tens of dollars."""
    year = 2025
    shares = read_threshold_shares()[year]
    thresholds = get_published_thresholds(year)
    mix = get_tenure_shares(year)
    moved = dict(mix)
    moved["renter"] += 0.01
    moved["owner_without_mortgage"] -= 0.01
    with pytest.raises(ValueError, match="identity"):
        bls_band_components(shares, thresholds, moved)


def test_identity_two_leaves_a_line_of_mixes():
    """Mixes along the direction that keeps their sum and sum_h P_h SU_h
    fixed also satisfy identity (2), so the mix comes from BLS's footnote,
    not from the identity."""
    year = 2025
    shares = read_threshold_shares()[year]
    thresholds = get_published_thresholds(year)
    mix = get_tenure_shares(year)
    band, _ = bls_band_components(shares, thresholds, mix)
    su = {
        t: sum(band.by_tenure[t][c] for c in SHELTER_UTILITIES)
        for t in TENURES
    }
    renter, mortgage, owner = TENURES
    direction = {
        renter: su[mortgage] - su[owner],
        mortgage: su[owner] - su[renter],
        owner: su[renter] - su[mortgage],
    }
    step = 0.01 / max(abs(v) for v in direction.values())
    moved = {t: mix[t] + step * direction[t] for t in TENURES}
    assert max(abs(moved[t] - mix[t]) for t in TENURES) == pytest.approx(0.01)
    other, _ = bls_band_components(shares, thresholds, moved)
    for tenure in TENURES:
        assert other.threshold(tenure) == pytest.approx(
            band.threshold(tenure), abs=1e-6
        )


def test_workbook_internet_rows_follow_the_tenure_invariant_one():
    """The row holding equal dollars across tenures changes in 2025, and
    the leaf rows overshoot by the broadband row in 2023 and 2024 only."""
    shares = read_threshold_shares()
    for year in YEARS:
        _, checks = bls_band_components(
            shares[year],
            get_published_thresholds(year),
            get_tenure_shares(year),
        )
        expected = "internet_total_row" if year == 2025 else "internet_oop_row"
        assert checks["internet_row"] == expected
        overshoot = checks["leaf_rows_above_threshold_dollars"]
        for tenure in TENURES:
            broadband = (
                shares[year][tenure]["broadband"]
                * get_published_thresholds(year)[tenure]
                / 0.82
            )
            if year in (2023, 2024):
                assert overshoot[tenure] == pytest.approx(broadband, abs=1e-3)
                assert overshoot[tenure] > 0
            else:
                assert overshoot[tenure] == pytest.approx(0.0, abs=1e-3)


def test_share_rows_cover_the_revised_columns():
    shares = read_threshold_shares()
    assert sorted(shares) == list(YEARS)
    assert shares[2019]["renter"]["food"] == pytest.approx(0.27739, abs=1e-5)
    assert shares[2025]["owner_with_mortgage"]["other"] == pytest.approx(
        0.16437, abs=1e-5
    )
    # BLS's n/a rows read as zero.
    assert shares[2022]["owner_with_mortgage"]["rental_assistance"] == 0.0
    assert shares[2022]["renter"]["broadband"] == 0.0


def synthetic_shares(band: BandComponents):
    """Shares for a BandComponents, in the workbook's layout."""
    thresholds = {t: band.threshold(t) for t in TENURES}
    shares = {}
    for tenure in TENURES:
        k = band.median_share / thresholds[tenure]
        row = {c: band.pooled[c] * k for c in COMMODITIES}
        row["internet_oop_row"] = (
            band.pooled["internet"] + band.pooled["broadband"]
        ) * k
        row["internet_total_row"] = row["internet_oop_row"]
        for component in TENURE_COMPONENTS:
            row[component] = band.by_tenure[tenure][component] * k
        row["other"] = 0.2 * band.fcsuti * k
        shares[tenure] = row
    return shares, thresholds


@PROPERTY
@given(
    seed=st.integers(0, 10_000),
    renter=st.floats(0.2, 0.6),
    no_mortgage=st.floats(0.05, 0.2),
)
def test_bls_components_round_trip(seed, renter, no_mortgage):
    """Components a share table implies are the ones that made it."""
    rng = np.random.default_rng(seed)
    mix = {
        "renter": renter,
        "owner_without_mortgage": no_mortgage,
        "owner_with_mortgage": 1 - renter - no_mortgage,
    }
    by_tenure = {
        t: {c: float(rng.uniform(100, 9000)) for c in TENURE_COMPONENTS}
        for t in TENURES
    }
    pooled = {c: float(rng.uniform(100, 9000)) for c in COMMODITIES}
    for component in TENURE_COMPONENTS:
        pooled[component] = sum(
            mix[t] * by_tenure[t][component] for t in TENURES
        )
    band = BandComponents(pooled, by_tenure, mix)
    shares, thresholds = synthetic_shares(band)
    recovered, checks = bls_band_components(shares, thresholds, mix)
    for component in COMPONENTS:
        assert recovered.pooled[component] == pytest.approx(
            band.pooled[component], abs=1e-6
        )
    for tenure in TENURES:
        assert recovered.threshold(tenure) == pytest.approx(
            thresholds[tenure], abs=1e-6
        )
    assert abs(checks["fcsuti_error_dollars"]) < 1e-6


def test_bls_components_reject_shares_that_differ_across_tenures():
    year = 2022
    shares = read_threshold_shares()[year]
    shares["renter"]["food"] *= 1.01
    with pytest.raises(ValueError, match="food"):
        bls_band_components(
            shares, get_published_thresholds(year), get_tenure_shares(year)
        )


@pytest.mark.parametrize("year", YEARS)
def test_separate_terms_reproduce_published_shares(year):
    """Invariant 5: BLS's ``"other_separate"`` terms over its thresholds
    give the shares it publishes, including the "Other Share" row, with home
    internet taken as the tenure-invariant internet row less broadband."""
    _, checks = bls_band_components(
        read_threshold_shares()[year],
        get_published_thresholds(year),
        get_tenure_shares(year),
    )
    errors = checks["other_separate_share_error"]
    assert set(errors) >= {OTHER, "internet", "broadband", "food"}
    assert max(errors.values()) < 1e-9


def test_separate_check_catches_pooled_broadband():
    """BLS's broadband row differs by tenure in 2023, so giving every tenure
    the pooled mean misses the published rows."""
    year = 2023
    shares = read_threshold_shares()[year]
    thresholds = get_published_thresholds(year)
    band, checks = bls_band_components(
        shares, thresholds, get_tenure_shares(year)
    )
    pooled_broadband = BandComponents(
        band.pooled,
        {
            t: dict(band.by_tenure[t], broadband=band.pooled["broadband"])
            for t in TENURES
        },
        band.tenure_mix,
    )
    errors = separate_share_errors(
        pooled_broadband, shares, thresholds, checks["internet_row"]
    )
    # Up to $2.52 of a threshold, a share error of 8.2e-5; the bound
    # below is 10,000 times the test above's.
    assert errors["broadband"] > 1e-5
    assert errors["internet"] > 1e-5


def test_band_components_refuse_separate_terms_that_miss(monkeypatch):
    """A dollar added to one Other-separate term makes bls_band_components
    raise, so the share check guards the separate branch itself."""
    real = BandComponents.threshold_terms

    def a_dollar_off(self, tenure, accounting="other_spread"):
        terms = real(self, tenure, accounting)
        if accounting == "other_separate":
            terms["broadband"] += 1.0
        return terms

    monkeypatch.setattr(BandComponents, "threshold_terms", a_dollar_off)
    year = 2023
    with pytest.raises(ValueError, match="other_separate terms miss"):
        bls_band_components(
            read_threshold_shares()[year],
            get_published_thresholds(year),
            get_tenure_shares(year),
        )


def test_threshold_terms_reject_an_unknown_accounting():
    band = band_components(staged(3))
    with pytest.raises(ValueError, match="accounting"):
        band.threshold_terms("renter", "other_shared")
    with pytest.raises(ValueError, match="accounting"):
        level_gap(band, band, "renter", "spread")


def test_read_rejects_a_workbook_without_the_rows(tmp_path):
    import openpyxl

    workbook = openpyxl.Workbook()
    workbook.active.append(["Renters"])
    path = tmp_path / "shares.xlsx"
    workbook.save(path)
    with pytest.raises(ValueError, match="no rows"):
        read_threshold_shares(path)


# ---------------------------------------------------------------------------
# Invariants 5-6: gaps and growth
# ---------------------------------------------------------------------------


@PROPERTY
@given(a=st.integers(0, 10_000), b=st.integers(0, 10_000))
def test_level_gap_terms_sum_to_the_threshold_gap(a, b):
    """Invariant 5."""
    ours, theirs = band_components(staged(a)), band_components(staged(b))
    for accounting in ACCOUNTINGS:
        for tenure in TENURES:
            gap = level_gap(ours, theirs, tenure, accounting)
            assert sum(gap.values()) == pytest.approx(
                ours.threshold(tenure) - theirs.threshold(tenure), abs=1e-6
            )


@PROPERTY
@given(
    a=st.integers(0, 10_000),
    b=st.integers(0, 10_000),
    price=st.floats(1.0, 1.05),
)
def test_shares_of_growth_beyond_inflation_sum_to_one(a, b, price):
    """Invariant 6: imputed plus non-imputed growth beyond prices is all of
    it. Random windows can have growth beyond prices near zero, where the
    ratio has no meaning."""
    base, target = band_components(staged(a)), band_components(staged(b))
    for accounting in ACCOUNTINGS:
        for tenure in TENURES:
            beyond = target.threshold(tenure) - price * base.threshold(tenure)
            if abs(beyond) < 1.0:
                continue
            imputed = imputed_share_beyond_inflation(
                base, target, tenure, price, accounting
            )
            rest = (
                (
                    target.threshold(tenure)
                    - target.imputed_term(tenure, accounting)
                )
                - price
                * (
                    base.threshold(tenure)
                    - base.imputed_term(tenure, accounting)
                )
            ) / beyond
            assert imputed + rest == pytest.approx(1.0, rel=1e-9)


def scaled_band(band: BandComponents, factor: float) -> BandComponents:
    return BandComponents(
        {c: v * factor for c, v in band.pooled.items()},
        {
            t: {c: v * factor for c, v in band.by_tenure[t].items()}
            for t in TENURES
        },
        band.tenure_mix,
    )


@PROPERTY
@given(seed=st.integers(0, 10_000), factor=st.floats(1.01, 1.5))
def test_uniform_growth_leaves_no_band_fixed_effect(seed, factor):
    """When every component grows alike, removing the imputed terms changes
    nothing and they supply their proportional share of growth beyond a
    flat price level."""
    base = band_components(staged(seed))
    target = scaled_band(base, factor)
    for tenure in TENURES:
        assert band_fixed_growth_effect(base, target, tenure) == pytest.approx(
            0.0, abs=1e-9
        )
        assert growth_without_imputed(base, target, tenure) == pytest.approx(
            growth_percent(base.threshold(tenure), target.threshold(tenure)),
            abs=1e-9,
        )
        for accounting in ACCOUNTINGS:
            assert imputed_share_beyond_inflation(
                base, target, tenure, 1.0, accounting
            ) == pytest.approx(
                base.imputed_term(tenure, accounting) / base.threshold(tenure),
                rel=1e-9,
            )


def test_growth_with_no_imputed_amounts_has_no_band_fixed_effect():
    run = prepare_out_of_pocket(
        definition_frame(5), 2024, cpi_series=flat_cpi()
    )
    base = band_components(run.expenditures)
    target = scaled_band(base, 1.2)
    for tenure in TENURES:
        assert base.imputed_term(tenure) == 0.0
        assert band_fixed_growth_effect(base, target, tenure) == pytest.approx(
            0.0, abs=1e-9
        )


# ---------------------------------------------------------------------------
# Invariant 7: BLS's written food, shelter and utilities definitions
# ---------------------------------------------------------------------------


@PROPERTY
@given(seed=st.integers(0, 10_000))
def test_definition_removes_exactly_what_it_names(seed):
    """Invariant 7, unit by unit, through the replication's own stages."""
    raw = definition_frame(seed)
    removed = removed_by_bls_paper_definition(raw)
    before = prepare_out_of_pocket(raw, 2024, cpi_series=flat_cpi())
    after = prepare_out_of_pocket(
        apply_bls_paper_definition(raw), 2024, cpi_series=flat_cpi()
    )
    a, b = before.expenditures, after.expenditures
    # Each unit's own price factor can change with the CPI weights, so
    # compare in nominal quarterly dollars.
    scale = REFERENCE_RAW_SCALE / a["equiv_scale"]
    assert (b["equiv_scale"] == a["equiv_scale"]).all()
    nominal_before = a["fcsuti_2a2c"] / a["inflation_factor"] / scale / 4
    nominal_after = b["fcsuti_2a2c"] / b["inflation_factor"] / scale / 4
    expected = removed.loc[a.index].sum(axis=1)
    np.testing.assert_allclose(
        nominal_before - nominal_after, expected, atol=1e-6
    )
    su_before = a["su_2a2c"] / a["inflation_factor"] / scale / 4
    su_after = b["su_2a2c"] / b["inflation_factor"] / scale / 4
    su_expected = removed.loc[
        a.index,
        [
            "other_lodging",
            "rent_as_pay",
            "vacation_home_principal",
            "home_equity_principal",
            "home_equity_interest",
            "vacation_utilities",
        ],
    ].sum(axis=1)
    np.testing.assert_allclose(su_before - su_after, su_expected, atol=1e-6)


@PROPERTY
@given(seed=st.integers(0, 10_000))
def test_definition_applied_twice_changes_nothing(seed):
    once = apply_bls_paper_definition(definition_frame(seed))
    twice = apply_bls_paper_definition(once)
    pd.testing.assert_frame_equal(once, twice)
    assert (removed_by_bls_paper_definition(once).to_numpy() == 0).all()


def test_definition_with_nothing_to_remove_reproduces_the_thresholds():
    raw = definition_frame(11)
    for stem in ("OTHLOD", "RNTAPY", "FDMAP"):
        for suffix in ("PQ", "CQ"):
            raw[f"{stem}{suffix}"] = 0.0
    raw["MRTPRNOP"] = raw["MRTPRNOC"] = 0.0
    raw[list(HOME_EQUITY_INPUTS)] = 0.0
    for _, owned, rented in VACATION_UTILITIES:
        raw[owned] = raw[rented] = 0.0
    for suffix in ("PQ", "CQ"):
        raw[f"SHELT{suffix}"] = raw[f"OWNDWE{suffix}"] + raw[f"RNTXRP{suffix}"]
    before = prepare_out_of_pocket(raw, 2024, cpi_series=flat_cpi())
    after = prepare_out_of_pocket(
        apply_bls_paper_definition(raw), 2024, cpi_series=flat_cpi()
    )
    assert after.result["thresholds"] == before.result["thresholds"]


def test_definition_keeps_missing_food_missing():
    raw = definition_frame(13)
    raw.loc[raw.index[:3], ["FOODPQ", "FDAWAYPQ"]] = np.nan
    out = apply_bls_paper_definition(raw)
    assert out["FOODPQ"].iloc[:3].isna().all()
    assert out["FDAWAYPQ"].iloc[:3].isna().all()
    assert out["FOODPQ"].iloc[3:].notna().all()


@pytest.mark.parametrize(
    "column", ["OTHLODPQ", "EMRTPNOC", *HOME_EQUITY_INPUTS]
)
def test_definition_needs_its_columns(column):
    raw = definition_frame(17).drop(columns=[column])
    with pytest.raises(ValueError, match=column):
        apply_bls_paper_definition(raw)
    with pytest.raises(ValueError, match=column):
        removed_by_bls_paper_definition(raw)


@PROPERTY
@given(seed=st.integers(0, 10_000))
def test_definition_removes_home_equity_for_every_tenure(seed):
    """Home-equity principal leaves EMRTPNO and its interest leaves SHELT and
    OWNDWE, in each quarter half, for owners and renters alike; nothing else
    in shelter moves when the other removed amounts are zero."""
    raw = definition_frame(seed)
    for stem in ("OTHLOD", "RNTAPY"):
        for suffix in ("PQ", "CQ"):
            raw[f"SHELT{suffix}"] = (
                raw[f"SHELT{suffix}"] - raw[f"{stem}{suffix}"]
            )
            raw[f"{stem}{suffix}"] = 0.0
    raw["MRTPRNOP"] = raw["MRTPRNOC"] = 0.0
    out = apply_bls_paper_definition(raw)
    (prn_pq, prn_cq), (int_pq, int_cq) = HOME_EQUITY_COLUMNS.values()
    for column, part in (("EMRTPNOP", prn_pq), ("EMRTPNOC", prn_cq)):
        np.testing.assert_allclose(out[column], raw[column] - raw[part])
    for suffix, part in (("PQ", int_pq), ("CQ", int_cq)):
        for stem in ("SHELT", "OWNDWE"):
            np.testing.assert_allclose(
                out[f"{stem}{suffix}"], raw[f"{stem}{suffix}"] - raw[part]
            )
        np.testing.assert_array_equal(
            out[f"RNTXRP{suffix}"], raw[f"RNTXRP{suffix}"]
        )
    assert (out[list(HOME_EQUITY_INPUTS)] == 0).all().all()
    removed = removed_by_bls_paper_definition(raw)
    np.testing.assert_allclose(
        removed["home_equity_principal"], raw[prn_pq] + raw[prn_cq]
    )
    np.testing.assert_allclose(
        removed["home_equity_interest"], raw[int_pq] + raw[int_cq]
    )
    assert (
        (removed[["home_equity_principal", "home_equity_interest"]] > 0)
        .all()
        .all()
    )
    # Through the replication's stages, shelter falls by exactly the
    # home-equity amounts, renters' included.
    before = prepare_out_of_pocket(raw, 2024, cpi_series=flat_cpi())
    after = prepare_out_of_pocket(out, 2024, cpi_series=flat_cpi())
    a, b = before.expenditures, after.expenditures
    factor = 4 * REFERENCE_RAW_SCALE / a["equiv_scale"]
    drop = (
        unit_components(a)["shelter"] / a["inflation_factor"]
        - unit_components(b)["shelter"] / b["inflation_factor"]
    ) / factor
    by_unit = (
        removed["home_equity_principal"] + removed["home_equity_interest"]
    )
    expected = by_unit.set_axis(raw["NEWID"]).loc[a["NEWID"]].to_numpy()
    np.testing.assert_allclose(drop, expected, atol=1e-6)
    renters = (a["tenure_type"] == "renter").to_numpy()
    assert renters.any() and (expected[renters] > 0).all()
    pd.testing.assert_frame_equal(apply_bls_paper_definition(out), out)


def test_definition_keeps_missing_mortgage_interest_summaries_optional():
    """``MRTINT`` loses the interest when the frame carries it, and the
    definition runs without it."""
    raw = definition_frame(37)
    (_, _), (int_pq, int_cq) = HOME_EQUITY_COLUMNS.values()
    raw["MRTINTPQ"] = raw[int_pq] + 10.0
    raw["MRTINTCQ"] = raw[int_cq] + 20.0
    out = apply_bls_paper_definition(raw)
    np.testing.assert_allclose(out["MRTINTPQ"], 10.0)
    np.testing.assert_allclose(out["MRTINTCQ"], 20.0)
    without = apply_bls_paper_definition(
        raw.drop(columns=["MRTINTPQ", "MRTINTCQ"])
    )
    pd.testing.assert_frame_equal(
        without, out.drop(columns=["MRTINTPQ", "MRTINTCQ"])
    )


def test_definition_removes_vacation_utilities_by_tenure():
    """Owners lose both vacation-home summaries and renters the rented one,
    including units with no other lodging."""
    raw = definition_frame(29)
    raw["CUTENURE"] = np.resize([1, 2, 3, 4, 5, 6], len(raw))
    for suffix in ("PQ", "CQ"):
        raw[f"SHELT{suffix}"] = raw[f"SHELT{suffix}"] - raw[f"OTHLOD{suffix}"]
        raw[f"OTHLOD{suffix}"] = 0.0
    owner = raw["CUTENURE"].isin([1, 2, 3])
    out = apply_bls_paper_definition(raw)
    removed = 0.0
    for suffix, owned, rented in VACATION_UTILITIES:
        taken = raw[rented] + raw[owned].where(owner, 0.0)
        np.testing.assert_allclose(
            out[f"UTIL{suffix}"], raw[f"UTIL{suffix}"] - taken
        )
        assert (out[rented] == 0).all()
        assert (out.loc[owner, owned] == 0).all()
        np.testing.assert_array_equal(
            out.loc[~owner, owned], raw.loc[~owner, owned]
        )
        removed = removed + taken
    np.testing.assert_allclose(
        removed_by_bls_paper_definition(raw)["vacation_utilities"], removed
    )
    assert (removed > 0).all()
    pd.testing.assert_frame_equal(apply_bls_paper_definition(out), out)


@pytest.mark.parametrize("food", ["legacy", "fallback", "redesigned"])
def test_declared_columns_suffice(food):
    """The definition and its pieces run on just the columns the comparison
    script loads, under each food schema, and remove what they name."""
    raw = definition_frame(19)
    if food == "fallback":
        raw = raw.drop(columns=["FOODPQ", "FOODCQ"])
    elif food == "redesigned":
        for suffix in ("PQ", "CQ"):
            raw[f"GROCER{suffix}"] = raw[f"FDHOME{suffix}"] / 0.8
        raw = raw.drop(columns=["FOODPQ", "FOODCQ", "FDHOMEPQ", "FDHOMECQ"])
    raw = raw[
        [
            c
            for c in raw.columns
            if c in KEEP | set(DEFINITION_COLUMNS) | set(HOME_EQUITY_INPUTS)
        ]
    ]
    removed = removed_by_bls_paper_definition(raw)
    before = prepare_out_of_pocket(raw, 2024, cpi_series=flat_cpi())
    after = prepare_out_of_pocket(
        apply_bls_paper_definition(raw), 2024, cpi_series=flat_cpi()
    )
    a, b = before.expenditures, after.expenditures
    scale = REFERENCE_RAW_SCALE / a["equiv_scale"]
    nominal = (a["fcsuti_2a2c"] / a["inflation_factor"]) - (
        b["fcsuti_2a2c"] / b["inflation_factor"]
    )
    np.testing.assert_allclose(
        nominal / scale / 4, removed.loc[a.index].sum(axis=1), atol=1e-6
    )
    meals = (
        (
            unit_components(a)["food"] / a["inflation_factor"]
            - unit_components(b)["food"] / b["inflation_factor"]
        )
        / scale
        / 4
    )
    np.testing.assert_allclose(
        meals, removed.loc[a.index, "meals_as_pay"], atol=1e-6
    )
    shelter_pieces(a)
    band_definition_pieces(a)


@PROPERTY
@given(seed=st.integers(0, 10_000))
def test_shelter_pieces_sum_to_shelter(seed):
    frame = staged(seed)
    pieces = shelter_pieces(frame)
    np.testing.assert_allclose(
        pieces.sum(axis=1), unit_components(frame)["shelter"]
    )
    band = band_definition_pieces(frame)
    components = band_components(frame)
    shelter_names = list(pieces.columns)
    assert not set(HOME_EQUITY_COLUMNS) & set(shelter_names)
    mask = band_mask(
        frame["fcsuti_2a2c"].to_numpy(), frame["ce_weight"].to_numpy()
    )
    quarterly = (
        4
        * frame["inflation_factor"]
        * REFERENCE_RAW_SCALE
        / frame["equiv_scale"]
    )
    for name, (pq, cq) in HOME_EQUITY_COLUMNS.items():
        values = ((frame[pq] + frame[cq]) * quarterly).to_numpy()
        assert band["pooled"][name] == pytest.approx(
            np.average(values[mask], weights=frame["ce_weight"][mask])
        )
    # Each home-equity piece is part of an owned-home piece.
    for group in band.values():
        assert group["home_equity_principal"] <= group[
            "owned_home_principal"
        ] * (1 + 1e-12)
        assert group["home_equity_interest"] <= group["owned_home"] * (
            1 + 1e-12
        )
    assert sum(band["pooled"][p] for p in shelter_names) == pytest.approx(
        components.pooled["shelter"], rel=1e-9
    )
    for tenure in TENURES:
        assert sum(band[tenure][p] for p in shelter_names) == pytest.approx(
            components.by_tenure[tenure]["shelter"], rel=1e-9
        )


def test_shelter_pieces_reject_a_frame_that_fails_the_identity():
    raw = definition_frame(23)
    raw["SHELTPQ"] = raw["SHELTPQ"] + 1.0
    run = prepare_out_of_pocket(raw, 2024, cpi_series=flat_cpi())
    with pytest.raises(ValueError, match="pieces"):
        shelter_pieces(run.expenditures)


# ---------------------------------------------------------------------------
# Invariant 8: home-equity amounts from the MTBI file
# ---------------------------------------------------------------------------


def _bundle_frames(tmp_path, fmli: pd.DataFrame, mtbi: pd.DataFrame):
    bundle = tmp_path / "intrvw19.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("intrvw19/fmli193.csv", fmli.to_csv(index=False))
        archive.writestr("intrvw19/mtbi193.csv", mtbi.to_csv(index=False))
    fmli.attrs["source"] = {
        "bundle_path": str(bundle),
        "member": "intrvw19/fmli193.csv",
    }
    return fmli


def _mortgage_fixture() -> tuple[pd.DataFrame, pd.DataFrame]:
    """2019Q3 interviews: one with a first mortgage and a home-equity line,
    one with a home-equity loan, one with neither. July to September 2019
    is this quarter, April to June last quarter."""
    mtbi = pd.DataFrame(
        {
            "NEWID": [101, 101, 101, 101, 101, 102, 102, 102, 102],
            "UCC": [
                "830201",
                "880120",
                "880120",
                "220311",
                "880110",
                "830203",
                "220313",
                "220313",
                "690114",
            ],
            "COST": [
                -300.0,
                -40.0,
                -20.0,
                500.0,
                30.0,
                -90.0,
                15.0,
                5.0,
                60.0,
            ],
            "REF_YR": [2019] * 9,
            "REF_MO": [5, 6, 7, 7, 8, 4, 6, 9, 7],
        }
    )
    fmli = pd.DataFrame(
        {
            "NEWID": [101, 102, 103],
            "ce_year": 2019,
            "ce_quarter": 3,
            "EMRTPNOP": [340.0, 90.0, 0.0],
            "EMRTPNOC": [20.0, 0.0, np.nan],
            "MRTINTPQ": [0.0, 15.0, 0.0],
            "MRTINTCQ": [530.0, 5.0, 0.0],
        }
    )
    return fmli, mtbi


@pytest.mark.parametrize("month_type", [int, float])
def test_home_equity_comes_from_its_mtbi_records(tmp_path, month_type):
    fmli, mtbi = _mortgage_fixture()
    mtbi["REF_MO"] = mtbi["REF_MO"].astype(month_type)
    amounts, check = read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))
    assert list(amounts.columns) == list(HOME_EQUITY_INPUTS)
    assert amounts.index.equals(fmli.index)
    (prn_pq, prn_cq), (int_pq, int_cq) = HOME_EQUITY_COLUMNS.values()
    assert amounts[prn_pq].tolist() == [40.0, 90.0, 0.0]
    assert amounts[prn_cq].tolist() == [20.0, 0.0, 0.0]
    assert amounts[int_pq].tolist() == [0.0, 15.0, 0.0]
    assert amounts[int_cq].tolist() == [30.0, 5.0, 0.0]
    assert check["units"] == 3
    principal = check["summaries"]["home_equity_principal"]
    assert principal["fmli"] == ["EMRTPNOP", "EMRTPNOC"]
    assert principal["mtbi_sign"] == -1.0
    assert principal["records"] == 4
    assert principal["records_against_sign"] == 0
    assert principal["largest_unit_gap_dollars"] == 0.0
    assert check["summaries"]["home_equity_interest"]["records"] == 4


def test_home_equity_reads_through_the_definition(tmp_path):
    """The amounts read from the MTBI file are what the definition takes
    from EMRTPNO and MRTINT, leaving the first mortgage's."""
    fmli, mtbi = _mortgage_fixture()
    amounts, _ = read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))
    raw = definition_frame(41, n=3)
    raw[list(HOME_EQUITY_INPUTS)] = amounts.to_numpy()
    for column in ("EMRTPNOP", "EMRTPNOC", "MRTINTPQ", "MRTINTCQ"):
        raw[column] = fmli[column].to_numpy()
    out = apply_bls_paper_definition(raw)
    np.testing.assert_allclose(out["EMRTPNOP"], [300.0, 0.0, 0.0])
    np.testing.assert_allclose(out["EMRTPNOC"], [0.0, 0.0, 0.0])
    np.testing.assert_allclose(out["MRTINTPQ"], [0.0, 0.0, 0.0])
    np.testing.assert_allclose(out["MRTINTCQ"], [500.0, 0.0, 0.0])


@pytest.mark.parametrize(
    ("column", "bump"),
    [("EMRTPNOP", 0.02), ("EMRTPNOC", -5.0), ("MRTINTCQ", 1.0)],
)
def test_home_equity_stops_when_mtbi_misses_fmli(tmp_path, column, bump):
    fmli, mtbi = _mortgage_fixture()
    fmli.loc[0, column] += bump
    with pytest.raises(ValueError, match=f"miss {column}"):
        read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))


def test_home_equity_accepts_gaps_within_tolerance(tmp_path):
    fmli, mtbi = _mortgage_fixture()
    fmli.loc[0, "EMRTPNOP"] += MTBI_TOLERANCE / 2
    _, check = read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))
    gap = check["summaries"]["home_equity_principal"][
        "largest_unit_gap_dollars"
    ]
    assert gap == pytest.approx(MTBI_TOLERANCE / 2)


def test_home_equity_counts_records_against_the_summary_sign(tmp_path):
    """A positive principal record is counted, and still has to reconcile."""
    fmli, mtbi = _mortgage_fixture()
    mtbi.loc[5, "COST"] = 90.0
    fmli.loc[1, "EMRTPNOP"] = -90.0
    _, check = read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))
    assert (
        check["summaries"]["home_equity_principal"]["records_against_sign"]
        == 1
    )


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            lambda f, m: m.__setitem__("REF_MO", m["REF_MO"].replace(4, 3)),
            "outside",
        ),
        (
            lambda f, m: m.__setitem__("NEWID", m["NEWID"].replace(102, 999)),
            "not in",
        ),
        (
            lambda f, m: f.__setitem__("NEWID", [101, 101, 103]),
            "NEWID repeats",
        ),
        (
            lambda f, m: f.__setitem__("ce_quarter", [3, 3, 2]),
            "one collection",
        ),
        (
            lambda f, m: m.__setitem__(
                "COST", m["COST"].replace(-300.0, np.inf)
            ),
            "finite",
        ),
    ],
)
def test_home_equity_rejects_malformed_input(tmp_path, edit, message):
    fmli, mtbi = _mortgage_fixture()
    edit(fmli, mtbi)
    with pytest.raises(ValueError, match=message):
        read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))


def test_home_equity_rejects_fractional_reference_month(tmp_path):
    fmli, mtbi = _mortgage_fixture()
    mtbi["REF_MO"] = mtbi["REF_MO"].replace(4, 4.5)
    with pytest.raises(ValueError, match="REF_MO must be a whole number"):
        read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))


@pytest.mark.parametrize(
    "ref_year, ref_month, message",
    [
        # These two compose to April 2019, the record's own month, so
        # without their guards the record would reconcile.
        (2019.25, 1, "REF_YR must be a whole number"),
        (2018, 16, "REF_MO must be from 1 to 12"),
        (2019, 0, "REF_MO must be from 1 to 12"),
        (2019, 13, "REF_MO must be from 1 to 12"),
    ],
)
def test_home_equity_rejects_malformed_reference_dates(
    tmp_path, ref_year, ref_month, message
):
    fmli, mtbi = _mortgage_fixture()
    mtbi = mtbi.astype({"REF_YR": float})
    # Record 5 is unit 102's home-equity principal, dated April 2019.
    assert mtbi.loc[5, ["UCC", "REF_YR", "REF_MO"]].tolist() == [
        "830203",
        2019.0,
        4,
    ]
    mtbi.loc[5, ["REF_YR", "REF_MO"]] = [ref_year, ref_month]
    with pytest.raises(ValueError, match=message):
        read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))


@pytest.mark.parametrize("ref_year", [2019 + 2**62, 0, 10_000])
def test_home_equity_rejects_reference_years_outside_its_range(
    tmp_path, ref_year
):
    """A whole REF_YR of 2019 + 2**62 reads back as int64, and its month
    index wraps in int64 to April 2019's, the record's own month, so
    without the range the record would reconcile."""
    fmli, mtbi = _mortgage_fixture()
    assert ce_bls_shares.REF_YEARS == (1, 9999)
    mtbi.loc[5, "REF_YR"] = ref_year
    assert mtbi["REF_YR"].dtype == np.int64
    years = np.array([2019, 2019 + 2**62], dtype=np.int64)
    assert np.all(years * 12 + 4 - 1 == 2019 * 12 + 3)
    with pytest.raises(ValueError, match="REF_YR must be from 1 to 9999"):
        read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))


def test_home_equity_needs_its_source():
    fmli, _ = _mortgage_fixture()
    with pytest.raises(ValueError, match="attrs"):
        read_home_equity(fmli)


@pytest.mark.parametrize(
    ("year", "quarter"), [(2014, 2), (2019, 1), (2025, 1)]
)
def test_home_equity_reconciles_on_cached_quarters(year, quarter):
    try:
        fmli = ce_threshold.load_ce_quarter(
            year,
            quarter,
            cache_dir=ce_threshold._default_cache_dir(),
            allow_download=False,
        )
    except FileNotFoundError:
        pytest.skip("CE bundle not cached")
    amounts, check = read_home_equity(fmli)
    for name, summary in check["summaries"].items():
        assert summary["largest_unit_gap_dollars"] <= MTBI_TOLERANCE
        assert summary["records_against_sign"] == 0
        pq, cq = HOME_EQUITY_COLUMNS[name]
        assert (amounts[[pq, cq]] >= 0).all().all()
        assert (amounts[pq] + amounts[cq] > 0).any()
    member = Path(fmli.attrs["source"]["member"]).name
    mtbi = ce_threshold._read_bundle_member(
        Path(fmli.attrs["source"]["bundle_path"]), mtbi_member(member)
    )
    ucc = pd.to_numeric(mtbi["UCC"], errors="coerce")
    for name, sign in (
        ("home_equity_principal", -1),
        ("home_equity_interest", 1),
    ):
        rows = mtbi[ucc.isin(ce_bls_shares.HOME_EQUITY_UCCS[name])]
        pq, cq = HOME_EQUITY_COLUMNS[name]
        assert (amounts[pq] + amounts[cq]).sum() == pytest.approx(
            sign * rows["COST"].sum(), abs=1e-6
        )


def committed_receipt() -> dict:
    return json.loads(RECEIPT.read_text())


def band_from(record: dict) -> BandComponents:
    return BandComponents(
        record["pooled"], record["by_tenure"], record["tenure_mix"]
    )


def test_committed_receipt_comes_from_this_code():
    receipt = committed_receipt()
    for name, digest in receipt["code_sha256"].items():
        assert sha256(ROOT / name) == digest, name
    for source in receipt["inputs"].values():
        # The CE bundles live outside the repository.
        if "path" in source:
            assert sha256(ROOT / source["path"]) == source["sha256"]
    assert receipt["inputs"]["internet_cpi"]["series_id"] == "CUUR0000SEEE03"
    for text in (
        "We take home internet from CE UCC 690114 alone and price it with "
        "CPI-U CUUR0000SEEE03; BLS has not published the UCCs or the price "
        "series",
        "We count home internet as out-of-pocket spending in its own "
        "component",
        "We estimate imputation uncertainty from the implicate spread and "
        "sampling uncertainty",
    ):
        assert any(text in s for s in receipt["limitations"]), text


def test_receipt_matches_the_in_kind_replication():
    receipt = committed_receipt()
    replication = json.loads(REPLICATION_RECEIPT.read_text())
    for year, result in replication["results"].items():
        for run, expected in (
            ("package", result),
            ("fcsuti", result["fcsuti_deflated"]),
        ):
            record = receipt["runs"][run]["years"][year]
            assert (
                record["without_in_kind"]["thresholds"]
                == expected["without_in_kind"]
            )
            for ours, theirs in zip(
                record["with_in_kind"]["thresholds_by_implicate"],
                expected["with_in_kind_by_implicate"],
            ):
                assert ours == pytest.approx(theirs, rel=1e-12)


def plain_sum(values, start=0):
    """The built-in ``sum`` before Python 3.12, with no rounding compensation."""
    total = start
    for value in values:
        total += value
    return total


def assert_same_record(actual, expected, tolerance=1e-9):
    """Nested records match in keys and strings, and in numbers within ``tolerance``.

    Python 3.12 made the built-in ``sum`` compensate for rounding, so float sums
    differ in their last bits across the versions CI runs, by about 1e-11 dollars
    here.
    """
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys()
        for key, value in expected.items():
            assert_same_record(actual[key], value, tolerance)
    elif isinstance(expected, str):
        assert actual == expected
    else:
        assert actual == pytest.approx(expected, abs=tolerance)


@pytest.mark.parametrize("summation", (sum, plain_sum))
def test_receipt_bls_bands_come_from_the_workbook(monkeypatch, summation):
    monkeypatch.setattr(ce_bls_shares, "sum", summation, raising=False)
    receipt = committed_receipt()
    shares = read_threshold_shares()
    for year in YEARS:
        band, checks = bls_band_components(
            shares[year],
            get_published_thresholds(year),
            get_tenure_shares(year),
        )
        record = receipt["bls"]["years"][str(year)]
        assert_same_record(record["band"], band.to_dict())
        assert_same_record(record["checks"], checks)
        assert record["imputed_total"] == pytest.approx(
            band.imputed_total, abs=1e-9
        )


@pytest.mark.parametrize("run", RUNS)
def test_receipt_bands_reproduce_thresholds_and_gaps(run):
    receipt = committed_receipt()
    for year, record in receipt["runs"][run]["years"].items():
        published = receipt["bls"]["years"][year]["published_thresholds"]
        without = record["without_in_kind"]
        with_stage = record["with_in_kind"]
        band = band_from(with_stage["band"])
        for tenure in TENURES:
            assert band_from(without["band"]).threshold(
                tenure
            ) == pytest.approx(without["thresholds"][tenure], rel=1e-9)
            assert band.threshold(tenure) == pytest.approx(
                np.mean(
                    [
                        implicate[tenure]
                        for implicate in with_stage["thresholds_by_implicate"]
                    ]
                ),
                rel=1e-9,
            )
            for accounting in ACCOUNTINGS:
                gap = record["level_gap_percent_of_bls"][accounting][tenure]
                assert sum(gap["terms"].values()) == pytest.approx(
                    gap["total"]
                )
                # BLS's published identities hold within a cent of dollars.
                assert gap["total"] == pytest.approx(
                    with_stage["gap_percent"][tenure], abs=1e-4
                )
            assert with_stage["gap_percent"][tenure] == pytest.approx(
                100
                * (with_stage["thresholds"][tenure] / published[tenure] - 1)
            )
        assert sum(band.tenure_mix.values()) == pytest.approx(1.0)


@pytest.mark.parametrize("run", RUNS)
def test_receipt_growth_follows_from_its_bands(run):
    receipt = committed_receipt()
    years = receipt["runs"][run]["years"]
    growth = receipt["runs"][run]["growth_2022_2025"]
    a = band_from(years["2022"]["with_in_kind"]["band"])
    b = band_from(years["2025"]["with_in_kind"]["band"])
    ratio = receipt["inputs"]["cpi"]["cpi_u_ratio_2022_2025"]
    assert growth["imputed_total"]["rise"] == pytest.approx(
        b.imputed_total - a.imputed_total
    )
    for tenure in TENURES:
        record = growth["by_tenure"][tenure]
        spread = record["other_spread"]
        assert record["growth_with_stage"] == pytest.approx(
            growth_percent(a.threshold(tenure), b.threshold(tenure))
        )
        assert spread["band_fixed_effect_points"] == pytest.approx(
            band_fixed_growth_effect(a, b, tenure)
        )
        assert spread["growth_without_imputed_terms"] == pytest.approx(
            growth_without_imputed(a, b, tenure)
        )
        for accounting in ACCOUNTINGS:
            for year, band in (("2022", a), ("2025", b)):
                assert record[accounting]["imputed_term_dollars"][
                    year
                ] == pytest.approx(band.imputed_term(tenure, accounting))
            assert record[accounting][
                "imputed_share_of_growth_beyond_cpi_u_percent"
            ] == pytest.approx(
                100
                * imputed_share_beyond_inflation(
                    a, b, tenure, ratio, accounting
                )
            )
        assert record["stage_change_points"] == pytest.approx(
            spread["band_fixed_effect_points"] + spread["rank_shift_points"]
        )
        # Growth of mean thresholds, against the mean of each implicate's.
        assert record["stage_change_points"] == pytest.approx(
            np.mean(record["stage_change_by_implicate"]), abs=0.01
        )


def test_receipt_bls_growth_follows_from_its_bands():
    receipt = committed_receipt()
    years = receipt["bls"]["years"]
    a = band_from(years["2022"]["band"])
    b = band_from(years["2025"]["band"])
    ratio = receipt["inputs"]["cpi"]["cpi_u_ratio_2022_2025"]
    for tenure in TENURES:
        record = receipt["bls"]["growth_2022_2025"]["by_tenure"][tenure]
        assert record["growth"] == pytest.approx(
            growth_percent(a.threshold(tenure), b.threshold(tenure))
        )
        for accounting in ACCOUNTINGS:
            block = record[accounting]
            for year, band in (("2022", a), ("2025", b)):
                assert block["imputed_term_dollars"][year] == pytest.approx(
                    band.imputed_term(tenure, accounting)
                )
            assert block[
                "imputed_share_of_growth_beyond_cpi_u_percent"
            ] == pytest.approx(
                100
                * imputed_share_beyond_inflation(
                    a, b, tenure, ratio, accounting
                )
            )


@pytest.mark.parametrize(
    "run", ("package_bls_definition", "fcsuti_bls_definition")
)
def test_receipt_definition_runs_hold_none_of_the_removed_amounts(run):
    receipt = committed_receipt()
    for record in receipt["runs"][run]["years"].values():
        for pieces in record["with_in_kind"]["band_pieces"].values():
            for piece in (
                "other_lodging",
                "rent_as_pay",
                "vacation_home_principal",
                "home_equity_principal",
                "home_equity_interest",
                "meals_as_pay",
                "vacation_utilities",
            ):
                assert pieces[piece] == 0.0


def test_receipt_broad_runs_hold_home_equity():
    """The runs with the replication's definitions keep home-equity
    principal and interest, which the definition runs remove."""
    receipt = committed_receipt()
    for run in ("package", "fcsuti"):
        for record in receipt["runs"][run]["years"].values():
            pieces = record["with_in_kind"]["band_pieces"]
            assert pieces["pooled"]["home_equity_principal"] > 0
            assert pieces["pooled"]["home_equity_interest"] > 0
            # Within the cent the MTBI and FMLI rounding can leave.
            for group in pieces.values():
                assert group["home_equity_principal"] <= (
                    group["owned_home_principal"] + 0.01
                )
                assert group["home_equity_interest"] <= (
                    group["owned_home"] + 0.01
                )


def test_receipt_definition_check_covers_home_equity():
    """Every window's MTBI records reproduce EMRTPNO and MRTINT for every
    unit, no principal record carries a positive cost, and shelter falls by
    exactly the removed amounts, home equity included."""
    for record in committed_receipt()["definition_check"].values():
        assert record["largest_unit_error_dollars"]["shelter"] <= 1e-6
        check = record["mtbi_home_equity"]
        assert check["quarters"] == 20
        assert check["tolerance_dollars"] == MTBI_TOLERANCE
        for name, summary in check["summaries"].items():
            assert summary["largest_unit_gap_dollars"] <= MTBI_TOLERANCE
            assert summary["records_against_sign"] == 0
            assert summary["records"] > 0
            assert record["units_with_amount_removed"][name] > 0
            assert record["units_with_negative_amount"][name] == 0
        assert check["summaries"]["home_equity_principal"]["mtbi_sign"] == -1
        assert check["summaries"]["home_equity_interest"]["mtbi_sign"] == 1


def test_receipt_definition_check_covers_utilities():
    """Real windows lose exactly the vacation-home utilities, and some units
    hold them."""
    for record in committed_receipt()["definition_check"].values():
        assert record["largest_unit_error_dollars"]["utilities"] <= 1e-6
        assert record["units_with_amount_removed"]["vacation_utilities"] > 0
        assert record["units_with_negative_amount"]["vacation_utilities"] == 0
        below = record["units_with_utilities_below_zero"]
        assert below["after"] == below["before"]


def test_receipt_bls_identities_hold_to_a_thousandth_of_a_cent():
    """The page says BLS's values satisfy both identities within $0.00001."""
    for record in committed_receipt()["bls"]["years"].values():
        checks = record["checks"]
        assert abs(checks["fcsuti_error_dollars"]) < 1e-5
        for tenure in TENURES:
            assert abs(checks["threshold_error_dollars"][tenure]) < 1e-5


def test_docs_page_holds_the_receipt_tables():
    page = (ROOT / "docs/ce-inkind-imputation.md").read_text()
    for name, table in render.render_tables(committed_receipt()).items():
        assert table in page, name


def test_docs_page_escapes_every_dollar_sign():
    """MyST reads paired dollar signs as inline math, so prose and tables
    escape each one; code spans and fenced blocks need no escape."""
    page = (ROOT / "docs/ce-inkind-imputation.md").read_text()
    prose = re.sub(r"```.*?```", "", page, flags=re.DOTALL)
    prose = re.sub(r"`[^`\n]*`", "", prose)
    bare = [
        line for line in prose.splitlines() if re.search(r"(?<!\\)\$", line)
    ]
    assert bare == []


def test_band_mask_rejects_what_the_estimator_rejects():
    with pytest.raises(ValueError, match="positive weights"):
        band_mask([1.0, 2.0, 3.0], [1.0, 0.0, 1.0])
    with pytest.raises(ValueError, match="finite"):
        band_mask([1.0, np.nan, 3.0], [1.0, 1.0, 1.0])
    with pytest.raises(ValueError, match="one weight per value"):
        band_mask([], [])


def test_unit_components_reject_a_nonfinite_target():
    frame = staged(31)
    frame.loc[frame.index[0], "fcsuti_2a2c"] = np.nan
    with pytest.raises(ValueError, match="finite"):
        unit_components(frame)


def test_comparison_checks_reject_nan():
    from scripts.compare_ce_inkind_bls_shares import largest_difference

    same = {t: 2.0 for t in TENURES}
    assert largest_difference(same, same, "same", 1e-12) == 0.0
    with pytest.raises(RuntimeError, match="nan"):
        largest_difference(dict(same, renter=float("nan")), same, "nan", 1e-12)


def test_home_equity_rejects_rounded_unit(tmp_path):
    fmli, mtbi = _mortgage_fixture()
    mtbi["NEWID"] = mtbi["NEWID"].astype(str)
    mtbi.loc[0, "NEWID"] = "101.0000000000000001"
    with pytest.raises(ValueError, match="NEWID"):
        read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))


def test_home_equity_rejects_boolean_january(tmp_path):
    fmli, mtbi = _mortgage_fixture()
    unit = fmli.iloc[:1].assign(
        ce_quarter=1, EMRTPNOP=0, EMRTPNOC=40, MRTINTCQ=0
    )
    record = mtbi.iloc[[1]].assign(REF_MO=True)
    with pytest.raises(ValueError, match="reference dates"):
        read_home_equity(_bundle_frames(tmp_path, unit, record))


@pytest.mark.parametrize("token", ["bad", "NULL", "NA", "inf"])
def test_home_equity_rejects_broken_summary(tmp_path, token):
    fmli, mtbi = _mortgage_fixture()
    fmli["MRTINTPQ"] = [token, "15", ""]
    with pytest.raises(ValueError, match="MRTINTPQ must contain numeric"):
        read_home_equity(_bundle_frames(tmp_path, fmli, mtbi))
