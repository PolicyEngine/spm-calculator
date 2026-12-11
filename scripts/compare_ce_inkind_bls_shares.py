"""Compare the replication's threshold components with BLS's published ones.

BLS publishes each threshold component's share of each threshold, by tenure
and year, and the band's tenure distribution
(``spm_calculator.ce_bls_shares`` shows how those give in-band dollars). This
script computes the same components for the in-kind replication, which
includes home internet (``spm_calculator.ce_internet``), with the package
composite CPI and with BLS's FCSUti index, and records:

- in-band amounts of each imputed benefit, ours and BLS's;
- each threshold term's part of the level gap to BLS;
- 2022-2025 growth of the imputed amounts and their part in threshold growth;
- the threshold terms under both accountings of ``0.2 F`` (``other_spread``
  and ``other_separate``; see ``spm_calculator.ce_bls_shares``), each figure
  under its accounting's key;
- the same replication with the shelter, utilities and food definitions in
  BLS's papers and slides, which leave out home-equity loans and lines of
  credit; its clothing stays FMLI's apparel summary, narrower than Garner and
  Munoz (2021), footnote 1; each unit's home-equity amounts come from the MTBI
  file beside its FMLI file
  (``spm_calculator.ce_bls_shares.read_home_equity``), and their sums must
  reproduce the FMLI mortgage principal and interest summaries;
- the same replication with food, shelter and utilities rebuilt from MTBI
  records (``spm_calculator.ce_detailed_items``) on the member-file sample
  with rent-free units (``spm_calculator.ce_item_sample``), with each
  deflator (``fcsuti_item_level``, the main run, and
  ``package_item_level``); the main run with each rule or sample choice
  changed alone, listed by the size of its effect; the
  ``fcsuti_bls_definition`` run with each clothing alternative; and one
  cumulative path from the broad run to the main run, each at three stages
  (out-of-pocket, with home internet, with in-kind benefits), in the order
  the receipt's ``item_level.cumulative.order`` lists;
- the unweighted counts behind the rent-free units' code-42 assumption
  (``item_level.utility_code_42_counts``).

The in-band means must reproduce every threshold. The runs with the
replication's own definitions must match
``ce_inkind_replication_2019_2025.json``: exactly without the stage, and
within rounding with it, since the numeric runtime can move the last bits.
The item-level path with every rule off, on the package's sample, must
reproduce the ``fcsuti`` run at every stage, and its
written-definition-plus-home-equity stage must match the
``fcsuti_bls_definition`` run unit by unit, apart from each unit's
utilities, which differ by UCC 250913 for owners and UCC 250914 for every
unit, and the sub-cent residuals of the summaries that run removes in full.
Otherwise the script stops. It makes no network requests, and its receipt
holds band means and counts, no CE or CPS records.

``scripts/render_ce_inkind_bls_tables.py`` prints the docs tables from the
receipt.

Run: uv run --no-sync python scripts/compare_ce_inkind_bls_shares.py
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.replicate_ce_inkind import (
    CODE_PATHS as REPLICATION_CODE_PATHS,
)
from scripts.replicate_ce_inkind import (
    IN_KIND_COLUMNS,
    KEEP,
    TARGETS,
    sha256,
)
from spm_calculator.ce_bls_shares import (
    ACCOUNTINGS,
    DEFINITION_COLUMNS,
    HOME_EQUITY_INPUTS,
    IMPUTED,
    MTBI_TOLERANCE,
    OWNER_CODES,
    TENURES,
    BandComponents,
    apply_bls_paper_definition,
    band_components,
    band_definition_pieces,
    band_fixed_growth_effect,
    bls_band_components,
    growth_percent,
    growth_without_imputed,
    imputed_share_beyond_inflation,
    level_gap,
    mean_components,
    read_home_equity,
    read_threshold_shares,
    removed_by_bls_paper_definition,
    unit_components,
)
from spm_calculator.ce_decomposition import BLS_FCSUTI_INDEX
from spm_calculator.ce_detailed_items import (
    APPAREL_BREAK,
    APPAREL_LEAF,
    APPAREL_TEN_UCCS,
    EXPN_CLASSES,
    FORMER_HOME_DROPPED,
    GROCERY_QUESTION_START,
    ITEM_FRAME_COLUMNS,
    MEMOS,
    RENTER_UTILITIES,
    RENTER_UTILITY_RULES,
    REPRODUCTION_TOLERANCE,
    SHELTER_LEAVES,
    UTILITY_LEAVES,
    ItemSteps,
    add_apparel,
    band_item_pieces,
    build_detailed_items,
    load_detailed_items,
    pair,
    sample_item_totals,
    tag_records,
    vintage,
    whole_ids,
    window_records,
)
from spm_calculator.ce_inkind import (
    InKindConfig,
    ce_unit_covariates,
    impute_in_kind,
    load_ce_unit_inputs,
)
from spm_calculator.ce_inkind_stage import (
    add_in_kind,
    prepare_out_of_pocket,
)
from spm_calculator.ce_internet import (
    INTERNET_COLUMN,
    INTERNET_CPI_RECEIPT,
    INTERNET_CPI_SERIES,
    add_home_internet,
    read_internet_costs,
    with_internet_cpi,
)
from spm_calculator.ce_item_sample import (
    ROLE_COLUMNS,
    ItemSamplePolicy,
    load_member_roles,
    prepare_item_out_of_pocket,
)
from spm_calculator.ce_threshold import (
    bls_quarter_window,
    estimate_thresholds,
    load_ce_quarter,
)
from spm_calculator.cps_asec import load_household_donors
from spm_calculator.equivalence_scale import REFERENCE_RAW_SCALE
from spm_calculator.fcsuti_cpi import CPI_SERIES
from spm_calculator.published_thresholds import (
    get_published_thresholds,
    get_tenure_shares,
)

DATA = ROOT / "spm_calculator/data/current"
REPLICATION_RECEIPT = DATA / "ce_inkind_replication_2019_2025.json"
RECEIPT = DATA / "ce_inkind_bls_components_2019_2025.json"
WORKBOOK = DATA / "bls_spm_shares.xlsx"
WORKBOOK_URL = "https://www.bls.gov/pir/spm/spm_shares.xlsx"
THRESHOLD_SERIES = ROOT / "spm_calculator/data/bls/threshold_series.json"
CODE_PATHS = (
    *REPLICATION_CODE_PATHS,
    "spm_calculator/ce_bls_shares.py",
    "spm_calculator/ce_detailed_items.py",
    "spm_calculator/ce_item_sample.py",
    "spm_calculator/published_thresholds.py",
    "scripts/compare_ce_inkind_bls_shares.py",
)
BASE_YEAR, TARGET_YEAR = 2022, 2025
CPI_U = "CUUR0000SA0"
#: Relative disagreement accepted between the band means and the estimator.
COMPONENT_TOLERANCE = 1e-9
#: Relative disagreement accepted with the in-kind replication receipt.
REPLICATION_TOLERANCE = 1e-12
#: Relative disagreement accepted between the item-level path with every
#: rule off, on the package's sample, and the broad ``fcsuti`` run.
ALL_OFF_TOLERANCE = 1e-9
#: Dollars a unit's threshold components may miss what a check expects.
UNIT_TOLERANCE = 1e-6
#: The FMLI summaries in each threshold component that keep a reproduction
#: residual on the item-level path: the summary's total less its MTBI
#: records. ``apply_bls_paper_definition`` removes these in full, while the
#: item-level rules remove only their records, so each unit's residuals,
#: at most ``REPRODUCTION_TOLERANCE`` dollars a quarter each, can separate
#: the two runs.
RESIDUAL_SUMMARIES = {
    "shelter": ("RNTAPY", "OTHLOD", "MRTPRNO"),
    "food": ("FDMAP",),
    "utilities": ("UTILOWN", "UTILRNT"),
    "clothing": (),
    "telephone": (),
    "internet": (),
}
#: The components no food, shelter or utilities definition moves.
UNMOVED_COMPONENTS = ("clothing", "telephone", "internet")
#: The collection quarters the grocery check must cover.
GROCERY_QUARTERS = ((2023, 2), (2023, 3), (2023, 4), (2024, 1))
#: What each accounting key in the receipt means.
ACCOUNTING_NOTES = {
    "other_spread": "Each term carries its component's part of the 1.2 multiplier, spreading 0.2 FCSUti in proportion to size, so a term gives what the threshold would lose without the component, with the band held fixed",
    "other_separate": "0.2 FCSUti forms its own 'other' term, as in the 'Other Share' row of BLS's shares workbook, and broadband takes each tenure's own mean, so each term over the threshold gives the component's share as BLS publishes it, except home internet, which matches the tenure-invariant internet row less broadband",
}
#: Run name -> (deflator, BLS's written shelter, utilities and food
#: definitions applied). Every run's clothing is FMLI's apparel summary.
RUNS = {
    "package": ("package", False),
    "fcsuti": ("fcsuti", False),
    "package_bls_definition": ("package", True),
    "fcsuti_bls_definition": ("fcsuti", True),
}
#: The main run's item-level rules and sample.
MAIN_STEPS = ItemSteps()
MAIN_SAMPLE = ItemSamplePolicy()
#: Run name -> (deflator, item-level rules, sample policy). Several of the
#: rules and the sample are our readings or assumptions, so the names say
#: how the runs are built, not whose method they follow.
ITEM_RUNS = {
    "fcsuti_item_level": ("fcsuti", MAIN_STEPS, MAIN_SAMPLE),
    "package_item_level": ("package", MAIN_STEPS, MAIN_SAMPLE),
}
#: The main run, deflated by BLS's FCSUti index.
MAIN_RUN = "fcsuti_item_level"
_OTHER_RENTER_RULE = next(
    rule for rule in RENTER_UTILITY_RULES if rule != RENTER_UTILITIES
)
#: The main run, deflated by BLS's FCSUti index, with one rule or sample
#: choice changed: name -> (item-level rules, sample policy). A rule turned
#: off lets its records fall to the next rule that matches.
LEAVE_ONE_OUT = {
    "pay_kept": (dataclasses.replace(MAIN_STEPS, pay=False), MAIN_SAMPLE),
    "other_lodging_kept": (
        dataclasses.replace(MAIN_STEPS, other_lodging=False),
        MAIN_SAMPLE,
    ),
    "vacation_kept": (
        dataclasses.replace(MAIN_STEPS, vacation=False),
        MAIN_SAMPLE,
    ),
    "home_equity_kept": (
        dataclasses.replace(MAIN_STEPS, home_equity=False),
        MAIN_SAMPLE,
    ),
    "cross_tenure_kept": (
        dataclasses.replace(MAIN_STEPS, cross_tenure=False),
        MAIN_SAMPLE,
    ),
    "current_residence_off": (
        dataclasses.replace(MAIN_STEPS, current_residence=False),
        MAIN_SAMPLE,
    ),
    f"former_home_{'kept' if FORMER_HOME_DROPPED else 'dropped'}": (
        dataclasses.replace(MAIN_STEPS, former_home=not FORMER_HOME_DROPPED),
        MAIN_SAMPLE,
    ),
    "other_property_kept": (
        dataclasses.replace(MAIN_STEPS, other_property=False),
        MAIN_SAMPLE,
    ),
    f"renter_utilities_{_OTHER_RENTER_RULE}": (
        dataclasses.replace(MAIN_STEPS, renter_utilities=_OTHER_RENTER_RULE),
        MAIN_SAMPLE,
    ),
    "food_fmli": (
        dataclasses.replace(MAIN_STEPS, food_at_home="fmli"),
        MAIN_SAMPLE,
    ),
    "food_all_quarters": (
        dataclasses.replace(MAIN_STEPS, food_at_home="all_quarters"),
        MAIN_SAMPLE,
    ),
    "food_no_190904": (
        dataclasses.replace(
            MAIN_STEPS, food_at_home="grocery_only_from_2023q2"
        ),
        MAIN_SAMPLE,
    ),
    "rent_free_vacation_code_dropped": (
        dataclasses.replace(MAIN_STEPS, rent_free_vacation="vacation"),
        MAIN_SAMPLE,
    ),
    "rent_free_unowned_code_dropped": (
        dataclasses.replace(MAIN_STEPS, rent_free_unowned="other_property"),
        MAIN_SAMPLE,
    ),
    "insurance_least_current": (
        dataclasses.replace(MAIN_STEPS, insurance_precedence="least_current"),
        MAIN_SAMPLE,
    ),
    "unresolved_property_dropped": (
        dataclasses.replace(MAIN_STEPS, unresolved_property="drop"),
        MAIN_SAMPLE,
    ),
    "no_property_code_cross_tenure": (
        dataclasses.replace(MAIN_STEPS, no_property_code="cross_tenure"),
        MAIN_SAMPLE,
    ),
    "apparel_groupings": (
        dataclasses.replace(MAIN_STEPS, apparel="groupings"),
        MAIN_SAMPLE,
    ),
    "apparel_ten_codes": (
        dataclasses.replace(MAIN_STEPS, apparel="ten_codes"),
        MAIN_SAMPLE,
    ),
    "tenure5_renter": (
        MAIN_STEPS,
        dataclasses.replace(MAIN_SAMPLE, tenure5="renter"),
    ),
    "tenure5_pooled_only": (
        MAIN_STEPS,
        dataclasses.replace(MAIN_SAMPLE, tenure5="pooled_only"),
    ),
    "tenure5_excluded": (
        MAIN_STEPS,
        dataclasses.replace(MAIN_SAMPLE, tenure5="exclude"),
    ),
    "unit_rule_fmli": (
        MAIN_STEPS,
        dataclasses.replace(MAIN_SAMPLE, unit_rule="fmli"),
    ),
}
#: The variants whose rule should reach no record. The receipt counts the
#: records each tags unlike the main run, over every unit in the window, and
#: the docs table says "moves no record" only when every count is zero.
COUNTED_VARIANTS = ("no_property_code_cross_tenure",)
#: The run under BLS's written food, shelter and utilities definitions, and
#: the apparel rules its clothing, FMLI's apparel summary, is also measured
#: under. BLS's FCSUti index deflates it.
DEFINITION_RUN = "fcsuti_bls_definition"
DEFINITION_APPAREL = {
    "apparel_groupings": "groupings",
    "apparel_ten_codes": "ten_codes",
}
_WRITTEN = ItemSteps.written_definition()
_CURRENT = dataclasses.replace(
    _WRITTEN,
    home_equity=True,
    cross_tenure=True,
    current_residence=True,
    former_home=MAIN_STEPS.former_home,
    other_property=MAIN_STEPS.other_property,
    renter_utilities=MAIN_STEPS.renter_utilities,
)
#: One fixed path from the broad ``fcsuti`` run to the main run, deflated
#: by BLS's FCSUti index: stage name -> (item-level rules, sample policy).
#: Each stage adds one step to the one before; the last is the main run.
#: Renters keep every utility but rented vacation homes' (``garner2021``)
#: until ``current_residence``, which also switches ``renter_utilities``
#: to the main run's ``current_only`` and turns on the former-home and
#: other-property rules, so renters' owned-home (suffix 2) utilities leave
#: there, not at ``cross_tenure``.
CUMULATIVE = {
    "written_definition": (_WRITTEN, ItemSamplePolicy.package()),
    "home_equity": (
        dataclasses.replace(_WRITTEN, home_equity=True),
        ItemSamplePolicy.package(),
    ),
    "cross_tenure": (
        dataclasses.replace(_WRITTEN, home_equity=True, cross_tenure=True),
        ItemSamplePolicy.package(),
    ),
    "current_residence": (_CURRENT, ItemSamplePolicy.package()),
    "sample": (_CURRENT, MAIN_SAMPLE),
    "food_at_home": (MAIN_STEPS, MAIN_SAMPLE),
}
#: The path's stages in order. The receipt is written with sorted keys, so
#: it stores this list beside the stages.
CUMULATIVE_ORDER = ("broad", *CUMULATIVE)
#: The three thresholds each compact record holds.
STAGES = ("without_home_internet", "without_in_kind", "with_in_kind")
LIMITATIONS = [
    "BLS's band means come from its shares of its thresholds; BLS has published neither its code nor unit-level values",
    "BLS's written shelter, utilities and food definitions come from Garner and Munoz (2021) and, for home-equity loans and lines of credit, from slide 40 of Garner's 2020 Brookings slides; BLS has not published the code behind its thresholds, which may differ from these sources and also carry later refinements and corrections",
    "BLS's slides name no UCCs for home-equity loans and lines of credit, so the definition runs remove the four the CE dictionary names: principal (UCCs 830203 and 880120) from owned-home principal and interest (UCCs 220313 and 880110) from shelter",
    "The definition runs depart from Garner and Munoz (2021, footnote 1) in three ways: their clothing is FMLI's apparel summary, narrower than the footnote's; their food away from home holds restaurant alcohol from 2023Q2, which the footnote leaves out and the files don't separate; and, since FMLI's summaries carry no property code, they keep whatever shelter those summaries hold on former homes, other rented units and land or business property, and whatever utilities owners report for such property, under the renters' UCCs (suffix 1) or as vacation-home coal, wood and other fuels (UCCs 250913 and 250914, which FMLI's vacation-home utility summaries leave out; 250914 stays for renters too), where the footnote restricts shelter and owners' utilities to the primary residence; the item-level runs remove these by property code and UCC, our reading",
    "Removing imputed terms holds each band as it stands; the replication's own with-and-without runs show how far rank shifts move that",
    "We take home internet from CE UCC 690114 alone and price it with CPI-U CUUR0000SEEE03; BLS has not published the UCCs or the price series behind its home internet term",
    "We count home internet as out-of-pocket spending in its own component, and no in-kind total, share or contribution includes it",
    "The archived replication excludes home internet, and the canonical forecast, nowcast and projections exclude it until the forecast is next rebuilt, which is a separate change",
    "We estimate imputation uncertainty from the implicate spread and sampling uncertainty in ce_replicate_uncertainty_2019_2025.json",
    "The item-level runs read our mapping of CE expenditure-file property codes to the current residence: shelter and utility outlays on a former home (OWNY 200), a vacation home (OWNY 300, or WHATPROP 42 outside rent-free units), another rented unit, a property neither owned nor rented, land or a business property leave, apart from a rent-free unit's own-home codes in the next limitation; the main run counts renters' utilities for the current residence only, a departure from Garner and Munoz (2021, footnote 1), who count them for any property but a rented vacation home; renter_utilities_garner2021 reports that reading, under which renters' utilities stay for any property but a rented vacation home (UCC suffix 4 or WHATPROP 42), while owners' utilities, and rent-free units' former-home and other-rental utilities, leave under either setting",
    "We assume a rent-free unit's own home carries, besides the codes that mark any unit's current home (WHATPROP 40, for one), either of two more, so its utility-section (UTC) records at WHATPROP 43 (a property neither owned nor rented) and 42 (a rented vacation property) and its repair and maintenance records at CRMPROPI 99 count as its current home; counting 42 departs from that code's CE label and, for utilities, from the CE's titles for the UCCs those records carry (rented vacation); in the 2014Q2-2025Q1 files, 710 of 3,528 rent-free unit-quarters report a utility coded 42, against 816 of owners' and renters' 237,938 (both denominators count unit-quarters with no utility record too; item_level.utility_code_42_counts gives these and the other code-42 counts); the CE dictionary doesn't say which code a unit that neither owns nor rents gives its own home, and some of its 42 records may be real vacation homes (rent_free_vacation_code_dropped and rent_free_unowned_code_dropped report the alternatives)",
    "A record whose property code is blank, or whose property number names no owned property, has no property class and keeps its outlay against the property-code rules, though the UCC rules still reach it (renter's insurance is among these records, since the CE dictionary ties a policy's property numbers to POLICYYB 300 and 500 only), and an insurance policy covering several properties takes the class of the most current one it names; both are our assumptions, and unresolved_property_dropped and insurance_least_current report the alternatives",
    "Shelter and utility records from CE sections we read no property code for take no property class; the UCC rules apply to them, and the receipt reports their records and dollars by leaf (shelter_and_utility_records_outside_expn_sections)",
    "The reproduction checks compare sums per unit, so they can't show a UCC our sets miss whose records net to zero in every unit, or one no FMLI summary sums",
    "Every run but the two clothing alternatives takes clothing from FMLI's apparel summary (APPAR), our assumption and a departure from Garner and Munoz (2021, footnote 1), who count all the goods and services the CE Division identifies as apparel; APPAR leaves out UCCs the CE's Interview groupings list under Apparel and services in every quarter (2025Q1 read with the 2024 groupings, the latest the CE publishes): through 2021Q1, men's, boys' and women's shirts and sweaters (360420, 370125 and 380315), and from 2021Q2, when it sums 720110, 720210 and 720310 alone, ten other codes (420115, 430110, 430120, 440110, 440120, 440130, 440140, 440150, 440210 and 440900) and men's suits (360110, which the CE dictionary ends at 2021Q1, the 2021 groupings list with no end quarter and the 2022-2024 groupings don't list, while MTBI carries it through 2025Q1); apparel_groupings adds all of these and apparel_ten_codes the ten alone, against the main run and, in definition_run_apparel, against fcsuti_bls_definition",
    "No rule here applies slide 40's eight additional refinements; five of them (watches, jewelry, watch and jewelry repair, clothing rental and clothing storage) are among the codes APPAR's own formula leaves out from 2021Q2",
    "From 2023Q2 the Interview's dining-out question includes alcohol (UCC 790400), and the files carry no separate amount, so food away from home includes restaurant alcohol in 4 of the 20 quarters of the 2024 thresholds and 8 of the 2025 thresholds, while Garner and Munoz (2021, footnote 1) count no alcoholic beverages; no run can remove it",
    "We assume the estimation sample includes rent-free units (CUTENURE 5), with owners without mortgages for the tenure means, the group that holds them in Census's SPM tables ('Owner/no mortgage/rent free'); student housing (CUTENURE 6) stays out, as Schild (2023) documents, and the same passage also leaves rent-free units out, which we keep in, with the effect reported",
    "We assume member roles set the adult and child counts: reference persons, spouses and unmarried partners count as adults at any age, every other member under 18 counts as a child, and a member with no age counts as an adult",
    "BLS's SPM methods page says the CE Interview has asked about food and nonfood groceries combined since April 2023 and, for its 2024 and 2025 thresholds, derives food at home as 80 percent of UCC 790210; it names neither UCC 190904 nor which quarters' files the rule covers (the CE dictionary and September 25, 2024 erratum include 190904 in FDHOME for 2023Q2-2024Q1 and in GROCER from 2024Q1); in the 2023Q2-2024Q1 MTBI files every unit's UCC 790240 equals 80 percent of its 790210 within half a cent (grocery_allocation_check), so the main run's food at home is 80 percent of 790210 plus 190904 on every file from 2023Q2, as FMLI's own food at home is on the 2023Q2-2024Q1 files; carrying 190904 in full past 2024Q1 and keeping FMLI's food at home on earlier files are our assumptions, with food_no_190904 (which drops 190904 from 2023Q2) and food_all_quarters reporting the alternatives; package_item_level carries 190904 in full from 2023Q2 like the main run, and the four summary runs hold 190904 in FMLI's summary through 2024Q1 and at 80 percent, inside GROCER, from 2024Q2",
    "The four shelter and utility UCCs new in the 2024Q2 housing section (230143, 230144, 270906 and 270907), which carry no property code, stay for every tenure (our assumption); the receipt reports their dollars, and no_property_code_cross_tenure applies the cross-tenure rule to them, and records_tagged_unlike_main counts the records that retags (in the 2024Q2-2025Q1 files, owners alone carry 230143 and 270907, renters and rent-free units alone carry 230144, and renters alone 270906); that section's other shelter and utility records (UCCs 230114 and 230150) carry no property code either and follow the UCC and cross-tenure rules",
    "The rental-assistance imputation's paid rent includes rent for rented units other than the unit the CE interviewed (RNT SAMP_UN 2), which the item-level runs remove from shelter",
    "Leave-one-out effects let a rule's records fall to the next rule that matches, so each measures what that rule alone removes, and the effects need not add to the cumulative path's; turning current residence off drops every use of the property codes for codes 1-4, the current-home shield included, so that row measures the property-code rules as a whole",
]


def _recorded_path(path: Path) -> str:
    """``path`` relative to the repository when it lies inside it."""
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(ROOT))
    except ValueError:
        return str(resolved)


def spread(values) -> float:
    return float(np.std(values, ddof=1)) if len(values) > 1 else 0.0


def largest_difference(ours, expected, what: str, tolerance: float) -> float:
    """The largest relative difference; raises when one exceeds tolerance
    or is not finite."""
    largest = 0.0
    for tenure in TENURES:
        difference = abs(ours[tenure] / expected[tenure] - 1.0)
        if not np.isfinite(difference) or difference > tolerance:
            raise RuntimeError(
                f"{what}: {tenure} {ours[tenure]} != {expected[tenure]}"
            )
        largest = max(largest, difference)
    return largest


def mtbi_record(checks: list[dict]) -> dict:
    """The MTBI home-equity checks of a window's quarters, combined."""
    summaries = {}
    for name in checks[0]["summaries"]:
        parts = [check["summaries"][name] for check in checks]
        summaries[name] = {
            "fmli": parts[0]["fmli"],
            "mtbi_uccs": parts[0]["mtbi_uccs"],
            "mtbi_sign": parts[0]["mtbi_sign"],
            "records": sum(part["records"] for part in parts),
            "records_against_sign": sum(
                part["records_against_sign"] for part in parts
            ),
            "largest_unit_gap_dollars": max(
                part["largest_unit_gap_dollars"] for part in parts
            ),
        }
    return {
        "quarters": len(checks),
        "fmli_records": sum(check["units"] for check in checks),
        "tolerance_dollars": MTBI_TOLERANCE,
        "summaries": summaries,
    }


