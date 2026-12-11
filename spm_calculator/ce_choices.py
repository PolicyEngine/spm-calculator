"""Five SPM threshold choices, varied on the CE replication.

BLS sets SPM thresholds from Consumer Expenditure Survey (CE) Interview
microdata through a series of choices (https://www.bls.gov/pir/spmhome.htm).
This module varies five of them on the package's out-of-pocket replication
(:mod:`spm_calculator.ce_threshold`):

1. the number of CE years and their lag (:data:`YEARS`, :data:`LAGS`);
2. the price index that brings each CE year's spending to the threshold
   year (:data:`PRICE_INDEXES`);
3. the estimation sample (:data:`SAMPLES`);
4. the percentile range that selects the estimation band (:data:`BANDS`);
5. how units fall into tenure groups within that band
   (:data:`TENURE_RULES`).

The first option of each choice is the replication's baseline, the one the
archived receipt ``data/current/ce_replication_2019_2025.json`` records. A
cell of the grid is one option for each choice; its ratio is the cell's
threshold over the baseline threshold of the same target year and tenure,
so a consumer can scale BLS's published threshold by it. The baseline cell's
ratio is exactly 1 (a number over itself).

The replication sits a few percent from BLS's published levels (see
``docs/current-ce-replication.md``) and leaves out home internet and BLS's
in-kind benefit imputations; ratios carry its response to a choice, not its
level.

``ce_threshold.py`` stays byte-identical, because the canonical forecast
seals its code identity. This module calls its public functions unchanged
and repeats the estimation step with a percentile range and tenure rule as
arguments; ``tests/test_ce_choices.py`` holds the repeat to
:func:`spm_calculator.ce_threshold.estimate_thresholds` bit for bit at the
baseline.

Invariants, tested in ``tests/test_ce_choices.py``:

- :func:`window_quarters` with five years and a one-year lag returns
  :func:`spm_calculator.ce_threshold.bls_quarter_window`;
- :func:`estimate` at the baseline band and tenure rule returns
  ``estimate_thresholds``' thresholds exactly when every tenure group has
  units in the band, and its pooled threshold is the band-weighted mean of
  the three;
- :func:`normalize_sample` at the baseline returns ``normalize_ce_sample``'s
  frame exactly; the other samples are subsets or supersets of the CE
  records as their definitions say;
- the CPI-U price index deflates every unit by the all-items CPI-U ratio;
- a cell that needs a quarter outside the cached files, or whose sample or
  band holds no units, is unavailable; a tenure group with no units in the
  range it uses has no threshold, and the pooled threshold has none when it
  needs that group. No value is filled from another rule.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from spm_calculator.ce_threshold import (
    MEDIAN_SHARE,
    TENURES,
    construct_normalized_expenditures,
    get_tenure_type,
    normalize_ce_sample,
)

#: Threshold years the replication covers.
TARGETS = tuple(range(2019, 2026))
#: First and last CE Interview collection quarters the cached files hold.
CE_COVERAGE = ((2014, 2), (2025, 1))
#: The youth policy of the archived receipt's baseline.
YOUTH_POLICY = "exclude_unresolved"
#: The all-items CPI-U series in the packaged CPI store.
CPI_U_ALL_ITEMS = "CUUR0000SA0"
#: The pooled threshold's key beside the three tenures.
POOLED = "pooled"
#: Fewest CE interviews a published ratio may rest on: every ratio rests on
#: the band's, a tenure ratio also on its group's, and under ``own_band``
#: the pooled ratio on every group's. ``thin_values`` names the ratios
#: below it, which the grid builder suppresses. The baseline's smallest
#: group holds 132.
MIN_GROUP_ROWS = 30


@dataclass(frozen=True)
class Option:
    """One option of a choice: its grid value and a plain label."""

    value: str
    label: str


@dataclass(frozen=True)
class Choice:
    """A threshold choice; ``options[0]`` is the replication's baseline."""

    key: str
    label: str
    options: tuple[Option, ...]

    @property
    def default(self) -> str:
        return self.options[0].value

    @property
    def values(self) -> tuple[str, ...]:
        return tuple(option.value for option in self.options)


