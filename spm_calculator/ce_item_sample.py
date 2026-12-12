"""An estimation sample built from the CE member file, with rent-free units.

The item-level runs estimate on this sample. The notes below say where its
defaults are our assumptions and where they depart from published text.

:func:`spm_calculator.ce_threshold.normalize_ce_sample` counts every member
under 18 as a child (FMLI's ``PERSLT18``) and drops rent-free units
(``CUTENURE`` 5) and student housing (6). This module builds the sample a
second way, as research options:

- Member roles from the MEMI file (``unit_rule="member_file"``) set the
  adult and child counts: the reference person, spouse and unmarried
  partner (``CU_CODE`` 1, 2 and 0) count as adults at any age, and every
  other member under 18 counts as a child, unrelated members included. A
  member with no ``AGE`` counts as an adult. This is our assumption. Only a
  member whose ``AGE`` is under 18 can count as a child, as in the CE
  dictionary's ``PERSLT18`` (``AGE < 18``), which also counts a reference
  person, spouse or partner under 18.
- Rent-free units: the estimation sample includes rent-free units (our
  assumption), as owners without mortgages for the tenure means by
  default. Census's SPM tables group "Owner/no mortgage/rent free"
  (``SPM_TENMORTSTATUS`` = 2; Census, *Poverty in the United States: 2025*,
  Table 4). The alternatives are renters, the pooled band alone
  (:data:`POOLED_ONLY`, in no tenure's mean) and exclusion.
- Student housing stays out, as Schild (2023) documents for BLS's
  thresholds. The same passage also leaves rent-free units out of BLS's
  estimation sample; we keep them in (our assumption), and the receipts
  report the effect. ``CUTENURE`` 3 (owner, mortgage status not reported)
  is excluded by default and has no rows with children in 2014Q2-2025Q1.

:func:`prepare_item_out_of_pocket` runs the out-of-pocket stages on this
sample and returns what
:func:`spm_calculator.ce_inkind_stage.prepare_out_of_pocket` returns, so
:func:`spm_calculator.ce_internet.add_home_internet` and the in-kind stage
extend it unchanged. With the FMLI rule, codes 5 and 6 out and code 3 as an
owner with a mortgage, it reproduces ``prepare_out_of_pocket`` with
``youth_policy="exclude_unresolved"`` exactly.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import asdict, dataclass
from typing import Mapping, Optional

import numpy as np
import pandas as pd

from spm_calculator.ce_bls_shares import TENURES
from spm_calculator.ce_detailed_items import REPORT_COLUMNS, ItemSteps
from spm_calculator.ce_inkind_stage import (
    OMITTED_APPROXIMATION,
    OutOfPocketRun,
)
from spm_calculator.ce_threshold import (
    MEDIAN_SHARE,
    construct_normalized_expenditures,
    estimate_thresholds,
    get_tenure_type,
)

UNIT_RULES = ("member_file", "fmli")
TENURE5_POLICIES = (
    "owner_without_mortgage",
    "renter",
    "pooled_only",
    "exclude",
)
TENURE3_POLICIES = ("exclude", "owner_with_mortgage")
TENURE6_POLICIES = ("exclude",)
#: Tenure label for units in the pooled band but in no tenure's mean;
#: :func:`spm_calculator.ce_threshold.estimate_thresholds` averages SU by
#: the three :data:`~spm_calculator.ce_bls_shares.TENURES` alone.
POOLED_ONLY = "pooled_only"
SAMPLE_LABELS = TENURES + (POOLED_ONLY,)
ADULTS_COLUMN = "adults_by_role"
CHILDREN_COLUMN = "children_by_role"
ROLE_COLUMNS = (ADULTS_COLUMN, CHILDREN_COLUMN)
#: ``CU_CODE`` values that count as adults at any age: unmarried partner,
#: reference person and spouse.
ADULT_ROLES = (0, 1, 2)
IMPLEMENTATION = "ce-item-sample-research-v1"
#: The construction note the package's food rule carries, and the one each
#: item-level food rule replaces it with.
GROCER_APPROXIMATION = (
    "80 percent allocation to combined GROCER summary for redesigned rows"
)
ITEM_FOOD_APPROXIMATIONS = {
    "from_2024q2": (
        "food at home from MTBI records on 2024Q2 and later files: 80 "
        "percent of UCC 790210 plus UCC 190904"
    ),
    "all_quarters": (
        "food at home from MTBI records on every file: 80 percent of UCC "
        "790210 plus UCC 190904"
    ),
    "grocery_only_from_2023q2": (
        "food at home from MTBI records on 2023Q2 and later files: 80 "
        "percent of UCC 790210, without UCC 190904"
    ),
}
#: Clothing notes, by ``ItemSteps.apparel``; the default needs none, since
#: every other run reads FMLI's apparel summary.
ITEM_APPAREL_APPROXIMATIONS = {
    "groupings": (
        "clothing adds the MTBI records of every code FMLI's summary omits "
        "that the CE's Interview groupings list under apparel and services, "
        "with men's suits (360110), which the 2022-2024 groupings don't list"
    ),
    "ten_codes": (
        "clothing adds the MTBI records of the ten other-apparel codes "
        "FMLI's summary omits from 2021Q2"
    ),
}


@dataclass(frozen=True)
class ItemSamplePolicy:
    """How the sample counts members and treats tenure codes 3, 5 and 6."""

    unit_rule: str = "member_file"
    tenure5: str = "owner_without_mortgage"
    tenure3: str = "exclude"
    tenure6: str = "exclude"

    def __post_init__(self) -> None:
        for name, allowed in (
            ("unit_rule", UNIT_RULES),
            ("tenure5", TENURE5_POLICIES),
            ("tenure3", TENURE3_POLICIES),
            ("tenure6", TENURE6_POLICIES),
        ):
            if getattr(self, name) not in allowed:
                raise ValueError(f"{name} must be one of {allowed}")

    @classmethod
    def package(cls) -> "ItemSamplePolicy":
        """The package's own sample: FMLI counts, codes 5 and 6 out, code 3
        an owner with a mortgage."""
        return cls(
            unit_rule="fmli", tenure5="exclude", tenure3="owner_with_mortgage"
        )

    def to_dict(self) -> dict:
        return asdict(self)


def memi_member(fmli_member: str) -> str:
    """The MEMI member that sits beside an FMLI member in a CE bundle."""
    head, slash, base = fmli_member.rpartition("/")
    if base[:4].lower() != "fmli":
        raise ValueError(f"Not an FMLI member: {fmli_member!r}")
    prefix = "MEMI" if base[:4].isupper() else "memi"
    return f"{head}{slash}{prefix}{base[4:]}"


def load_member_roles(fmli: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Each FMLI unit's adults and children by member role.

    ``fmli`` must come from :func:`spm_calculator.ce_threshold.load_ce_quarter`;
    the MEMI file is read from the same bundle and quarter.

    Returns:
        :data:`ROLE_COLUMNS` aligned to ``fmli``'s rows, and a record:
        units, members, members without ``AGE``, units whose counts differ
        from FMLI's, and units with ``CUTENURE`` 3 in all, with children
        by FMLI's count and with children by role.

    Raises:
        ValueError: If a unit has no members, a member's unit is not in
            ``fmli``, an ``AGE`` is neither blank, ``.`` nor a whole number
            from 0,
            a ``CU_CODE`` is missing or outside 0-9, a unit lacks
            exactly one reference person, its member count differs from
            ``FAM_SIZE``, or it has more children than ``PERSLT18``.
    """
    source = fmli.attrs.get("source") or {}
    bundle, member = source.get("bundle_path"), source.get("member")
    if not bundle or not member:
        raise ValueError(
            "FMLI frame lacks attrs['source'] from load_ce_quarter"
        )
    target = memi_member(member)
    with zipfile.ZipFile(bundle) as archive:
        with archive.open(target) as handle:
            memi = pd.read_csv(
                handle,
                usecols=["NEWID", "AGE", "CU_CODE"],
                dtype=str,
                low_memory=False,
                keep_default_na=False,
            )
    age_text = memi["AGE"].astype("string").str.strip()
    for column in ("NEWID", "AGE", "CU_CODE"):
        memi[column] = pd.to_numeric(memi[column], errors="coerce")
    age = memi["AGE"]
    blank = age_text.isna() | age_text.isin(["", "."])
    whole = np.isfinite(age) & (age >= 0) & (age == np.floor(age))
    if not (blank | whole).all():
        raise ValueError(f"{target}: AGE must be blank or a whole number")
    if memi["NEWID"].isna().any():
        raise ValueError(f"{target}: a member lacks its NEWID")
    role = memi["CU_CODE"]
    if role.isna().any() or not role.isin(range(10)).all():
        raise ValueError(f"{target}: CU_CODE must lie in 0-9")
    newids = pd.to_numeric(fmli["NEWID"], errors="raise").astype(np.int64)
    if not newids.is_unique:
        raise ValueError(f"{member}: NEWID repeats")
    unit = memi["NEWID"].astype(np.int64)
    stray = pd.Index(unit.unique()).difference(pd.Index(newids))
    if len(stray):
        raise ValueError(f"{target}: {len(stray)} units are not in {member}")
    child = (memi["AGE"] < 18) & ~role.isin(ADULT_ROLES)
    grouped = pd.DataFrame(
        {
            "members": 1,
            "children": child.astype(int),
            "heads": (role == 1).astype(int),
        }
    ).groupby(unit.to_numpy())
    counts = grouped.sum().reindex(newids.to_numpy())
    if counts["members"].isna().any():
        raise ValueError(f"{target}: some units have no members")
    counts = counts.astype(np.int64)
    if not (counts["heads"] == 1).all():
        raise ValueError(
            f"{target}: a unit lacks exactly one reference person"
        )
    family = pd.to_numeric(fmli["FAM_SIZE"], errors="raise").to_numpy()
    under_18 = pd.to_numeric(fmli["PERSLT18"], errors="raise").to_numpy()
    if not np.array_equal(counts["members"].to_numpy(), family):
        raise ValueError(f"{target}: member counts differ from FAM_SIZE")
    if (counts["children"].to_numpy() > under_18).any():
        raise ValueError(f"{target}: more member-role children than PERSLT18")
    out = pd.DataFrame(
        {
            ADULTS_COLUMN: counts["members"].to_numpy()
            - counts["children"].to_numpy(),
            CHILDREN_COLUMN: counts["children"].to_numpy(),
        },
        index=fmli.index,
    )
    code_3 = pd.to_numeric(fmli["CUTENURE"], errors="coerce").to_numpy() == 3
    by_role = out[CHILDREN_COLUMN].to_numpy() > 0
    return out, {
        "units": len(fmli),
        "members": len(memi),
        "members_without_age": int(memi["AGE"].isna().sum()),
        "units_with_counts_unlike_fmli": int(
            (out[CHILDREN_COLUMN].to_numpy() != under_18).sum()
        ),
        "code_3_units": int(code_3.sum()),
        "code_3_units_with_children_fmli": int(
            (code_3 & (under_18 > 0)).sum()
        ),
        "code_3_units_with_children_by_role": int((code_3 & by_role).sum()),
    }


