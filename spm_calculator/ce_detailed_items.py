"""Food, shelter and utilities rebuilt from CE Interview MTBI records.

The replication reads FMLI summaries (``SHELT``, ``UTIL``, ``FOOD`` and the
mortgage principal pairs), which sum detailed MTBI expenditure records by
universal classification code (UCC). This module tags every MTBI record
those summaries hold with at most one reason to leave it out of the
threshold's food, shelter and utilities, and writes the kept totals back
into the FMLI pair columns, so :mod:`spm_calculator.ce_threshold` builds
FCSUti from them unchanged.

Each quarter's records must first reproduce every FMLI summary they sum, to
:data:`REPRODUCTION_TOLERANCE` dollars per unit, with the UCC sets below.
Those sums can't show a UCC the sets miss whose records net to zero in every
unit, or one no FMLI summary sums.
The sets start from the CE PUMD dictionary's formulas
(https://www.bls.gov/cex/pumd/ce-pumd-interview-diary-dictionary.xlsx) and
follow what the 2014Q2-2025Q1 files show. Three vintages differ; the
dictionary's formulas for food away from home, other lodging, maintenance,
rent and rental costs, and water and public services carry none of these
changes:

- from 2023Q2, food away from home adds UCCs 190905 and 790400 and drops
  190901, 790410 and 790430, and other lodging drops 220212, 240313 and
  240323 and adds 320626;
- from 2024Q2, ``GROCER`` (790210 + 190904) replaces ``FOOD`` and
  ``FDHOME``, maintenance drops 230142 and adds 230143, rent and rental
  costs drop 230141 and add 230144, and water and public services add
  270906 and 270907.

A quarter outside 2014Q2-2025Q1 raises, since its sets are unchecked.

Records keep their sign as an outlay: MTBI stores mortgage principal as a
negative cost, and ``EMRTPNO`` and ``MRTPRNO`` hold minus the sum, so this
module negates those records. Gifts (``GIFT`` = 1) stay, as FMLI keeps
them; no rule reads ``GIFT``.

The rules, in priority order, one reason per record (:data:`REASONS`):

1. ``pay``: meals and rent as pay (800700, 800710);
2. ``other_lodging``: lodging on trips and housing at school (210210,
   210310);
3. ``vacation``: vacation-home shelter (the rest of ``OTHLOD``, and
   ``MRTPRNO``), owned and rented vacation-home utilities (UCC suffixes 3
   and 4), and, with ``current_residence``, any shelter or utility record
   whose property code marks a vacation home;
4. ``home_equity``: :data:`spm_calculator.ce_bls_shares.HOME_EQUITY_UCCS`;
5. ``cross_tenure``: owners' renter outlays (``RNTXRP`` UCCs and suffix-1
   utilities) and renters' owner outlays (``OWNDWE`` and ``EMRTPNO`` UCCs
   and suffix-2 utilities), keyed on ``CUTENURE``; never for rent-free
   units (code 5);
6. ``former_home`` and 7. ``other_property``: with ``current_residence``,
   shelter and utility records whose property code marks a former home or
   another property.

For the UCCs modeled in :data:`LEAF_UCCS`, records in :data:`EXPN_SECTIONS`
link to the CE expenditure (EXPN) file named by their MTBI ``RTYPE``
(:func:`expn_classes`). We count shelter and utilities for the current
residence only, using the CE's property codes;
that mapping is our reading. With ``current_residence``, a record coded as
the unit's current home is shielded from rules 3, 5, 6 and 7, never from
1, 2 or 4. Turning ``current_residence`` off drops every use of the
property codes for codes 1-4: no record leaves for its code and none is
shielded, so the UCC rules alone apply.

For rent-free units (``CUTENURE`` 5) the shield applies whatever
``current_residence`` says, and we assume the unit's own home carries, besides
the codes that mark any unit's current home (``WHATPROP`` 40, for one), either
of two more: a property neither owned nor rented (utility-section records at
``WHATPROP`` 43 and repair and maintenance records at ``CRMPROPI`` 99) or a
rented vacation property (``WHATPROP`` 42). Records at both count as the current
home. Counting 42 departs from that code's CE label and, for utilities,
from the CE's titles for the UCCs those records carry (rented vacation).
Each has a switch (``rent_free_unowned``, ``rent_free_vacation``).

Turning a rule off lets its records fall to the next rule that matches, so
a leave-one-out effect measures what that rule alone removes. Since
``current_residence`` also lifts the shield for codes 1-4, its
leave-one-out effect measures the property-code rules as a whole.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import asdict, dataclass, fields
from decimal import Decimal
from typing import Mapping, Optional

import numpy as np
import pandas as pd

from spm_calculator.ce_bls_shares import (
    HOME_EQUITY_COLUMNS,
    HOME_EQUITY_UCCS,
    OWNER_CODES,
    TENURES,
    band_mask,
)
from spm_calculator.ce_internet import mtbi_member
from spm_calculator.ce_threshold import FOOD_AT_HOME_GROCERY_SHARE
from spm_calculator.equivalence_scale import REFERENCE_RAW_SCALE

#: Renters' utilities. ``"current_only"``, our reading, counts them for the
#: current residence only, using the CE's property codes, as for owners:
#: the property-code rules and the cross-tenure (suffix 2) and
#: owned-vacation (suffix 3) rules apply to them. ``"garner2021"`` keeps a
#: renter's utilities for any property but a rented vacation home, as
#: Garner and Munoz (2021, fn. 1) write.
RENTER_UTILITIES = "current_only"
#: Whether outlays on a home the unit left during the reference period
#: (``OWNY*`` 200) leave the current residence: our reading.
FORMER_HOME_DROPPED = True

RENTER_UTILITY_RULES = ("garner2021", "current_only")
FOOD_AT_HOME_RULES = (
    "fmli",
    "from_2024q2",
    "all_quarters",
    "grocery_only_from_2023q2",
)
#: The first collection quarter of the CE's combined grocery question, which
#: BLS's SPM methods page dates to April 2023. For its 2024 and 2025
#: thresholds the page derives food at home as 80 percent of UCC 790210 and
#: names no file quarter; starting the rule here is our assumption.
GROCERY_QUESTION_START = (2023, 2)

#: First and last collection quarters whose UCC sets reproduce FMLI.
COVERAGE = ((2014, 2), (2025, 1))
#: Dollars a unit's MTBI records may miss an FMLI summary by.
REPRODUCTION_TOLERANCE = 0.005
#: Units allowed beyond the tolerance, by (year, quarter) and summary.
#: Every 2014Q2-2025Q1 unit reproduces, so none are allowed.
KNOWN_EXCEPTIONS: Mapping[tuple[int, int], Mapping[str, int]] = {}

REASONS = (
    "kept",
    "pay",
    "other_lodging",
    "vacation",
    "home_equity",
    "cross_tenure",
    "former_home",
    "other_property",
)
REMOVAL_REASONS = REASONS[1:]

#: How a rent-free unit's records coded for a rented vacation property
#: (``WHATPROP`` 42) and for a property neither owned nor rented
#: (``WHATPROP`` 43, ``CRMPROPI`` 99) count.
RENT_FREE_VACATION_RULES = ("current", "vacation")
RENT_FREE_UNOWNED_RULES = ("current", "other_property")
#: Which property an insurance policy covering several takes.
INSURANCE_PRECEDENCES = ("most_current", "least_current")
#: A record whose property reference names no property we can class.
UNRESOLVED_PROPERTY_RULES = ("keep", "drop")
#: Whether the cross-tenure rule reaches :data:`NO_PROPERTY_CODE_UCCS`.
NO_PROPERTY_CODE_RULES = ("keep", "cross_tenure")
#: Clothing: FMLI's apparel summary; that plus every code it leaves out that
#: the CE's Interview groupings list under apparel, men's suits included
#: (:func:`apparel_uccs`); or that plus the ten other-apparel codes it leaves
#: out from :data:`APPAREL_BREAK`.
APPAREL_RULES = ("fmli", "groupings", "ten_codes")

# --- UCC sets -------------------------------------------------------------
# fmt: off
PAY_UCCS = (800700, 800710)
OTHER_LODGING_UCCS = (210210, 210310)
HOME_EQUITY_ALL = tuple(u for pair in HOME_EQUITY_UCCS.values() for u in pair)
#: The shelter and utility UCCs new in the 2024Q2 HSV section, which carries
#: no property code; every tenure keeps them (our assumption) and the receipts
#: report them.
#: HSV's other shelter and utility UCCs, 230114 and 230150, follow the UCC
#: and cross-tenure rules.
NO_PROPERTY_CODE_UCCS = (230143, 230144, 270906, 270907)
TELEPHONE_UCCS = (270102, 270104, 270106)
#: Utility UCCs by the property type their last digit codes, with the two
#: 2024Q2 UCCs whose titles name the tenure ("Septic tank cleaning (renter)"
#: and "(owner)" in CE's 2024 Interview groupings).
RENTER_UTILITY_UCCS = (
    250111, 250211, 250911, 260111, 260211, 270211, 270411, 270901, 270906,
)
OWNED_HOME_UTILITY_UCCS = (
    250112, 250212, 250912, 260112, 260212, 270212, 270412, 270902, 270907,
)
OWNED_VACATION_UTILITY_UCCS = (
    250113, 250213, 250223, 250903, 250913, 260113, 260213, 270213, 270413,
    270903,
)
RENTED_VACATION_UTILITY_UCCS = (
    250114, 250214, 250224, 250904, 250914, 260114, 260214, 270214, 270414,
    270904,
)
#: FMLI's vacation utility summaries, which leave out 250913 and 250914.
UTILOWN_UCCS = tuple(u for u in OWNED_VACATION_UTILITY_UCCS if u != 250913)
UTILRNT_UCCS = tuple(u for u in RENTED_VACATION_UTILITY_UCCS if u != 250914)

_OTHLOD_A = (
    210210, 210310, 210902, 220112, 220122, 220212, 220312, 220314, 220902,
    230119, 230123, 230152, 230902, 240113, 240123, 240214, 240223, 240313,
    240323, 320613, 320623, 320633, 340912, 880310, 990940, 680905,
)
_OTHLOD_B = tuple(
    sorted(set(_OTHLOD_A) - {220212, 240313, 240323} | {320626})
)
_MRPINS_A = (
    210901, 220111, 220121, 220901, 230112, 230113, 230114, 230115, 230116,
    230122, 230142, 230151, 230901, 240112, 240122, 240212, 240213, 240222,
    240312, 240322, 320612, 320622, 320632, 340911, 990930,
)
_MRPINS_C = tuple(sorted(set(_MRPINS_A) - {230142} | {230143}))
_RNTXRP_A = (
    210110, 230111, 230121, 230141, 230150, 240111, 240121, 240211, 240221,
    240311, 240321, 320611, 320621, 320631, 350110, 790690, 990910, 990920,
)
_RNTXRP_C = tuple(sorted(set(_RNTXRP_A) - {230141} | {230144}))
_WATRPS_A = (
    270211, 270212, 270213, 270214, 270411, 270412, 270413, 270414, 270901,
    270902, 270903, 270904,
)
_WATRPS_C = _WATRPS_A + (270906, 270907)
#: Every code the 2014-2021 Interview groupings list under "Apparel and
#: services" and not as new in 2021Q2. The 2014 file's 360340, 360410,
#: 370120, 370130, 380312, 380313, 420110 and 420120 appear in no later file.
_APPAREL_LISTED = (
    360110, 360120, 360210, 360311, 360312, 360320, 360330, 360340, 360350,
    360360, 360410, 360420, 360513, 360901, 360902, 370110, 370120, 370125,
    370130, 370211, 370212, 370213, 370220, 370311, 370314, 370360, 370902,
    370903, 370904, 380110, 380210, 380311, 380312, 380313, 380315, 380320,
    380333, 380340, 380360, 380410, 380420, 380430, 380510, 380901, 380902,
    380903, 390110, 390120, 390210, 390223, 390230, 390310, 390321, 390322,
    390360, 390901, 390902, 400110, 400210, 400220, 400310, 410110, 410120,
    410130, 410140, 410901, 420110, 420115, 420120, 430110, 430120, 440110,
    440120, 440130, 440140, 440150, 440210, 440900,
)
#: Men's, boys' and women's shirts and sweaters, which FMLI's apparel
#: summary leaves out through 2021Q1.
APPAREL_SHIRT_UCCS = (360420, 370125, 380315)
#: The ten codes of "Other apparel products and services" (sewing materials,
#: watches, jewelry, shoe repair, laundry and dry cleaning, alterations,
#: clothing rental, watch and jewelry repair, storage), which the summary
#: leaves out from 2021Q2.
APPAREL_TEN_UCCS = (
    420115, 430110, 430120, 440110, 440120, 440130, 440140, 440150, 440210,
    440900,
)
#: Men's suits, which the summary also leaves out from 2021Q2. The 2021
#: groupings list the code; the 2022-2024 files don't, though MTBI does.
APPAREL_SUITS_UCCS = (360110,)
#: The codes FMLI's apparel summary sums from 2021Q2.
APPAREL_GLOBAL_UCCS = (720110, 720210, 720310)
_FDXMAP_A = (190901, 190902, 190903, 790410, 790430)
_FDXMAP_B = (190902, 190903, 190905, 790400)
_COMMON = {
    "FDMAP": (800700,),
    "MRTINT": (220311, 220313, 880110),
    "PROPTX": (220211,),
    "RNTAPY": (800710,),
    "EMRTPNO": (830201, 830203, 880120),
    "MRTPRNO": (830102, 830202, 830204, 880320),
    "ELCTRC": (260111, 260112, 260113, 260114),
    "NTLGAS": (260211, 260212, 260213, 260214),
    "FULOIL": (250111, 250112, 250113, 250114),
    "OTHFLS": (
        250211, 250212, 250213, 250214, 250223, 250224, 250903, 250904,
        250911, 250912, 250913, 250914,
    ),
    "TELEPH": TELEPHONE_UCCS,
}
# fmt: on
#: Each vintage's finest summaries ("leaves") and their UCCs. A UCC belongs
#: to at most one leaf in a vintage. ``grocery_memo`` holds UCC 790210
#: where no FMLI summary sums it, for the food-at-home rule.
LEAF_UCCS = {
    "A": {
        **_COMMON,
        "FDHOME": (190904, 790240),
        "FDXMAP": _FDXMAP_A,
        "MRPINS": _MRPINS_A,
        "RNTXRP": _RNTXRP_A,
        "OTHLOD": _OTHLOD_A,
        "WATRPS": _WATRPS_A,
        "grocery_memo": (790210,),
    },
    "B": {
        **_COMMON,
        "FDHOME": (190904, 790240),
        "FDXMAP": _FDXMAP_B,
        "MRPINS": _MRPINS_A,
        "RNTXRP": _RNTXRP_A,
        "OTHLOD": _OTHLOD_B,
        "WATRPS": _WATRPS_A,
        "grocery_memo": (790210,),
    },
    "C": {
        **_COMMON,
        "GROCER": (790210, 190904),
        "FDXMAP": _FDXMAP_B,
        "MRPINS": _MRPINS_C,
        "RNTXRP": _RNTXRP_C,
        "OTHLOD": _OTHLOD_B,
        "WATRPS": _WATRPS_C,
    },
}
#: Leaves whose records the sign turns into outlays.
NEGATED_LEAVES = ("EMRTPNO", "MRTPRNO")
UTILITY_LEAVES = ("ELCTRC", "NTLGAS", "FULOIL", "OTHFLS", "WATRPS")
OWNED_HOME_LEAVES = ("MRTINT", "PROPTX", "MRPINS", "EMRTPNO")
#: The leaf of apparel records FMLI's apparel summary leaves out. They sit
#: outside :data:`LEAF_UCCS`: no reproduction target sums them and no rule
#: removes them.
APPAREL_LEAF = "apparel_omitted"
LEAVES = tuple(
    sorted(
        {leaf for table in LEAF_UCCS.values() for leaf in table}
        | {APPAREL_LEAF}
    )
)
#: The first collection quarter whose FMLI apparel summary sums
#: :data:`APPAREL_GLOBAL_UCCS` alone.
APPAREL_BREAK = (2021, 2)
#: Summaries that sum leaves, by vintage where they differ.
COMPOSITES = {
    "FDAWAY": ("FDXMAP", "FDMAP"),
    "FOOD": ("FDHOME", "FDXMAP", "FDMAP"),
    "OWNDWE": ("MRTINT", "PROPTX", "MRPINS"),
    "RENDWE": ("RNTXRP", "RNTAPY"),
    "SHELT": ("MRTINT", "PROPTX", "MRPINS", "RNTXRP", "RNTAPY", "OTHLOD"),
    "ALLFUL": ("FULOIL", "OTHFLS"),
    "UTIL": ("ELCTRC", "NTLGAS", "FULOIL", "OTHFLS", "TELEPH", "WATRPS"),
}
#: Memo summaries that sum UCCs across leaves.
MEMOS = {"UTILOWN": UTILOWN_UCCS, "UTILRNT": UTILRNT_UCCS}
#: Leaves whose records the window build never needs, dropped after the
#: reproduction check.
_UNUSED_LEAVES = ("FDXMAP", "TELEPH")
_FOOD_UCCS = (190904, 790210, 800700)


def pair(summary: str) -> tuple[str, str]:
    """The FMLI (last quarter, this quarter) columns of a summary."""
    if summary in ("EMRTPNO", "MRTPRNO", "UTILOWN", "UTILRNT"):
        return f"{summary}P", f"{summary}C"
    return f"{summary}PQ", f"{summary}CQ"


#: FMLI summaries the window build writes back.
WRITTEN = (
    "FOOD",
    "FDHOME",
    "FDAWAY",
    "FDMAP",
    "GROCER",
    "SHELT",
    "OWNDWE",
    "MRTINT",
    "RENDWE",
    "RNTXRP",
    "RNTAPY",
    "OTHLOD",
    "EMRTPNO",
    "MRTPRNO",
    "UTIL",
    "UTILOWN",
    "UTILRNT",
)
#: FMLI columns :func:`build_detailed_items` reads; ``FOOD`` is absent from
#: 2024Q2 files and ``GROCER`` before them.
ITEM_FRAME_COLUMNS = tuple(
    column for summary in WRITTEN for column in pair(summary)
) + ("TELEPHPQ", "TELEPHCQ")
_REQUIRED_FRAME = tuple(
    column
    for summary in WRITTEN
    if summary not in ("FOOD", "GROCER", "FDHOME")
    for column in pair(summary)
) + ("NEWID", "CUTENURE", "ce_year", "ce_quarter")
#: Per-unit report columns the build adds, in quarterly dollars.
REMOVED_COLUMNS = tuple(f"item_removed_{r}" for r in REMOVAL_REASONS)
#: Removed dollars by threshold component; shelter includes the mortgage
#: principal the replication adds to it.
COMPONENT_REMOVED_COLUMNS = (
    "item_removed_from_food",
    "item_removed_from_shelter",
    "item_removed_from_utilities",
)
SHELTER_LEAVES = (
    "MRTINT",
    "PROPTX",
    "MRPINS",
    "RNTXRP",
    "RNTAPY",
    "OTHLOD",
    "EMRTPNO",
    "MRTPRNO",
)
REPORT_COLUMNS = (
    REMOVED_COLUMNS
    + COMPONENT_REMOVED_COLUMNS
    + (
        "item_food_at_home_change",
        "item_no_property_code_kept",
        "item_unclassified_kept",
        "item_apparel_outside_summary",
    )
)


def _check_tables() -> None:
    for vintage, table in LEAF_UCCS.items():
        seen: dict[int, str] = {}
        for leaf, uccs in table.items():
            for ucc in uccs:
                if ucc in seen:
                    raise AssertionError(
                        f"{vintage}: UCC {ucc} in {seen[ucc]} and {leaf}"
                    )
                seen[ucc] = leaf


_check_tables()


def vintage(year: int, quarter: int) -> str:
    """The UCC-set vintage of a collection quarter.

    Raises:
        ValueError: Outside :data:`COVERAGE`.
    """
    key = (int(year), int(quarter))
    if not COVERAGE[0] <= key <= COVERAGE[1]:
        raise ValueError(
            f"{key[0]}Q{key[1]} is outside the checked UCC sets "
            f"({COVERAGE[0][0]}Q{COVERAGE[0][1]}-"
            f"{COVERAGE[1][0]}Q{COVERAGE[1][1]})"
        )
    if key < (2023, 2):
        return "A"
    return "B" if key < (2024, 2) else "C"


def apparel_uccs(year: int, quarter: int) -> tuple[tuple, tuple]:
    """A collection quarter's apparel codes: those FMLI's summary sums, and
    those the CE's Interview groupings list and the summary leaves out.

    The groupings are read by collection year; 2025Q1 takes 2024's, since
    the CE publishes none for 2025. Men's suits (360110) count in every
    quarter from 2021Q2: the 2021 groupings list the code with no end
    quarter, the 2022-2024 files list it nowhere, and MTBI carries it.
    """
    if (int(year), int(quarter)) >= APPAREL_BREAK:
        return APPAREL_GLOBAL_UCCS, APPAREL_TEN_UCCS + APPAREL_SUITS_UCCS
    return (
        tuple(u for u in _APPAREL_LISTED if u not in APPAREL_SHIRT_UCCS),
        APPAREL_SHIRT_UCCS,
    )


# --- Switches -------------------------------------------------------------
@dataclass(frozen=True)
class ItemSteps:
    """Which rules the item-level build applies.

    The defaults are the main run's. ``food_at_home`` sets food at home to
    80 percent of UCC 790210 plus UCC 190904 on 2024Q2+ files
    (``"from_2024q2"``), on every file (``"all_quarters"``), to 80 percent
    of UCC 790210 alone, the amount BLS's methods page names, on files from
    2023Q2, our start quarter (``"grocery_only_from_2023q2"``), or leaves
    FMLI's summaries (``"fmli"``).
    In the 2023Q2-2024Q1 MTBI files each unit's UCC 790240 equals 80 percent
    of its 790210 within half a cent, so ``"from_2024q2"`` gives 80 percent
    of 790210 plus 190904 on every file from 2023Q2.

    The five property-code fields hold assumptions, each with
    one alternative: ``rent_free_vacation`` and ``rent_free_unowned`` class
    a rent-free unit's records coded 42 and 43 (or ``CRMPROPI`` 99);
    ``insurance_precedence`` picks the property a policy covering several
    takes; ``unresolved_property`` says whether a record whose property
    reference names no property we can class leaves with other property;
    ``no_property_code`` says whether the cross-tenure rule reaches
    :data:`NO_PROPERTY_CODE_UCCS`.

    ``apparel`` sets clothing: FMLI's apparel summary (``"fmli"``, our
    assumption and a departure from Garner and Munoz (2021), footnote 1);
    that plus every code it leaves out that the CE's Interview groupings
    list under apparel (``"groupings"``, see :func:`apparel_uccs` for men's
    suits, 360110, which the 2022-2024 groupings don't list); or that plus
    the ten other-apparel codes it leaves out from 2021Q2
    (``"ten_codes"``).
    """

    pay: bool = True
    other_lodging: bool = True
    vacation: bool = True
    home_equity: bool = True
    cross_tenure: bool = True
    current_residence: bool = True
    former_home: bool = FORMER_HOME_DROPPED
    other_property: bool = True
    renter_utilities: str = RENTER_UTILITIES
    food_at_home: str = "from_2024q2"
    rent_free_vacation: str = "current"
    rent_free_unowned: str = "current"
    insurance_precedence: str = "most_current"
    unresolved_property: str = "keep"
    no_property_code: str = "keep"
    apparel: str = "fmli"

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if field.type in (bool, "bool") and not isinstance(value, bool):
                raise TypeError(f"{field.name} must be a bool")
        if self.renter_utilities not in RENTER_UTILITY_RULES:
            raise ValueError(
                f"renter_utilities must be one of {RENTER_UTILITY_RULES}"
            )
        if self.food_at_home not in FOOD_AT_HOME_RULES:
            raise ValueError(
                f"food_at_home must be one of {FOOD_AT_HOME_RULES}"
            )
        for name, allowed in (
            ("rent_free_vacation", RENT_FREE_VACATION_RULES),
            ("rent_free_unowned", RENT_FREE_UNOWNED_RULES),
            ("insurance_precedence", INSURANCE_PRECEDENCES),
            ("unresolved_property", UNRESOLVED_PROPERTY_RULES),
            ("no_property_code", NO_PROPERTY_CODE_RULES),
            ("apparel", APPAREL_RULES),
        ):
            if getattr(self, name) not in allowed:
                raise ValueError(f"{name} must be one of {allowed}")

    @classmethod
    def all_off(cls) -> "ItemSteps":
        """No rule: the build reproduces FMLI's summaries."""
        return cls(
            pay=False,
            other_lodging=False,
            vacation=False,
            home_equity=False,
            cross_tenure=False,
            current_residence=False,
            former_home=False,
            other_property=False,
            food_at_home="fmli",
        )

    @classmethod
    def written_definition(cls) -> "ItemSteps":
        """Garner and Munoz's (2021) written food, shelter and utilities
        definitions alone: pay, other lodging and vacation homes out,
        renters keeping every utility but rented vacation homes'. Clothing
        stays FMLI's apparel summary, narrower than their footnote 1, food
        keeps restaurant alcohol from 2023Q2, and no property code restricts
        shelter or owners' utilities to the primary residence."""
        return cls(
            home_equity=False,
            cross_tenure=False,
            current_residence=False,
            former_home=False,
            other_property=False,
            renter_utilities="garner2021",
            food_at_home="fmli",
        )

    def to_dict(self) -> dict:
        return asdict(self)


# --- Loading --------------------------------------------------------------
def numeric_keys(frame: pd.DataFrame, columns) -> pd.DataFrame:
    """``columns`` as numbers, unparseable entries (such as '.') missing.

    The 2014-2016 MTBI files store some keys as text.
    """
    out = frame.copy()
    for column in columns:
        out[column] = pd.to_numeric(out[column], errors="coerce")
    return out


def _holds_booleans(cells: pd.Series) -> bool:
    """Whether ``cells`` hold booleans, as pandas reads ``True`` and
    ``False`` text: a boolean column, or, beside blanks, an object one.
    :func:`pandas.to_numeric` keeps the first and reads the second's as 1
    and 0, so neither stops it."""
    if pd.api.types.is_bool_dtype(cells):
        return True
    return cells.dtype == object and bool(
        cells.map(lambda cell: isinstance(cell, (bool, np.bool_))).any()
    )


#: Unit IDs must stay under this in absolute value: a float64 holds every
#: whole number below it exactly, so an ID moves to int64 unchanged.
_EXACT_IDS = 2**53

#: Text a unit ID may be written in: ASCII digits, with spaces or tabs
#: around them, as the interview files write every ``NEWID``. A sign, a
#: point, an exponent, other scripts' digits or other whitespace is
#: refused rather than read.
_NUMERAL = re.compile(r"[ \t]*[0-9]+[ \t]*", re.ASCII)


def whole_ids(
    values: pd.Series, what: str, error: type[Exception] = ValueError
) -> np.ndarray:
    """``values``, unit IDs such as ``NEWID``, as int64.

    Raises ``error`` unless each ID is a whole number under 2**53 in
    absolute value, so the cast changes no ID and no two IDs meet, and
    each text ID is plain digits (see :data:`_NUMERAL`). A bare cast would
    read ``NEWID`` 1.5 as unit 1, and pandas' parser reads the text
    ``1.0000000000000001`` as 1 and ``7728619602461188.0`` as
    7728619602461187; text in plain digits is read exactly, and so is a
    :class:`~decimal.Decimal`. Only integers and real floats may otherwise
    supply IDs.
    """
    message = (
        f"{what} must be whole numbers under 2**53 in absolute value, "
        "and plain digits when written as text"
    )
    if _holds_booleans(values):
        raise error(message)
    ids = np.zeros(len(values), dtype=np.int64)
    written = np.zeros(len(values), dtype=bool)
    if not pd.api.types.is_integer_dtype(values):
        for position, cell in enumerate(values):
            if isinstance(cell, str):
                number = _written_id(cell)
                if number is None:
                    raise error(message)
                ids[position], written[position] = number, True
            elif isinstance(cell, Decimal):
                if not _whole_decimal(cell):
                    raise error(message)
                ids[position], written[position] = int(cell), True
            elif isinstance(cell, (float, np.floating)):
                if not np.isfinite(cell) or cell != np.floor(cell):
                    raise error(message)
            elif not isinstance(cell, (int, np.integer)):
                raise error(message)
    if written.all():
        return ids
    try:
        parsed = pd.to_numeric(values[~written], errors="raise")
        if pd.api.types.is_complex_dtype(parsed):
            raise TypeError("complex unit IDs")
        parsed = parsed.to_numpy(dtype=float, na_value=np.nan)
    except (TypeError, ValueError, ArithmeticError) as cause:
        # ArithmeticError includes an int too large for a float.
        raise error(message) from cause
    # NaN fails the first test and an infinity the second.
    whole = (np.floor(parsed) == parsed) & (np.abs(parsed) < _EXACT_IDS)
    if not whole.all():
        raise error(message)
    ids[~written] = parsed.astype(np.int64)
    return ids


def _whole_decimal(cell: Decimal) -> bool:
    """Whether ``cell`` holds a whole number under 2**53 exactly."""
    # Ordering a NaN raises, so is_finite comes first.
    return (
        cell.is_finite()
        and -_EXACT_IDS < cell < _EXACT_IDS
        and cell == cell.to_integral_value()
    )


def _written_id(cell: str) -> int | None:
    """The unit ID ``cell`` writes in plain digits, or ``None`` unless it
    writes one that way under 2**53."""
    if not _NUMERAL.fullmatch(cell):
        return None
    digits = cell.strip(" \t").lstrip("0") or "0"
    # 2**53 has 16 digits; a longer string is past it, and int() would
    # refuse a long enough one with a ValueError of its own.
    if len(digits) > 16:
        return None
    number = int(digits)
    return number if number < _EXACT_IDS else None


#: EXPN property classes, as small integer codes.
EXPN_CLASSES = (
    "none",
    "unknown",
    "current",
    "former_home",
    "vacation",
    "rented_vacation",
    "other_rental",
    "not_owned_or_rented",
    "land_or_business",
)
_CLASS = {name: code for code, name in enumerate(EXPN_CLASSES)}
#: ``OWNY*`` property codes (CE dictionary).
_OWNY = {
    100: "current",
    200: "former_home",
    300: "vacation",
    400: "land_or_business",
    600: "land_or_business",
}
_WHATPROP = {
    40: "current",
    41: "other_rental",
    42: "rented_vacation",
    43: "not_owned_or_rented",
}
_CRMPROPI = {97: "current", 98: "other_rental", 99: "not_owned_or_rented"}
_SAMP_UN = {1: "current", 2: "other_rental"}
#: Most current first, for an insurance policy covering several properties
#: (our assumption: a policy that covers the current home stays;
#: ``insurance_precedence`` reverses the order).
_PRECEDENCE = ("current", "former_home", "vacation", "land_or_business")
#: MTBI ``RTYPE`` -> EXPN sections, each (file stem, class column).
EXPN_SECTIONS = {
    "RNT": (("rnt", "SAMP_UN"),),
    "UTC": (("utc", "WHATPROP"),),
    "OPB": (("opb", "OWNYB"),),
    "OPF": (("mor", "OWNYF"), ("hel", "OWNYG")),
    "OPH": (("oph", "OWNYH"),),
    "OPI": (("opi", "OWNYI"),),
    "OPD": (("opd", "OWNYD"),),
    "CRB": (("crb", "CRMPROPI"),),
    "INB": (("inb", "INSPRPY"),),
}
#: The other sections shelter and utility records come from in the
#: 2014Q2-2025Q1 files. We read no property code for them, so the
#: property-code rules never reach their records; the UCC rules do.
OTHER_SECTIONS = (
    "CRA",
    "EDA",
    "EQB",
    "FCE",
    "HSV",
    "SUB",
    "TRB",
    "TRD",
    "TRE",
    "TRF",
    "VOT",
    "VQB",
)
_KEYS = ["NEWID", "SEQNO", "ALCNO"]


def _member(archive: zipfile.ZipFile, suffix: str) -> str:
    matches = [
        name
        for name in archive.namelist()
        if name.lower().endswith(suffix.lower())
        and (len(name) == len(suffix) or name[-len(suffix) - 1] == "/")
    ]
    if len(matches) != 1:
        raise FileNotFoundError(f"{suffix}: {len(matches)} bundle members")
    return matches[0]


def _code_values(codes: pd.Series, what: str) -> pd.Series:
    """EXPN codes as numbers. A blank or '.' is missing; any other entry
    that isn't a number stops the loader."""
    values = pd.to_numeric(codes, errors="coerce")
    text = codes.astype("string").str.strip()
    bad = values.isna() & text.notna() & ~text.isin(["", "."])
    if bad.any():
        raise ValueError(
            f"{what}: codes {sorted(text[bad].unique())} are not in the "
            "dictionary"
        )
    return values


def _property_numbers(codes: pd.Series, what: str) -> pd.Series:
    """EXPN property numbers as numbers, read as :func:`_code_values`
    reads codes. Any other than a whole number from 1 up stops the
    loader."""
    values = _code_values(codes, what)
    bad = values.notna() & (
        ~np.isfinite(values) | (values != np.floor(values)) | (values < 1)
    )
    if bad.any():
        raise ValueError(
            f"{what}: property numbers must be whole numbers from 1 up"
        )
    return values


def _owny_class(codes: pd.Series, what: str) -> pd.Series:
    values = _code_values(codes, what)
    bad = values.notna() & ~values.isin(list(_OWNY))
    if bad.any():
        raise ValueError(
            f"{what}: property codes {sorted(values[bad].unique())} are "
            "not in the dictionary"
        )
    return values.map(_OWNY).fillna("unknown")


def _coded_class(codes: pd.Series, mapping: dict, what: str) -> pd.Series:
    values = _code_values(codes, what)
    bad = values.notna() & ~values.isin(list(mapping))
    if bad.any():
        raise ValueError(
            f"{what}: codes {sorted(values[bad].unique())} are not in the "
            "dictionary"
        )
    return values.map(mapping).fillna("unknown")


def _unique_keys(table: pd.DataFrame, what: str) -> pd.DataFrame:
    """One row per key; duplicate keys must agree on their class and, in
    UTC, on their ``WHATPROP`` code. Rows with a missing key identify no
    record and drop."""
    table = table.dropna(subset=_KEYS).drop_duplicates()
    if table.duplicated(_KEYS).any():
        raise ValueError(
            f"{what}: EXPN keys repeat with different classes or codes"
        )
    return table


def expn_classes(
    archive: zipfile.ZipFile, bundle_year: int, year: int, quarter: int
) -> tuple[dict[str, pd.DataFrame], dict]:
    """Each EXPN section's (NEWID, SEQNO, ALCNO) -> property class table.

    ``cls`` is the class the main run reads; ``cls_least`` differs only for
    an insurance policy covering several properties, where it is the class
    of the least current one.

    Property numbers in UTC (``WHATPROP`` below 40), CRB (``CRMPROPI``
    below 97) and INB (``INSPRPY1``-``INSPRPY6``) take the class of the OPB
    property (``NEWID``, ``PROP_NOB``) they name. Property numbers, there
    and in ``PROP_NOB``, must be whole and at least 1; the dictionary
    labels 01-06, and some files carry higher ones. A number with no OPB
    property is ``unknown``. The UTC table also keeps ``whatprop``, the
    row's ``WHATPROP`` code (40-43), missing for a property number or a
    blank, so code 40 stays apart from a property number that names the
    current home. Only rows with ``QYEAR`` equal to the collection quarter
    count. Keys must be plain digits or a historical missing marker
    (blank or dot), even on rows outside the collection quarter.
    """
    yy = f"{int(bundle_year) % 100:02d}"
    qyear = int(year) * 10 + int(quarter)

    def read(stem: str) -> pd.DataFrame:
        name = _member(archive, f"expn{yy}/{stem}{yy}.csv")
        with archive.open(name) as handle:
            table = pd.read_csv(
                handle, dtype=str, low_memory=False, keep_default_na=False
            )
        for column in ("QYEAR", *_KEYS):
            cells = table[column]
            # Historical missing keys identify no record. Validate every
            # other token before filtering by quarter or dropping rows.
            present = ~cells.str.strip().isin(["", "."])
            ids = whole_ids(cells[present], f"{name}: {column}")
            table[column] = pd.Series(ids, index=cells.index[present])
        return table.loc[table["QYEAR"] == qyear]

    opb = read("opb")
    properties = opb.assign(
        PROP_NOB=_property_numbers(opb["PROP_NOB"], f"opb{yy} PROP_NOB"),
        cls=_owny_class(opb["OWNYB"], "OPB"),
    )[["NEWID", "PROP_NOB", "cls"]].dropna(subset=["PROP_NOB"])
    properties = properties.drop_duplicates()
    if properties.duplicated(["NEWID", "PROP_NOB"]).any():
        raise ValueError(f"opb{yy}: a property carries two codes")
    lookup = properties.set_index(["NEWID", "PROP_NOB"])["cls"]

    def by_property(newid: pd.Series, number: pd.Series) -> pd.Series:
        index = pd.MultiIndex.from_arrays([newid, number])
        return pd.Series(
            lookup.reindex(index).to_numpy(), index=newid.index
        ).fillna("unknown")

    tables, owny = (
        {},
        sorted(
            int(v)
            for v in pd.to_numeric(opb["OWNYB"], errors="coerce")
            .dropna()
            .unique()
        ),
    )
    for rtype, sections in EXPN_SECTIONS.items():
        parts = []
        for stem, column in sections:
            table = read(stem)
            codes = {}
            if rtype == "UTC":
                number = _property_numbers(table[column], f"utc{yy} {column}")
                linked = number.between(1, min(_WHATPROP) - 1)
                cls = _coded_class(
                    number.where(~linked), _WHATPROP, f"utc{yy}"
                )
                cls[linked] = by_property(table["NEWID"], number)[linked]
                codes["whatprop"] = number.where(~linked).to_numpy()
            elif rtype == "CRB":
                number = _property_numbers(table[column], f"crb{yy} {column}")
                linked = number.between(1, min(_CRMPROPI) - 1)
                cls = _coded_class(
                    number.where(~linked), _CRMPROPI, f"crb{yy}"
                )
                cls[linked] = by_property(table["NEWID"], number)[linked]
            elif rtype == "RNT":
                cls = _coded_class(table[column], _SAMP_UN, f"rnt{yy}")
            elif rtype == "INB":
                found = pd.DataFrame(
                    {
                        k: by_property(
                            table["NEWID"],
                            _property_numbers(
                                table[f"{column}{k}"], f"inb{yy} {column}{k}"
                            ),
                        )
                        for k in range(1, 7)
                    }
                )
                cls = pd.Series("unknown", index=table.index)
                for name in reversed(_PRECEDENCE):
                    cls[(found == name).any(axis=1)] = name
                least = pd.Series("unknown", index=table.index)
                for name in _PRECEDENCE:
                    least[(found == name).any(axis=1)] = name
            else:
                cls = _owny_class(table[column], f"{stem}{yy}")
            parts.append(
                table[_KEYS].assign(
                    cls=cls.to_numpy(),
                    cls_least=(least if rtype == "INB" else cls).to_numpy(),
                    **codes,
                )
            )
        tables[rtype] = _unique_keys(
            pd.concat(parts, ignore_index=True), f"{rtype} {year}Q{quarter}"
        )
    return tables, {"opb_property_codes": owny}


def load_detailed_items(fmli: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """A quarter's MTBI records for the threshold summaries, with classes.

    ``fmli`` must come from :func:`spm_calculator.ce_threshold.load_ce_quarter`
    with all its columns. The records must reproduce every leaf, composite
    and memo summary of :data:`LEAF_UCCS`, :data:`COMPOSITES` and
    :data:`MEMOS` for every unit within :data:`REPRODUCTION_TOLERANCE`,
    beyond the units :data:`KNOWN_EXCEPTIONS` allows. That check is the
    guard against a UCC the sets miss. On the files from 2023Q2 that still
    carry UCC 790240 (vintage B), FMLI's food at home sums 790240 and
    190904, so the main food rule, which starts at 2024Q2, covers them only
    if each unit's 790240 is 80 percent of its 790210; the check records
    the largest gap and stops beyond the tolerance. Summaries read as
    :func:`_summary_amount` reads them: a blank is zero. The original
    CSV tokens are checked before accepting pandas' missing values.

    Returns:
        The records (``ce_year``, ``ce_quarter``, ``NEWID``, ``UCC``,
        ``leaf``, ``amount`` as an outlay, ``expn_class`` and
        ``expn_class_least`` codes, and ``whatprop``, a utility-section
        record's ``WHATPROP`` code, 40-43, or 0 for a property number, a
        blank or another section), less the food-away and telephone
        records no rule reads, with the apparel records outside FMLI's
        apparel summary (:data:`APPAREL_LEAF`), and a record of the checks:
        units, records,
        the largest gap per summary, linked records by EXPN section, shelter and
        utility records and dollars outside every EXPN section by leaf,
        records by class and, on vintage B files, the largest gap between
        UCC 790240 and 80 percent of 790210 (``None`` elsewhere).

    Raises:
        ValueError: On a missing source, a quarter outside :data:`COVERAGE`, an
            FMLI or record ``NEWID`` that :func:`whole_ids` refuses in the
            file or supplied frame or that reads as another
            unit as a number, a repeated ``NEWID``, a
            record for a unit not in ``fmli``, a nonfinite cost, summary text
            that is neither a number nor blank (``True`` and ``False``
            included), a nonfinite gap or a summary the records miss, a record
            of a :data:`LEAF_UCCS` UCC in an EXPN section that fails to link, a
            property number that is not a whole number from 1 up, an EXPN code
            outside the dictionary (whole property numbers above its 06
            allowed, see :func:`expn_classes`), a shelter or utility record
            from a section outside :data:`EXPN_SECTIONS` and
            :data:`OTHER_SECTIONS`, an apparel record or summary
            :func:`_apparel_records` refuses, or, on a vintage B file, a unit
            whose UCC 790240 misses 80 percent of its 790210.
    """
    source = fmli.attrs.get("source") or {}
    bundle, member = source.get("bundle_path"), source.get("member")
    bundle_year = source.get("bundle_year")
    if not bundle or not member or bundle_year is None:
        raise ValueError(
            "FMLI frame lacks attrs['source'] from load_ce_quarter"
        )
    collection = fmli[["ce_year", "ce_quarter"]].drop_duplicates()
    if len(collection) != 1:
        raise ValueError(f"{member}: expected one collection quarter")
    year, quarter = (int(v) for v in collection.iloc[0])
    table = LEAF_UCCS[vintage(year, quarter)]
    newids = pd.Series(
        whole_ids(fmli["NEWID"], f"{member}: NEWIDs"), index=fmli.index
    )
    if not newids.is_unique:
        raise ValueError(f"{member}: NEWID repeats")
    leaf_of = {ucc: leaf for leaf, uccs in table.items() for ucc in uccs}
    with zipfile.ZipFile(bundle) as archive:
        summaries = {*table, *COMPOSITES, *MEMOS, "APPAR"}
        if (year, quarter) < APPAREL_BREAK:
            summaries.add("OTHAPL")
        check_fmli_tokens(
            archive, member, {col for name in summaries for col in pair(name)}
        )
        target = mtbi_member(member)
        with archive.open(target) as handle:
            mtbi = pd.read_csv(
                handle,
                usecols=["NEWID", "SEQNO", "ALCNO", "RTYPE", "UCC", "COST"],
                dtype=str,
                low_memory=False,
            )
        # whole_ids reads NEWIDs as the file writes them, in plain digits:
        # numeric_keys would read 1.0000000000000001 as unit 1.
        written = mtbi["NEWID"]
        mtbi = numeric_keys(mtbi, [*_KEYS, "UCC"])
        apparel, apparel_check = _apparel_records(
            mtbi.assign(NEWID=written), newids, fmli, member, year, quarter
        )
        kept = mtbi["UCC"].isin(list(leaf_of)).to_numpy()
        mtbi = mtbi.loc[kept].reset_index(drop=True)
        written = written.loc[kept].reset_index(drop=True)
        classes, expn_check = expn_classes(archive, bundle_year, year, quarter)
    cost = pd.to_numeric(mtbi["COST"], errors="raise").to_numpy(dtype=float)
    if not np.isfinite(cost).all():
        raise ValueError(f"{target}: costs must be finite")
    if mtbi["NEWID"].isna().any():
        raise ValueError(f"{target}: a record lacks its NEWID")
    record_unit = whole_ids(written, f"{target}: NEWIDs")
    # The EXPN merges below key on numeric_keys' NEWIDs, so those must be
    # the units the records write.
    if not (mtbi["NEWID"].to_numpy(dtype=float) == record_unit).all():
        raise ValueError(
            f"{target}: NEWIDs read as numbers name other units than the "
            "file writes"
        )
    unknown = pd.Index(record_unit).difference(pd.Index(newids.to_numpy()))
    if len(unknown):
        raise ValueError(
            f"{target}: {len(unknown)} units with records are not in {member}"
        )
    ucc = mtbi["UCC"].to_numpy(dtype=np.int64)
    leaf = np.array([leaf_of[u] for u in ucc], dtype=object)
    amount = np.where(np.isin(leaf, NEGATED_LEAVES), -cost, cost)

    # Classes from EXPN.
    rtype = mtbi["RTYPE"].fillna("").str.strip().to_numpy()
    expn = np.full(len(mtbi), _CLASS["none"], dtype=np.int8)
    least = expn.copy()
    whatprop = np.zeros(len(mtbi), dtype=np.int8)
    linked = {}
    for section, keyed in classes.items():
        use = rtype == section
        if not use.any():
            continue
        joined = mtbi.loc[use, _KEYS].merge(
            keyed, on=_KEYS, how="left", validate="many_to_one"
        )
        unlinked = int(joined["cls"].isna().sum())
        if unlinked:
            raise ValueError(
                f"{target}: {unlinked} {section} records do not link to "
                "their EXPN rows"
            )
        expn[use] = [_CLASS[c] for c in joined["cls"]]
        least[use] = [_CLASS[c] for c in joined["cls_least"]]
        if "whatprop" in joined:
            whatprop[use] = joined["whatprop"].fillna(0).to_numpy(np.int8)
        linked[section] = int(use.sum())

    # Shelter and utility records outside every EXPN section.
    property_item = np.isin(leaf, SHELTER_LEAVES + UTILITY_LEAVES)
    outside = property_item & ~np.isin(rtype, list(classes))
    unexpected = sorted(set(rtype[outside]) - set(OTHER_SECTIONS))
    if unexpected:
        raise ValueError(
            f"{target}: shelter or utility records come from sections "
            f"{unexpected}, which carry no known property code"
        )
    sectionless = {
        name: {
            "records": int((outside & (leaf == name)).sum()),
            "dollars": float(amount[outside & (leaf == name)].sum()),
        }
        for name in sorted(set(leaf[outside]))
    }

    # Reproduction check.
    units = pd.Index(newids.to_numpy())
    position = units.get_indexer(record_unit)
    sums = {
        name: np.bincount(
            position[leaf == name],
            weights=amount[leaf == name],
            minlength=len(units),
        )
        for name in table
    }
    targets = {name: (name,) for name in table if name != "grocery_memo"}
    targets.update(
        {
            name: parts
            for name, parts in COMPOSITES.items()
            if all(part in table for part in parts)
        }
    )
    allowed = KNOWN_EXCEPTIONS.get((year, quarter), {})
    gaps, failures = {}, {}
    for name, parts in {**targets, **{m: None for m in MEMOS}}.items():
        pq, cq = pair(name)
        if pq not in fmli or cq not in fmli:
            if name == "FDHOME" and "GROCER" in table:
                continue
            raise ValueError(f"{member} lacks {pq}/{cq}")
        summary = (
            _summary_amount(fmli, pq, member)
            + _summary_amount(fmli, cq, member)
        ).to_numpy(dtype=float)
        if parts is None:
            use = np.isin(ucc, MEMOS[name])
            ours = np.bincount(
                position[use], weights=amount[use], minlength=len(units)
            )
        else:
            ours = sum(sums[part] for part in parts)
        gap = np.abs(ours - summary)
        if not np.isfinite(gap).all():
            raise ValueError(
                f"{member}: {name} reproduction has a nonfinite gap"
            )
        gaps[name] = float(gap.max(initial=0.0))
        over = int((gap > REPRODUCTION_TOLERANCE).sum())
        if over > allowed.get(name, 0):
            failures[name] = over
    if failures:
        raise ValueError(
            f"{target}: MTBI records miss FMLI summaries for {failures} "
            f"units beyond {REPRODUCTION_TOLERANCE} dollars"
        )
    grocery_gap = None
    if vintage(year, quarter) == "B":

        def by_unit(code: int) -> np.ndarray:
            use = ucc == code
            return np.bincount(
                position[use], weights=amount[use], minlength=len(units)
            )

        grocery_gap = float(
            np.abs(
                by_unit(790240) - FOOD_AT_HOME_GROCERY_SHARE * by_unit(790210)
            ).max(initial=0.0)
        )
        if grocery_gap > REPRODUCTION_TOLERANCE:
            raise ValueError(
                f"{target}: UCC 790240 misses 80 percent of 790210 by "
                f"{grocery_gap} dollars"
            )

    keep = ~np.isin(leaf, _UNUSED_LEAVES) & ~(
        np.isin(leaf, ("FDHOME", "GROCER", "grocery_memo"))
        & ~np.isin(ucc, _FOOD_UCCS)
    )
    records = pd.DataFrame(
        {
            "ce_year": np.int16(year),
            "ce_quarter": np.int8(quarter),
            "NEWID": record_unit[keep],
            "UCC": ucc[keep].astype(np.int32),
            "leaf": pd.Categorical(leaf[keep], categories=LEAVES),
            "amount": amount[keep],
            "expn_class": expn[keep],
            "expn_class_least": least[keep],
            "whatprop": whatprop[keep],
        }
    )
    records = pd.concat([records, apparel], ignore_index=True)
    check = {
        "quarter": f"{year}Q{quarter}",
        "vintage": vintage(year, quarter),
        "units": len(fmli),
        "records": int(len(mtbi)),
        "tolerance_dollars": REPRODUCTION_TOLERANCE,
        "largest_unit_gap_dollars": gaps,
        "grocery_allocation_gap_dollars": grocery_gap,
        "allowed_exceptions": dict(allowed),
        "linked_records": linked,
        "shelter_and_utility_records_outside_expn_sections": sectionless,
        "records_by_class": {
            name: int((expn == code).sum())
            for code, name in enumerate(EXPN_CLASSES)
        },
        "apparel": apparel_check,
        **expn_check,
    }
    return records, check


def check_fmli_tokens(
    archive: zipfile.ZipFile, member: str, summaries: set[str]
) -> None:
    """Check IDs before float inference and summaries before NA inference."""
    columns = {"NEWID", *summaries}
    with archive.open(member) as handle:
        raw = pd.read_csv(
            handle,
            usecols=columns.__contains__,
            dtype=str,
            keep_default_na=False,
        )
    whole_ids(raw["NEWID"], f"{member}: NEWIDs")
    for column in raw.columns:
        if column in summaries:
            _summary_amount(raw, column, member)


def _summary_amount(fmli: pd.DataFrame, column: str, member: str) -> pd.Series:
    """An FMLI summary column as numbers, a blank cell as zero.

    Any other text stops the loader, ``True`` and ``False`` among it,
    though pandas reads those as booleans.
    """
    message = f"{member}: {column} must contain numeric values or blanks"
    if _holds_booleans(fmli[column]):
        raise ValueError(message)
    cells = fmli[column].replace(r"^\s*$", np.nan, regex=True)
    try:
        return pd.to_numeric(cells, errors="raise").fillna(0.0)
    except (ValueError, OverflowError) as error:
        raise ValueError(message) from error


def _apparel_records(
    mtbi: pd.DataFrame,
    newids: pd.Series,
    fmli: pd.DataFrame,
    member: str,
    year: int,
    quarter: int,
) -> tuple[pd.DataFrame, dict]:
    """A quarter's apparel records outside FMLI's apparel summary, as
    :data:`APPAREL_LEAF` records, and a record of the check.

    :func:`apparel_uccs` splits the quarter's listed codes into those the
    summary sums and those it leaves out. The first must reproduce the
    summary for every unit within :data:`REPRODUCTION_TOLERANCE`, so adding
    the second counts no dollar twice. Before :data:`APPAREL_BREAK` the ten
    other-apparel codes must also reproduce FMLI's ``OTHAPL`` on their own;
    later files carry no ``OTHAPL``.

    Raises:
        ValueError: On a missing summary column, nonnumeric summary text,
            a nonfinite cost or gap, a record ``NEWID`` that
            :func:`whole_ids` refuses, a unit not in ``newids``, a record of
            an apparel code the quarter's lists leave out, or a unit whose
            summary the codes miss.
    """
    summed, omitted = apparel_uccs(year, quarter)
    known = {*_APPAREL_LISTED, *APPAREL_GLOBAL_UCCS}
    rows = mtbi.loc[mtbi["UCC"].isin(list(known)), ["NEWID", "UCC", "COST"]]
    ucc = rows["UCC"].to_numpy(dtype=np.int64)
    cost = pd.to_numeric(rows["COST"], errors="raise").to_numpy(dtype=float)
    if not np.isfinite(cost).all():
        raise ValueError(f"{member}: apparel costs must be finite")
    stray = sorted({int(u) for u in ucc} - {*summed, *omitted})
    if stray:
        raise ValueError(
            f"{member}: apparel records carry UCCs {stray}, which the "
            "quarter's lists leave out"
        )
    unit = whole_ids(rows["NEWID"], f"{member}: apparel record NEWIDs")
    units = pd.Index(newids.to_numpy())
    position = units.get_indexer(unit)
    if (position < 0).any():
        raise ValueError(f"{member}: apparel records name unknown units")

    def largest_gap(name: str, codes: tuple) -> float:
        pq, cq = pair(name)
        if pq not in fmli or cq not in fmli:
            raise ValueError(f"{member} lacks {pq}/{cq}")
        summary = (
            _summary_amount(fmli, pq, member)
            + _summary_amount(fmli, cq, member)
        ).to_numpy(dtype=float)
        use = np.isin(ucc, codes)
        gap = np.abs(
            np.bincount(position[use], weights=cost[use], minlength=len(units))
            - summary
        )
        if not np.isfinite(gap).all():
            raise ValueError(
                f"{member}: {name} reproduction has a nonfinite gap"
            )
        over = int((gap > REPRODUCTION_TOLERANCE).sum())
        if over:
            raise ValueError(
                f"{member}: MTBI apparel records miss FMLI's {name} for "
                f"{over} units beyond {REPRODUCTION_TOLERANCE} dollars"
            )
        return float(gap.max(initial=0.0))

    gap = largest_gap("APPAR", summed)
    other_gap = (
        None
        if (int(year), int(quarter)) >= APPAREL_BREAK
        else largest_gap("OTHAPL", APPAREL_TEN_UCCS)
    )
    out = ~np.isin(ucc, summed)
    records = pd.DataFrame(
        {
            "ce_year": np.int16(year),
            "ce_quarter": np.int8(quarter),
            "NEWID": unit[out],
            "UCC": ucc[out].astype(np.int32),
            "leaf": pd.Categorical(
                [APPAREL_LEAF] * int(out.sum()), categories=LEAVES
            ),
            "amount": cost[out],
            "expn_class": np.int8(_CLASS["none"]),
            "expn_class_least": np.int8(_CLASS["none"]),
            "whatprop": np.int8(0),
        }
    )
    return records, {
        "largest_unit_gap_dollars": gap,
        "largest_other_apparel_gap_dollars": other_gap,
        "records_outside_summary": {
            str(code): int((ucc[out] == code).sum()) for code in omitted
        },
        "dollars_outside_summary": float(cost[out].sum()),
    }


# --- Tagging and write-back ----------------------------------------------
HOME_CLASSES = (
    "unknown",
    "current",
    "former_home",
    "other_property",
    "vacation",
)
_HOME = {name: code for code, name in enumerate(HOME_CLASSES)}
_HOME_OF = np.array(
    [
        _HOME[
            {
                "none": "unknown",
                "unknown": "unknown",
                "current": "current",
                "former_home": "former_home",
                "vacation": "vacation",
                "rented_vacation": "vacation",
                "other_rental": "other_property",
                "not_owned_or_rented": "other_property",
                "land_or_business": "other_property",
            }[name]
        ]
        for name in EXPN_CLASSES
    ],
    dtype=np.int8,
)


def record_classes(records: pd.DataFrame, steps: "ItemSteps") -> np.ndarray:
    """Each record's EXPN class code under ``insurance_precedence``."""
    if steps.insurance_precedence == "least_current":
        return records["expn_class_least"].to_numpy()
    return records["expn_class"].to_numpy()


def home_class(
    expn_class: np.ndarray,
    cutenure: np.ndarray,
    steps: "ItemSteps" = None,
) -> np.ndarray:
    """Each record's ``home_class`` code (:data:`HOME_CLASSES`).

    For rent-free units (``CUTENURE`` 5), ``rent_free_unowned`` says whether
    records coded for a property neither owned nor rented (utilities and
    repair and maintenance records alike) count as the current home, and
    ``rent_free_vacation`` whether records coded for a rented vacation
    property do.
    """
    steps = ItemSteps() if steps is None else steps
    out = _HOME_OF[np.asarray(expn_class, dtype=np.int64)].copy()
    rent_free = np.asarray(cutenure) == 5
    current = [
        _CLASS[name]
        for name, rule in (
            ("rented_vacation", steps.rent_free_vacation),
            ("not_owned_or_rented", steps.rent_free_unowned),
        )
        if rule == "current"
    ]
    out[rent_free & np.isin(expn_class, current)] = _HOME["current"]
    return out


def tag_records(
    records: pd.DataFrame, cutenure: np.ndarray, steps: ItemSteps
) -> np.ndarray:
    """Each record's reason code (:data:`REASONS`); 0 keeps it.

    ``cutenure`` gives each record's unit's ``CUTENURE``.
    """
    ucc = records["UCC"].to_numpy()
    leaf = records["leaf"].astype(str).to_numpy()
    expn = record_classes(records, steps)
    tenure = np.asarray(cutenure, dtype=float)
    owner = np.isin(tenure, OWNER_CODES)
    renter = tenure == 4
    rent_free = tenure == 5
    home = home_class(
        expn,
        tenure,
        steps,
    )
    # For codes 1-4 the shield sits on the current-residence switch, so
    # turning it off drops every use of the property codes; rent-free units
    # keep theirs, which follow the two rent-free switches.
    shield = (home == _HOME["current"]) & (steps.current_residence | rent_free)
    no_code = np.isin(ucc, NO_PROPERTY_CODE_UCCS) & (
        steps.no_property_code == "keep"
    )
    unresolved = (expn == _CLASS["unknown"]) & (
        steps.unresolved_property == "drop"
    )
    utility = np.isin(leaf, UTILITY_LEAVES)
    rented_vacation = np.isin(ucc, RENTED_VACATION_UTILITY_UCCS) | (
        steps.current_residence & (expn == _CLASS["rented_vacation"])
    )
    exempt = (
        renter
        & utility
        & (steps.renter_utilities == "garner2021")
        & ~rented_vacation
    )
    open_ = ~shield & ~exempt
    # Property codes speak to shelter and utility outlays only.
    property_item = np.isin(leaf, SHELTER_LEAVES + UTILITY_LEAVES)
    by_code = steps.current_residence & property_item
    vacation_ucc = (
        np.isin(leaf, ("OTHLOD", "MRTPRNO"))
        & ~np.isin(ucc, OTHER_LODGING_UCCS)
    ) | np.isin(
        ucc, OWNED_VACATION_UTILITY_UCCS + RENTED_VACATION_UTILITY_UCCS
    )
    cross = (
        owner & ((leaf == "RNTXRP") | np.isin(ucc, RENTER_UTILITY_UCCS))
    ) | (
        renter
        & (
            np.isin(leaf, OWNED_HOME_LEAVES)
            | np.isin(ucc, OWNED_HOME_UTILITY_UCCS)
        )
    )
    conditions = [
        steps.pay & np.isin(ucc, PAY_UCCS),
        steps.other_lodging & np.isin(ucc, OTHER_LODGING_UCCS),
        steps.vacation
        & open_
        & (vacation_ucc | (by_code & (home == _HOME["vacation"]))),
        steps.home_equity & np.isin(ucc, HOME_EQUITY_ALL),
        steps.cross_tenure & open_ & cross & ~no_code,
        by_code & steps.former_home & open_ & (home == _HOME["former_home"]),
        by_code
        & steps.other_property
        & open_
        & ((home == _HOME["other_property"]) | unresolved),
    ]
    reason = np.select(
        [np.broadcast_to(c, ucc.shape) for c in conditions],
        list(range(1, len(REASONS))),
        0,
    ).astype(np.int8)
    if np.isin(ucc[reason > 0], TELEPHONE_UCCS).any():
        raise AssertionError("A property rule tagged telephone service")
    if (leaf[reason > 0] == APPAREL_LEAF).any():
        raise AssertionError("A rule tagged an apparel record")
    return reason


def _total(frame: pd.DataFrame, summary: str) -> np.ndarray:
    pq, cq = pair(summary)
    return (frame[pq].fillna(0) + frame[cq].fillna(0)).to_numpy(dtype=float)


def _has_data(frame: pd.DataFrame, summary: str) -> np.ndarray:
    pq, cq = pair(summary)
    if pq not in frame and cq not in frame:
        return np.zeros(len(frame), dtype=bool)
    return frame[[pq, cq]].notna().any(axis=1).to_numpy()


def _write(
    out: pd.DataFrame,
    summary: str,
    values: np.ndarray,
    where: Optional[np.ndarray] = None,
) -> None:
    """Write a total into the summary's this-quarter column, zero into last
    quarter's; rows outside ``where`` stay missing."""
    pq, cq = pair(summary)
    values = np.asarray(values, dtype=float)
    if where is None:
        out[pq], out[cq] = 0.0, values
    else:
        out[pq] = np.where(where, 0.0, np.nan)
        out[cq] = np.where(where, values, np.nan)


def window_records(records: Mapping, quarters) -> pd.DataFrame:
    """The records of a window's quarters, from :func:`load_detailed_items`
    results keyed by (year, quarter)."""
    return pd.concat([records[q] for q in quarters], ignore_index=True)


def _unit_rows(frame: pd.DataFrame, records: pd.DataFrame) -> np.ndarray:
    """Each record's row in ``frame``."""
    frame_key, record_key = (
        pd.MultiIndex.from_arrays(
            [
                pd.to_numeric(table[c], errors="raise").to_numpy(
                    dtype=np.int64
                )
                for c in ("ce_year", "ce_quarter", "NEWID")
            ]
        )
        for table in (frame, records)
    )
    if not frame_key.is_unique:
        raise ValueError("Units repeat within a quarter")
    row = frame_key.get_indexer(record_key)
    if (row < 0).any():
        raise ValueError(
            f"{int((row < 0).sum())} records name units not in the frame"
        )
    return row


def apparel_dollars(
    frame: pd.DataFrame, records: pd.DataFrame, rule: str
) -> np.ndarray:
    """Each unit's three-month dollars an apparel rule adds to FMLI's
    summary (:data:`APPAREL_RULES`).

    Raises:
        ValueError: On an unknown rule.
        AssertionError: If an :data:`APPAREL_LEAF` record's code is one its
            collection quarter's summary already sums.
    """
    if rule not in APPAREL_RULES:
        raise ValueError(f"apparel must be one of {APPAREL_RULES}")
    outside = records.loc[(records["leaf"] == APPAREL_LEAF).to_numpy()]
    ucc = outside["UCC"].to_numpy()
    first_year, first_quarter = APPAREL_BREAK
    after = (
        outside["ce_year"].to_numpy(dtype=np.int64) * 10
        + outside["ce_quarter"].to_numpy(dtype=np.int64)
    ) >= first_year * 10 + first_quarter
    ten = after & np.isin(ucc, APPAREL_TEN_UCCS)
    listed = (
        ten
        | (after & np.isin(ucc, APPAREL_SUITS_UCCS))
        | (~after & np.isin(ucc, APPAREL_SHIRT_UCCS))
    )
    if not listed.all():
        raise AssertionError("An apparel record sits inside FMLI's summary")
    use = {
        "fmli": np.zeros(len(outside), dtype=bool),
        "ten_codes": ten,
        "groupings": listed,
    }[rule]
    return np.bincount(
        _unit_rows(frame, outside)[use],
        weights=outside["amount"].to_numpy(dtype=float)[use],
        minlength=len(frame),
    ).astype(float)


def add_apparel(
    frame: pd.DataFrame, records: pd.DataFrame, rule: str
) -> pd.DataFrame:
    """``frame`` with a rule's apparel dollars added to this quarter's
    ``APPAR`` column; units with none keep theirs untouched."""
    added = apparel_dollars(frame, records, rule)
    out = frame.copy()
    if rule == "fmli":
        return out
    _, cq = pair("APPAR")
    if cq not in out:
        raise ValueError(f"The apparel rule needs {cq}")
    have = added != 0
    base = pd.to_numeric(out[cq], errors="coerce").to_numpy(dtype=float)
    out[cq] = np.where(have, np.nan_to_num(base) + added, base)
    return out


def build_detailed_items(
    frame: pd.DataFrame, records: pd.DataFrame, steps: ItemSteps
) -> pd.DataFrame:
    """FMLI rows with the kept food, shelter and utilities written back.

    ``frame`` holds raw FMLI rows (any quarters in :data:`COVERAGE`) with
    :data:`ITEM_FRAME_COLUMNS`; ``records`` holds every record
    :func:`load_detailed_items` returns for those quarters' units. Each
    kept summary is FMLI's total (last plus this quarter) less the records
    removed from it, written to the this-quarter column with zero in last
    quarter's, so with :meth:`ItemSteps.all_off` every pair sums to FMLI's
    exactly.

    Each rule's switch also zeroes the summaries below, so
    :func:`spm_calculator.ce_bls_shares.apply_bls_paper_definition` changes
    nothing after them: ``pay`` zeroes ``RNTAPY`` (moving any kept cents to
    ``RNTXRP``) and ``FDMAP``; ``other_lodging`` with ``vacation`` zeroes
    ``OTHLOD``, moving shielded current-home amounts to ``OWNDWE``;
    ``vacation`` zeroes ``MRTPRNO`` (to ``EMRTPNO``) and the vacation
    utility memos, whose kept amounts ``UTIL`` holds. The
    :data:`~spm_calculator.ce_bls_shares.HOME_EQUITY_INPUTS` columns hold
    the kept home-equity amounts. The food rule writes ``FOOD`` for every
    row and sets ``GROCER`` missing. ``TELEPH`` stays, and so does ``APPAR``
    unless ``apparel`` adds the codes it leaves out (:func:`add_apparel`).

    Returns:
        A copy of ``frame`` with those columns and :data:`REPORT_COLUMNS`.

    Raises:
        ValueError: On missing columns, repeated units, or a record whose
            unit is not in ``frame``.
    """
    if not isinstance(steps, ItemSteps):
        raise TypeError("steps must be an ItemSteps")
    missing = [c for c in _REQUIRED_FRAME if c not in frame]
    if missing:
        raise ValueError(f"The item build needs FMLI columns {missing}")
    n = len(frame)
    row = _unit_rows(frame, records)
    cutenure = pd.to_numeric(frame["CUTENURE"], errors="coerce").to_numpy(
        dtype=float
    )
    reason = tag_records(records, cutenure[row], steps)
    ucc = records["UCC"].to_numpy()
    leaf = records["leaf"].astype(str).to_numpy()
    amount = records["amount"].to_numpy(dtype=float)

    def per_row(mask: np.ndarray) -> np.ndarray:
        # bincount returns integers when no record matches.
        return np.bincount(
            row[mask], weights=amount[mask], minlength=n
        ).astype(float)

    removed = reason > 0
    rem = {name: per_row(removed & (leaf == name)) for name in LEAVES}
    by_reason = {
        name: per_row(reason == code)
        for code, name in enumerate(REASONS)
        if code
    }
    leaf_total = sum(rem[name] for name in LEAVES)
    reason_total = sum(by_reason.values())
    if np.abs(leaf_total - reason_total).max(initial=0.0) > 1e-6:
        raise AssertionError("Removed dollars by leaf and by reason differ")

    out = add_apparel(frame, records, steps.apparel)
    kept = {
        "MRTINT": _total(frame, "MRTINT") - rem["MRTINT"],
        "OWNDWE": _total(frame, "OWNDWE")
        - (rem["MRTINT"] + rem["PROPTX"] + rem["MRPINS"]),
        "RNTXRP": _total(frame, "RNTXRP") - rem["RNTXRP"],
        "RNTAPY": _total(frame, "RNTAPY") - rem["RNTAPY"],
        "RENDWE": _total(frame, "RENDWE") - (rem["RNTXRP"] + rem["RNTAPY"]),
        "OTHLOD": _total(frame, "OTHLOD") - rem["OTHLOD"],
        "SHELT": _total(frame, "SHELT")
        - (
            rem["MRTINT"]
            + rem["PROPTX"]
            + rem["MRPINS"]
            + rem["RNTXRP"]
            + rem["RNTAPY"]
            + rem["OTHLOD"]
        ),
        "EMRTPNO": _total(frame, "EMRTPNO") - rem["EMRTPNO"],
        "MRTPRNO": _total(frame, "MRTPRNO") - rem["MRTPRNO"],
        "UTIL": _total(frame, "UTIL")
        - sum(rem[name] for name in UTILITY_LEAVES),
        "UTILOWN": _total(frame, "UTILOWN")
        - per_row(removed & np.isin(ucc, UTILOWN_UCCS)),
        "UTILRNT": _total(frame, "UTILRNT")
        - per_row(removed & np.isin(ucc, UTILRNT_UCCS)),
        "FDMAP": _total(frame, "FDMAP") - rem["FDMAP"],
        "FDAWAY": _total(frame, "FDAWAY") - rem["FDMAP"],
    }
    if steps.pay:
        kept["RNTXRP"] = kept["RNTXRP"] + kept["RNTAPY"]
        kept["RNTAPY"] = np.zeros(n)
        kept["FDMAP"] = np.zeros(n)
    if steps.other_lodging and steps.vacation:
        kept["OWNDWE"] = kept["OWNDWE"] + kept["OTHLOD"]
        kept["OTHLOD"] = np.zeros(n)
    if steps.vacation:
        kept["EMRTPNO"] = kept["EMRTPNO"] + kept["MRTPRNO"]
        kept["MRTPRNO"] = np.zeros(n)
        kept["UTILOWN"] = np.zeros(n)
        kept["UTILRNT"] = np.zeros(n)
    for name in (
        "MRTINT",
        "OWNDWE",
        "RNTXRP",
        "RNTAPY",
        "RENDWE",
        "OTHLOD",
        "SHELT",
        "EMRTPNO",
        "MRTPRNO",
        "UTIL",
        "UTILOWN",
        "UTILRNT",
    ):
        _write(out, name, kept[name])
    for name in ("FDMAP", "FDAWAY"):
        _write(out, name, kept[name], _has_data(frame, name))

    # Food.
    has_grocer = _has_data(frame, "GROCER")
    if "FOODPQ" in frame or "FOODCQ" in frame:
        old_food = np.where(
            has_grocer,
            FOOD_AT_HOME_GROCERY_SHARE * _total_if(frame, "GROCER")
            + kept["FDAWAY"],
            _total(frame, "FOOD") - rem["FDMAP"],
        )
    else:
        old_food = (
            FOOD_AT_HOME_GROCERY_SHARE * _total_if(frame, "GROCER")
            + kept["FDAWAY"]
        )
    change = np.zeros(n)
    if steps.food_at_home == "fmli":
        if "FOODPQ" in frame or "FOODCQ" in frame:
            _write(
                out,
                "FOOD",
                _total(frame, "FOOD") - rem["FDMAP"],
                _has_data(frame, "FOOD"),
            )
    else:
        quarter_key = (
            pd.to_numeric(frame["ce_year"]).to_numpy() * 10
            + pd.to_numeric(frame["ce_quarter"]).to_numpy()
        )
        if steps.food_at_home == "all_quarters":
            rewrite = np.ones(n, dtype=bool)
        elif steps.food_at_home == "grocery_only_from_2023q2":
            first_year, first_quarter = GROCERY_QUESTION_START
            rewrite = quarter_key >= first_year * 10 + first_quarter
        else:
            rewrite = quarter_key >= 20242
        grocery = per_row(ucc == 790210)
        prepared = (
            np.zeros(n)
            if steps.food_at_home == "grocery_only_from_2023q2"
            else per_row(ucc == 190904)
        )
        at_home = FOOD_AT_HOME_GROCERY_SHARE * grocery + prepared
        if has_grocer[~rewrite].any():
            raise ValueError("GROCER rows must take the food-at-home rule")
        new_food = np.where(rewrite, at_home + kept["FDAWAY"], old_food)
        if not np.isfinite(new_food).all():
            raise ValueError("Food is missing for rows the rule keeps")
        fdhome = np.where(rewrite, at_home, _total_if(frame, "FDHOME"))
        _write(out, "FOOD", new_food)
        _write(out, "FDHOME", fdhome)
        out["GROCERPQ"], out["GROCERCQ"] = np.nan, np.nan
        change = new_food - old_food

    for name, (pq, cq) in HOME_EQUITY_COLUMNS.items():
        uccs = HOME_EQUITY_UCCS[name]
        out[pq] = 0.0
        out[cq] = per_row((reason == 0) & np.isin(ucc, uccs))
    for code, name in enumerate(REASONS):
        if code:
            out[f"item_removed_{name}"] = by_reason[name]
    out["item_removed_from_food"] = rem["FDMAP"]
    out["item_removed_from_shelter"] = sum(
        rem[name] for name in SHELTER_LEAVES
    )
    out["item_removed_from_utilities"] = sum(
        rem[name] for name in UTILITY_LEAVES
    )
    out["item_food_at_home_change"] = change
    out["item_no_property_code_kept"] = per_row(
        (reason == 0) & np.isin(ucc, NO_PROPERTY_CODE_UCCS)
    )
    out["item_unclassified_kept"] = per_row(
        (reason == 0) & (record_classes(records, steps) == _CLASS["unknown"])
    )
    out["item_apparel_outside_summary"] = per_row(leaf == APPAREL_LEAF)
    for column in ("TELEPHPQ", "TELEPHCQ"):
        if column in frame and not out[column].equals(frame[column]):
            raise AssertionError("Telephone service changed")
    return out


def _total_if(frame: pd.DataFrame, summary: str) -> np.ndarray:
    pq, cq = pair(summary)
    if pq not in frame and cq not in frame:
        return np.zeros(len(frame))
    return _total(frame, summary)


def record_reasons(
    frame: pd.DataFrame, records: pd.DataFrame, steps: ItemSteps
) -> pd.DataFrame:
    """Dollars of records by reason, leaf and ``CUTENURE``, for receipts."""
    key = pd.MultiIndex.from_arrays(
        [
            pd.to_numeric(frame[c]).to_numpy(dtype=np.int64)
            for c in ("ce_year", "ce_quarter", "NEWID")
        ]
    )
    row = key.get_indexer(
        pd.MultiIndex.from_arrays(
            [
                records[c].to_numpy(dtype=np.int64)
                for c in ("ce_year", "ce_quarter", "NEWID")
            ]
        )
    )
    if (row < 0).any():
        raise ValueError("records name units not in the frame")
    tenure = pd.to_numeric(frame["CUTENURE"]).to_numpy(dtype=float)[row]
    reason = tag_records(records, tenure, steps)
    table = pd.DataFrame(
        {
            "reason": np.asarray(REASONS, dtype=object)[reason],
            "leaf": records["leaf"].astype(str).to_numpy(),
            "cutenure": tenure,
            "amount": records["amount"].to_numpy(),
        }
    )
    return table.groupby(["reason", "leaf", "cutenure"], as_index=False)[
        "amount"
    ].sum()


# --- Band reports ---------------------------------------------------------
def band_item_pieces(frame: pd.DataFrame) -> dict[str, dict[str, float]]:
    """In-band means of :data:`REPORT_COLUMNS` in threshold-year 2A2C
    dollars, pooled and by tenure.

    ``frame`` is a normalized expenditure frame built from
    :func:`build_detailed_items` output, which carries the report columns
    through the sample and construction stages.
    """
    factor = (
        4.0
        * frame["inflation_factor"].to_numpy(dtype=float)
        * (REFERENCE_RAW_SCALE / frame["equiv_scale"]).to_numpy(dtype=float)
    )
    weights = frame["ce_weight"].to_numpy(dtype=float)
    mask = band_mask(frame["fcsuti_2a2c"].to_numpy(dtype=float), weights)
    tenure = frame["tenure_type"].to_numpy(dtype=object)
    pieces = {
        c: frame[c].to_numpy(dtype=float) * factor for c in REPORT_COLUMNS
    }

    def means(use: np.ndarray) -> dict[str, float]:
        return {
            c.removeprefix("item_"): float(
                np.average(values[use], weights=weights[use])
            )
            for c, values in pieces.items()
        }

    out = {"pooled": means(mask)}
    for name in TENURES:
        use = mask & (tenure == name)
        out[name] = means(use) if use.any() else dict(out["pooled"])
    return out


def sample_item_totals(frame: pd.DataFrame) -> dict[str, dict[str, float]]:
    """Weighted annual means of :data:`REPORT_COLUMNS` over every sample
    unit, in collection-year dollars, by ``CUTENURE`` code."""
    weights = pd.to_numeric(frame["FINLWT21"]).to_numpy(dtype=float)
    code = pd.to_numeric(frame["CUTENURE"]).to_numpy()
    out = {}
    for value in sorted(set(code.tolist())):
        use = code == value
        out[str(int(value))] = {
            c.removeprefix("item_"): float(
                4.0
                * np.average(
                    frame[c].to_numpy(dtype=float)[use], weights=weights[use]
                )
            )
            for c in REPORT_COLUMNS
        }
    return out