#: Number of CE years in the window.
YEARS = Choice(
    "years",
    "Number of CE years",
    (
        Option("5", "Five years (20 quarters)"),
        Option("3", "Three years (12 quarters)"),
        Option("1", "One year (4 quarters)"),
    ),
)
#: Where the window ends relative to the threshold year T. BLS's one-year
#: lag ends the window in the first quarter of T.
LAGS = Choice(
    "lag",
    "Lag of the CE window",
    (
        Option("1", "One-year lag: window ends in Q1 of the threshold year"),
        Option("2", "Two-year lag: window ends in Q1 of the year before"),
        Option("0", "No lag: window ends in Q1 of the year after"),
    ),
)
#: Index carrying each CE year's spending to threshold-year dollars.
PRICE_INDEXES = Choice(
    "price_index",
    "Price index for each CE year's spending",
    (
        Option(
            "fcsuti",
            "FCSUti price index (the replication's CE-weighted composite "
            "of CPI-U components)",
        ),
        Option("cpi_u", "CPI-U, all items"),
    ),
)
#: Consumer units the band is drawn from.
SAMPLES = Choice(
    "sample",
    "Estimation sample",
    (
        Option("with_children", "Consumer units with children"),
        Option("two_children", "Consumer units with exactly two children"),
        Option("all_units", "All consumer units"),
    ),
)
#: Percentile range of equivalized FCSUti that selects the band.
BANDS = Choice(
    "band",
    "Percentile range",
    (
        Option("47_53", "47th to 53rd percentile"),
        Option("45_55", "45th to 55th percentile"),
        Option("40_60", "40th to 60th percentile"),
        Option("30_36", "30th to 36th percentile"),
    ),
)
#: How units fall into tenure groups within the band.
TENURE_RULES = Choice(
    "tenure",
    "Tenure groups within the range",
    (
        Option(
            "pooled_band",
            "Each group's units within the pooled range; rent-free and "
            "student-housing units left out",
        ),
        Option(
            "own_band",
            "Each group's own percentile range of its own FCSUti",
        ),
        Option(
            "rent_free_renters",
            "Rent-free units added, as renters",
        ),
        Option(
            "rent_free_owners",
            "Rent-free units added, as owners without mortgages",
        ),
    ),
)
#: The five choices in grid-key order (the first carries two keys).
CHOICES = (YEARS, LAGS, PRICE_INDEXES, SAMPLES, BANDS, TENURE_RULES)
#: Percentile range by band value, as the fractions the CDF compares.
BAND_LIMITS = {
    "47_53": (0.47, 0.53),
    "45_55": (0.45, 0.55),
    "40_60": (0.40, 0.60),
    "30_36": (0.30, 0.36),
}
#: CE tenure codes the rent-free rules recode before sampling: rent-free
#: (CUTENURE 5) becomes rented (4) or owned without a mortgage (2).
#: Student housing (6) stays out under every rule.
RENT_FREE_RECODE = {"rent_free_renters": 4, "rent_free_owners": 2}
#: The CE's tenure code for units occupied without payment of cash rent.
RENT_FREE_CODE = 5


@dataclass(frozen=True)
class Cell:
    """One option of every choice."""

    years: str = YEARS.default
    lag: str = LAGS.default
    price_index: str = PRICE_INDEXES.default
    sample: str = SAMPLES.default
    band: str = BANDS.default
    tenure: str = TENURE_RULES.default

    def __post_init__(self):
        for choice in CHOICES:
            value = getattr(self, choice.key)
            if value not in choice.values:
                raise ValueError(
                    f"{choice.key} must be one of {choice.values}, "
                    f"got {value!r}"
                )

    @property
    def key(self) -> str:
        """The grid key, the options in :data:`CHOICES` order."""
        return "|".join(getattr(self, choice.key) for choice in CHOICES)

    @classmethod
    def from_key(cls, key: str) -> "Cell":
        values = key.split("|")
        if len(values) != len(CHOICES):
            raise ValueError(f"Grid key {key!r} needs {len(CHOICES)} parts")
        return cls(
            **{choice.key: value for choice, value in zip(CHOICES, values)}
        )

    @property
    def changed(self) -> tuple[str, ...]:
        """The choices whose option differs from the baseline."""
        return tuple(
            choice.key
            for choice in CHOICES
            if getattr(self, choice.key) != choice.default
        )


BASELINE = Cell()


def all_cells() -> list[Cell]:
    """Every cell of the full factorial grid, the baseline first."""
    return [
        Cell(**dict(zip((c.key for c in CHOICES), values)))
        for values in itertools.product(*(c.values for c in CHOICES))
    ]


def single_choice_cells() -> list[Cell]:
    """The cells that change exactly one option from the baseline."""
    return [cell for cell in all_cells() if len(cell.changed) == 1]


