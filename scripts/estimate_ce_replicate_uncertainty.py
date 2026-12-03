"""Replicate-weight standard errors for the 2019-2025 CE replication.

Reruns the replication with home internet (``spm_calculator.ce_internet``),
with and without the in-kind stage, under each of the CE's 44 replicate
weights, for every target year
from 2019 to 2025, with the package's composite CPI and with BLS's
published FCSUti index (``spm_calculator.ce_replicates``), each with the
replication's own definitions and with the summary-level definition runs
(``package_bls_definition`` and ``fcsuti_bls_definition``, via
``spm_calculator.ce_bls_shares.apply_bls_paper_definition``, which depart from
Garner and Munoz (2021, footnote 1) on clothing, restaurant alcohol from
2023Q2, and non-primary-residence items kept in FMLI's summaries),
and, for
the two item-level runs (``fcsuti_item_level`` and ``package_item_level``),
with food, shelter and utilities rebuilt from MTBI records on the
member-file sample with rent-free units (``spm_calculator.ce_detailed_items``
and ``spm_calculator.ce_item_sample``), as in
``scripts/compare_ce_inkind_bls_shares.py``. Each implicate's imputed
amounts stay as the full-sample imputation drew them. The receipt reports
standard errors for:

- threshold levels by tenure, beside BLS's published standard errors;
- 2022-2025 and 2024-2025 growth by tenure, with and without the stage,
  and the stage's change to growth;
- the band's imputed benefits per consumer unit, rental assistance per
  renter and school lunch, and their 2022-2025 rise.

The full-sample runs with the replication's definitions must reproduce
``spm_calculator/data/current/ce_inkind_replication_2019_2025.json``, and
every full-sample run must reproduce its run's thresholds and band amounts
in ``spm_calculator/data/current/ce_inkind_bls_components_2019_2025.json``.
The item-level path with every rule off, on the package's sample, must
reproduce the full-sample ``fcsuti`` run with home internet.

No network requests are made.

Run: uv run --no-sync python scripts/estimate_ce_replicate_uncertainty.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import scipy
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.compare_ce_inkind_bls_shares import ALL_OFF_TOLERANCE, ITEM_RUNS
from scripts.replicate_ce_inkind import IN_KIND_COLUMNS, KEEP
from spm_calculator.ce_bls_shares import (
    DEFINITION_COLUMNS,
    HOME_EQUITY_INPUTS,
    BandComponents,
    apply_bls_paper_definition,
    read_home_equity,
)
from spm_calculator.ce_decomposition import BLS_FCSUTI_INDEX
from spm_calculator.ce_detailed_items import (
    ITEM_FRAME_COLUMNS,
    ItemSteps,
    build_detailed_items,
    load_detailed_items,
    window_records,
)
from spm_calculator.ce_inkind import (
    InKindConfig,
    ce_unit_covariates,
    impute_in_kind,
    load_ce_unit_inputs,
)
from spm_calculator.ce_internet import (
    INTERNET_COLUMN,
    INTERNET_CPI_RECEIPT,
    INTERNET_CPI_SERIES,
    read_internet_costs,
    with_internet_cpi,
)
from spm_calculator.ce_item_sample import (
    ROLE_COLUMNS,
    ItemSamplePolicy,
    item_sample_normalizer,
    load_member_roles,
)
from spm_calculator.ce_replicates import (
    IDENTITY_TOLERANCE,
    REPLICATES,
    STANDARD_BRR,
    STRATA,
    check_standard_brr,
    combine_replicated,
    replicate_estimates,
    replicate_variance,
    replicate_weight_matrix,
)
from spm_calculator.ce_threshold import (
    TENURES,
    bls_quarter_window,
    load_ce_quarter,
)
from spm_calculator.cps_asec import load_household_donors
from spm_calculator.fcsuti_cpi import CPI_SERIES
from spm_calculator.published_thresholds import (
    get_published_thresholds,
    get_standard_errors,
)

CURRENT = ROOT / "spm_calculator/data/current"
RECEIPT = CURRENT / "ce_replicate_uncertainty_2019_2025.json"
REPLICATION_RECEIPT = CURRENT / "ce_inkind_replication_2019_2025.json"
COMPONENTS_RECEIPT = CURRENT / "ce_inkind_bls_components_2019_2025.json"
#: BLS's published thresholds and standard errors.
THRESHOLD_SERIES = ROOT / "spm_calculator/data/bls/threshold_series.json"
TARGETS = tuple(range(2019, 2026))
#: 2022-2025, then every year over the year before.
GROWTH_SPANS = ((2022, 2025),) + tuple((t - 1, t) for t in TARGETS[1:])
AMOUNT_SPAN = (2022, 2025)
#: Band amounts the components receipt reports per implicate.
AMOUNTS = ("imputed_total", "rental_assistance_per_renter", "school_lunch")
#: The components receipt's per-implicate field for each amount.
AMOUNT_FIELDS = {name: f"{name}_by_implicate" for name in AMOUNTS}
#: Run name -> (deflator, BLS's written food, shelter and utilities
#: definitions applied), as in
#: scripts/compare_ce_inkind_bls_shares.py.
RUNS = {
    "package": ("package", False),
    "fcsuti": ("fcsuti", False),
    "package_bls_definition": ("package", True),
    "fcsuti_bls_definition": ("fcsuti", True),
}
#: The runs with the replication's own definitions, which the replication
#: receipt also holds.
BROAD_RUNS = tuple(run for run, (_, written) in RUNS.items() if not written)
#: The item-level runs, scripts/compare_ce_inkind_bls_shares.py's
#: ``ITEM_RUNS``: run name -> (deflator, item-level rules, sample policy).
#: Each builds its window once and selects each replicate's sample with
#: :func:`spm_calculator.ce_item_sample.item_sample_normalizer`.
ITEM_LEVEL_RUNS = ITEM_RUNS
#: Largest relative gap from the replication receipt's thresholds.
REPLICATION_TOLERANCE = 1e-12
#: Largest relative gap from the components receipt's band amounts.
AMOUNT_TOLERANCE = 1e-12
CODE_PATHS = (
    "spm_calculator/ce_replicates.py",
    "spm_calculator/ce_threshold.py",
    "spm_calculator/ce_inkind.py",
    "spm_calculator/ce_inkind_stage.py",
    "spm_calculator/ce_internet.py",
    "spm_calculator/ce_bls_shares.py",
    "spm_calculator/ce_detailed_items.py",
    "spm_calculator/ce_item_sample.py",
    "spm_calculator/ce_decomposition.py",
    "spm_calculator/cps_asec.py",
    "spm_calculator/fcsuti_cpi.py",
    "spm_calculator/equivalence_scale.py",
    "spm_calculator/published_thresholds.py",
    "scripts/replicate_ce_inkind.py",
    "scripts/compare_ce_inkind_bls_shares.py",
    "scripts/estimate_ce_replicate_uncertainty.py",
)
METHOD = {
    "variance": "balanced repeated replication, standard form",
    "formula": "V = sum_r (theta_r - theta)^2 / (R (1 - k)^2)",
    "replicates": REPLICATES,
    "fay_coefficient": STANDARD_BRR,
    "strata": STRATA,
    "complete_data_df": STRATA,
    "combining": (
        "Rubin's rules: T = U + (1 + 1/M) B, with U the mean of the "
        "implicates' replicate variances and B the variance of their "
        "full-sample estimates (divisor M - 1)"
    ),
    "df": (
        "Barnard and Rubin (1999): 1 / (1 / nu_m + 1 / nu_obs), with "
        "nu_m = (M - 1) / lambda^2, nu_obs = nu_com (nu_com + 1) "
        "(1 - lambda) / (nu_com + 3), lambda = (1 + 1/M) B / T and "
        "nu_com = 43; figures without the stage use 43"
    ),
    "interval": "estimate +/- t_975 * standard_error, t on df",
    "sources": {
        "brr": "https://www.bls.gov/opub/hom/cex/calculation.htm",
        "standard_errors": "https://www.bls.gov/cex/ce-standarderrors.htm",
        "rubin": "Rubin, D. B. (1987). Multiple Imputation for Nonresponse in Surveys. Wiley.",
        "barnard_rubin": "Barnard, J. and Rubin, D. B. (1999). Small-sample degrees of freedom with multiple imputation. Biometrika 86(4): 948-955.",
    },
    "bls_written_definitions": (
        "the *_bls_definition runs apply apply_bls_paper_definition to the "
        "full-sample records before any replicate runs, removing each "
        "unit's other lodging, rent and meals as pay, vacation-home "
        "principal and utilities, and home-equity principal and interest "
        "(MTBI UCCs 830203, 880120, 220313 and 880110); clothing stays "
        "FMLI's apparel summary, narrower than Garner and Munoz (2021), "
        "footnote 1"
    ),
    "item_level": (
        "the fcsuti_item_level and package_item_level runs rebuild each "
        "unit's food, shelter and utilities from its MTBI records and count "
        "its adults and children from the member file once, before any "
        "replicate runs; each replicate then selects the sample with rent-"
        "free units, as the full-sample run does"
    ),
    "replicated": [
        "the sample: records whose replicate weight is zero drop out",
        "the package deflator's CPI component weights, which come from CE spending",
        "normalization to the reference family",
        "the 47th-53rd percentile band and the band means",
    ],
    "held_fixed": [
        "each implicate's imputed in-kind amounts, as the full-sample imputation drew them",
        "the CPS ASEC participation and amount models and the CE rent model, fit once with full-sample weights; each implicate draws their parameters from the inverse of the ridge-penalized weighted information matrix, with weights scaled to mean one",
        "the CPI series and BLS's FCSUti index",
    ],
}
LIMITATIONS = [
    "Each implicate's imputed amounts stay fixed across replicates, so the replicates leave out the sampling variability of the CE rent model and of the CPS ASEC samples behind the participation models",
    "Implicates draw model parameters from covariances that ignore the CPS ASEC and CE designs' strata and clusters",
    "In 2015Q2 and 2017Q1, most consumer units interviewed in both that quarter and the one before changed their pattern of positive and zero replicate weights, so under one replicate number a unit's interviews on either side can fall in different half samples; the 2019-2021 windows span one or both quarters, and their replicates can miss part of the correlation between a unit's interviews",
    "The FCSUti-index run deflates every component by BLS's published index, so its price factors do not vary across replicates",
    "Each unit's home internet cost (CE UCC 690114) stays fixed across replicates, and its CPI weight follows each replicate's spending, as the other components' weights do",
    "In the written-definition runs, each unit's removed amounts, home-equity principal and interest from its MTBI records among them, stay fixed across replicates",
    "In the item-level runs, each unit's kept and removed MTBI amounts and its member-file adults and children stay fixed across replicates",
    "Garner (2010, BLS Working Paper 436) computed the standard errors of BLS's 2006-2008 experimental thresholds by balanced repeated replication with the CE's 44 replicate weights; BLS's methods page and threshold workbooks do not say how its current replicates treat the percentile band or the imputed benefits",
]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def growth(base: float, target: float) -> float:
    return 100 * (target / base - 1)


def amounts(band: BandComponents) -> dict[str, float]:
    """The band amounts the components receipt reports."""
    return {
        "imputed_total": band.imputed_total,
        "rental_assistance_per_renter": band.by_tenure["renter"][
            "rental_assistance"
        ],
        "school_lunch": band.pooled["nslp"],
    }


def t_975(df: float) -> float:
    return float(stats.t.ppf(0.975, df))


def brr_block(values: list[float]) -> dict:
    """BRR standard error; ``values[0]`` is the full-sample estimate."""
    variance = replicate_variance(values[0], values[1:])
    return {
        "estimate": values[0],
        "standard_error": math.sqrt(variance),
        "variance": variance,
        "df": STRATA,
        "t_975": t_975(STRATA),
    }


def rubin_block(by_implicate: list[list[float]]) -> dict:
    """Rubin's rules; ``by_implicate[m][0]`` is implicate m's full sample."""
    block = combine_replicated(by_implicate).to_dict()
    block["by_implicate"] = [values[0] for values in by_implicate]
    block["t_975"] = t_975(block["df"])
    return block


def half_sample_changes(records: pd.DataFrame) -> dict:
    """How often a unit's replicate pattern changes between interviews.

    ``records`` holds one row per interview: CUID, a quarter index and the
    interview's pattern of positive replicate weights.
    """
    records = records.sort_values(["cuid", "quarter_index"])
    previous = records.groupby("cuid")[["quarter_index", "pattern"]].shift()
    consecutive = (
        records["quarter_index"] - previous["quarter_index"]
    ).to_numpy() == 1
    kept = (
        records["pattern"].to_numpy() == previous["pattern"].to_numpy()
    ) & consecutive
    by_quarter = (
        pd.DataFrame(
            {
                "quarter": records["quarter"].to_numpy()[consecutive],
                "kept": kept[consecutive],
            }
        )
        .groupby("quarter")["kept"]
        .agg(["size", "mean"])
    )
    changed = by_quarter[by_quarter["mean"] < 1]
    return {
        "consecutive_interview_pairs": int(consecutive.sum()),
        "distinct_patterns": int(records["pattern"].nunique()),
        "quarters_with_changes": {
            quarter: {
                "pairs": int(row["size"]),
                "share_keeping_pattern": float(row["mean"]),
            }
            for quarter, row in changed.iterrows()
        },
        "quarters_without_changes": int((by_quarter["mean"] == 1).sum()),
    }


def compact_numbers(text: str) -> str:
    """Put each JSON array of numbers on one line."""
    number = r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
    pattern = re.compile(rf"\[\s*({number}(?:,\s*{number})*)\s*\]")
    return pattern.sub(
        lambda match: (
            "["
            + ", ".join(part.strip() for part in match.group(1).split(","))
            + "]"
        ),
        text,
    )


def year_record(estimates, published, errors, imputed_terms: bool) -> dict:
    without = {t: [r[t] for r in estimates.without] for t in TENURES}
    with_stage = {
        t: [[r[t] for r in runs] for runs in estimates.with_stage]
        for t in TENURES
    }
    lift = {
        t: [
            [
                100 * (staged[t] / plain[t] - 1)
                for staged, plain in zip(runs, estimates.without)
            ]
            for runs in estimates.with_stage
        ]
        for t in TENURES
    }
    band_amounts = {
        name: [[amounts(b)[name] for b in bands] for bands in estimates.bands]
        for name in AMOUNTS
    }
    record = {
        "without_in_kind": {t: brr_block(without[t]) for t in TENURES},
        "with_in_kind": {t: rubin_block(with_stage[t]) for t in TENURES},
        "in_kind_lift_percent": {t: rubin_block(lift[t]) for t in TENURES},
        "amounts": {name: rubin_block(band_amounts[name]) for name in AMOUNTS},
        "bls": {"thresholds": published, "standard_errors": errors},
        "replicates": {
            "without_in_kind": without,
            "with_in_kind": with_stage,
            "amounts": band_amounts,
        },
    }
    if imputed_terms:
        record["replicates"]["imputed_terms"] = {
            t: [
                [b.imputed_term(t) for b in bands] for bands in estimates.bands
            ]
            for t in TENURES
        }
    record["ratio_to_bls_standard_error"] = {
        "without_in_kind": {
            t: record["without_in_kind"][t]["standard_error"] / errors[t]
            for t in TENURES
        },
        "with_in_kind": {
            t: record["with_in_kind"][t]["standard_error"] / errors[t]
            for t in TENURES
        },
        "with_in_kind_within": {
            t: record["with_in_kind"][t]["within_standard_error"] / errors[t]
            for t in TENURES
        },
    }
    return record


def growth_record(estimates: dict, base: int, target: int) -> dict:
    a, b = estimates[base], estimates[target]
    implicates = range(len(a.with_stage))
    without = {
        t: [growth(x[t], y[t]) for x, y in zip(a.without, b.without)]
        for t in TENURES
    }
    with_stage = {
        t: [
            [
                growth(x[t], y[t])
                for x, y in zip(a.with_stage[m], b.with_stage[m])
            ]
            for m in implicates
        ]
        for t in TENURES
    }
    change = {
        t: [
            [g - h for g, h in zip(with_stage[t][m], without[t])]
            for m in implicates
        ]
        for t in TENURES
    }
    record = {
        "without_in_kind": {t: brr_block(without[t]) for t in TENURES},
        "with_in_kind": {t: rubin_block(with_stage[t]) for t in TENURES},
        "stage_change_points": {t: rubin_block(change[t]) for t in TENURES},
        "bls_growth": {
            t: growth(
                get_published_thresholds(base)[t],
                get_published_thresholds(target)[t],
            )
            for t in TENURES
        },
    }
    for t in TENURES:
        start = float(np.mean([a.with_stage[m][0][t] for m in implicates]))
        end = float(np.mean([b.with_stage[m][0][t] for m in implicates]))
        record["with_in_kind"][t]["from_mean_thresholds"] = growth(start, end)
        record["stage_change_points"][t]["from_mean_thresholds"] = growth(
            start, end
        ) - growth(a.without[0][t], b.without[0][t])
    if (base, target) == AMOUNT_SPAN:
        record["growth_without_imputed_terms"] = without_imputed_terms(a, b)
    return record


def without_imputed_terms(a, b) -> dict:
    """Growth with each band's imputed terms taken out of its thresholds."""
    implicates = range(len(a.with_stage))

    def net(estimates, m, r, tenure):
        return estimates.with_stage[m][r][tenure] - estimates.bands[m][
            r
        ].imputed_term(tenure)

    out = {}
    for t in TENURES:
        draws = [
            [
                growth(net(a, m, r, t), net(b, m, r, t))
                for r in range(len(a.with_stage[m]))
            ]
            for m in implicates
        ]
        out[t] = rubin_block(draws)
        start = float(np.mean([net(a, m, 0, t) for m in implicates]))
        end = float(np.mean([net(b, m, 0, t) for m in implicates]))
        out[t]["from_mean_thresholds"] = growth(start, end)
    return out