def definition_check(
    window: pd.DataFrame, target: int, cpi: dict, mtbi_checks: list[dict]
) -> dict:
    """Largest unit errors of BLS's written food, shelter and utilities
    definitions against what they name.

    With one price index for every component, each unit keeps its price
    factor under both definitions, so its shelter, utilities and food must
    fall by exactly the amounts the definitions remove, and its clothing,
    telephone and home internet must not move. ``mtbi_checks`` holds
    :func:`~spm_calculator.ce_bls_shares.read_home_equity`'s check for each
    quarter in the window.
    """
    before = with_home_internet(window, target, cpi).expenditures
    after = with_home_internet(
        apply_bls_paper_definition(window), target, cpi
    ).expenditures
    if not before["NEWID"].equals(after["NEWID"]):
        raise RuntimeError(f"{target}: the definitions changed the sample")
    removed = removed_by_bls_paper_definition(before)
    factor = (
        4.0
        * before["inflation_factor"].to_numpy(dtype=float)
        * (REFERENCE_RAW_SCALE / before["equiv_scale"]).to_numpy(dtype=float)
    )
    units_before, units_after = unit_components(before), unit_components(after)
    expected_shelter = (
        removed["other_lodging"]
        + removed["rent_as_pay"]
        + removed["vacation_home_principal"]
        + removed["home_equity_principal"]
        + removed["home_equity_interest"]
    ).to_numpy() * factor
    expected_food = removed["meals_as_pay"].to_numpy() * factor
    expected_utilities = removed["vacation_utilities"].to_numpy() * factor
    errors = {
        "shelter": float(
            np.abs(
                (units_before["shelter"] - units_after["shelter"]).to_numpy()
                - expected_shelter
            ).max()
        ),
        "food": float(
            np.abs(
                (units_before["food"] - units_after["food"]).to_numpy()
                - expected_food
            ).max()
        ),
        "utilities": float(
            np.abs(
                (
                    units_before["utilities"] - units_after["utilities"]
                ).to_numpy()
                - expected_utilities
            ).max()
        ),
        **{
            piece: float(
                np.abs(
                    (units_before[piece] - units_after[piece]).to_numpy()
                ).max()
            )
            for piece in UNMOVED_COMPONENTS
        },
    }
    if not all(np.isfinite(e) and e <= 1e-6 for e in errors.values()):
        raise RuntimeError(f"{target}: definitions miss by {errors}")
    return {
        "largest_unit_error_dollars": errors,
        "mtbi_home_equity": mtbi_record(mtbi_checks),
        "units": len(before),
        "units_with_amount_removed": {
            piece: int((removed[piece] > 0).sum()) for piece in removed
        },
        "units_with_negative_amount": {
            piece: int((removed[piece] < 0).sum()) for piece in removed
        },
        "units_with_utilities_below_zero": {
            "before": int((units_before["utilities"] < 0).sum()),
            "after": int((units_after["utilities"] < 0).sum()),
        },
    }