def window_quarters(target: int, years: int, lag: int) -> list[tuple]:
    """CE collection quarters for a ``years``-year window with ``lag``.

    With a lag of one year the window ends in the first quarter of the
    target year T, as BLS's does; a lag of ``L`` ends it in the first
    quarter of ``T + 1 - L``. The window starts in the second quarter of
    the year ``years`` before its last.
    """
    if years < 1:
        raise ValueError("A window needs at least one year")
    end = target + 1 - lag
    quarters = []
    for year in range(end - years, end + 1):
        for quarter in (1, 2, 3, 4):
            if year == end - years and quarter < 2:
                continue
            if year == end and quarter > 1:
                continue
            quarters.append((year, quarter))
    return quarters


def window_covered(quarters: Sequence[tuple]) -> bool:
    """Whether every quarter lies in :data:`CE_COVERAGE`."""
    first, last = CE_COVERAGE
    return all(first <= tuple(q) <= last for q in quarters)


def cell_quarters(target: int, cell: Cell) -> list[tuple]:
    return window_quarters(target, int(cell.years), int(cell.lag))


def _normalize_all_units(
    ce: pd.DataFrame, *, youth_policy: str
) -> tuple[pd.DataFrame, dict]:
    """Every consumer unit, units with children normalized as the baseline.

    Units with children go through ``normalize_ce_sample`` unchanged. Units
    without children must carry a whole positive ``FAM_SIZE``, a positive
    finite weight, a whole collection year and a CE tenure code; they count
    ``FAM_SIZE`` adults, take their tenure group from ``get_tenure_type``,
    and, like units with children, leave the sample under tenure codes 5
    and 6. The frame keeps the CE's row order.
    """
    frame = ce.copy().reset_index(drop=True)
    frame["_position"] = np.arange(len(frame))
    # Every record lands in one of the two parts below, or its family
    # composition raises here. The sealed normalizer checks the other fields
    # of units with children, and the check below those of childless units
    # (unless there are no units with children, an empty sample).
    validate_family_composition(frame)
    children = pd.to_numeric(frame["PERSLT18"], errors="raise")
    with_children, diagnostics = normalize_ce_sample(
        frame.loc[children > 0],
        youth_policy=youth_policy,
        tenure_policy="exclude_5_6_code3_mortgage",
    )
    childless = frame.loc[children == 0].copy()
    for column in ("FAM_SIZE", "PERSLT18", "FINLWT21", "ce_year"):
        childless[column] = pd.to_numeric(childless[column], errors="raise")
    family = childless["FAM_SIZE"].to_numpy(dtype=float)
    weight = childless["FINLWT21"].to_numpy(dtype=float)
    year = childless["ce_year"].to_numpy(dtype=float)
    valid = (
        np.isfinite(family)
        & (family >= 1)
        & (family == np.floor(family))
        & np.isfinite(weight)
        & (weight > 0)
        & np.isfinite(year)
        & (year == np.floor(year))
    )
    if not valid.all():
        raise ValueError(
            "Childless CE units need whole FAM_SIZE >= 1, a positive finite "
            "weight and a whole collection year"
        )
    childless["num_adults"] = childless["FAM_SIZE"]
    childless["num_children"] = childless["PERSLT18"]
    childless["tenure_type"] = get_tenure_type(childless)
    excluded = childless["tenure_type"].isna()
    diagnostics = {
        **diagnostics,
        "sample": "all_units",
        "childless": {
            "rows": int((~excluded).sum()),
            "weight_sum": float(childless.loc[~excluded, "FINLWT21"].sum()),
            "excluded_tenure_5_6_rows": int(excluded.sum()),
        },
    }
    result = pd.concat(
        [with_children, childless.loc[~excluded]], ignore_index=True
    ).sort_values("_position", kind="stable")
    diagnostics["included"] = {
        "rows": len(result),
        "weight_sum": float(result["FINLWT21"].sum()),
    }
    return result.drop(columns="_position").reset_index(drop=True), (
        diagnostics
    )


