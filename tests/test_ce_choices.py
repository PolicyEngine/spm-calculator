"""Five SPM threshold choices on the CE replication, and their ratio grid.

Invariants (``spm_calculator.ce_choices`` and
``scripts/build_ce_choice_ratios.py``):

1. The baseline window is BLS's: five years and a one-year lag give
   ``bls_quarter_window``.
2. ``estimate`` at the baseline band and tenure rule returns
   ``estimate_thresholds``' thresholds bit for bit, on tiny samples too,
   except that a tenure group with no units in the band has no threshold
   where ``estimate_thresholds`` falls back to the pooled mean; its pooled
   threshold is the band-weighted mean of the others.
3. ``normalize_sample`` at the baseline is ``normalize_ce_sample``; the
   other samples hold exactly the units their definitions name.
4. The CPI-U option deflates every unit by the all-items CPI-U ratio.
5. ``own_band`` ranks each tenure group on its own; a frame with one
   tenure gives that group the pooled band.
6. An empty sample, band or set of thresholds leaves a cell unavailable;
   an empty tenure group leaves only its own threshold, and under own
   bands the pooled one when the group is in the band, without a value.
7. The committed grid comes from this code, lists every cell for every
   year, gives the baseline a ratio of exactly 1 and reproduces the
   archived receipt, nulls a value exactly when it is thin or lacks a
   replicate draw, and marks a cell unavailable only for the reasons the
   builder names. ``tests/test_build_ce_choice_ratios.py`` checks the
   builder's cells and standard errors against a fresh computation.
"""

import ast
import hashlib
import json
import math
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from spm_calculator import ce_choices
from spm_calculator.ce_choices import (
    BAND_LIMITS,
    BASELINE,
    CHOICES,
    MIN_GROUP_ROWS,
    POOLED,
    SAMPLES,
    TARGETS,
    Cell,
    all_cells,
    estimate,
    expenditures_for,
    normalize_sample,
    price_series,
    ratios,
    single_choice_cells,
    thin_values,
    window_covered,
    window_quarters,
)
from spm_calculator.ce_threshold import (
    TENURES,
    bls_quarter_window,
    construct_normalized_expenditures,
    estimate_thresholds,
    normalize_ce_sample,
)
from spm_calculator.fcsuti_cpi import CPI_SERIES

ROOT = Path(__file__).resolve().parent.parent
GRID = ROOT / "spm_calculator/data/current/ce_choice_ratios_2019_2025.json"
ARCHIVED = ROOT / "spm_calculator/data/current/ce_replication_2019_2025.json"
PROPERTY = settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


def cpi(growth: float = 0.03) -> dict:
    """Component CPI series that grow at different rates."""
    years = range(2010, 2027)
    out = {}
    for offset, sid in enumerate(sorted(set(CPI_SERIES.values()))):
        rate = growth + 0.004 * offset
        out[sid] = pd.Series(
            {year: 100.0 * (1 + rate) ** (year - 2010) for year in years}
        )
    return out


def ce_frame(
    seed: int,
    n: int = 80,
    *,
    tenures=(1, 2, 4),
    childless: bool = False,
    rent_free: bool = False,
) -> pd.DataFrame:
    """CE FMLI-like rows with varied composition, years and spending."""
    rng = np.random.default_rng(seed)
    children = rng.integers(0 if childless else 1, 4, n)
    adults = rng.integers(1, 3, n)
    codes = list(tenures) + ([5, 6] if rent_free else [])
    frame = pd.DataFrame(
        {
            "NEWID": np.arange(1, n + 1) * 10 + 1,
            "CUTENURE": rng.choice(codes, n),
            "PERSLT18": children,
            "FAM_SIZE": children + adults,
            "ce_year": rng.choice([2020, 2021, 2022, 2023], n),
            "ce_quarter": rng.integers(1, 5, n),
            "FINLWT21": rng.uniform(500, 5000, n),
        }
    )
    for name, scale in (
        ("FOOD", 1500),
        ("APPAR", 300),
        ("SHELT", 3000),
        ("UTIL", 800),
        ("TELEPH", 200),
    ):
        for q in ("PQ", "CQ"):
            frame[f"{name}{q}"] = rng.uniform(0, scale, n)
    return frame