def item_load_record(checks: list[dict]) -> dict:
    """The MTBI reproduction and EXPN link checks of a window's quarters."""
    linked = {}
    for check in checks:
        for section, count in check["linked_records"].items():
            linked[section] = linked.get(section, 0) + count
    outside = {}
    for check in checks:
        parts = check["shelter_and_utility_records_outside_expn_sections"]
        for leaf, part in parts.items():
            entry = outside.setdefault(leaf, {"records": 0, "dollars": 0.0})
            entry["records"] += part["records"]
            entry["dollars"] += part["dollars"]
    return {
        "quarters": [check["quarter"] for check in checks],
        "mtbi_records": sum(check["records"] for check in checks),
        "tolerance_dollars": checks[0]["tolerance_dollars"],
        "largest_unit_gap_dollars": max(
            max(check["largest_unit_gap_dollars"].values()) for check in checks
        ),
        "allowed_exceptions": {
            check["quarter"]: check["allowed_exceptions"]
            for check in checks
            if check["allowed_exceptions"]
        },
        "linked_records": linked,
        "shelter_and_utility_records_outside_expn_sections": outside,
        "records_by_class": {
            name: sum(check["records_by_class"][name] for check in checks)
            for name in checks[0]["records_by_class"]
        },
        "apparel": {
            "largest_unit_gap_dollars": max(
                check["apparel"]["largest_unit_gap_dollars"]
                for check in checks
            ),
            # The ten other-apparel codes against OTHAPL, which FMLI carries
            # through 2021Q1.
            "largest_other_apparel_gap_dollars": max(
                (
                    check["apparel"]["largest_other_apparel_gap_dollars"]
                    for check in checks
                    if check["apparel"]["largest_other_apparel_gap_dollars"]
                    is not None
                ),
                default=None,
            ),
            "dollars_outside_summary": sum(
                check["apparel"]["dollars_outside_summary"] for check in checks
            ),
            "records_outside_summary": {
                code: sum(
                    check["apparel"]["records_outside_summary"].get(code, 0)
                    for check in checks
                )
                for code in sorted(
                    {
                        code
                        for check in checks
                        for code in check["apparel"]["records_outside_summary"]
                    }
                )
            },
        },
    }