def amount_rise_record(estimates: dict, base: int, target: int) -> dict:
    a, b = estimates[base], estimates[target]
    out = {}
    for name in AMOUNTS:
        rises = [
            [
                amounts(y)[name] - amounts(x)[name]
                for x, y in zip(a.bands[m], b.bands[m])
            ]
            for m in range(len(a.bands))
        ]
        out[name] = rubin_block(rises)
    return out


def largest_gap(
    ours: list[float], expected: list[float], what: str, tolerance: float
) -> float:
    if len(ours) != len(expected):
        raise RuntimeError(
            f"{what}: {len(ours)} values, {len(expected)} expected"
        )
    largest = 0.0
    for value, reference in zip(ours, expected):
        gap = abs(value / reference - 1)
        if not gap <= tolerance:
            raise RuntimeError(f"{what}: {value} != {reference}")
        largest = max(largest, gap)
    return largest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ce-cache",
        type=Path,
        default=Path.home() / ".cache/spm-calculator/ce-pumd",
    )
    parser.add_argument(
        "--cps-cache",
        type=Path,
        default=Path.home() / ".cache/spm-calculator/cps-asec",
    )
    parser.add_argument(
        "--cpi-input",
        type=Path,
        default=ROOT / "spm_calculator/data/bls/cpi_annual.json",
    )
    parser.add_argument("--implicates", type=int, default=5)
    parser.add_argument(
        "--targets",
        type=int,
        nargs="+",
        default=list(TARGETS),
        help="Target years to run (a smoke run may pick a subset)",
    )
    parser.add_argument(
        "--replicates",
        type=int,
        default=REPLICATES,
        help="Run replicates 1..N (a smoke run may pick fewer than 44)",
    )
    parser.add_argument("--receipt", type=Path, default=RECEIPT)
    args = parser.parse_args()
    complete = sorted(args.targets) == list(TARGETS) and (
        args.replicates == REPLICATES
    )
    if args.receipt.resolve() == RECEIPT.resolve() and not complete:
        parser.error("A partial run cannot overwrite the committed receipt")
    started = time.time()
    cpi_document = json.loads(args.cpi_input.read_text())
    cpi_series = with_internet_cpi(
        {
            sid: pd.Series({int(y): v for y, v in values.items()})
            for sid, values in cpi_document["series"].items()
        }
    )
    fcsuti_series = pd.Series(
        {year: float(level) for year, level in BLS_FCSUTI_INDEX.items()}
    )
    deflators = {
        "package": cpi_series,
        "fcsuti": {
            sid: fcsuti_series
            for sid in (*CPI_SERIES.values(), INTERNET_CPI_SERIES)
        },
    }
    replication = json.loads(REPLICATION_RECEIPT.read_text())
    components = json.loads(COMPONENTS_RECEIPT.read_text())

    # The imputation reads every quarter of 2019-2025, as in
    # scripts/replicate_ce_inkind.py, whatever --targets selects.
    quarters = sorted({q for t in TARGETS for q in bls_quarter_window(t)})
    raw, weights, bundles, patterns = {}, {}, {}, []
    # Columns only the written-definition windows read, which the
    # imputation and the other windows never see.
    definition_inputs = {}
    # The item-level runs' records and inputs, also kept apart.
    item_records, item_inputs = {}, {}
    weight_sum_gap = 0.0
    for quarter in quarters:
        frame = load_ce_quarter(
            *quarter, cache_dir=args.ce_cache, allow_download=False
        )
        source = frame.attrs["source"]
        bundle = Path(source["bundle_path"])
        bundles.setdefault(
            bundle.name, {"sha256": sha256(bundle), "url": source["url"]}
        )
        matrix = replicate_weight_matrix(frame)
        check_standard_brr(matrix)
        full = pd.to_numeric(frame["FINLWT21"]).to_numpy(dtype=float)
        weight_sum_gap = max(
            weight_sum_gap,
            float(np.abs(matrix.sum(axis=0) / full.sum() - 1).max()),
        )
        patterns.append(
            pd.DataFrame(
                {
                    "cuid": pd.to_numeric(frame["CUID"]).to_numpy(),
                    "quarter": f"{quarter[0]}Q{quarter[1]}",
                    "quarter_index": quarter[0] * 4 + quarter[1] - 1,
                    "pattern": [row.tobytes() for row in matrix > 0],
                }
            )
        )
        columns = [c for c in frame.columns if c in KEEP | IN_KIND_COLUMNS]
        raw[quarter] = frame[columns].copy()
        raw[quarter][INTERNET_COLUMN] = read_internet_costs(frame)
        raw[quarter].attrs = {}
        missing = sorted(set(DEFINITION_COLUMNS) - set(frame.columns))
        if missing:
            raise RuntimeError(f"{quarter}: FMLI lacks {missing}")
        extra = [c for c in DEFINITION_COLUMNS if c not in columns]
        definition_inputs[quarter] = pd.concat(
            [frame[extra].copy(), read_home_equity(frame)[0]], axis=1
        )
        definition_inputs[quarter].attrs = {}
        item_records[quarter], _ = load_detailed_items(frame)
        taken = set(columns) | set(definition_inputs[quarter].columns)
        item_inputs[quarter] = pd.concat(
            [
                frame[
                    [
                        c
                        for c in ITEM_FRAME_COLUMNS
                        if c in frame and c not in taken
                    ]
                ].copy(),
                load_member_roles(frame)[0],
            ],
            axis=1,
        )
        item_inputs[quarter].attrs = {}
        weights[quarter] = matrix
    records = sum(len(m) for m in weights.values())
    if bundles != components["inputs"]["ce_bundles"]:
        raise RuntimeError(
            "the CE bundles differ from the components receipt's"
        )
    print(f"Loaded {len(raw)} CE quarters, {records} records", flush=True)
    fmli = pd.concat(raw.values(), ignore_index=True)
    units = load_ce_unit_inputs(quarters, cache_dir=args.ce_cache)
    ce_units = ce_unit_covariates(fmli, units)
    reference_years = sorted(
        int(y) for y in ce_units["reference_year"].unique()
    )
    donors, cps_provenance = load_household_donors(
        [year + 1 for year in reference_years], args.cps_cache
    )
    config = InKindConfig(implicates=args.implicates)
    imputation = impute_in_kind(ce_units, donors, config)
    print(f"Imputed in {time.time() - started:.0f}s", flush=True)

    keep_written = KEEP | set(DEFINITION_COLUMNS) | set(HOME_EQUITY_INPUTS)
    keep_items = keep_written | set(ITEM_FRAME_COLUMNS) | set(ROLE_COLUMNS)

    def item_window(target: int, steps) -> tuple[pd.DataFrame, np.ndarray]:
        """The item-level build of a window, rows in the weights' order."""
        window_quarters = bls_quarter_window(target)
        frame = pd.concat(
            [
                pd.concat(
                    [raw[q], definition_inputs[q], item_inputs[q]], axis=1
                )
                for q in window_quarters
            ],
            ignore_index=True,
        )
        built = build_detailed_items(
            frame[[c for c in frame.columns if c in keep_items]],
            window_records(item_records, window_quarters),
            steps,
        )
        return built, np.vstack([weights[q] for q in window_quarters])

    def window(target: int, written: bool) -> tuple[pd.DataFrame, np.ndarray]:
        window_quarters = bls_quarter_window(target)
        if not written:
            frame = pd.concat(
                [raw[q] for q in window_quarters], ignore_index=True
            )
            frame = frame[[c for c in frame.columns if c in KEEP]]
        else:
            frame = pd.concat(
                [
                    pd.concat([raw[q], definition_inputs[q]], axis=1)
                    for q in window_quarters
                ],
                ignore_index=True,
            )
            frame = apply_bls_paper_definition(
                frame[[c for c in frame.columns if c in keep_written]]
            )
        return frame, np.vstack([weights[q] for q in window_quarters])

    targets = sorted(args.targets)
    replicate_numbers = list(range(1, args.replicates + 1))
    # The item-level path with every rule off, on the package's sample,
    # must reproduce the full-sample fcsuti run (replicate 0 alone).
    all_off_gap = 0.0
    for target in targets:
        frame, matrix = item_window(target, ItemSteps.all_off())
        anchor = replicate_estimates(
            frame,
            target,
            weights=matrix,
            replicates=(),
            cpi_series=deflators["fcsuti"],
            normalize=item_sample_normalizer(ItemSamplePolicy.package()),
        )
        expected = replication["results"][str(target)]["fcsuti_deflated"]
        all_off_gap = max(
            all_off_gap,
            largest_gap(
                [anchor.without[0][t] for t in TENURES],
                [expected["without_in_kind"][t] for t in TENURES],
                f"item-level path with every rule off {target}",
                ALL_OFF_TOLERANCE,
            ),
        )
        del frame, matrix, anchor
    runs = {}
    # Checks of the runs with the replication's definitions, then of the
    # written-definition runs.
    kinds = ("broad", "written", "item_level")
    identity_gap = {kind: 0.0 for kind in kinds}
    full_sample = {kind: {"thresholds": 0.0, "amounts": 0.0} for kind in kinds}
    plan = {
        **{
            run: (deflator, "written" if written else "broad", None, None)
            for run, (deflator, written) in RUNS.items()
        },
        **{
            run: (deflator, "item_level", steps, policy)
            for run, (deflator, steps, policy) in ITEM_LEVEL_RUNS.items()
        },
    }
    for run, (deflator, kind, steps, policy) in plan.items():
        written = kind != "broad"
        estimates = {}
        for target in targets:
            if kind == "item_level":
                frame, matrix = item_window(target, steps)
                options = {"normalize": item_sample_normalizer(policy)}
            else:
                frame, matrix = window(target, written)
                options = {"youth_policy": "exclude_unresolved"}
            tables = [
                imputation.for_target(m, target)
                for m in range(config.implicates)
            ]
            estimates[target] = replicate_estimates(
                frame,
                target,
                tables,
                weights=matrix,
                replicates=replicate_numbers,
                cpi_series=deflators[deflator],
                **options,
            )
            identity_gap[kind] = max(
                identity_gap[kind], estimates[target].identity_gap
            )
            recorded = components["runs"][run]["years"][str(target)]
            if written:
                expected = {
                    "without_in_kind": recorded["without_in_kind"][
                        "thresholds"
                    ],
                    "with_in_kind_by_implicate": recorded["with_in_kind"][
                        "thresholds_by_implicate"
                    ],
                }
            else:
                expected = replication["results"][str(target)]
                if run == "fcsuti":
                    expected = expected["fcsuti_deflated"]
            if estimates[target].without[0] != expected["without_in_kind"]:
                raise RuntimeError(f"{run} {target}: out-of-pocket run moved")
            checked = full_sample[kind]
            for m in range(config.implicates):
                ours = estimates[target].with_stage[m][0]
                reference = expected["with_in_kind_by_implicate"][m]
                checked["thresholds"] = max(
                    checked["thresholds"],
                    largest_gap(
                        [ours[t] for t in TENURES],
                        [reference[t] for t in TENURES],
                        f"{run} {target} implicate {m} thresholds",
                        REPLICATION_TOLERANCE,
                    ),
                )
            for name, field in AMOUNT_FIELDS.items():
                checked["amounts"] = max(
                    checked["amounts"],
                    largest_gap(
                        [
                            amounts(bands[0])[name]
                            for bands in estimates[target].bands
                        ],
                        recorded["with_in_kind"][field],
                        f"{run} {target} {name}",
                        AMOUNT_TOLERANCE,
                    ),
                )
            print(
                f"{run} {target}: {time.time() - started:.0f}s",
                flush=True,
            )
        years = {
            str(target): year_record(
                estimates[target],
                get_published_thresholds(target),
                get_standard_errors(target),
                target in AMOUNT_SPAN,
            )
            for target in targets
        }
        record = {"years": years, "growth": {}}
        for base, target in GROWTH_SPANS:
            if base in estimates and target in estimates:
                record["growth"][f"{base}-{target}"] = growth_record(
                    estimates, base, target
                )
        if all(year in estimates for year in AMOUNT_SPAN):
            record[f"amount_rise_{AMOUNT_SPAN[0]}_{AMOUNT_SPAN[1]}"] = (
                amount_rise_record(estimates, *AMOUNT_SPAN)
            )
        ratios = {
            stage: [
                years[y]["ratio_to_bls_standard_error"][stage][t]
                for y in years
                for t in TENURES
            ]
            for stage in ("without_in_kind", "with_in_kind")
        }
        record["ratio_to_bls_standard_error_range"] = {
            stage: [min(values), max(values)]
            for stage, values in ratios.items()
        }
        record["deflator"] = (
            "package composite CPI"
            if deflator == "package"
            else "BLS's published FCSUti index"
        )
        runs[run] = record

    git_head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    receipt = {
        "schema_version": 5,
        "classification": "current_retrospective_research",
        "generated_by": "scripts/estimate_ce_replicate_uncertainty.py",
        "generated_on": datetime.now(timezone.utc).date().isoformat(),
        "git_head": git_head,
        "complete": complete,
        "targets": targets,
        "replicates_run": len(replicate_numbers),
        "code_sha256": {path: sha256(ROOT / path) for path in CODE_PATHS},
        "inputs": {
            "ce_bundles": bundles,
            "cps_asec_files": cps_provenance,
            "cpi": {
                "path": str(args.cpi_input.relative_to(ROOT)),
                "sha256": sha256(args.cpi_input),
            },
            "threshold_series": {
                "path": str(THRESHOLD_SERIES.relative_to(ROOT)),
                "sha256": sha256(THRESHOLD_SERIES),
            },
            "internet_cpi": {
                "path": str(INTERNET_CPI_RECEIPT.relative_to(ROOT)),
                "sha256": sha256(INTERNET_CPI_RECEIPT),
                "series_id": INTERNET_CPI_SERIES,
            },
            "replication_receipt": {
                "path": str(REPLICATION_RECEIPT.relative_to(ROOT)),
                "sha256": sha256(REPLICATION_RECEIPT),
            },
            "components_receipt": {
                "path": str(COMPONENTS_RECEIPT.relative_to(ROOT)),
                "sha256": sha256(COMPONENTS_RECEIPT),
            },
            "implicates": config.implicates,
            "imputation_seed": config.seed,
        },
        "method": METHOD,
        "checks": {
            "standard_brr": {
                "quarters": len(weights),
                "records": records,
                "positive_replicate_weights_per_record": REPLICATES // 2,
            },
            "replicate_weight_sum_largest_relative_gap": weight_sum_gap,
            "half_sample_patterns": half_sample_changes(
                pd.concat(patterns, ignore_index=True)
            ),
            "full_sample": {
                "with_home_internet_matches_replication_receipt": True,
                "with_in_kind_largest_relative_gap": full_sample["broad"][
                    "thresholds"
                ],
                "with_in_kind_tolerance": REPLICATION_TOLERANCE,
                "amounts_largest_relative_gap": full_sample["broad"][
                    "amounts"
                ],
                "amounts_tolerance": AMOUNT_TOLERANCE,
            },
            "threshold_identity_largest_relative_gap": identity_gap["broad"],
            "threshold_identity_tolerance": IDENTITY_TOLERANCE,
            "bls_definition_runs": {
                "runs": [run for run in RUNS if run not in BROAD_RUNS],
                "with_home_internet_matches_components_receipt": True,
                "with_in_kind_largest_relative_gap": full_sample["written"][
                    "thresholds"
                ],
                "with_in_kind_tolerance": REPLICATION_TOLERANCE,
                "amounts_largest_relative_gap": full_sample["written"][
                    "amounts"
                ],
                "amounts_tolerance": AMOUNT_TOLERANCE,
                "threshold_identity_largest_relative_gap": identity_gap[
                    "written"
                ],
                "threshold_identity_tolerance": IDENTITY_TOLERANCE,
            },
            "item_level_runs": {
                "runs": list(ITEM_LEVEL_RUNS),
                "with_home_internet_matches_components_receipt": True,
                "with_in_kind_largest_relative_gap": full_sample["item_level"][
                    "thresholds"
                ],
                "with_in_kind_tolerance": REPLICATION_TOLERANCE,
                "amounts_largest_relative_gap": full_sample["item_level"][
                    "amounts"
                ],
                "amounts_tolerance": AMOUNT_TOLERANCE,
                "threshold_identity_largest_relative_gap": identity_gap[
                    "item_level"
                ],
                "threshold_identity_tolerance": IDENTITY_TOLERANCE,
                "all_rules_off_largest_relative_gap_from_fcsuti": all_off_gap,
                "all_rules_off_tolerance": ALL_OFF_TOLERANCE,
            },
        },
        "runs": runs,
        "limitations": LIMITATIONS,
        "runtime": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "scipy": scipy.__version__,
        },
        "runtime_seconds": round(time.time() - started),
    }
    text = json.dumps(receipt, indent=2, sort_keys=True, allow_nan=False)
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(compact_numbers(text) + "\n")
    print(f"Wrote {args.receipt} in {time.time() - started:.0f}s", flush=True)


if __name__ == "__main__":
    main()