def expenditures(frame: pd.DataFrame, target: int = 2023) -> pd.DataFrame:
    normalized, _ = normalize_ce_sample(
        frame, youth_policy="exclude_unresolved"
    )
    out, _ = construct_normalized_expenditures(
        normalized, target, cpi_series=cpi()
    )
    return out


# ---------------------------------------------------------------------------
# Invariant 1: the window
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("target", range(2005, 2031))
def test_baseline_window_is_bls(target):
    assert window_quarters(target, 5, 1) == bls_quarter_window(target)


@pytest.mark.parametrize("years", [1, 3, 5])
@pytest.mark.parametrize("lag", [0, 1, 2])
def test_window_has_four_quarters_a_year_and_ends_in_q1(years, lag):
    quarters = window_quarters(2022, years, lag)
    assert len(quarters) == 4 * years
    assert quarters[-1] == (2023 - lag, 1)
    assert quarters[0] == (2023 - lag - years, 2)
    assert quarters == sorted(set(quarters))


def test_cached_coverage_blocks_only_the_edge_windows():
    assert not window_covered(window_quarters(2019, 5, 2))
    assert window_covered(window_quarters(2019, 4, 2))
    assert not window_covered(window_quarters(2025, 1, 0))
    assert window_covered(window_quarters(2024, 5, 0))
    for target in TARGETS:
        assert window_covered(window_quarters(target, 5, 1))


# ---------------------------------------------------------------------------
# Invariant 2: the estimator at the baseline
# ---------------------------------------------------------------------------


@PROPERTY
@given(
    seed=st.integers(0, 10_000),
    n=st.integers(1, 120),
    tenures=st.sampled_from([(1, 2, 4), (4,), (1, 4), (2,), (1, 2, 3, 4)]),
)
def test_baseline_estimate_is_estimate_thresholds_bit_for_bit(
    seed, n, tenures
):
    frame = expenditures(ce_frame(seed, n, tenures=tenures))
    expected, diagnostics = estimate_thresholds(frame)
    ours = estimate(frame)
    if diagnostics["band_fallback"]:
        assert ours.unavailable
        return
    assert ours.unavailable is None
    for tenure in TENURES:
        if diagnostics["tenures"][tenure]["pooled_fallback"]:
            assert ours.thresholds[tenure] is None
            assert ours.diagnostics["tenure_mix"][tenure] == 0
        else:
            assert ours.thresholds[tenure] == expected[tenure]
    assert ours.diagnostics["band_rows"] == diagnostics["band_rows"]
    mix = ours.diagnostics["tenure_mix"]
    assert sum(mix.values()) == pytest.approx(1.0, abs=1e-12)
    assert ours.thresholds[POOLED] == pytest.approx(
        sum(
            mix[t] * ours.thresholds[t]
            for t in TENURES
            if ours.thresholds[t] is not None
        ),
        rel=1e-12,
    )


@PROPERTY
@given(seed=st.integers(0, 10_000))
def test_pooled_threshold_is_the_band_formula(seed):
    """At the baseline, sum_h P_h T_h = m * 1.2 * FCSUti_E."""
    frame = expenditures(ce_frame(seed, 200))
    ours = estimate(frame)
    if ours.unavailable:
        return
    m = ce_choices.MEDIAN_SHARE
    assert ours.thresholds[POOLED] == pytest.approx(
        m * 1.2 * ours.diagnostics["fcsuti_mean"], rel=1e-9
    )


@pytest.mark.parametrize("band", list(BAND_LIMITS))
def test_wider_bands_hold_more_rows(band):
    frame = expenditures(ce_frame(3, 400))
    rows = estimate(frame, band=band).diagnostics["band_rows"]
    lower, upper = BAND_LIMITS[band]
    weights = frame["ce_weight"].to_numpy()
    order = np.argsort(frame["fcsuti_2a2c"].to_numpy(), kind="stable")
    cdf = (np.cumsum(weights[order]) - weights[order] / 2) / weights.sum()
    assert rows == int(((cdf >= lower) & (cdf <= upper)).sum())