def removed_dollars(
    base: pd.DataFrame,
    records: pd.DataFrame,
    steps: ItemSteps,
    index: pd.MultiIndex,
) -> dict[str, np.ndarray]:
    """Each unit's dollars over the records ``steps`` remove, by threshold
    component, summed from the records rather than read from the build."""
    tenure = pd.Series(
        pd.to_numeric(base["CUTENURE"], errors="coerce").to_numpy(dtype=float),
        index=unit_index(base),
    )
    removed = (
        tag_records(
            records, tenure.reindex(unit_index(records)).to_numpy(), steps
        )
        > 0
    )
    leaf = records["leaf"].astype(str).to_numpy()
    return {
        piece: unit_sums(records, removed & np.isin(leaf, leaves), index)
        for piece, leaves in (
            ("shelter", SHELTER_LEAVES),
            ("utilities", UTILITY_LEAVES),
            ("food", ("FDMAP",)),
        )
    }


def item_definition_check(
    base: pd.DataFrame, records: pd.DataFrame, target: int, cpi: dict
) -> dict:
    """Largest unit errors of the item-level rules against what they remove.

    Both runs use the main run's sample, so each unit keeps its price
    factor and scale, and its shelter, utilities and food must fall by
    exactly the dollars its tagged records hold, summed here from the
    records themselves (food also moves by the food-at-home rule), with
    clothing, telephone and home internet unchanged. Home-equity records
    alone must give each unit's MTBI home-equity amounts.
    """
    off_steps = ItemSteps.all_off()
    before = with_home_internet_item_level(
        build_detailed_items(base, records, off_steps),
        target,
        cpi,
        off_steps,
        MAIN_SAMPLE,
    ).expenditures
    after = with_home_internet_item_level(
        build_detailed_items(base, records, MAIN_STEPS),
        target,
        cpi,
        MAIN_STEPS,
        MAIN_SAMPLE,
    ).expenditures
    keys = ["ce_year", "ce_quarter", "NEWID"]
    if not before[keys].equals(after[keys]):
        raise RuntimeError(
            f"{target}: the item-level rules changed the sample"
        )
    factor = (
        4.0
        * before["inflation_factor"].to_numpy(dtype=float)
        * (REFERENCE_RAW_SCALE / before["equiv_scale"]).to_numpy(dtype=float)
    )
    units_before, units_after = unit_components(before), unit_components(after)
    removed = removed_dollars(base, records, MAIN_STEPS, unit_index(after))
    expected = {
        "shelter": removed["shelter"] * factor,
        "utilities": removed["utilities"] * factor,
        "food": (
            removed["food"] - after["item_food_at_home_change"].to_numpy()
        )
        * factor,
        **{piece: np.zeros(len(after)) for piece in UNMOVED_COMPONENTS},
    }
    for piece, values in removed.items():
        reported = after[f"item_removed_from_{piece}"].to_numpy(dtype=float)
        if not np.abs(reported - values).max(initial=0.0) <= UNIT_TOLERANCE:
            raise RuntimeError(
                f"{target}: the removed {piece} column misses its records"
            )
    errors = {
        piece: float(
            np.abs(
                (units_before[piece] - units_after[piece]).to_numpy()
                - expected[piece]
            ).max()
        )
        for piece in expected
    }
    if not all(np.isfinite(e) and e <= 1e-6 for e in errors.values()):
        raise RuntimeError(f"{target}: item-level rules miss by {errors}")
    alone = build_detailed_items(
        base,
        records,
        dataclasses.replace(ItemSteps.all_off(), home_equity=True),
    )
    mtbi = sum(
        base[column].to_numpy(dtype=float) for column in HOME_EQUITY_INPUTS
    )
    home_equity_gap = float(
        np.abs(alone["item_removed_home_equity"].to_numpy() - mtbi).max()
    )
    if not home_equity_gap <= MTBI_TOLERANCE:
        raise RuntimeError(
            f"{target}: home-equity records miss read_home_equity by "
            f"{home_equity_gap}"
        )
    return {
        "largest_unit_error_dollars": errors,
        "home_equity_largest_unit_gap_dollars": home_equity_gap,
        "units": len(after),
        "sample_annual_means_by_cutenure": sample_item_totals(after),
        "units_with_utilities_below_zero": {
            "before": int((units_before["utilities"] < 0).sum()),
            "after": int((units_after["utilities"] < 0).sum()),
        },
        "units_with_shelter_below_zero": {
            "before": int((units_before["shelter"] < 0).sum()),
            "after": int((units_after["shelter"] < 0).sum()),
        },
    }


def apparel_rule_check(runs: dict, records: pd.DataFrame, target: int) -> dict:
    """Largest unit errors of the apparel rules against what they add.

    ``runs`` maps an apparel rule (``"fmli"`` included) to the prepared
    expenditures of one run that differs in nothing else. Each unit's
    clothing must rise by exactly its records the rule names, summed here
    from the records themselves; every other component, the unit keys,
    survey weights and tenure labels must hold, and :data:`APPAREL_TEN_UCCS`
    must add nothing before
    :data:`APPAREL_BREAK`.

    Raises:
        RuntimeError: Otherwise.
    """
    base = runs["fmli"]
    index = unit_index(base)
    factor = (
        4.0
        * base["inflation_factor"].to_numpy(dtype=float)
        * (REFERENCE_RAW_SCALE / base["equiv_scale"]).to_numpy(dtype=float)
    )
    before = unit_components(base)
    outside = (records["leaf"] == APPAREL_LEAF).to_numpy()
    ten = outside & records["UCC"].isin(APPAREL_TEN_UCCS).to_numpy()
    late = (
        base["ce_year"].to_numpy(dtype=np.int64) * 10
        + base["ce_quarter"].to_numpy(dtype=np.int64)
        >= APPAREL_BREAK[0] * 10 + APPAREL_BREAK[1]
    )
    out = {}
    for rule, use in (("groupings", outside), ("ten_codes", ten)):
        frame = runs[rule]
        if not index.equals(unit_index(frame)):
            raise RuntimeError(
                f"{target}: the {rule} apparel rule changed the sample"
            )
        for column, label in (
            ("ce_weight", "survey weights"),
            ("tenure_type", "tenure labels"),
        ):
            if (
                not base[column]
                .reset_index(drop=True)
                .equals(frame[column].reset_index(drop=True))
            ):
                raise RuntimeError(
                    f"{target}: the {rule} apparel rule changed {label}"
                )
        after = unit_components(frame)
        dollars = unit_sums(records, use, index)
        errors = {
            piece: float(
                np.abs(
                    (after[piece] - before[piece]).to_numpy()
                    - (dollars * factor if piece == "clothing" else 0.0)
                ).max(initial=0.0)
            )
            for piece in (
                "food",
                "clothing",
                "shelter",
                "utilities",
                "telephone",
                "internet",
            )
        }
        if not all(
            np.isfinite(e) and e <= UNIT_TOLERANCE for e in errors.values()
        ):
            raise RuntimeError(
                f"{target}: the {rule} apparel rule misses by {errors}"
            )
        if rule == "ten_codes" and dollars[~late].any():
            raise RuntimeError(
                f"{target}: the ten codes add dollars before 2021Q2"
            )
        out[rule] = {
            "largest_unit_error_dollars": errors,
            "units_with_added_clothing": int((dollars != 0).sum()),
            "units": len(base),
        }
    return out


def grocery_allocation_check(item_checks: dict) -> dict:
    """The loader's largest unit gap between UCC 790240 and 80 percent of
    UCC 790210 on the files from 2023Q2 that still carry 790240.

    FMLI's food at home on those files sums 790240 and 190904, so the main
    run's food rule, which starts at 2024Q2, covers them only if 790240 is
    80 percent of 790210 for every unit; ``load_detailed_items`` stops
    beyond ``REPRODUCTION_TOLERANCE``.
    """
    quarters = sorted(
        q
        for q in item_checks
        if q >= GROCERY_QUESTION_START and vintage(*q) == "B"
    )
    if tuple(quarters) != GROCERY_QUARTERS:
        raise RuntimeError(
            f"the grocery check covers {quarters}, not {GROCERY_QUARTERS}"
        )
    gaps = [item_checks[q]["grocery_allocation_gap_dollars"] for q in quarters]
    if any(gap is None for gap in gaps):
        raise RuntimeError("a 2023Q2-2024Q1 file lacks the grocery check")
    return {
        "quarters": [f"{y}Q{q}" for y, q in quarters],
        "units": sum(item_checks[q]["units"] for q in quarters),
        "largest_unit_gap_dollars": max(gaps),
        "tolerance_dollars": REPRODUCTION_TOLERANCE,
    }


#: The groups of ``CUTENURE`` codes the code-42 counts report: owners
#: (1-3) and renters (4), rent-free units (5) and student housing (6).
CODE_42_GROUPS = {
    "owners_and_renters": (*OWNER_CODES, 4),
    "rent_free": (5,),
    "student_housing": (6,),
}
#: What the receipt's ``utility_code_42_counts`` counts.
CODE_42_NOTE = (
    "Unweighted counts over the quarters listed, with or without children: "
    "FMLI unit-quarters by CUTENURE group, whether or not they hold a "
    "utility record, and MTBI utility records (the UTILITY_LEAVES UCCs, "
    "telephone aside); a record's code is its utility-section WHATPROP, so "
    "code 40 ('Rented sample unit') excludes property numbers that name the "
    "current home"
)