def normalize_sample(
    ce: pd.DataFrame,
    *,
    sample: str = SAMPLES.default,
    tenure: str = TENURE_RULES.default,
    youth_policy: str = YOUTH_POLICY,
) -> tuple[pd.DataFrame, dict]:
    """The estimation sample for a cell's ``sample`` and ``tenure`` options.

    The baseline (units with children, rent-free and student housing left
    out) is ``normalize_ce_sample`` itself. Exactly two children keeps the
    CE records with ``PERSLT18 == 2`` before that step. The rent-free rules
    recode ``CUTENURE`` 5 before it, so rent-free units enter the sample
    and its band as renters or as owners without mortgages.
    """
    if sample not in SAMPLES.values:
        raise ValueError(f"sample must be one of {SAMPLES.values}")
    if tenure not in TENURE_RULES.values:
        raise ValueError(f"tenure must be one of {TENURE_RULES.values}")
    frame = ce
    if tenure in RENT_FREE_RECODE:
        frame = ce.copy()
        codes = pd.to_numeric(frame["CUTENURE"], errors="raise")
        frame["CUTENURE"] = codes.where(
            codes != RENT_FREE_CODE, RENT_FREE_RECODE[tenure]
        )
    if sample == "two_children":
        # The sealed normalizer checks the family composition of every
        # record it receives before it keeps units with children, so check
        # composition before choosing some. Its other checks (weights,
        # years) cover the records it receives: here, units with exactly
        # two children.
        validate_family_composition(frame)
        children = pd.to_numeric(frame["PERSLT18"], errors="raise")
        frame = frame.loc[children == 2]
    try:
        if sample == "all_units":
            return _normalize_all_units(frame, youth_policy=youth_policy)
        return normalize_ce_sample(
            frame,
            youth_policy=youth_policy,
            tenure_policy="exclude_5_6_code3_mortgage",
        )
    except ValueError as error:
        # A sample can hold no units with children, which every sample
        # needs for its CPI component weights, or its exclusions (rent-free,
        # student housing, unresolved youth) can leave nothing. Malformed
        # family composition still raises; other malformed fields raise when
        # they sit in records the sealed normalizer receives.
        if str(error) not in EMPTY_SAMPLE_ERRORS:
            raise
        return frame.iloc[0:0].copy(), {"empty": str(error)}


#: The sealed normalizer's message when its exclusions leave no units.
NO_RESEARCH_SAMPLE = "No consumer units in the selected SPM research sample"
NO_UNITS_WITH_CHILDREN = "No consumer units with children found"
#: The sealed normalizer's messages for an empty sample, not bad records.
EMPTY_SAMPLE_ERRORS = (NO_UNITS_WITH_CHILDREN, NO_RESEARCH_SAMPLE)


def validate_family_composition(ce: pd.DataFrame) -> None:
    """Raise as ``normalize_ce_sample`` does for malformed child counts.

    It checks every record before it keeps units with children; a sample
    that selects records first must check them first too.
    """
    family = pd.to_numeric(ce["FAM_SIZE"], errors="raise").to_numpy(float)
    children = pd.to_numeric(ce["PERSLT18"], errors="raise").to_numpy(float)
    valid = (
        np.isfinite(family)
        & np.isfinite(children)
        & (family >= 1)
        & (children >= 0)
        & (family >= children)
        & (family == np.floor(family))
        & (children == np.floor(children))
    )
    if not valid.all():
        raise ValueError(
            "Malformed CE family composition: FAM_SIZE/PERSLT18 must be "
            "finite integer counts, 0 <= PERSLT18 <= FAM_SIZE and "
            "FAM_SIZE >= 1. "
            f"Invalid row positions: {np.flatnonzero(~valid)[:10].tolist()}"
        )


def price_series(
    cpi_series: Mapping[str, pd.Series], price_index: str
) -> dict[str, pd.Series]:
    """CPI inputs for a price-index option.

    ``fcsuti`` passes the packaged component series through, so
    ``construct_normalized_expenditures`` builds the replication's
    CE-weighted composite. ``cpi_u`` gives every component the all-items
    CPI-U, so the composite is the all-items index whatever its weights.
    """
    if price_index == "fcsuti":
        return dict(cpi_series)
    if price_index == "cpi_u":
        if CPI_U_ALL_ITEMS not in cpi_series:
            raise ValueError(f"CPI inputs lack {CPI_U_ALL_ITEMS}")
        all_items = cpi_series[CPI_U_ALL_ITEMS]
        return {series_id: all_items for series_id in cpi_series}
    raise ValueError(f"price_index must be one of {PRICE_INDEXES.values}")