def test_estimate_rejects_unknown_options_and_bad_inputs():
    frame = expenditures(ce_frame(1))
    with pytest.raises(ValueError, match="band"):
        estimate(frame, band="50_50")
    with pytest.raises(ValueError, match="tenure"):
        estimate(frame, tenure="nearest")
    bad = frame.copy()
    bad.loc[0, "ce_weight"] = 0.0
    with pytest.raises(ValueError, match="positive weights"):
        estimate(bad)


# ---------------------------------------------------------------------------
# Invariant 3: samples
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(8))
def test_baseline_sample_is_normalize_ce_sample(seed):
    frame = ce_frame(seed, childless=True, rent_free=True)
    ours, _ = normalize_sample(frame)
    expected, _ = normalize_ce_sample(frame, youth_policy="exclude_unresolved")
    pd.testing.assert_frame_equal(ours, expected)


@pytest.mark.parametrize("seed", range(8))
def test_two_children_keeps_exactly_two(seed):
    frame = ce_frame(seed, 200, childless=True)
    ours, _ = normalize_sample(frame, sample="two_children")
    baseline, _ = normalize_sample(frame)
    assert set(ours["NEWID"]) == set(
        baseline.loc[baseline["num_children"] == 2, "NEWID"]
    )
    assert (ours["num_children"] == 2).all()


@pytest.mark.parametrize("seed", range(8))
def test_all_units_adds_childless_units_in_ce_order(seed):
    frame = ce_frame(seed, 200, childless=True, rent_free=True)
    ours, diagnostics = normalize_sample(frame, sample="all_units")
    baseline, _ = normalize_sample(frame)
    with_kids = ours.loc[ours["num_children"] > 0].reset_index(drop=True)
    pd.testing.assert_frame_equal(
        with_kids[baseline.columns], baseline, check_dtype=False
    )
    childless = ours.loc[ours["num_children"] == 0]
    expected = frame.loc[
        (frame["PERSLT18"] == 0) & frame["CUTENURE"].isin([1, 2, 3, 4])
    ]
    assert set(childless["NEWID"]) == set(expected["NEWID"])
    assert (childless["num_adults"] == childless["FAM_SIZE"]).all()
    order = frame.set_index("NEWID").index.get_indexer(ours["NEWID"])
    assert (np.diff(order) > 0).all()
    assert diagnostics["included"]["rows"] == len(ours)


@pytest.mark.parametrize("sample", SAMPLES.values)
def test_every_sample_rejects_a_malformed_child_count(sample):
    frame = ce_frame(2, 50, childless=True)
    frame.loc[frame.index[frame["PERSLT18"] == 0][0], "PERSLT18"] = -1
    with pytest.raises(ValueError, match="Malformed"):
        normalize_sample(frame, sample=sample)


def test_all_units_rejects_a_malformed_childless_unit():
    frame = ce_frame(2, 50, childless=True)
    row = frame.index[frame["PERSLT18"] == 0][0]
    frame.loc[row, "FINLWT21"] = 0
    with pytest.raises(ValueError, match="Childless"):
        normalize_sample(frame, sample="all_units")


@pytest.mark.parametrize(
    "rule,group", [("rent_free_renters", 4), ("rent_free_owners", 2)]
)
def test_rent_free_rules_add_rent_free_units_to_one_group(rule, group):
    frame = ce_frame(4, 300, rent_free=True)
    ours, _ = normalize_sample(frame, tenure=rule)
    baseline, _ = normalize_sample(frame)
    rent_free = set(frame.loc[frame["CUTENURE"] == 5, "NEWID"])
    student = set(frame.loc[frame["CUTENURE"] == 6, "NEWID"])
    assert rent_free and student
    assert set(ours["NEWID"]) == set(baseline["NEWID"]) | rent_free
    assert not student & set(ours["NEWID"])
    moved = ours.loc[ours["NEWID"].isin(rent_free)]
    expected = {4: "renter", 2: "owner_without_mortgage"}[group]
    assert (moved["tenure_type"] == expected).all()
    # The input frame is never modified.
    assert (frame["CUTENURE"] == 5).sum() == len(rent_free)