def code_42_counts(fmli: pd.DataFrame, records: pd.DataFrame) -> dict:
    """One quarter's unweighted counts behind the rent-free code-42
    assumption, from its FMLI units and its
    :func:`~spm_calculator.ce_detailed_items.load_detailed_items` records.

    Utility records are the records of :data:`UTILITY_LEAVES`, which
    leave telephone out. A record's code is its ``whatprop``, the
    utility section's ``WHATPROP`` code, so code 40 stays apart from a
    property number that names the unit's current home. Unit-quarters
    count whether or not they hold a utility record.

    Raises:
        RuntimeError: If a unit's ``CUTENURE`` falls in no group of
            :data:`CODE_42_GROUPS`, a ``NEWID`` in ``fmli`` or ``records``
            is not a whole number under 2**53 in absolute value as
            :func:`~spm_calculator.ce_detailed_items.whole_ids` reads it
            (text as written; so a record of unit 1 can't meet unit 1.5),
            a ``NEWID`` repeats, a record names a unit not in ``fmli``, or
            code 42 and the rented-vacation class disagree on a record.
    """
    tenure = pd.to_numeric(fmli["CUTENURE"], errors="coerce").to_numpy()
    groups = {
        name: np.isin(tenure, codes) for name, codes in CODE_42_GROUPS.items()
    }
    if (np.sum(list(groups.values()), axis=0) != 1).any():
        raise RuntimeError(
            f"CUTENURE codes outside {CODE_42_GROUPS} in the code-42 counts"
        )
    groups = {"all": np.ones(len(fmli), dtype=bool), **groups}

    def ids(frame: pd.DataFrame, side: str) -> np.ndarray:
        what = f"{side} NEWIDs in the code-42 counts"
        return whole_ids(frame["NEWID"], what, RuntimeError)

    units = pd.Index(ids(fmli, "FMLI"))
    if not units.is_unique:
        raise RuntimeError("NEWID repeats in the code-42 counts")
    row = units.get_indexer(ids(records, "record"))
    if (row < 0).any():
        raise RuntimeError("records name units not in the code-42 counts")
    code = records["whatprop"].to_numpy()
    rented_vacation = records["expn_class"].to_numpy() == EXPN_CLASSES.index(
        "rented_vacation"
    )
    if not np.array_equal(code == 42, rented_vacation):
        raise RuntimeError("code 42 and the rented-vacation class disagree")
    utility = records["leaf"].isin(UTILITY_LEAVES).to_numpy()

    def units_with(use: np.ndarray) -> np.ndarray:
        return np.bincount(row[use], minlength=len(units)) > 0

    has_utility = units_with(utility)
    has = {c: units_with(utility & (code == c)) for c in (40, 42, 43)}
    coded_42 = utility & (code == 42)
    rent_free_42 = groups["rent_free"] & has[42]
    return {
        "unit_quarters": {g: int(m.sum()) for g, m in groups.items()},
        "unit_quarters_with_utility_records": {
            g: int((m & has_utility).sum()) for g, m in groups.items()
        },
        "utility_records_coded_42": {
            g: int((coded_42 & m[row]).sum()) for g, m in groups.items()
        },
        "unit_quarters_with_a_utility_record_coded_42": {
            g: int((m & has[42]).sum()) for g, m in groups.items()
        },
        "rent_free_unit_quarters_with_a_utility_record_coded_42": {
            "no_utility_coded_43_or_40": int(
                (rent_free_42 & ~has[43] & ~has[40]).sum()
            ),
            "a_utility_coded_43": int((rent_free_42 & has[43]).sum()),
            "a_utility_coded_40": int((rent_free_42 & has[40]).sum()),
            "utilities_coded_43_and_40": int(
                (rent_free_42 & has[43] & has[40]).sum()
            ),
        },
    }


def code_42_record(counts: dict) -> dict:
    """:func:`code_42_counts` summed over the quarters ``counts`` keys by
    (year, quarter), for the receipt's ``utility_code_42_counts``."""
    quarters = sorted(counts)

    def total(parts: list):
        if isinstance(parts[0], dict):
            return {key: total([p[key] for p in parts]) for key in parts[0]}
        return sum(parts)

    return {
        "note": CODE_42_NOTE,
        "quarters": [f"{y}Q{q}" for y, q in quarters],
        "cutenure_groups": {g: list(c) for g, c in CODE_42_GROUPS.items()},
        "utility_leaves": list(UTILITY_LEAVES),
        **total([counts[q] for q in quarters]),
    }


def all_rules_off_check(anchor: dict, broad: dict, target: int) -> float:
    """The largest relative difference, over :data:`STAGES`, each
    implicate's thresholds and tenures, between the item-level path with
    every rule off on the package's sample (``anchor``) and the broad
    ``fcsuti`` run (``broad``), both :func:`compact_record` results.

    The cumulative path's first stage is measured against the broad run,
    which a different code path builds, so any drift between the two paths
    would land in that stage's effect.

    Raises:
        RuntimeError: Beyond :data:`ALL_OFF_TOLERANCE`.
    """
    what = f"{target} item-level path with every rule off"
    draws = [record["with_in_kind_by_implicate"] for record in (anchor, broad)]
    if len(draws[0]) != len(draws[1]):
        raise RuntimeError(f"{what}: implicate counts differ")
    pairs = [(anchor[s], broad[s], s) for s in STAGES] + [
        (ours, theirs, f"implicate {m}")
        for m, (ours, theirs) in enumerate(zip(*draws))
    ]
    return max(
        largest_difference(
            ours, theirs, f"{what} at {stage}", ALL_OFF_TOLERANCE
        )
        for ours, theirs, stage in pairs
    )


#: UCCs that FMLI's vacation utility memos (``UTILOWN``, ``UTILRNT``) leave
#: out and the item-level vacation rule removes: 250913 for owners, whose
#: owned-vacation utilities leave, and 250914 for every unit.
VACATION_FUELS = (250913, 250914)


_UNIT_KEYS = ["ce_year", "ce_quarter", "NEWID"]


def unit_index(frame: pd.DataFrame) -> pd.MultiIndex:
    return pd.MultiIndex.from_arrays(
        [frame[c].to_numpy(dtype=np.int64) for c in _UNIT_KEYS]
    )


def records_tagged_unlike(
    base: pd.DataFrame, records: pd.DataFrame, steps: ItemSteps
) -> int:
    """How many of a window's records ``steps`` tags unlike the main run's
    rules: kept by one and removed by the other, or removed for another
    reason. Every unit in ``base`` counts, with or without children."""
    cutenure = pd.to_numeric(base["CUTENURE"], errors="coerce").to_numpy(
        dtype=float
    )[unit_index(base).get_indexer(unit_index(records))]
    return int(
        (
            tag_records(records, cutenure, steps)
            != tag_records(records, cutenure, MAIN_STEPS)
        ).sum()
    )


def unit_sums(
    records: pd.DataFrame, use: np.ndarray, index: pd.MultiIndex
) -> np.ndarray:
    """Each unit's dollars over the records ``use`` selects."""
    sums = (
        pd.Series(
            records["amount"].to_numpy(dtype=float)[use],
            index=unit_index(records.loc[use]),
        )
        .groupby(level=[0, 1, 2])
        .sum()
    )
    return sums.reindex(index, fill_value=0.0).to_numpy(dtype=float)


def summary_residuals(
    base: pd.DataFrame, records: pd.DataFrame, index: pd.MultiIndex
) -> dict[str, np.ndarray]:
    """Each unit's total absolute residual over a component's
    :data:`RESIDUAL_SUMMARIES`, in quarterly dollars: FMLI's summary less
    the unit's records for it."""
    leaf = records["leaf"].astype(str).to_numpy()
    ucc = records["UCC"].to_numpy()
    out = {}
    for piece, summaries in RESIDUAL_SUMMARIES.items():
        total = np.zeros(len(index))
        for name in summaries:
            use = np.isin(ucc, MEMOS[name]) if name in MEMOS else leaf == name
            pq, cq = pair(name)
            fmli = pd.Series(
                (
                    pd.to_numeric(base[pq], errors="coerce").fillna(0.0)
                    + pd.to_numeric(base[cq], errors="coerce").fillna(0.0)
                ).to_numpy(dtype=float),
                index=unit_index(base),
            )
            total += np.abs(
                fmli.reindex(index).to_numpy() - unit_sums(records, use, index)
            )
        out[piece] = total
    return out


def written_stage_check(
    stage: pd.DataFrame,
    written: pd.DataFrame,
    base: pd.DataFrame,
    records: pd.DataFrame,
    target: int,
) -> dict:
    """Largest unit gaps between the item-level path's
    written-definition-plus-home-equity stage and ``fcsuti_bls_definition``.

    ``stage`` and ``written`` are the two runs' expenditures, both on the
    package's sample with BLS's FCSUti index, so each unit keeps its price
    factor and scale. Each unit's shelter, food, clothing, telephone and
    home internet must match, and its utilities must differ by its records
    for :data:`VACATION_FUELS`: UCC 250913 for owners (``CUTENURE`` 1-3) and
    250914 for every unit. Each component may also differ by the unit's own
    reproduction residuals over its :data:`RESIDUAL_SUMMARIES`, read from
    ``base`` (raw FMLI rows) and ``records`` (:func:`summary_residuals`) and
    annualized and scaled like the unit's threshold, plus
    :data:`UNIT_TOLERANCE`.

    Raises:
        RuntimeError: If the samples differ, or a unit's gap exceeds its
            bound.
    """
    index = unit_index(stage)
    if not index.equals(unit_index(written)):
        raise RuntimeError(
            f"{target}: the written-definition stage changed the sample"
        )
    ucc = records["UCC"].to_numpy()
    owner = pd.to_numeric(stage["CUTENURE"]).isin(OWNER_CODES).to_numpy()
    owned, rented = (
        unit_sums(records, ucc == code, index) for code in VACATION_FUELS
    )
    factor = (
        4.0
        * written["inflation_factor"].to_numpy(dtype=float)
        * (REFERENCE_RAW_SCALE / written["equiv_scale"]).to_numpy(dtype=float)
    )
    expected = {
        "shelter": np.zeros(len(stage)),
        "food": np.zeros(len(stage)),
        **{piece: np.zeros(len(stage)) for piece in UNMOVED_COMPONENTS},
        "utilities": (np.where(owner, owned, 0.0) + rented) * factor,
    }
    ours, theirs = unit_components(stage), unit_components(written)
    gaps = {
        piece: np.abs(
            (theirs[piece] - ours[piece]).to_numpy() - expected[piece]
        )
        for piece in expected
    }
    residuals = summary_residuals(base, records, index)
    bounds = {
        piece: UNIT_TOLERANCE + residuals[piece] * factor for piece in expected
    }
    errors = {piece: float(gaps[piece].max(initial=0.0)) for piece in gaps}
    excess = {
        piece: float((gaps[piece] - bounds[piece]).max(initial=-np.inf))
        for piece in gaps
    }
    if not all(np.isfinite(e) for e in errors.values()) or any(
        e > 0 for e in excess.values()
    ):
        raise RuntimeError(
            f"{target}: the written-definition stage differs from "
            f"fcsuti_bls_definition beyond UCCs 250913 and 250914 and the "
            f"reproduction residuals: largest gaps {errors}, largest excess "
            f"over each unit's bound {excess}"
        )
    return {
        "largest_unit_error_dollars": errors,
        "largest_unit_excess_over_bound_dollars": excess,
        "tolerance_dollars": UNIT_TOLERANCE,
        "reproduction_tolerance_dollars": REPRODUCTION_TOLERANCE,
        "residual_summaries": {
            piece: list(names) for piece, names in RESIDUAL_SUMMARIES.items()
        },
        "largest_unit_residual_dollars": {
            piece: float(values.max(initial=0.0))
            for piece, values in residuals.items()
        },
        "units": len(stage),
        "units_with_250913_removed": int(((owned != 0) & owner).sum()),
        "units_with_250914_removed": int((rented != 0).sum()),
    }