def _mass(frame: pd.DataFrame) -> dict:
    return {"rows": len(frame), "weight_sum": float(frame["FINLWT21"].sum())}


def build_item_sample(
    ce: pd.DataFrame, policy: ItemSamplePolicy = ItemSamplePolicy()
) -> tuple[pd.DataFrame, dict]:
    """Select the estimation sample under ``policy``.

    Mirrors :func:`spm_calculator.ce_threshold.normalize_ce_sample`'s
    stages and checks: units with children, a tenure label per unit, then
    units without an adult dropped (only the FMLI rule produces them). The
    member rule reads :data:`ROLE_COLUMNS` from ``ce``
    (:func:`load_member_roles`), so replicate reweighting keeps them.
    ``CUTENURE`` stays unchanged. Row order follows ``ce``, and the
    returned labels are fresh positional indexes.

    Raises:
        ValueError: On malformed counts, weights or years, a tenure code
            outside 1-6, missing role columns, or role counts that do not
            sum to ``FAM_SIZE``.
    """
    if not isinstance(policy, ItemSamplePolicy):
        raise TypeError("policy must be an ItemSamplePolicy")
    required = ("PERSLT18", "FAM_SIZE", "FINLWT21", "CUTENURE", "ce_year")
    if policy.unit_rule == "member_file":
        required = required + ROLE_COLUMNS
    missing = [column for column in required if column not in ce]
    if missing:
        raise ValueError(f"CE data is missing required columns {missing}")
    frame = ce.copy().reset_index(drop=True)
    for column in ("FAM_SIZE", "PERSLT18", "FINLWT21", "ce_year", "CUTENURE"):
        try:
            frame[column] = pd.to_numeric(frame[column], errors="raise")
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"{column} must contain numeric values"
            ) from error
    family = frame["FAM_SIZE"]
    under_18 = frame["PERSLT18"]
    valid = (
        np.isfinite(family)
        & np.isfinite(under_18)
        & (family >= 1)
        & (under_18 >= 0)
        & (family >= under_18)
        & (family == np.floor(family))
        & (under_18 == np.floor(under_18))
    )
    if not valid.all():
        raise ValueError("Malformed CE family composition")
    weights = frame["FINLWT21"].to_numpy(dtype=float)
    if not (np.isfinite(weights) & (weights > 0)).all():
        raise ValueError(
            "CE survey weights must be finite and strictly positive"
        )
    years = frame["ce_year"].to_numpy(dtype=float)
    if not (np.isfinite(years) & (years == np.floor(years))).all():
        raise ValueError("ce_year must contain finite integer years")
    if policy.unit_rule == "member_file":
        adults = pd.to_numeric(frame[ADULTS_COLUMN], errors="raise")
        children = pd.to_numeric(frame[CHILDREN_COLUMN], errors="raise")
        if not (
            (adults + children == family).all()
            and (children <= under_18).all()
            and (adults >= 1).all()
            and (children >= 0).all()
        ):
            raise ValueError(
                "Member roles must give at least one adult, no more children "
                "than PERSLT18, and FAM_SIZE members"
            )
        frame["num_adults"] = family - children
        frame["num_children"] = children
    else:
        children = under_18
        frame["num_adults"] = family - children
        frame["num_children"] = children
    diagnostics = {
        "policy": policy.to_dict(),
        "raw": _mass(frame),
        "exclusions": {"no_children": _mass(frame.loc[children == 0])},
        "units_with_children_unlike_fmli": int(
            ((children > 0) != (under_18 > 0)).sum()
        ),
        "units_with_counts_unlike_fmli": int((children != under_18).sum()),
    }
    frame = frame.loc[children > 0].copy()
    if frame.empty:
        raise ValueError("No consumer units with children found")
    diagnostics["with_children"] = _mass(frame)
    frame["tenure_type"] = get_tenure_type(frame)
    code = frame["CUTENURE"]
    if policy.tenure3 == "exclude":
        frame.loc[code == 3, "tenure_type"] = np.nan
    if policy.tenure5 != "exclude":
        frame.loc[code == 5, "tenure_type"] = policy.tenure5
    for value in (3, 5, 6):
        diagnostics[f"tenure_{value}"] = _mass(frame.loc[code == value])
        diagnostics["exclusions"][f"tenure_{value}"] = _mass(
            frame.loc[(code == value) & frame["tenure_type"].isna()]
        )
    frame = frame.loc[frame["tenure_type"].notna()].copy()
    labels = set(frame["tenure_type"].unique())
    if not labels <= set(SAMPLE_LABELS):
        raise ValueError(
            f"Tenure labels {sorted(labels)} are not in {SAMPLE_LABELS}"
        )
    unresolved = frame["num_adults"] == 0
    diagnostics["exclusions"]["unresolved_youth"] = _mass(
        frame.loc[unresolved]
    )
    frame = frame.loc[~unresolved].copy()
    if frame.empty:
        raise ValueError("No consumer units in the selected sample")
    diagnostics["included"] = _mass(frame)
    diagnostics["included_by_tenure"] = {
        label: _mass(frame.loc[frame["tenure_type"] == label])
        for label in SAMPLE_LABELS
    }
    return frame.reset_index(drop=True), diagnostics