# ---------------------------------------------------------------------------
# Invariant 4: price index
# ---------------------------------------------------------------------------


def test_cpi_u_option_deflates_by_the_all_items_ratio():
    series = cpi()
    frame = ce_frame(6, 120)
    normalized, _ = normalize_sample(frame)
    out, construction = construct_normalized_expenditures(
        normalized, 2023, cpi_series=price_series(series, "cpi_u")
    )
    all_items = series["CUUR0000SA0"]
    for year, factor in construction["inflation_factors"].items():
        assert factor == pytest.approx(
            all_items[2023] / all_items[year], rel=1e-12
        )
    composite, _ = construct_normalized_expenditures(
        normalized, 2023, cpi_series=price_series(series, "fcsuti")
    )
    assert not np.allclose(
        composite["inflation_factor"], out["inflation_factor"]
    )


def test_price_series_rejects_an_unknown_index():
    with pytest.raises(ValueError, match="price_index"):
        price_series(cpi(), "pce")
    with pytest.raises(ValueError, match="CUUR0000SA0"):
        price_series(
            {k: v for k, v in cpi().items() if k != "CUUR0000SA0"}, "cpi_u"
        )


# ---------------------------------------------------------------------------
# Invariants 5 and 6: own bands and unavailable cells
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(6))
def test_a_missing_tenure_group_has_no_threshold(seed):
    frame = expenditures(ce_frame(seed, 150, tenures=(4,)))
    for rule in ("pooled_band", "own_band"):
        result = estimate(frame, tenure=rule)
        assert result.unavailable is None
        assert result.thresholds["owner_with_mortgage"] is None
        assert result.thresholds["owner_without_mortgage"] is None
        # Renters hold the whole band, so the pooled threshold is theirs.
        assert result.thresholds[POOLED] == pytest.approx(
            result.thresholds["renter"], rel=1e-12
        )
        assert result.thresholds[POOLED] == pytest.approx(
            ce_choices.MEDIAN_SHARE * 1.2 * result.diagnostics["fcsuti_mean"],
            rel=1e-9,
        )


def own_band_frame(group_values: dict, su_scale: dict) -> pd.DataFrame:
    """Normalized rows: each group's FCSUti values, SU = scale * FCSUti."""
    rows = [
        {
            "fcsuti_2a2c": float(value),
            "su_2a2c": su_scale[group] * float(value),
            "ce_weight": 1.0,
            "tenure_type": group,
        }
        for group, values in group_values.items()
        for value in values
    ]
    return pd.DataFrame(rows)


def test_own_band_thresholds_use_each_groups_own_range():
    values = {
        "renter": np.arange(1, 101) * 100.0,
        "owner_with_mortgage": 5_000 + np.arange(1, 101) * 150.0,
        "owner_without_mortgage": 2_000 + np.arange(1, 101) * 80.0,
    }
    scale = {
        "renter": 0.5,
        "owner_with_mortgage": 0.4,
        "owner_without_mortgage": 0.2,
    }
    frame = own_band_frame(values, scale)
    result = estimate(frame, tenure="own_band")
    pooled = estimate(frame)
    m = ce_choices.MEDIAN_SHARE
    lower, upper = BAND_LIMITS[BASELINE.band]
    f_e = pooled.diagnostics["fcsuti_mean"]
    su_e = pooled.diagnostics["su_mean"]
    assert result.diagnostics["fcsuti_mean"] == f_e
    for group, group_values in values.items():
        # Equal weights: the midpoint CDF of the i-th of n is (i - 0.5) / n.
        cdf = (np.arange(1, len(group_values) + 1) - 0.5) / len(group_values)
        own = group_values[(cdf >= lower) & (cdf <= upper)]
        assert result.diagnostics["tenures"][group]["rows"] == len(own)
        expected = m * (1.2 * f_e - su_e + scale[group] * own.mean())
        assert result.thresholds[group] == pytest.approx(expected, rel=1e-12)
        # The pooled band holds a different slice of the group.
        assert (
            result.thresholds[group]
            != pytest.approx(pooled.thresholds[group], rel=1e-6)
            or pooled.thresholds[group] is None
        )
    mix = result.diagnostics["tenure_mix"]
    assert mix == pooled.diagnostics["tenure_mix"]
    assert result.thresholds[POOLED] == pytest.approx(
        sum(mix[g] * result.thresholds[g] for g in TENURES if mix[g] > 0),
        rel=1e-12,
    )