def gap_record(
    band: BandComponents, bls: BandComponents, published: dict
) -> dict:
    """Each term's part of the level gap, in percent of BLS's threshold,
    under each accounting."""
    out = {}
    for accounting in ACCOUNTINGS:
        out[accounting] = {}
        for tenure in TENURES:
            terms = level_gap(band, bls, tenure, accounting)
            percent = {
                c: 100 * v / published[tenure] for c, v in terms.items()
            }
            out[accounting][tenure] = {
                "terms": percent,
                "imputed": sum(percent[c] for c in IMPUTED),
                "total": sum(percent.values()),
            }
    return out


def share_record(
    base: BandComponents,
    target: BandComponents,
    tenure: str,
    price_ratio: float,
    accounting: str,
) -> dict:
    """The imputed terms' dollars and share of growth beyond CPI-U."""
    return {
        "imputed_share_of_growth_beyond_cpi_u_percent": 100
        * imputed_share_beyond_inflation(
            base, target, tenure, price_ratio, accounting
        ),
        "imputed_term_dollars": {
            str(BASE_YEAR): base.imputed_term(tenure, accounting),
            str(TARGET_YEAR): target.imputed_term(tenure, accounting),
        },
    }


def with_home_internet(window: pd.DataFrame, target: int, cpi: dict):
    """The replication with home internet, as scripts/replicate_ce_inkind.py
    builds it."""
    return add_home_internet(
        prepare_out_of_pocket(
            window, target, youth_policy="exclude_unresolved", cpi_series=cpi
        ),
        cpi,
    )


def internet_record(
    band: BandComponents,
    bls: BandComponents,
    thresholds: dict,
    published: dict,
) -> dict:
    """Our home internet term beside BLS's, under each accounting.

    Ours is over our thresholds with home internet and benefits, BLS's over
    its published thresholds; both bands include in-kind benefits. Under
    Other separate, each internet term also carries the band's mean
    broadband less the tenure's own, as
    :meth:`~spm_calculator.ce_bls_shares.BandComponents.threshold_terms`
    gives it.
    """
    out = {}
    for accounting in ACCOUNTINGS:
        out[accounting] = {}
        for tenure in TENURES:
            ours = band.threshold_terms(tenure, accounting)["internet"]
            theirs = bls.threshold_terms(tenure, accounting)["internet"]
            out[accounting][tenure] = {
                "ours_dollars": ours,
                "bls_dollars": theirs,
                "ours_percent_of_threshold": 100 * ours / thresholds[tenure],
                "bls_percent_of_threshold": 100 * theirs / published[tenure],
            }
    return out


def with_home_internet_item_level(
    frame: pd.DataFrame,
    target: int,
    cpi: dict,
    steps: ItemSteps,
    policy: ItemSamplePolicy,
):
    """The item-level replication with home internet, on the item-level
    sample ``policy`` selects."""
    return add_home_internet(
        prepare_item_out_of_pocket(
            frame, target, policy=policy, item_steps=steps, cpi_series=cpi
        ),
        cpi,
    )


def compact_record(prepared, target: int, imputation, implicates: int):
    """A run's thresholds at :data:`STAGES`; with in-kind benefits, the
    mean over implicates."""
    by_implicate = []
    for implicate in range(implicates):
        frame, _ = add_in_kind(
            prepared.expenditures, imputation.for_target(implicate, target)
        )
        by_implicate.append(
            estimate_thresholds(frame, prepared.median_share)[0]
        )
    return {
        "without_home_internet": prepared.result["without_home_internet"][
            "thresholds"
        ],
        "without_in_kind": prepared.result["thresholds"],
        "with_in_kind": {
            t: float(np.mean([r[t] for r in by_implicate])) for t in TENURES
        },
        "with_in_kind_by_implicate": by_implicate,
        "band_rows": prepared.result["estimation"]["band_rows"],
    }


def effect_percent(after: dict, before: dict) -> dict:
    """``after``'s thresholds over ``before``'s, less one, in percent, by
    stage and tenure."""
    return {
        stage: {
            t: 100 * (after[stage][t] / before[stage][t] - 1) for t in TENURES
        }
        for stage in STAGES
    }


def year_record(
    prepared,
    target: int,
    imputation,
    implicates: int,
    bls: BandComponents,
    published: dict,
    expected: dict | None,
    item_level: bool = False,
) -> tuple[dict, BandComponents, list[BandComponents]]:
    without_internet = prepared.result["without_home_internet"]["thresholds"]
    without_thresholds = prepared.result["thresholds"]
    without = band_components(prepared.expenditures, prepared.median_share)
    largest_difference(
        {t: without.threshold(t) for t in TENURES},
        without_thresholds,
        f"{target} components without the stage",
        COMPONENT_TOLERANCE,
    )
    if expected is not None and (
        without_thresholds != expected["without"]
        or without_internet != expected["without_home_internet"]
    ):
        raise RuntimeError(f"{target}: out-of-pocket run != receipt")
    bands, thresholds, pieces, items = [], [], [], []
    from_receipt = 0.0
    for implicate in range(implicates):
        frame, _ = add_in_kind(
            prepared.expenditures, imputation.for_target(implicate, target)
        )
        estimated, _ = estimate_thresholds(frame, prepared.median_share)
        band = band_components(frame, prepared.median_share)
        largest_difference(
            {t: band.threshold(t) for t in TENURES},
            estimated,
            f"{target} implicate {implicate} components",
            COMPONENT_TOLERANCE,
        )
        if expected is not None:
            from_receipt = max(
                from_receipt,
                largest_difference(
                    estimated,
                    expected["with"][implicate],
                    f"{target} implicate {implicate} against the receipt",
                    REPLICATION_TOLERANCE,
                ),
            )
        bands.append(band)
        thresholds.append(estimated)
        pieces.append(band_definition_pieces(frame))
        if item_level:
            items.append(band_item_pieces(frame))
    mean = mean_components(bands)
    mean_thresholds = {t: mean.threshold(t) for t in TENURES}
    mean_pieces = {
        group: {
            piece: float(np.mean([p[group][piece] for p in pieces]))
            for piece in pieces[0][group]
        }
        for group in pieces[0]
    }
    record = {
        # Out-of-pocket spending alone; home internet is the next stage.
        "without_home_internet": {
            "thresholds": without_internet,
            "gap_percent": {
                t: 100 * (without_internet[t] / published[t] - 1)
                for t in TENURES
            },
        },
        "without_in_kind": {
            "thresholds": without_thresholds,
            "gap_percent": {
                t: 100 * (without_thresholds[t] / published[t] - 1)
                for t in TENURES
            },
            "band": without.to_dict(),
            "band_rows": prepared.result["estimation"]["band_rows"],
        },
        "with_in_kind": {
            "thresholds": mean_thresholds,
            "thresholds_by_implicate": thresholds,
            "between_implicate_sd": {
                t: spread([r[t] for r in thresholds]) for t in TENURES
            },
            "gap_percent": {
                t: 100 * (mean_thresholds[t] / published[t] - 1)
                for t in TENURES
            },
            "band": mean.to_dict(),
            "imputed_total": mean.imputed_total,
            "imputed_total_by_implicate": [b.imputed_total for b in bands],
            "rental_assistance_per_renter_by_implicate": [
                b.by_tenure["renter"]["rental_assistance"] for b in bands
            ],
            "school_lunch_by_implicate": [b.pooled["nslp"] for b in bands],
            "band_pieces": mean_pieces,
        },
        "level_gap_percent_of_bls": gap_record(mean, bls, published),
        "home_internet": internet_record(
            mean, bls, mean_thresholds, published
        ),
        "shelter_excess_dollars": {
            t: mean.by_tenure[t]["shelter"] - bls.by_tenure[t]["shelter"]
            for t in TENURES
        },
        "largest_relative_difference_from_receipt": from_receipt,
    }
    if item_level:
        record["with_in_kind"]["band_item_pieces"] = {
            group: {
                piece: float(np.mean([p[group][piece] for p in items]))
                for piece in items[0][group]
            }
            for group in items[0]
        }
    return record, without, bands