def _digest(document: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            document, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def _stages(
    ce: pd.DataFrame,
    target_year: int,
    policy: ItemSamplePolicy,
    median_share: float,
    cpi_series: Optional[Mapping[str, pd.Series]],
):
    sample, diagnostics = build_item_sample(ce, policy)
    expenditures, construction = construct_normalized_expenditures(
        sample, target_year, cpi_series=cpi_series
    )
    thresholds, estimation = estimate_thresholds(expenditures, median_share)
    return diagnostics, expenditures, construction, thresholds, estimation


def prepare_item_out_of_pocket(
    ce: pd.DataFrame,
    target_year: int,
    *,
    policy: ItemSamplePolicy = ItemSamplePolicy(),
    item_steps: Optional[ItemSteps] = None,
    median_share: float = MEDIAN_SHARE,
    cpi_series: Optional[Mapping[str, pd.Series]] = None,
) -> OutOfPocketRun:
    """The out-of-pocket replication on :func:`build_item_sample`'s sample.

    ``ce`` holds raw FMLI rows, or :func:`spm_calculator.ce_detailed_items.build_detailed_items`
    output, in which case ``item_steps`` must name the rules it applied;
    they enter the methodology configuration, and the food rule replaces
    the package's ``GROCER`` construction note. Principal and annualization
    keep their defaults, which the band means need. The stages run twice
    and must agree exactly.

    Returns:
        An :class:`~spm_calculator.ce_inkind_stage.OutOfPocketRun` whose
        result has ``replicate_thresholds``' keys.
    """
    if item_steps is None and any(c in ce for c in REPORT_COLUMNS):
        raise ValueError("Item-level frames need their item_steps")
    if item_steps is not None and not all(c in ce for c in REPORT_COLUMNS):
        raise ValueError(
            "item_steps given for a frame the item build did not make"
        )
    first = _stages(ce, target_year, policy, median_share, cpi_series)
    second = _stages(ce, target_year, policy, median_share, cpi_series)
    if first[2] != second[2] or first[3] != second[3]:
        raise RuntimeError("Rebuilt item-level sample stages differ")
    diagnostics, expenditures, construction, thresholds, estimation = first
    construction = dict(construction)
    approximations = list(construction["approximations"])
    if OMITTED_APPROXIMATION not in approximations:
        raise RuntimeError("The construction stage changed its notes")
    if item_steps is not None and item_steps.food_at_home != "fmli":
        approximations = [
            (
                ITEM_FOOD_APPROXIMATIONS[item_steps.food_at_home]
                if a == GROCER_APPROXIMATION
                else a
            )
            for a in approximations
        ]
    if (
        item_steps is not None
        and item_steps.apparel in ITEM_APPAREL_APPROXIMATIONS
    ):
        approximations.append(ITEM_APPAREL_APPROXIMATIONS[item_steps.apparel])
    construction["approximations"] = approximations
    config = {
        "implementation": IMPLEMENTATION,
        "sample_policy": policy.to_dict(),
        "item_steps": None if item_steps is None else item_steps.to_dict(),
        "mortgage_principal": construction["mortgage_principal"],
        "annualization": construction["annualization"],
        "median_share": float(median_share),
        "percentile_convention": estimation["percentile_convention"],
        "cpi_input_mode": construction["cpi_input_mode"],
    }
    result = {
        "target_year": target_year,
        "methodology_id": f"{IMPLEMENTATION}:{_digest(config)}",
        "methodology_config": config,
        "classification": "research_replication_with_approximations",
        "thresholds": thresholds,
        "sample": diagnostics,
        "construction": construction,
        "estimation": estimation,
        "uncertainty": {
            "status": "unavailable",
            "reason": "Sampling and imputation uncertainty not estimated",
        },
    }
    return OutOfPocketRun(result, expenditures, float(median_share))


def item_sample_normalizer(policy: ItemSamplePolicy = ItemSamplePolicy()):
    """A ``normalize`` hook for
    :func:`spm_calculator.ce_replicates.replicate_estimates`."""

    def normalize(frame: pd.DataFrame):
        return build_item_sample(frame, policy)

    return normalize