def test_own_band_pooled_needs_every_group_in_the_band():
    # Two equal-weight owners without a mortgage sit at CDF 0.25 and 0.75,
    # so their own 47-53 range is empty.
    values = {
        "renter": np.arange(1, 101) * 100.0,
        "owner_with_mortgage": np.arange(1, 101) * 100.0 + 50.0,
        "owner_without_mortgage": np.array([4_900.0, 5_100.0]),
    }
    scale = dict.fromkeys(values, 0.3)
    result = estimate(own_band_frame(values, scale), tenure="own_band")
    assert result.unavailable is None
    assert result.thresholds["owner_without_mortgage"] is None
    assert (
        result.diagnostics["tenures"]["owner_without_mortgage"][
            "pooled_band_rows"
        ]
        > 0
    )
    assert result.thresholds[POOLED] is None
    assert result.thresholds["renter"] is not None
    # Outside the pooled band, the same empty group adds nothing.
    values["owner_without_mortgage"] = np.array([10.0, 20_000.0])
    result = estimate(own_band_frame(values, scale), tenure="own_band")
    assert result.thresholds["owner_without_mortgage"] is None
    assert result.diagnostics["tenure_mix"]["owner_without_mortgage"] == 0
    assert result.thresholds[POOLED] is not None


def test_own_band_ranks_each_group_on_its_own():
    frame = expenditures(ce_frame(9, 600))
    own = estimate(frame, tenure="own_band")
    for group in TENURES:
        members = frame.loc[frame["tenure_type"] == group]
        rows = estimate_thresholds(members.reset_index(drop=True))[1][
            "band_rows"
        ]
        assert own.diagnostics["tenures"][group]["rows"] == rows


def test_empty_groups_null_their_ratios_and_empty_bands_are_unavailable():
    frame = expenditures(ce_frame(5, 200, tenures=(1, 4)))
    result = estimate(frame)
    assert result.unavailable is None
    assert result.thresholds["owner_without_mortgage"] is None
    ratio = ratios(result, estimate(expenditures(ce_frame(5, 200))))
    assert ratio["owner_without_mortgage"] is None
    assert all(ratio[k] > 0 for k in ("renter", "owner_with_mortgage"))
    assert ratio[POOLED] > 0
    with pytest.raises(ValueError, match="lacks a threshold"):
        ratios(estimate(frame), result)
    # Two equal weights sit at CDF 0.25 and 0.75: no row in 47-53.
    pair = own_band_frame({"renter": np.array([1.0, 2.0])}, {"renter": 0.3})
    empty = estimate(pair)
    assert empty.unavailable == "no units in the percentile range"
    with pytest.raises(ValueError, match="unavailable"):
        ratios(empty, estimate(expenditures(ce_frame(5, 200))))
    assert estimate(pair.iloc[0:0]).unavailable == "no units in the sample"
    # Under own bands every group can miss its own range.
    pairs = own_band_frame(
        {g: np.array([1.0, 2.0]) for g in TENURES}, dict.fromkeys(TENURES, 1)
    )
    assert estimate(pairs, band="40_60").unavailable is None
    assert estimate(pairs, band="47_53", tenure="own_band").unavailable