def growth_record(
    without: dict[int, BandComponents],
    bands: dict[int, list[BandComponents]],
    bls: dict[int, BandComponents],
    price_ratio: float,
) -> dict:
    """2022-2025 growth of the imputed amounts and of the thresholds."""
    base_mean = mean_components(bands[BASE_YEAR])
    target_mean = mean_components(bands[TARGET_YEAR])
    a0, b0 = without[BASE_YEAR], without[TARGET_YEAR]
    pairs = list(zip(bands[BASE_YEAR], bands[TARGET_YEAR]))
    a_bls, b_bls = bls[BASE_YEAR], bls[TARGET_YEAR]
    by_tenure = {}
    for tenure in TENURES:
        growth_without = growth_percent(
            a0.threshold(tenure), b0.threshold(tenure)
        )
        growth_with = growth_percent(
            base_mean.threshold(tenure), target_mean.threshold(tenure)
        )
        change = growth_with - growth_without
        change_by_implicate = [
            growth_percent(a.threshold(tenure), b.threshold(tenure))
            - growth_without
            for a, b in pairs
        ]
        band_fixed = band_fixed_growth_effect(base_mean, target_mean, tenure)
        without_imputed = growth_without_imputed(
            base_mean, target_mean, tenure
        )
        bls_growth = growth_percent(
            a_bls.threshold(tenure), b_bls.threshold(tenure)
        )
        by_tenure[tenure] = {
            "growth_without_stage": growth_without,
            "growth_with_stage": growth_with,
            "stage_change_points": change,
            "stage_change_between_implicate_sd": spread(change_by_implicate),
            "stage_change_by_implicate": change_by_implicate,
            "growth_less_bls_points": growth_with - bls_growth,
            "other_spread": {
                "band_fixed_effect_points": band_fixed,
                "band_fixed_effect_between_implicate_sd": spread(
                    [band_fixed_growth_effect(a, b, tenure) for a, b in pairs]
                ),
                "rank_shift_points": change - band_fixed,
                "growth_without_imputed_terms": without_imputed,
                "growth_without_imputed_terms_by_implicate": [
                    growth_without_imputed(a, b, tenure) for a, b in pairs
                ],
                "growth_without_imputed_terms_less_bls_points": without_imputed
                - growth_without_imputed(a_bls, b_bls, tenure),
                **share_record(
                    base_mean, target_mean, tenure, price_ratio, "other_spread"
                ),
            },
            "other_separate": share_record(
                base_mean, target_mean, tenure, price_ratio, "other_separate"
            ),
        }
    return {
        "imputed_total": {
            str(BASE_YEAR): base_mean.imputed_total,
            str(TARGET_YEAR): target_mean.imputed_total,
            "rise": target_mean.imputed_total - base_mean.imputed_total,
            "rise_by_implicate": [
                b.imputed_total - a.imputed_total for a, b in pairs
            ],
        },
        "rental_assistance_per_renter": {
            str(BASE_YEAR): base_mean.by_tenure["renter"]["rental_assistance"],
            str(TARGET_YEAR): target_mean.by_tenure["renter"][
                "rental_assistance"
            ],
            "rise": target_mean.by_tenure["renter"]["rental_assistance"]
            - base_mean.by_tenure["renter"]["rental_assistance"],
        },
        "school_lunch": {
            str(BASE_YEAR): base_mean.pooled["nslp"],
            str(TARGET_YEAR): target_mean.pooled["nslp"],
            "rise": target_mean.pooled["nslp"] - base_mean.pooled["nslp"],
        },
        "by_tenure": by_tenure,
    }