@dataclass(frozen=True)
class Estimate:
    """A cell's thresholds, or why it has none.

    ``thresholds`` holds the three tenures and :data:`POOLED`, which mixes
    the tenure thresholds by each group's weight in the pooled band. A
    value is None when its group has no units in the range it uses, and
    under own bands :data:`POOLED` is None when a group with pooled-band
    weight has none. ``unavailable`` is None for a usable cell and
    otherwise names the reason; ``thresholds`` is then None.
    """

    thresholds: Optional[dict[str, Optional[float]]]
    diagnostics: dict
    unavailable: Optional[str] = None


def _band(values: np.ndarray, weights: np.ndarray, limits) -> np.ndarray:
    """Positions, in stable sort order, of the rows in the band."""
    lower, upper = limits
    order = np.argsort(values, kind="stable")
    cumulative = np.cumsum(weights[order])
    cdf = (cumulative - weights[order] / 2) / cumulative[-1]
    in_range = (cdf >= lower) & (cdf <= upper)
    return order[in_range]


def estimate(
    frame: pd.DataFrame,
    *,
    band: str = BANDS.default,
    tenure: str = TENURE_RULES.default,
    median_share: float = MEDIAN_SHARE,
) -> Estimate:
    """Thresholds from normalized expenditures for a band and tenure rule.

    At the baseline this repeats ``estimate_thresholds`` operation for
    operation: a stable sort of equivalized FCSUti, the midpoint CDF, the
    inclusive band, the band means of FCSUti and SU, and each tenure's SU
    mean over its units in the band. ``own_band`` takes each tenure's SU
    mean over the band of its own units' FCSUti distribution instead, and
    keeps the pooled band for ``1.2 FCSUti - SU``. Where
    ``estimate_thresholds`` falls back to the row nearest the median, this
    returns an unavailable estimate. Where it falls back to the pooled SU
    mean for a tenure group with no units in the range it uses, this gives
    that group no threshold (None) instead. The pooled threshold mixes the
    groups by their pooled-band weight, so a group with no units in the
    pooled band adds nothing to it; under ``own_band`` a group with units in
    the pooled band but none in its own range leaves the pooled threshold
    None too.
    """
    if band not in BAND_LIMITS:
        raise ValueError(f"band must be one of {BANDS.values}")
    if tenure not in TENURE_RULES.values:
        raise ValueError(f"tenure must be one of {TENURE_RULES.values}")
    if not np.isfinite(median_share) or not 0 < median_share <= 1:
        raise ValueError("median_share must be finite and in (0, 1]")
    if frame.empty:
        return Estimate(None, {}, "no units in the sample")
    values = frame["fcsuti_2a2c"].to_numpy(dtype=float)
    weights = frame["ce_weight"].to_numpy(dtype=float)
    if not (np.isfinite(values) & np.isfinite(weights) & (weights > 0)).all():
        raise ValueError(
            "Estimation values must be finite with positive weights"
        )
    limits = BAND_LIMITS[band]
    rows = _band(values, weights, limits)
    if rows.size == 0:
        return Estimate(None, {}, "no units in the percentile range")
    estimation = frame.iloc[rows]
    est_weights = estimation["ce_weight"].to_numpy()
    fcsuti_e = float(
        np.average(estimation["fcsuti_2a2c"], weights=est_weights)
    )
    su_e = float(np.average(estimation["su_2a2c"], weights=est_weights))
    thresholds, groups = {}, {}
    for group in TENURES:
        in_pooled = estimation["tenure_type"] == group
        if tenure == "own_band":
            members = frame.loc[frame["tenure_type"] == group]
            own_rows = (
                _band(
                    members["fcsuti_2a2c"].to_numpy(dtype=float),
                    members["ce_weight"].to_numpy(dtype=float),
                    limits,
                )
                if not members.empty
                else np.array([], dtype=int)
            )
            subset = members.iloc[own_rows]
        else:
            subset = estimation.loc[in_pooled]
        groups[group] = {
            "rows": len(subset),
            "weight_sum": float(subset["ce_weight"].sum()),
            "pooled_band_rows": int(in_pooled.sum()),
            "pooled_band_weight_sum": float(
                estimation.loc[in_pooled, "ce_weight"].sum()
            ),
        }
        if subset.empty:
            thresholds[group] = None
            continue
        su_eh = float(
            np.average(subset["su_2a2c"], weights=subset["ce_weight"])
        )
        thresholds[group] = median_share * (1.2 * fcsuti_e - su_e + su_eh)
    total = float(est_weights.sum())
    mix = {
        group: groups[group]["pooled_band_weight_sum"] / total
        for group in TENURES
    }
    if any(thresholds[g] is None and mix[g] > 0 for g in TENURES):
        thresholds[POOLED] = None
    else:
        thresholds[POOLED] = float(
            sum(
                mix[group] * thresholds[group]
                for group in TENURES
                if thresholds[group] is not None
            )
        )
    if all(value is None for value in thresholds.values()):
        return Estimate(
            None, {}, "no tenure group has units in the range it uses"
        )
    if not all(
        np.isfinite(v) and v > 0 for v in thresholds.values() if v is not None
    ):
        raise ValueError("Estimated thresholds must be finite and positive")
    return Estimate(
        thresholds,
        {
            "band_rows": len(estimation),
            "band_weight_sum": total,
            "fcsuti_mean": fcsuti_e,
            "su_mean": su_e,
            "tenure_mix": mix,
            "tenures": groups,
        },
    )