def test_an_empty_selection_is_an_unavailable_cell():
    frame = ce_frame(3, 60)
    frame["PERSLT18"] = np.where(frame["PERSLT18"] == 2, 1, frame["PERSLT18"])
    cell = Cell(sample="two_children")
    out, record = expenditures_for(frame, 2023, cell, cpi())
    assert out.empty
    assert estimate(out).unavailable == "no units in the sample"
    # Exclusions that leave nothing are unavailable too; bad records raise.
    student = ce_frame(3, 40, tenures=(6,))
    out, _ = expenditures_for(student, 2023, BASELINE, cpi())
    assert out.empty
    childless = ce_frame(3, 40, childless=True)
    childless["PERSLT18"] = 0
    childless["FAM_SIZE"] = childless["FAM_SIZE"].clip(lower=1)
    out, _ = expenditures_for(childless, 2023, Cell(sample="all_units"), cpi())
    assert out.empty
    bad = ce_frame(3, 40)
    bad.loc[bad.index[bad["PERSLT18"] == 2][0], "FAM_SIZE"] = 0
    with pytest.raises(ValueError, match="Malformed"):
        expenditures_for(bad, 2023, Cell(sample="two_children"), cpi())


def test_cells_and_keys():
    cells = all_cells()
    assert cells[0] == BASELINE
    assert len(cells) == math.prod(len(c.options) for c in CHOICES)
    assert len({cell.key for cell in cells}) == len(cells)
    for cell in cells[:50]:
        assert Cell.from_key(cell.key) == cell
    singles = single_choice_cells()
    assert len(singles) == sum(len(c.options) - 1 for c in CHOICES)
    with pytest.raises(ValueError, match="band"):
        Cell(band="50_50")


def test_expenditures_for_uses_the_cell_options():
    frame = ce_frame(8, 200, childless=True)
    out, record = expenditures_for(
        frame, 2023, Cell(sample="all_units", price_index="cpi_u"), cpi()
    )
    assert (out["num_children"] == 0).any()
    assert record["sample"]["sample"] == "all_units"
    base, _ = expenditures_for(frame, 2023, BASELINE, cpi())
    assert (base["num_children"] > 0).all()


def test_thin_values_name_ratios_on_too_few_interviews():
    rows = {
        "renter": 80,
        "owner_with_mortgage": 40,
        "owner_without_mortgage": 19,
    }
    # The pooled threshold under the pooled band needs only the band.
    thin, why = thin_values("pooled_band", 139, rows)
    assert thin == {"owner_without_mortgage"}
    assert (
        why == "owner_without_mortgage rests on 19 interviews (fewer than 30)"
    )
    # Under own bands it mixes every group's mean.
    thin, _ = thin_values("own_band", 139, rows)
    assert thin == {"owner_without_mortgage", POOLED}
    thin, why = thin_values("rent_free_owners", 25, {**rows, "renter": 9})
    # A thin band thins every ratio, since each takes 1.2 FCSUti - SU there.
    assert thin == {*TENURES, POOLED}
    assert why == (
        "renter rests on 9 interviews; owner_without_mortgage rests on 19 "
        "interviews; the band rests on 25 interviews (fewer than 30)"
    )
    assert thin_values(
        "pooled_band", MIN_GROUP_ROWS, dict.fromkeys(rows, MIN_GROUP_ROWS)
    ) == (set(), None)
    with pytest.raises(ValueError):
        thin_values("other", 139, rows)


# ---------------------------------------------------------------------------
# Invariant 7: the committed grid
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def grid():
    return json.loads(GRID.read_text())