def bls_growth_record(
    bls: dict[int, BandComponents], price_ratio: float
) -> dict:
    a, b = bls[BASE_YEAR], bls[TARGET_YEAR]
    return {
        "imputed_total": {
            str(BASE_YEAR): a.imputed_total,
            str(TARGET_YEAR): b.imputed_total,
            "rise": b.imputed_total - a.imputed_total,
        },
        "rental_assistance_per_renter": {
            str(BASE_YEAR): a.by_tenure["renter"]["rental_assistance"],
            str(TARGET_YEAR): b.by_tenure["renter"]["rental_assistance"],
            "rise": b.by_tenure["renter"]["rental_assistance"]
            - a.by_tenure["renter"]["rental_assistance"],
        },
        "school_lunch": {
            str(BASE_YEAR): a.pooled["nslp"],
            str(TARGET_YEAR): b.pooled["nslp"],
            "rise": b.pooled["nslp"] - a.pooled["nslp"],
        },
        "by_tenure": {
            t: {
                "growth": growth_percent(a.threshold(t), b.threshold(t)),
                "other_spread": {
                    "band_fixed_effect_points": band_fixed_growth_effect(
                        a, b, t
                    ),
                    "growth_without_imputed_terms": growth_without_imputed(
                        a, b, t
                    ),
                    **share_record(a, b, t, price_ratio, "other_spread"),
                },
                "other_separate": share_record(
                    a, b, t, price_ratio, "other_separate"
                ),
            }
            for t in TENURES
        },
    }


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
    parser.add_argument("--receipt", type=Path, default=RECEIPT)
    args = parser.parse_args()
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
    price_ratio = float(cpi_series[CPI_U][TARGET_YEAR]) / float(
        cpi_series[CPI_U][BASE_YEAR]
    )
    replication = json.loads(REPLICATION_RECEIPT.read_text())

    shares = read_threshold_shares(WORKBOOK)
    published = {t: get_published_thresholds(t) for t in TARGETS}
    bls, bls_checks = {}, {}
    for target in TARGETS:
        bls[target], bls_checks[target] = bls_band_components(
            shares[target], published[target], get_tenure_shares(target)
        )
        if (
            published[target]
            != replication["results"][str(target)]["published"]
        ):
            raise RuntimeError(f"{target}: published thresholds changed")

    quarters = sorted({q for t in TARGETS for q in bls_quarter_window(t)})
    wanted = KEEP | IN_KIND_COLUMNS | set(DEFINITION_COLUMNS)
    raw, home_equity, mtbi_checks, bundles = {}, {}, {}, {}
    # The item-level runs' inputs, kept apart from ``raw``, which the
    # imputation reads.
    item_records, item_checks, item_inputs, role_checks = {}, {}, {}, {}
    code_42 = {}
    for quarter in quarters:
        frame = load_ce_quarter(
            *quarter, cache_dir=args.ce_cache, allow_download=False
        )
        source = frame.attrs["source"]
        bundle = Path(source["bundle_path"])
        bundles.setdefault(
            bundle.name, {"sha256": sha256(bundle), "url": source["url"]}
        )
        missing = sorted(set(DEFINITION_COLUMNS) - set(frame.columns))
        if missing:
            raise RuntimeError(f"{quarter}: FMLI lacks {missing}")
        raw[quarter] = frame[[c for c in frame.columns if c in wanted]].copy()
        raw[quarter][INTERNET_COLUMN] = read_internet_costs(frame)
        raw[quarter].attrs = {}
        # The imputation reads ``raw``; only the windows carry these.
        home_equity[quarter], mtbi_checks[quarter] = read_home_equity(frame)
        item_records[quarter], item_checks[quarter] = load_detailed_items(
            frame
        )
        code_42[quarter] = code_42_counts(frame, item_records[quarter])
        roles, role_checks[quarter] = load_member_roles(frame)
        item_inputs[quarter] = pd.concat(
            [
                frame[
                    [
                        c
                        for c in ITEM_FRAME_COLUMNS
                        if c in frame and c not in raw[quarter]
                    ]
                ].copy(),
                roles,
            ],
            axis=1,
        )
        item_inputs[quarter].attrs = {}
    if bundles != replication["ce_bundles"]:
        raise RuntimeError("the CE bundles differ from the receipt's")
    print(f"Loaded {len(raw)} CE quarters", flush=True)
    grocery_check = grocery_allocation_check(item_checks)
    fmli = pd.concat(raw.values(), ignore_index=True)
    units = load_ce_unit_inputs(quarters, cache_dir=args.ce_cache)
    ce_units = ce_unit_covariates(fmli, units)
    reference_years = sorted(
        int(y) for y in ce_units["reference_year"].unique()
    )
    donors, _ = load_household_donors(
        [year + 1 for year in reference_years], args.cps_cache
    )
    config = InKindConfig(implicates=args.implicates)
    imputation = impute_in_kind(ce_units, donors, config)
    print(f"Imputed in {time.time() - started:.0f}s", flush=True)

    keep = KEEP | set(DEFINITION_COLUMNS) | set(HOME_EQUITY_INPUTS)
    keep_items = keep | set(ITEM_FRAME_COLUMNS) | set(ROLE_COLUMNS)

    def window(target: int, definition: bool) -> pd.DataFrame:
        frame = pd.concat(
            [
                pd.concat([raw[q], home_equity[q]], axis=1)
                for q in bls_quarter_window(target)
            ],
            ignore_index=True,
        )
        frame = frame[[c for c in frame.columns if c in keep]]
        return apply_bls_paper_definition(frame) if definition else frame

    def item_base(target: int) -> pd.DataFrame:
        frame = pd.concat(
            [
                pd.concat([raw[q], home_equity[q], item_inputs[q]], axis=1)
                for q in bls_quarter_window(target)
            ],
            ignore_index=True,
        )
        return frame[[c for c in frame.columns if c in keep_items]]

    def expected_for(run: str, target: int) -> dict | None:
        result = replication["results"][str(target)]
        if run == "package":
            return {
                "without_home_internet": result["without_home_internet"],
                "without": result["without_in_kind"],
                "with": result["with_in_kind_by_implicate"],
            }
        if run == "fcsuti":
            deflated = result["fcsuti_deflated"]
            return {
                "without_home_internet": deflated["without_home_internet"],
                "without": deflated["without_in_kind"],
                "with": deflated["with_in_kind_by_implicate"],
            }
        return None

    runs = {}
    for run, (deflator, definition) in RUNS.items():
        years, without_bands, implicate_bands = {}, {}, {}
        for target in TARGETS:
            (
                years[str(target)],
                without_bands[target],
                implicate_bands[target],
            ) = year_record(
                with_home_internet(
                    window(target, definition), target, deflators[deflator]
                ),
                target,
                imputation,
                config.implicates,
                bls[target],
                published[target],
                expected_for(run, target),
            )
        runs[run] = {
            "deflator": deflator,
            "bls_written_definitions": definition,
            "years": years,
            "growth_2022_2025": growth_record(
                without_bands, implicate_bands, bls, price_ratio
            ),
        }
        print(f"Finished {run} at {time.time() - started:.0f}s", flush=True)

    fcsuti = deflators["fcsuti"]
    item_runs = {
        run: {"years": {}, "without": {}, "bands": {}} for run in ITEM_RUNS
    }
    leave_one_out = {
        name: {
            "item_steps": steps.to_dict(),
            "sample_policy": policy.to_dict(),
            "years": {},
        }
        for name, (steps, policy) in LEAVE_ONE_OUT.items()
    }
    cumulative = {
        "order": list(CUMULATIVE_ORDER),
        "stages": {
            "broad": "the fcsuti run",
            **{
                name: {
                    "item_steps": steps.to_dict(),
                    "sample_policy": policy.to_dict(),
                }
                for name, (steps, policy) in CUMULATIVE.items()
            },
        },
        "years": {},
    }
    definition_apparel = {
        name: {"apparel": rule, "years": {}}
        for name, rule in DEFINITION_APPAREL.items()
    }
    apparel_checks = {}
    item_checks_by_year, cumulative_gate = {}, {}
    all_off_gap, written_checks = {}, {}
    for target in TARGETS:
        window_quarters = bls_quarter_window(target)
        base = item_base(target)
        records = window_records(item_records, window_quarters)
        main_frame = build_detailed_items(base, records, MAIN_STEPS)
        prepared = {}
        for run, (deflator, steps, policy) in ITEM_RUNS.items():
            prepared[run] = with_home_internet_item_level(
                main_frame
                if steps == MAIN_STEPS
                else build_detailed_items(base, records, steps),
                target,
                deflators[deflator],
                steps,
                policy,
            )
            entry = item_runs[run]
            (
                entry["years"][str(target)],
                entry["without"][target],
                entry["bands"][target],
            ) = year_record(
                prepared[run],
                target,
                imputation,
                config.implicates,
                bls[target],
                published[target],
                None,
                item_level=True,
            )
        main = compact_record(
            prepared[MAIN_RUN],
            target,
            imputation,
            config.implicates,
        )
        apparel_runs = {"fmli": prepared[MAIN_RUN].expenditures}
        for name, (steps, policy) in LEAVE_ONE_OUT.items():
            prepared_variant = with_home_internet_item_level(
                build_detailed_items(base, records, steps),
                target,
                fcsuti,
                steps,
                policy,
            )
            if name in DEFINITION_APPAREL:
                apparel_runs[steps.apparel] = prepared_variant.expenditures
            variant = compact_record(
                prepared_variant,
                target,
                imputation,
                config.implicates,
            )
            del prepared_variant
            leave_one_out[name]["years"][str(target)] = {
                **variant,
                "main_effect_percent": effect_percent(main, variant),
            }
            if name in COUNTED_VARIANTS:
                leave_one_out[name]["years"][str(target)][
                    "records_tagged_unlike_main"
                ] = records_tagged_unlike(base, records, steps)
        apparel_checks[str(target)] = {
            MAIN_RUN: apparel_rule_check(apparel_runs, records, target)
        }
        del apparel_runs
        definition_window = window(target, True)
        definition_runs = {
            rule: with_home_internet(
                add_apparel(definition_window, records, rule), target, fcsuti
            )
            for rule in ("fmli", *DEFINITION_APPAREL.values())
        }
        apparel_checks[str(target)][DEFINITION_RUN] = apparel_rule_check(
            {rule: r.expenditures for rule, r in definition_runs.items()},
            records,
            target,
        )
        definition_records = {
            rule: compact_record(
                prepared_run, target, imputation, config.implicates
            )
            for rule, prepared_run in definition_runs.items()
        }
        del definition_window, definition_runs
        as_run = runs[DEFINITION_RUN]["years"][str(target)]
        if any(
            definition_records["fmli"][stage] != as_run[stage]["thresholds"]
            for stage in ("without_home_internet", "without_in_kind")
        ):
            raise RuntimeError(
                f"{target}: the apparel comparison misses {DEFINITION_RUN}"
            )
        largest_difference(
            definition_records["fmli"]["with_in_kind"],
            as_run["with_in_kind"]["thresholds"],
            f"{target} apparel comparison against {DEFINITION_RUN}",
            COMPONENT_TOLERANCE,
        )
        for name, rule in DEFINITION_APPAREL.items():
            definition_apparel[name]["years"][str(target)] = {
                **definition_records[rule],
                "run_effect_percent": effect_percent(
                    definition_records["fmli"], definition_records[rule]
                ),
            }
        previous = compact_record(
            with_home_internet(window(target, False), target, fcsuti),
            target,
            imputation,
            config.implicates,
        )
        off = ItemSteps.all_off()
        all_off_gap[str(target)] = all_rules_off_check(
            compact_record(
                with_home_internet_item_level(
                    build_detailed_items(base, records, off),
                    target,
                    fcsuti,
                    off,
                    ItemSamplePolicy.package(),
                ),
                target,
                imputation,
                config.implicates,
            ),
            previous,
            target,
        )
        stages = {"broad": previous}
        for name, (steps, policy) in CUMULATIVE.items():
            prepared_stage = with_home_internet_item_level(
                build_detailed_items(base, records, steps),
                target,
                fcsuti,
                steps,
                policy,
            )
            if name == "home_equity":
                written_checks[str(target)] = written_stage_check(
                    prepared_stage.expenditures,
                    with_home_internet(
                        window(target, True), target, fcsuti
                    ).expenditures,
                    base,
                    records,
                    target,
                )
            stage = compact_record(
                prepared_stage, target, imputation, config.implicates
            )
            del prepared_stage
            stages[name] = {
                **stage,
                "effect_percent": effect_percent(stage, previous),
            }
            previous = stage
        if any(previous[s] != main[s] for s in STAGES):
            raise RuntimeError(
                f"{target}: the cumulative path misses the main run"
            )
        cumulative["years"][str(target)] = stages
        written = runs["fcsuti_bls_definition"]["years"][str(target)]
        cumulative_gate[str(target)] = {
            stage: {
                t: 100
                * (
                    stages["home_equity"][stage][t]
                    / written[stage]["thresholds"][t]
                    - 1
                )
                for t in TENURES
            }
            for stage in STAGES
        }
        item_checks_by_year[str(target)] = {
            **item_definition_check(base, records, target, fcsuti),
            "mtbi_items": item_load_record(
                [item_checks[q] for q in window_quarters]
            ),
            "member_roles": {
                key: sum(role_checks[q][key] for q in window_quarters)
                for key in role_checks[window_quarters[0]]
            },
        }
        del base, records, main_frame, prepared
        print(
            f"Finished item-level {target} at {time.time() - started:.0f}s",
            flush=True,
        )
    for run, (deflator, steps, policy) in ITEM_RUNS.items():
        entry = item_runs[run]
        runs[run] = {
            "deflator": deflator,
            "item_level": True,
            "item_steps": steps.to_dict(),
            "sample_policy": policy.to_dict(),
            "years": entry["years"],
            "growth_2022_2025": growth_record(
                entry["without"], entry["bands"], bls, price_ratio
            ),
        }
    ranking = sorted(
        LEAVE_ONE_OUT,
        key=lambda name: (
            -float(
                np.mean(
                    [
                        abs(record["main_effect_percent"]["with_in_kind"][t])
                        for record in leave_one_out[name]["years"].values()
                        for t in TENURES
                    ]
                )
            )
        ),
    )

    definition_checks = {
        str(target): definition_check(
            window(target, False),
            target,
            deflators["fcsuti"],
            [mtbi_checks[q] for q in bls_quarter_window(target)],
        )
        for target in TARGETS
    }

    receipt = {
        "schema_version": 5,
        "generated_by": "scripts/compare_ce_inkind_bls_shares.py",
        "generated_on": datetime.now(timezone.utc).date().isoformat(),
        "classification": "current_retrospective_research",
        "git_head": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "code_sha256": {p: sha256(ROOT / p) for p in CODE_PATHS},
        "runtime": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "pandas": pd.__version__,
        },
        "inputs": {
            "ce_bundles": bundles,
            "bls_shares_workbook": {
                "path": str(WORKBOOK.relative_to(ROOT)),
                "sha256": sha256(WORKBOOK),
                "url": WORKBOOK_URL,
            },
            "threshold_series": {
                "path": str(THRESHOLD_SERIES.relative_to(ROOT)),
                "sha256": sha256(THRESHOLD_SERIES),
            },
            "replication_receipt": {
                "path": str(REPLICATION_RECEIPT.relative_to(ROOT)),
                "sha256": sha256(REPLICATION_RECEIPT),
            },
            "cpi": {
                "path": _recorded_path(args.cpi_input),
                "sha256": sha256(args.cpi_input),
                "cpi_u_ratio_2022_2025": price_ratio,
            },
            "internet_cpi": {
                "path": str(INTERNET_CPI_RECEIPT.relative_to(ROOT)),
                "sha256": sha256(INTERNET_CPI_RECEIPT),
                "series_id": INTERNET_CPI_SERIES,
            },
        },
        "replication_receipt_check": {
            run: {
                "out_of_pocket_thresholds_identical": True,
                "with_in_kind_largest_relative_difference": max(
                    record["largest_relative_difference_from_receipt"]
                    for record in runs[run]["years"].values()
                ),
                "with_in_kind_tolerance": REPLICATION_TOLERANCE,
            }
            for run in ("package", "fcsuti")
        },
        "definition_check": definition_checks,
        "item_level": {
            "main_run": MAIN_RUN,
            "item_steps": MAIN_STEPS.to_dict(),
            "sample_policy": MAIN_SAMPLE.to_dict(),
            "definition_check": item_checks_by_year,
            "grocery_allocation_check": grocery_check,
            "utility_code_42_counts": code_42_record(code_42),
            "leave_one_out": leave_one_out,
            "leave_one_out_ranking": ranking,
            "definition_run_apparel": {
                "run": DEFINITION_RUN,
                "variants": definition_apparel,
            },
            "apparel_rule_check": apparel_checks,
            "cumulative": cumulative,
            "home_equity_stage_less_fcsuti_bls_definition_percent": (
                cumulative_gate
            ),
            "written_stage_check": written_checks,
            "all_rules_off_check": {
                "sample_policy": ItemSamplePolicy.package().to_dict(),
                "largest_relative_difference_from_fcsuti": all_off_gap,
                "tolerance": ALL_OFF_TOLERANCE,
            },
        },
        "accountings": ACCOUNTING_NOTES,
        "bls": {
            "years": {
                str(t): {
                    "published_thresholds": published[t],
                    "band": bls[t].to_dict(),
                    "imputed_total": bls[t].imputed_total,
                    "checks": bls_checks[t],
                }
                for t in TARGETS
            },
            "growth_2022_2025": bls_growth_record(bls, price_ratio),
        },
        "runs": runs,
        "limitations": LIMITATIONS,
        "runtime_seconds": round(time.time() - started),
    }
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(
        json.dumps(receipt, indent=2, sort_keys=True, allow_nan=False) + "\n"
    )
    print(f"Saved {args.receipt} in {time.time() - started:.0f}s", flush=True)


if __name__ == "__main__":
    main()