def expenditures_for(
    ce: pd.DataFrame,
    target: int,
    cell: Cell,
    cpi_series: Mapping[str, pd.Series],
) -> tuple[pd.DataFrame, dict]:
    """Normalized expenditures for a cell's window frame ``ce``."""
    normalized, sample = normalize_sample(
        ce, sample=cell.sample, tenure=cell.tenure
    )
    if normalized.empty:
        # ``estimate`` reports an empty frame as "no units in the sample".
        empty = pd.DataFrame(
            {
                "fcsuti_2a2c": pd.Series(dtype=float),
                "su_2a2c": pd.Series(dtype=float),
                "ce_weight": pd.Series(dtype=float),
                "tenure_type": pd.Series(dtype=object),
            }
        )
        return empty, {"sample": sample, "construction": None}
    frame, construction = construct_normalized_expenditures(
        normalized,
        target,
        cpi_series=price_series(cpi_series, cell.price_index),
    )
    return frame, {"sample": sample, "construction": construction}


def thin_values(
    tenure: str,
    band_rows: int,
    group_rows: dict[str, int],
    min_rows: int = MIN_GROUP_ROWS,
) -> tuple[set[str], Optional[str]]:
    """Name the ratios that rest on fewer than ``min_rows`` interviews.

    ``group_rows`` counts each tenure group's interviews in the range it
    uses: the pooled band, or under ``own_band`` its own range. Every
    threshold takes ``1.2 FCSUti - SU`` from the pooled band, so a thin band
    thins all four ratios. A tenure ratio also rests on its group's rows.
    Under ``pooled_band`` and the rent-free rules the pooled threshold is
    ``m * 1.2 * FCSUti_E`` over the band, so it needs only the band. Under
    ``own_band`` it mixes each group's own-range mean by the group's
    pooled-band weight, so any thin group thins it. That is conservative for
    a group with no interviews in the pooled band, which adds nothing to the
    pooled threshold.

    Returns the tenure and pooled keys to suppress and a reason naming each
    thin group, or an empty set and None.
    """
    if tenure not in TENURE_RULES.values:
        raise ValueError(f"tenure must be one of {TENURE_RULES.values}")
    thin_groups = {g for g in TENURES if group_rows[g] < min_rows}
    if band_rows < min_rows:
        thin = {*TENURES, POOLED}
    else:
        thin = set(thin_groups)
        if tenure == "own_band" and thin_groups:
            thin.add(POOLED)
    if not thin:
        return set(), None
    parts = [
        f"{group} rests on {group_rows[group]} interviews"
        for group in TENURES
        if group in thin_groups
    ]
    if band_rows < min_rows:
        parts.append(f"the band rests on {band_rows} interviews")
    return thin, f"{'; '.join(parts)} (fewer than {min_rows})"


def ratios(cell: Estimate, baseline: Estimate) -> dict[str, Optional[float]]:
    """A cell's thresholds over the baseline's, by tenure and pooled.

    A value the cell has no threshold for is None. The baseline must have
    all four.
    """
    if baseline.unavailable or baseline.thresholds is None:
        raise ValueError("The baseline estimate is unavailable")
    if any(baseline.thresholds[k] is None for k in (*TENURES, POOLED)):
        raise ValueError("The baseline estimate lacks a threshold")
    if cell.unavailable or cell.thresholds is None:
        raise ValueError(f"The cell is unavailable: {cell.unavailable}")
    return {
        key: None
        if cell.thresholds[key] is None
        else cell.thresholds[key] / baseline.thresholds[key]
        for key in (*TENURES, POOLED)
    }