def builder_code_paths():
    """The modules the builder hashes, read from its source."""
    tree = ast.parse((ROOT / "scripts/build_ce_choice_ratios.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            getattr(target, "id", None) == "CODE_PATHS"
            for target in node.targets
        ):
            return set(ast.literal_eval(node.value))
    raise AssertionError("the builder names no CODE_PATHS")


def test_grid_comes_from_this_code(grid):
    # These compare the hashes the receipt lists with this checkout's
    # files. They cannot recompute the ratios, which need the CE files.
    assert len(grid["git_head"]) == 40
    assert set(grid["code_sha256"]) == builder_code_paths()
    for path, digest in grid["code_sha256"].items():
        actual = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
        assert actual == digest, f"{path} changed; rebuild the grid"
    for section in (
        "cpi_input",
        "archived_receipt",
        "published_thresholds_input",
    ):
        path = ROOT / grid[section]["path"]
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        assert actual == grid[section]["sha256"], f"{path} changed; rebuild"


def test_grid_code_hashes_match_recorded_commit(grid):
    head = grid["git_head"]
    # Keep the check local even in a partial clone with a promisor remote.
    env = os.environ | {"GIT_NO_LAZY_FETCH": "1"}
    object_info = subprocess.check_output(
        ["git", "cat-file", "--batch-check"],
        input=f"{head}\n",
        cwd=ROOT,
        env=env,
        text=True,
    ).split()
    if object_info == [head, "missing"]:
        pytest.skip(
            f"Receipt commit {head} is absent locally. Shallow checkouts "
            "and squash merges can omit the recorded commit."
        )
    assert object_info[:2] == [head, "commit"], object_info
    for path, digest in grid["code_sha256"].items():
        blob = subprocess.check_output(
            ["git", "cat-file", "blob", f"{head}:{path}"], cwd=ROOT, env=env
        )
        assert hashlib.sha256(blob).hexdigest() == digest, f"{head}:{path}"


def test_grid_reads_the_archived_replications_ce_files(grid):
    """A cache with other bytes could move ratios but not the baseline."""
    archived = json.loads(ARCHIVED.read_text())
    bundles, quarters = grid["source_bundles"], grid["source_quarters"]
    assert set(bundles) == set(archived["source_bundles"])
    for name, record in bundles.items():
        expected = archived["source_bundles"][name]
        assert record["sha256"] == expected["sha256"], name
        assert record["size_bytes"] == expected["size_bytes"], name
    assert set(quarters) == set(archived["source_quarters"])
    for quarter, record in quarters.items():
        expected = archived["source_quarters"][quarter]
        assert record["bundle"] == expected["bundle"], quarter
        assert record["member"] == expected["member"], quarter
        assert record["rows"] == expected["raw_rows"], quarter
        assert record["sha256"] == expected["sha256"], quarter


def test_grid_describes_the_module_choices(grid):
    assert grid["key_order"] == [choice.key for choice in CHOICES]
    assert grid["baseline_key"] == BASELINE.key
    assert grid["ratio_order"] == [*TENURES, POOLED]
    assert grid["min_group_rows"] == MIN_GROUP_ROWS
    for record, choice in zip(grid["choices"], CHOICES):
        assert record["default"] == choice.default
        assert [o["value"] for o in record["options"]] == list(choice.values)


def test_every_cell_is_listed_and_the_baseline_is_exactly_one(grid):
    keys = {cell.key for cell in all_cells()}
    assert set(grid["cells"]) == {str(t) for t in TARGETS}
    for target, cells in grid["cells"].items():
        assert set(cells) == keys
        assert cells[BASELINE.key] == [1.0, 1.0, 1.0, 1.0]
        errors = grid["cell_standard_errors"][target]
        assert errors[BASELINE.key] == [0.0, 0.0, 0.0, 0.0]


def test_baseline_reproduces_the_archived_receipt(grid):
    archived = json.loads(ARCHIVED.read_text())
    for target in TARGETS:
        record = grid["baseline"][str(target)]
        expected = archived["results"][str(target)]["variants"][
            "exclude_unresolved"
        ]
        assert record["archived_receipt_match"] is True
        for tenure in TENURES:
            assert (
                record["thresholds"][tenure]
                == (expected["thresholds"][tenure])
            )


UNAVAILABLE_REASONS = (
    "outside the cached CE files",
    "no units in the sample",
    "no units in the percentile range",
    "no tenure group has units in the range it uses",
    "(fewer than",
    "no standard error",
)


def test_cells_are_finite_or_unavailable_for_a_named_reason(grid):
    assert set(grid["no_standard_error"]) == set(grid["cells"])
    for target, cells in grid["cells"].items():
        diagnostics = grid["cell_diagnostics"][target]
        errors = grid["cell_standard_errors"][target]
        lost_draws = grid["no_standard_error"][target]
        for key, entry in cells.items():
            cell = Cell.from_key(key)
            covered = window_covered(
                window_quarters(int(target), int(cell.years), int(cell.lag))
            )
            if isinstance(entry, dict):
                reason = entry["unavailable"]
                assert key not in grid["suppressed"][target]
                assert key not in lost_draws and key not in errors
                if not covered:
                    assert "outside the cached CE files" in reason
                else:
                    assert any(r in reason for r in UNAVAILABLE_REASONS), (
                        reason
                    )
                continue
            assert covered
            assert len(entry) == 4
            # A value is null exactly when it is thin or lost a replicate
            # draw, and every value that ships carries a standard error.
            band_rows, *rows = diagnostics[key]
            thin, why = thin_values(
                cell.tenure, band_rows, dict(zip(TENURES, rows))
            )
            lost = lost_draws.get(key, {})
            assert not thin & set(lost)
            nulls = {
                name
                for name, value in zip(grid["ratio_order"], entry)
                if value is None
            }
            assert nulls == thin | set(lost), (target, key)
            reason = grid["suppressed"][target].get(key)
            if not nulls:
                assert reason is None
            else:
                assert reason.startswith(why or "")
                for name in lost:
                    assert f"{name} has no standard error" in reason or (
                        f"{name} have no standard error" in reason
                    )
            assert [v is None for v in errors[key]] == [
                v is None for v in entry
            ]
            for value, se in zip(entry, errors[key]):
                if value is not None:
                    assert math.isfinite(value) and value > 0
                    assert math.isfinite(se) and se >= 0
                    # A ratio that moves has replicate draws that move too,
                    # and none moves by more than the ratio itself.
                    if key != BASELINE.key and value != 1.0:
                        assert 0 < se < value


def test_wider_bands_hold_at_least_as_many_rows(grid):
    """Bands nest: 47-53 sits inside 45-55, which sits inside 40-60."""
    for target, diagnostics in grid["cell_diagnostics"].items():
        for key, counts in diagnostics.items():
            cell = Cell.from_key(key)
            if cell.band != "47_53":
                continue
            for wider in ("45_55", "40_60"):
                other = diagnostics.get(replace(cell, band=wider).key)
                if other is not None:
                    assert all(a <= b for a, b in zip(counts, other)), (
                        target,
                        key,
                        wider,
                    )


def test_unavailable_windows_are_only_the_edge_ones(grid):
    edge = {
        "2019": {"5|2"},
        "2025": {"5|0", "3|0", "1|0"},
    }
    for target, cells in grid["cells"].items():
        for key, entry in cells.items():
            window = "|".join(key.split("|")[:2])
            outside = isinstance(entry, dict) and (
                "outside the cached CE files" in entry["unavailable"]
            )
            assert outside == (window in edge.get(target, set()))


def test_single_choice_records_match_the_grid(grid):
    singles = {cell.key: cell for cell in single_choice_cells()}
    assert set(grid["single_choice"]) == set(singles)
    for key, record in grid["single_choice"].items():
        assert record["changed"] == singles[key].changed[0]
        for target, year in record["years"].items():
            entry = grid["cells"][target][key]
            if isinstance(entry, dict):
                assert year == {"unavailable": entry["unavailable"]}
                continue
            order = grid["ratio_order"]
            assert [year["ratios"][k] for k in order] == entry
            assert [year["standard_errors"][k] for k in order] == (
                grid["cell_standard_errors"][target][key]
            )
            assert year.get("suppressed") == grid["suppressed"][target].get(
                key
            )
            assert year.get("no_standard_error") == (
                grid["no_standard_error"][target].get(key)
            )
            band_rows, *rows = grid["cell_diagnostics"][target][key]
            assert year["band_rows"] == band_rows
            assert year["group_rows"] == dict(zip(TENURES, rows))
        assert set(record["years"]) == set(grid["cells"])
