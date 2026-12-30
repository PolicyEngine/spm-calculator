"""Tests for the item-level food, shelter and utilities build.

Synthetic records only: a hand-built 2019Q3 bundle for the loader, and
seeded random records for the build's properties.
"""

from __future__ import annotations

import dataclasses
import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from spm_calculator import ce_detailed_items as items
from spm_calculator.ce_bls_shares import (
    HOME_EQUITY_COLUMNS,
    HOME_EQUITY_UCCS,
    apply_bls_paper_definition,
)
from spm_calculator.ce_detailed_items import (
    APPAREL_LEAF,
    APPAREL_SHIRT_UCCS,
    APPAREL_SUITS_UCCS,
    APPAREL_TEN_UCCS,
    EXPN_CLASSES,
    LEAF_UCCS,
    REASONS,
    ItemSteps,
    add_apparel,
    apparel_uccs,
    build_detailed_items,
    load_detailed_items,
    pair,
    tag_records,
)
from spm_calculator.ce_threshold import _food_expenditure, _sum_pair

ROOT = Path(__file__).resolve().parent.parent
COMPONENTS_RECEIPT = (
    ROOT
    / "spm_calculator/data/current/ce_inkind_bls_components_2019_2025.json"
)
REPLICATION_RECEIPT = (
    ROOT / "spm_calculator/data/current/ce_inkind_replication_2019_2025.json"
)
UNCERTAINTY_RECEIPT = (
    ROOT
    / "spm_calculator/data/current/ce_replicate_uncertainty_2019_2025.json"
)
CLASS = {name: code for code, name in enumerate(EXPN_CLASSES)}
RULES = (
    "pay",
    "other_lodging",
    "vacation",
    "home_equity",
    "cross_tenure",
    "former_home",
    "other_property",
)


#: The fields that hold an assumption about property codes: the default and
#: its alternative.
CODE_FIELDS = {
    "rent_free_vacation": items.RENT_FREE_VACATION_RULES,
    "rent_free_unowned": items.RENT_FREE_UNOWNED_RULES,
    "insurance_precedence": items.INSURANCE_PRECEDENCES,
    "unresolved_property": items.UNRESOLVED_PROPERTY_RULES,
    "no_property_code": items.NO_PROPERTY_CODE_RULES,
}


# --- Sets and switches ----------------------------------------------------
def test_vintages_cover_2014q2_to_2025q1_only():
    assert items.vintage(2014, 2) == "A"
    assert items.vintage(2023, 1) == "A"
    assert items.vintage(2023, 2) == "B"
    assert items.vintage(2024, 1) == "B"
    assert items.vintage(2024, 2) == "C"
    assert items.vintage(2025, 1) == "C"
    for year, quarter in ((2014, 1), (2025, 2)):
        with pytest.raises(ValueError, match="outside"):
            items.vintage(year, quarter)


def test_ucc_sets_follow_the_files_changes():
    a, b, c = (LEAF_UCCS[v] for v in "ABC")
    assert 790240 in a["FDHOME"] and 790240 in b["FDHOME"]
    assert "FDHOME" not in c and set(c["GROCER"]) == {790210, 190904}
    assert {220212, 240313, 240323} <= set(a["OTHLOD"])
    assert not {220212, 240313, 240323} & set(b["OTHLOD"])
    assert 320626 in b["OTHLOD"] and 320626 not in a["OTHLOD"]
    assert 230143 in c["MRPINS"] and 230142 not in c["MRPINS"]
    assert 230144 in c["RNTXRP"] and 230141 not in c["RNTXRP"]
    assert {270906, 270907} <= set(c["WATRPS"])
    assert {190905, 790400} <= set(b["FDXMAP"])
    for table in LEAF_UCCS.values():
        for leaf in items.UTILITY_LEAVES:
            assert not set(table[leaf]) & set(items.TELEPHONE_UCCS)
    # FMLI's vacation memos leave out the two vacation fuels.
    assert 250913 not in items.UTILOWN_UCCS
    assert 250914 not in items.UTILRNT_UCCS


def test_apparel_lists_split_the_groupings_at_2021q2():
    """Before the break FMLI's summary sums every listed code but the three
    shirt codes; from it, the three global codes, leaving out the ten and
    men's suits. Neither list shares a code with the other, or with a leaf."""
    for quarter in ((2014, 2), (2021, 1)):
        summed, omitted = apparel_uccs(*quarter)
        assert omitted == APPAREL_SHIRT_UCCS == (360420, 370125, 380315)
        assert set(APPAREL_TEN_UCCS + APPAREL_SUITS_UCCS) < set(summed)
        assert not set(items.APPAREL_GLOBAL_UCCS) & set(summed)
    for quarter in ((2021, 2), (2022, 1), (2025, 1)):
        summed, omitted = apparel_uccs(*quarter)
        assert summed == (720110, 720210, 720310)
        assert omitted == APPAREL_TEN_UCCS + APPAREL_SUITS_UCCS
        assert not set(summed) & set(omitted)
    assert len(APPAREL_TEN_UCCS) == 10 and APPAREL_SUITS_UCCS == (360110,)
    apparel = {*items._APPAREL_LISTED, *items.APPAREL_GLOBAL_UCCS}
    assert len(items._APPAREL_LISTED) == len(set(items._APPAREL_LISTED))
    for table in LEAF_UCCS.values():
        assert not apparel & {u for uccs in table.values() for u in uccs}
        assert APPAREL_LEAF not in table


def test_steps_validate_and_name_the_main_run():
    main = ItemSteps()
    assert main.apparel == ItemSteps.all_off().apparel == "fmli"
    assert ItemSteps.written_definition().apparel == "fmli"
    assert main.to_dict()["apparel"] == "fmli"
    with pytest.raises(ValueError, match="apparel"):
        ItemSteps(apparel="all")
    assert main.renter_utilities == items.RENTER_UTILITIES
    assert main.former_home is items.FORMER_HOME_DROPPED
    assert main.food_at_home == "from_2024q2"
    off = ItemSteps.all_off()
    assert not any(getattr(off, rule) for rule in RULES)
    written = ItemSteps.written_definition()
    assert written.pay and written.other_lodging and written.vacation
    assert written.renter_utilities == "garner2021"
    with pytest.raises(ValueError):
        ItemSteps(renter_utilities="all")
    with pytest.raises(ValueError):
        ItemSteps(food_at_home="sometimes")
    with pytest.raises(TypeError):
        ItemSteps(pay=1)
    # Each property-code assumption has one alternative, and no default
    # but the first.
    for field, allowed in CODE_FIELDS.items():
        assert getattr(main, field) == allowed[0]
        assert getattr(off, field) == allowed[0]
        assert getattr(written, field) == allowed[0]
        assert ItemSteps(**{field: allowed[1]}).to_dict()[field] == allowed[1]
        with pytest.raises(ValueError, match=field):
            ItemSteps(**{field: "other"})


# --- Loader on a hand-built bundle ---------------------------------------
#: (NEWID, SEQNO, ALCNO, RTYPE, UCC, COST): unit 1 owns its home with a
#: mortgage, unit 2 rents, unit 3 lives rent free.
RECORDS = [
    (1, 1, 1, "UTC", 260112, 100.0),  # owned-home electricity, property 1
    (1, 2, 1, "OPB", 220211, 300.0),  # property tax, current home
    (1, 3, 1, "OPB", 220211, 50.0),  # property tax, former home
    (1, 4, 1, "RNT", 210110, 400.0),  # rent for another unit
    (1, 5, 1, "MIS", 800700, 20.0),  # meals as pay
    (1, 6, 1, "TRB", 210210, 70.0),  # trip lodging
    (1, 7, 1, "UTC", 260113, 30.0),  # vacation electricity, property 3
    (1, 8, 1, "OPF", 830203, -90.0),  # home-equity loan principal
    (1, 9, 1, "OPF", 220313, 15.0),  # home-equity loan interest
    (2, 1, 1, "RNT", 210110, 900.0),  # rent, current home (SAMP_UN 1)
    (2, 2, 1, "UTC", 260111, 80.0),  # renter electricity, rented unit
    (2, 3, 1, "UTC", 260112, 25.0),  # owned-home code, not owned or rented
    (2, 4, 1, "UTC", 260114, 10.0),  # rented vacation property
    (3, 1, 1, "UTC", 260111, 40.0),  # not owned or rented
    (3, 2, 1, "UTC", 260114, 12.0),  # rented vacation property
    (3, 3, 1, "RNT", 800710, 600.0),  # rent as pay
]
#: Each unit's FMLI leaves, summed by hand.
LEAVES = {
    1: {
        "ELCTRC": 130.0,
        "PROPTX": 350.0,
        "RNTXRP": 400.0,
        "FDMAP": 20.0,
        "OTHLOD": 70.0,
        "EMRTPNO": 90.0,
        "MRTINT": 15.0,
        "UTILOWN": 30.0,
    },
    2: {"RNTXRP": 900.0, "ELCTRC": 115.0, "UTILRNT": 10.0},
    3: {"ELCTRC": 52.0, "UTILRNT": 12.0, "RNTAPY": 600.0},
}
SUMMARIES = (
    "FOOD", "FDHOME", "FDAWAY", "FDXMAP", "FDMAP", "SHELT", "OWNDWE",
    "MRTINT", "PROPTX", "MRPINS", "RENDWE", "RNTXRP", "RNTAPY", "OTHLOD",
    "EMRTPNO", "MRTPRNO", "UTIL", "NTLGAS", "ELCTRC", "ALLFUL", "FULOIL",
    "OTHFLS", "TELEPH", "WATRPS", "UTILOWN", "UTILRNT", "APPAR", "OTHAPL",
)  # fmt: skip


def hand_fmli(
    year: int = 2019, quarter: int = 3, leaves=LEAVES
) -> pd.DataFrame:
    rows = []
    for newid, cutenure in ((1, 1), (2, 4), (3, 5)):
        leaf = {name: leaves[newid].get(name, 0.0) for name in SUMMARIES}
        leaf["OWNDWE"] = leaf["MRTINT"] + leaf["PROPTX"] + leaf["MRPINS"]
        leaf["RENDWE"] = leaf["RNTXRP"] + leaf["RNTAPY"]
        leaf["SHELT"] = leaf["OWNDWE"] + leaf["RENDWE"] + leaf["OTHLOD"]
        leaf["UTIL"] = leaf["ELCTRC"]
        leaf["FDAWAY"] = leaf["FDMAP"]
        leaf["FOOD"] = leaf["FDAWAY"]
        row = {
            "NEWID": newid,
            "CUTENURE": cutenure,
            "ce_year": year,
            "ce_quarter": quarter,
        }
        for name, total in leaf.items():
            pq, cq = pair(name)
            row[pq], row[cq] = total / 4, total - total / 4
        rows.append(row)
    return pd.DataFrame(rows)


def expn_tables() -> dict[str, pd.DataFrame]:
    def table(rows, columns):
        frame = pd.DataFrame(
            rows, columns=["NEWID", "SEQNO", "ALCNO", *columns]
        )
        frame.insert(0, "QYEAR", 20193)
        return frame

    return {
        "opb": table(
            [(1, 2, 1, 1, 100), (1, 3, 1, 2, 200), (1, 20, 1, 3, 300)],
            ["PROP_NOB", "OWNYB"],
        ),
        "utc": table(
            [
                (1, 1, 1, 1),
                (1, 7, 1, 3),
                (2, 2, 1, 40),
                (2, 3, 1, 43),
                (2, 4, 1, 42),
                (3, 1, 1, 43),
                (3, 2, 1, 42),
            ],
            ["WHATPROP"],
        ),
        "rnt": table([(1, 4, 1, 2), (2, 1, 1, 1), (3, 3, 1, 1)], ["SAMP_UN"]),
        "mor": table([(1, 8, 1, 100)], ["OWNYF"]),
        "hel": table([(1, 9, 1, 100)], ["OWNYG"]),
        "oph": table([], ["OWNYH"]),
        "opi": table([], ["OWNYI"]),
        "opd": table([], ["OWNYD"]),
        "crb": table([], ["CRMPROPI"]),
        "inb": table([], [*(f"INSPRPY{k}" for k in range(1, 7)), "INSPTYPE"]),
    }


def hand_bundle(tmp_path, fmli=None, expn=None, records=RECORDS):
    fmli = hand_fmli() if fmli is None else fmli
    expn = expn_tables() if expn is None else expn
    mtbi = pd.DataFrame(
        records, columns=["NEWID", "SEQNO", "ALCNO", "RTYPE", "UCC", "COST"]
    )
    bundle = tmp_path / "intrvw19.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("intrvw19/fmli193.csv", fmli.to_csv(index=False))
        archive.writestr("intrvw19/mtbi193.csv", mtbi.to_csv(index=False))
        for stem, table in expn.items():
            archive.writestr(
                f"intrvw19/expn19/{stem}19.csv", table.to_csv(index=False)
            )
    fmli.attrs["source"] = {
        "bundle_path": str(bundle),
        "member": "intrvw19/fmli193.csv",
        "bundle_year": 2019,
    }
    return fmli


def kept(frame: pd.DataFrame, summary: str) -> np.ndarray:
    return _sum_pair(frame, *pair(summary)).to_numpy()


def test_loader_reproduces_and_classifies_the_hand_bundle(tmp_path):
    fmli = hand_bundle(tmp_path)
    records, check = load_detailed_items(fmli)
    assert check["largest_unit_gap_dollars"]["SHELT"] == 0.0
    assert check["linked_records"] == {
        "RNT": 3,
        "UTC": 7,
        "OPB": 2,
        "OPF": 2,
    }
    assert check["shelter_and_utility_records_outside_expn_sections"] == {
        "OTHLOD": {"records": 1, "dollars": 70.0}
    }
    # Only a policy covering several properties has two classes.
    assert (records["expn_class"] == records["expn_class_least"]).all()
    # Principal is stored as a negative cost; the loader records an outlay.
    principal = (records["NEWID"] == 1) & (records["UCC"] == 830203)
    assert records.loc[principal, "amount"].tolist() == [90.0]
    classes = records.groupby("NEWID")["expn_class"].apply(set)
    assert CLASS["former_home"] in classes[1]
    assert CLASS["vacation"] in classes[1]
    assert {CLASS["rented_vacation"], CLASS["not_owned_or_rented"]} <= (
        classes[3]
    )
    assert check["opb_property_codes"] == [100, 200, 300]


def test_main_rules_on_the_hand_bundle(tmp_path):
    fmli = hand_bundle(tmp_path)
    records, _ = load_detailed_items(fmli)
    frame = fmli.copy()
    frame.attrs = {}
    out = build_detailed_items(frame, records, ItemSteps())
    # Owner: current home and its electricity stay; former home, another
    # unit's rent, trip lodging and home equity go.
    np.testing.assert_allclose(kept(out, "SHELT"), [300.0, 900.0, 0.0])
    np.testing.assert_allclose(kept(out, "EMRTPNO"), [0.0, 0.0, 0.0])
    np.testing.assert_allclose(kept(out, "UTIL"), [100.0, 80.0, 52.0])
    np.testing.assert_allclose(kept(out, "FOOD"), [0.0, 0.0, 0.0])
    assert out["item_removed_cross_tenure"].tolist() == [400.0, 25.0, 0.0]
    assert out["item_removed_former_home"].tolist() == [50.0, 0.0, 0.0]
    assert out["item_removed_home_equity"].tolist() == [105.0, 0.0, 0.0]
    assert out["item_removed_vacation"].tolist() == [30.0, 10.0, 0.0]
    assert out["item_removed_pay"].tolist() == [20.0, 0.0, 600.0]
    # Renters keep every utility but rented vacation homes' under
    # Garner and Munoz's reading.
    garner = build_detailed_items(
        frame,
        records,
        dataclasses.replace(ItemSteps(), renter_utilities="garner2021"),
    )
    np.testing.assert_allclose(kept(garner, "UTIL"), [100.0, 105.0, 52.0])


def test_rent_free_code_switches_on_the_hand_bundle(tmp_path):
    """Unit 3 lives rent free and reports utilities at 42 (a rented vacation
    property) and at 43 (neither owned nor rented): each code has its own
    switch, with the unit still in the sample."""
    fmli = hand_bundle(tmp_path)
    records, _ = load_detailed_items(fmli)
    frame = fmli.copy()
    frame.attrs = {}

    def build(**changes):
        steps = dataclasses.replace(ItemSteps(), **changes)
        return build_detailed_items(frame, records, steps)

    for current_residence in (True, False):
        for rule, utilities in (("vacation", 40.0), ("current", 52.0)):
            out = build(
                current_residence=current_residence, rent_free_vacation=rule
            )
            np.testing.assert_allclose(kept(out, "UTIL")[2], utilities)
            assert out["item_removed_vacation"].tolist() == [
                30.0,
                10.0,
                52.0 - utilities,
            ]
    for rule, utilities in (("vacation", 0.0), ("current", 12.0)):
        out = build(
            rent_free_vacation=rule, rent_free_unowned="other_property"
        )
        np.testing.assert_allclose(kept(out, "UTIL"), [100.0, 80.0, utilities])
        assert out["item_removed_other_property"].tolist() == [0.0, 0.0, 40.0]
        assert out["item_removed_vacation"].tolist() == [
            30.0,
            10.0,
            12.0 - utilities,
        ]


#: Records that reach the property-code rules: a vacation-home property tax
#: (OPB property 3, OWNY 300), a land property tax (OWNY 400), the owner's
#: rent for its own unit (SAMP_UN 1), which only the current-home shield
#: keeps from the cross-tenure rule, and the renter's rent for another unit
#: (SAMP_UN 2).
CODED_RECORDS = [
    (1, 20, 1, "OPB", 220211, 45.0),  # property tax, vacation home
    (1, 10, 1, "OPB", 220211, 80.0),  # property tax, land
    (1, 12, 1, "RNT", 210110, 60.0),  # owner's rent, current home
    (2, 5, 1, "RNT", 210110, 200.0),  # renter's rent, another unit
]


def coded_bundle(tmp_path):
    """The hand bundle plus :data:`CODED_RECORDS`, loaded."""
    leaves = {newid: dict(values) for newid, values in LEAVES.items()}
    leaves[1]["PROPTX"] += 45.0 + 80.0
    leaves[1]["RNTXRP"] += 60.0
    leaves[2]["RNTXRP"] += 200.0
    expn = expn_tables()
    expn["opb"] = pd.concat(
        [
            expn["opb"],
            pd.DataFrame(
                [(20193, 1, 10, 1, 4, 400)], columns=expn["opb"].columns
            ),
        ],
        ignore_index=True,
    )
    expn["rnt"] = pd.concat(
        [
            expn["rnt"],
            pd.DataFrame(
                [(20193, 1, 12, 1, 1), (20193, 2, 5, 1, 2)],
                columns=expn["rnt"].columns,
            ),
        ],
        ignore_index=True,
    )
    fmli = hand_bundle(
        tmp_path,
        fmli=hand_fmli(leaves=leaves),
        expn=expn,
        records=RECORDS + CODED_RECORDS,
    )
    records, _ = load_detailed_items(fmli)
    frame = fmli.copy()
    frame.attrs = {}
    return frame, records


def test_property_codes_reach_vacation_and_other_property(tmp_path):
    frame, records = coded_bundle(tmp_path)
    out = build_detailed_items(frame, records, ItemSteps())
    # The vacation-home property tax leaves by its property code alone,
    # the land tax and the renter's rent for another unit as other
    # property, and the shield keeps the owner's rent for its own unit.
    assert out["item_removed_vacation"].tolist() == [75.0, 10.0, 0.0]
    assert out["item_removed_other_property"].tolist() == [80.0, 200.0, 0.0]
    assert out["item_removed_cross_tenure"].tolist() == [400.0, 25.0, 0.0]
    assert out["item_removed_former_home"].tolist() == [50.0, 0.0, 0.0]
    np.testing.assert_allclose(kept(out, "SHELT"), [360.0, 900.0, 0.0])
    np.testing.assert_allclose(kept(out, "UTIL"), [100.0, 80.0, 52.0])


def test_current_residence_off_drops_property_codes_for_codes_1_to_4(
    tmp_path,
):
    """Without the current-residence rule, no record of codes 1-4 leaves
    for its property code and none is shielded, so the UCC rules alone
    apply; rent-free units keep their current-home shield."""
    frame, records = coded_bundle(tmp_path)
    out = build_detailed_items(
        frame,
        records,
        dataclasses.replace(ItemSteps(), current_residence=False),
    )
    assert out["item_removed_former_home"].tolist() == [0.0, 0.0, 0.0]
    assert out["item_removed_other_property"].tolist() == [0.0, 0.0, 0.0]
    # Vacation and cross-tenure by UCC only: the owner's rent for its own
    # unit loses the shield and leaves as cross-tenure.
    assert out["item_removed_vacation"].tolist() == [30.0, 10.0, 0.0]
    assert out["item_removed_cross_tenure"].tolist() == [460.0, 25.0, 0.0]
    np.testing.assert_allclose(kept(out, "SHELT"), [475.0, 1100.0, 0.0])
    # The rent-free unit keeps its rented-vacation-coded utility.
    np.testing.assert_allclose(kept(out, "UTIL"), [100.0, 80.0, 52.0])


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1), st.data())
def test_current_residence_off_ignores_codes_1_to_4_property_codes(seed, data):
    steps = dataclasses.replace(
        data.draw(steps_strategy()), current_residence=False
    )
    frame, records = synthetic(seed)
    tenure = frame.set_index("NEWID").loc[records["NEWID"], "CUTENURE"]
    tenure = tenure.to_numpy(dtype=float)
    coded = tag_records(records, tenure, steps)
    none = np.full(len(records), CLASS["none"], dtype=np.int8)
    blind = tag_records(
        records.assign(expn_class=none, expn_class_least=none), tenure, steps
    )
    paying = tenure != 5
    assert (coded[paying] == blind[paying]).all()


def test_every_rule_off_reproduces_fmli_exactly(tmp_path):
    fmli = hand_bundle(tmp_path)
    records, _ = load_detailed_items(fmli)
    frame = fmli.copy()
    frame.attrs = {}
    out = build_detailed_items(frame, records, ItemSteps.all_off())
    for summary in items.WRITTEN:
        if pair(summary)[0] in frame:
            assert np.array_equal(kept(out, summary), kept(frame, summary))
    for column in items.REMOVED_COLUMNS:
        assert (out[column] == 0).all()


#: A UCC no set holds, on MTBI records the loader must not skip quietly.
MISSED_UCC = 220299


def test_a_ucc_the_sets_miss_stops_the_loader(tmp_path):
    """An MTBI record of a UCC no set holds, in FMLI's property taxes."""
    assert all(
        MISSED_UCC not in uccs
        for table in LEAF_UCCS.values()
        for uccs in table.values()
    )
    fmli = hand_fmli()
    for column in ("PROPTXCQ", "OWNDWECQ", "SHELTCQ"):
        fmli.loc[0, column] += 5.0
    missed = [(1, 30, 1, "OPB", MISSED_UCC, 5.0)]
    with pytest.raises(ValueError, match="miss FMLI summaries"):
        load_detailed_items(
            hand_bundle(tmp_path, fmli=fmli, records=RECORDS + missed)
        )


def test_reproduction_cannot_show_a_missed_ucc_that_nets_to_zero(tmp_path):
    """The check's stated limit: it compares sums per unit, so a missed UCC
    whose records net to zero in every unit passes it."""
    missed = [
        (1, 30, 1, "OPB", MISSED_UCC, 100.0),
        (1, 31, 1, "OPB", MISSED_UCC, -100.0),
    ]
    fmli = hand_bundle(tmp_path, records=RECORDS + missed)
    records, check = load_detailed_items(fmli)
    assert MISSED_UCC not in records["UCC"].to_numpy()
    assert check["largest_unit_gap_dollars"]["SHELT"] == 0.0


@pytest.mark.parametrize("column", ["PROPTXCQ", "UTILOWNP"])
def test_reproduction_rejects_nonnumeric_summary_text(tmp_path, column):
    """Unit 3 holds no property tax and no owned vacation utilities, so
    text in those summaries, read as zero, would pass the check."""
    fmli = hand_fmli()
    fmli[column] = fmli[column].astype(object)
    fmli.loc[2, column] = "bad summary"
    with pytest.raises(
        ValueError, match=rf"{column} must contain numeric values or blanks"
    ):
        load_detailed_items(hand_bundle(tmp_path, fmli=fmli))


@pytest.mark.parametrize(
    "cells, read_as", [(["False"] * 3, bool), (["False", "", ""], object)]
)
@pytest.mark.parametrize("column", ["MRPINSCQ", "APPARPQ"])
def test_reproduction_rejects_true_false_summary_text(
    tmp_path, column, cells, read_as
):
    """pandas reads a column of ``False`` text as booleans, or beside blanks
    as an object column, and ``pd.to_numeric`` keeps the first and reads
    the second as 0. No hand unit holds maintenance (the main check) or
    apparel (the apparel check), so ``False`` read as zero would pass."""
    text = hand_fmli().assign(**{column: cells}).to_csv(index=False)
    # As load_ce_quarter reads FMLI: pandas' defaults.
    fmli = pd.read_csv(io.StringIO(text))
    assert fmli[column].dtype == read_as
    with pytest.raises(
        ValueError, match=rf"{column} must contain numeric values or blanks"
    ):
        load_detailed_items(hand_bundle(tmp_path, fmli=fmli))


def test_the_hand_fmli_read_from_text_passes(tmp_path):
    """The round trip above changes nothing else the loader reads."""
    fmli = pd.read_csv(io.StringIO(hand_fmli().to_csv(index=False)))
    _, check = load_detailed_items(hand_bundle(tmp_path, fmli=fmli))
    assert check["largest_unit_gap_dollars"]["MRPINS"] == 0.0
    assert check["apparel"]["largest_unit_gap_dollars"] == 0.0


#: The meals-as-pay record: its section has no EXPN file, so a NEWID of
#: 1.5 there still joins nothing.
MEALS_AS_PAY = RECORDS.index((1, 5, 1, "MIS", 800700, 20.0))
#: NEWID text with a fraction finer than a float64 holds: read as a
#: float, each is unit 1.
FINE_FRACTIONS = ["1.0000000000000001", "0.99999999999999999"]


@pytest.mark.parametrize("bad", [1.5, *FINE_FRACTIONS])
@pytest.mark.parametrize(
    "side, match",
    [
        ("fmli", r"fmli193\.csv: NEWIDs must be whole numbers"),
        ("record", r"mtbi193\.csv: NEWIDs must be whole numbers"),
        ("apparel", r"apparel record NEWIDs must be whole numbers"),
    ],
)
def test_the_loader_stops_on_a_newid_that_is_not_whole(
    tmp_path, side, match, bad
):
    """A bare int64 cast reads NEWID 1.5 as unit 1, so unit 1's records
    would count against unit 1.5, or a record of unit 1.5 against unit 1:
    the summaries would still reproduce. MTBI ``NEWID`` text read as
    floats would do the same with :data:`FINE_FRACTIONS`, so the loader
    checks it as the file writes it."""
    fmli, records = hand_fmli(), list(RECORDS)
    if side == "fmli":
        fmli["NEWID"] = [bad, 2, 3]
    elif side == "record":
        records[MEALS_AS_PAY] = (bad, 5, 1, "MIS", 800700, 20.0)
    else:
        # A shirt, outside the 2019Q3 apparel summary.
        records.append((bad, 10, 1, "CLA", APPAREL_SHIRT_UCCS[0], 40.0))
    with pytest.raises(ValueError, match=match):
        load_detailed_items(hand_bundle(tmp_path, fmli=fmli, records=records))


#: Unit 1's NEWID near 2**53, where pandas' parser moves whole IDs written
#: with a point: it reads ``7728619602461188.0``, the next unit, as this
#: one, and ``4378950860017470.0`` as 4378950860017470.5.
BIG_UNIT = 7728619602461187
#: Whole IDs written other than in plain digits, which the loader refuses
#: rather than read.
NOT_PLAIN = [
    f"{BIG_UNIT + 1}.0",
    "4378950860017470.0",
    "77286196024611.88e2",
    f"-{2**53 - 1}.000",
    "1.0",
    "1e1",
    "+4",
    "-0",
    "\xa01",
    "1\u3000",
    "1\n",
]


@pytest.mark.parametrize(
    "bad",
    [
        1.5,
        np.inf,
        -np.inf,
        np.nan,
        2**53,
        -(2**53),
        2**53 + 1,
        1 + 2j,
        "1x",
        True,
        *FINE_FRACTIONS,
        *NOT_PLAIN,
        "4503599627370495.5",
        "15e-1",
        str(2**53),
        "9" * 5000,
        "1_5",
        "١",
        "Infinity",
        "1e1000000000000000000",
        Decimal(FINE_FRACTIONS[0]),
        Decimal(FINE_FRACTIONS[1]),
        Decimal(2**53),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
    ],
)
def test_whole_ids_refuse_what_a_cast_would_change(bad):
    """``2**53 + 1`` reads as the float ``2**53``, so the bound is strict.
    Text must be plain ASCII digits, which is how the interview files
    write NEWIDs: pandas reads :data:`FINE_FRACTIONS` as 1, and
    ``4503599627370495.5``, which a float64 holds, as ``2**52 - 1``;
    Python's Decimal and int read ``1_5`` as 15 and the Arabic-Indic digit
    one as 1. Every refusal raises the caller's error, not one of pandas',
    decimal's or int's."""
    with pytest.raises(RuntimeError, match="unit IDs must be whole numbers"):
        items.whole_ids(pd.Series([1, 2, bad]), "unit IDs", RuntimeError)


def test_whole_ids_refuse_an_int_too_large_for_a_float():
    """pandas raises OverflowError on it, which must come out as the
    caller's error."""
    huge = pd.Series([1, 2, 10**400], dtype=object)
    with pytest.raises(RuntimeError, match="unit IDs must be whole numbers"):
        items.whole_ids(huge, "unit IDs", RuntimeError)


@pytest.mark.parametrize("dtype", [object, str])
@pytest.mark.parametrize(
    "text", [f"{BIG_UNIT + 1}", f"{2**53 - 1}", " 0042 ", "\t7\t", "0"]
)
def test_whole_ids_take_the_id_the_text_writes(text, dtype):
    ids = items.whole_ids(pd.Series(["1", text], dtype=dtype), "unit IDs")
    assert ids.dtype == np.int64
    assert ids.tolist() == [1, int(text)]


def renumbered_bundle(tmp_path, unit, records):
    """The hand bundle with unit 1 renumbered ``unit`` in FMLI, EXPN and
    ``records``, the MTBI records."""
    fmli = hand_fmli()
    fmli["NEWID"] = [unit, 2, 3]
    expn = {
        stem: table.assign(NEWID=table["NEWID"].replace(1, unit))
        for stem, table in expn_tables().items()
    }
    records = [(unit if r[0] == 1 else r[0], *r[1:]) for r in records]
    return hand_bundle(tmp_path, fmli=fmli, expn=expn, records=records)


@pytest.mark.parametrize(
    "side, match",
    [
        ("record", r"mtbi193\.csv: 1 units with records are not in"),
        ("apparel", r"apparel records name unknown units"),
    ],
)
def test_the_loader_reads_long_newid_text_as_written(tmp_path, side, match):
    """A record of the unit after :data:`BIG_UNIT` stays that unit, and so
    names a unit the FMLI file lacks."""
    records, text = list(RECORDS), f"{BIG_UNIT + 1}"
    if side == "record":
        records[MEALS_AS_PAY] = (text, 5, 1, "MIS", 800700, 20.0)
    else:
        records.append((text, 10, 1, "CLA", APPAREL_SHIRT_UCCS[0], 40.0))
    with pytest.raises(ValueError, match=match):
        load_detailed_items(renumbered_bundle(tmp_path, BIG_UNIT, records))


@pytest.mark.parametrize("side", ["record", "apparel"])
def test_the_loader_refuses_a_newid_written_with_a_point(tmp_path, side):
    """pandas' parser reads ``7728619602461188.0`` as :data:`BIG_UNIT`, so
    the record would join that unit."""
    records, text = list(RECORDS), f"{BIG_UNIT + 1}.0"
    if side == "record":
        records[MEALS_AS_PAY] = (text, 5, 1, "MIS", 800700, 20.0)
    else:
        records.append((text, 10, 1, "CLA", APPAREL_SHIRT_UCCS[0], 40.0))
    with pytest.raises(ValueError, match="NEWIDs must be whole numbers"):
        load_detailed_items(renumbered_bundle(tmp_path, BIG_UNIT, records))


def test_the_loader_keeps_a_long_plain_newid(tmp_path):
    unit, records = BIG_UNIT, list(RECORDS)
    records[MEALS_AS_PAY] = (str(unit), 5, 1, "MIS", 800700, 20.0)
    out, check = load_detailed_items(
        renumbered_bundle(tmp_path, unit, records)
    )
    assert out.loc[out["UCC"] == 800700, "NEWID"].tolist() == [unit]
    assert check["largest_unit_gap_dollars"]["FDMAP"] == 0.0


def test_the_loader_stops_when_its_merge_keys_name_other_units(
    tmp_path, monkeypatch
):
    """The EXPN merges key on numeric_keys' NEWIDs, which must be the units
    the records write."""
    real = items.numeric_keys

    def shifted(frame, columns):
        out = real(frame, columns)
        if "NEWID" in columns and "RTYPE" in frame:
            out["NEWID"] = out["NEWID"].replace(1, 2)
        return out

    monkeypatch.setattr(items, "numeric_keys", shifted)
    with pytest.raises(ValueError, match="name other units than the file"):
        load_detailed_items(hand_bundle(tmp_path))


@pytest.mark.parametrize(
    "values",
    [
        [1, 2, 2**53 - 1],
        [Decimal(4), Decimal("5.000"), Decimal(2**53 - 1)],
        [1.0, 2.0, -3.0],
        ["1", "2", " 3 "],
        ["0042", "\t7", "8 ", "0"],
        [1, "2", 3.0],
    ],
)
def test_whole_ids_keep_every_whole_id(values):
    ids = items.whole_ids(pd.Series(values), "unit IDs")
    assert ids.dtype == np.int64
    assert ids.tolist() == [int(float(v)) for v in values]


@pytest.mark.parametrize("blank", [np.nan, "", " "])
def test_reproduction_reads_a_blank_summary_as_zero(tmp_path, blank):
    fmli = hand_fmli().astype({"PROPTXPQ": object, "PROPTXCQ": object})
    fmli.loc[2, ["PROPTXPQ", "PROPTXCQ"]] = blank
    _, check = load_detailed_items(hand_bundle(tmp_path, fmli=fmli))
    assert check["largest_unit_gap_dollars"]["PROPTX"] == 0.0


def test_reproduction_rejects_a_nan_gap(tmp_path):
    """Halves of inf and -inf sum to NaN, which passes any comparison with
    the tolerance."""
    fmli = hand_fmli()
    fmli.loc[2, ["PROPTXPQ", "PROPTXCQ"]] = [np.inf, -np.inf]
    with pytest.raises(
        ValueError, match="PROPTX reproduction has a nonfinite gap"
    ):
        load_detailed_items(hand_bundle(tmp_path, fmli=fmli))


#: One record each from the sections the hand bundle leaves empty, linked
#: to its EXPN row: mortgage principal and interest, a repair, insurance.
SECTION_RECORDS = {
    "OPH": (1, 40, 1, "OPH", 220313, 11.0),
    "OPI": (1, 41, 1, "OPI", 220901, 12.0),
    "OPD": (1, 42, 1, "OPD", 210901, 13.0),
    "CRB": (1, 43, 1, "CRB", 230112, 14.0),
    "INB": (1, 44, 1, "INB", 220121, 16.0),
}
SECTION_ROWS = {
    "oph": [(20193, 1, 40, 1, 100)],
    "opi": [(20193, 1, 41, 1, 100)],
    "opd": [(20193, 1, 42, 1, 100)],
    "crb": [(20193, 1, 43, 1, 1)],
    "inb": [(20193, 1, 44, 1, 1, 3, "", "", "", "", 1)],
}


def section_expn(rows=SECTION_ROWS) -> dict[str, pd.DataFrame]:
    """The hand bundle's EXPN tables with ``rows`` in the sections it
    leaves empty."""
    expn = expn_tables()
    for stem, values in rows.items():
        expn[stem] = pd.DataFrame(values, columns=expn[stem].columns)
    return expn


def section_bundle(tmp_path, rows=SECTION_ROWS, expn=None):
    """The hand bundle plus :data:`SECTION_RECORDS` on unit 1, with
    :func:`section_expn` tables unless ``expn`` gives others."""
    expn = section_expn(rows) if expn is None else expn
    leaves = {newid: dict(values) for newid, values in LEAVES.items()}
    leaves[1]["MRTINT"] += 11.0
    leaves[1]["MRPINS"] = 12.0 + 13.0 + 14.0 + 16.0
    return hand_bundle(
        tmp_path,
        fmli=hand_fmli(leaves=leaves),
        expn=expn,
        records=RECORDS + list(SECTION_RECORDS.values()),
    )


def test_every_section_links_and_classifies(tmp_path):
    records, check = load_detailed_items(section_bundle(tmp_path))
    assert set(check["linked_records"]) == {"RNT", "UTC", "OPB", "OPF"} | set(
        SECTION_RECORDS
    )
    policy = records.loc[records["UCC"] == 220121]
    assert policy["expn_class"].tolist() == [CLASS["current"]]
    assert policy["expn_class_least"].tolist() == [CLASS["vacation"]]
    others = records.loc[records["UCC"] != 220121]
    assert (others["expn_class"] == others["expn_class_least"]).all()


def test_insurance_precedence_picks_the_policys_property(tmp_path):
    """A policy on the current home and a vacation home stays; the other
    precedence takes it out with the vacation home."""
    fmli = section_bundle(tmp_path)
    records, _ = load_detailed_items(fmli)
    frame = fmli.copy()
    frame.attrs = {}
    main = build_detailed_items(frame, records, ItemSteps())
    least = build_detailed_items(
        frame, records, ItemSteps(insurance_precedence="least_current")
    )
    np.testing.assert_allclose(
        kept(main, "SHELT") - kept(least, "SHELT"), [16.0, 0.0, 0.0]
    )
    np.testing.assert_allclose(
        least["item_removed_vacation"] - main["item_removed_vacation"],
        [16.0, 0.0, 0.0],
    )


def test_unresolved_property_switch(tmp_path):
    """A repair on property 5, which no owned-property row lists, has no
    property class: it stays, or leaves with other property."""
    rows = {**SECTION_ROWS, "crb": [(20193, 1, 43, 1, 5)]}
    fmli = section_bundle(tmp_path, rows=rows)
    records, _ = load_detailed_items(fmli)
    repair = records.loc[records["UCC"] == 230112, "expn_class"]
    assert repair.tolist() == [CLASS["unknown"]]
    frame = fmli.copy()
    frame.attrs = {}
    main = build_detailed_items(frame, records, ItemSteps())
    drop = build_detailed_items(
        frame, records, ItemSteps(unresolved_property="drop")
    )
    assert main["item_unclassified_kept"].tolist() == [14.0, 0.0, 0.0]
    assert drop["item_unclassified_kept"].tolist() == [0.0, 0.0, 0.0]
    assert main["item_removed_other_property"].tolist() == [0.0, 0.0, 0.0]
    assert drop["item_removed_other_property"].tolist() == [14.0, 0.0, 0.0]
    np.testing.assert_allclose(
        kept(main, "SHELT") - kept(drop, "SHELT"), [14.0, 0.0, 0.0]
    )


@pytest.mark.parametrize("section", sorted(SECTION_RECORDS))
def test_an_unlinked_record_stops_the_loader(tmp_path, section):
    rows = {k: v for k, v in SECTION_ROWS.items() if k != section.lower()}
    with pytest.raises(ValueError, match=f"1 {section} records do not link"):
        load_detailed_items(section_bundle(tmp_path, rows=rows))


def test_an_unlinked_utility_record_stops_the_loader(tmp_path):
    expn = expn_tables()
    expn["utc"] = expn["utc"].iloc[1:]
    with pytest.raises(ValueError, match="do not link"):
        load_detailed_items(hand_bundle(tmp_path, expn=expn))


def test_a_code_outside_the_dictionary_stops_the_loader(tmp_path):
    expn = expn_tables()
    expn["rnt"].loc[0, "SAMP_UN"] = 7
    with pytest.raises(ValueError, match="not in the dictionary"):
        load_detailed_items(hand_bundle(tmp_path, expn=expn))


@pytest.mark.parametrize(
    "stem, column",
    [("opb", "OWNYB"), ("utc", "WHATPROP"), ("rnt", "SAMP_UN")]
    + [("mor", "OWNYF"), ("crb", "CRMPROPI"), ("inb", "INSPRPY2")],
)
def test_a_malformed_code_stops_the_loader(tmp_path, stem, column):
    """A nonblank code that isn't a number, such as a letter O for a zero,
    stops the loader rather than reading as missing."""
    tables = {**expn_tables()}
    for name, rows in SECTION_ROWS.items():
        tables[name] = pd.DataFrame(rows, columns=tables[name].columns)
    table = tables[stem].astype(object)
    table.loc[0, column] = "3O"
    tables[stem] = table
    with pytest.raises(ValueError, match="3O.*not in the dictionary"):
        load_detailed_items(hand_bundle(tmp_path, expn=tables))


@pytest.mark.parametrize("token", ["NA", "NaN", "NULL"])
@pytest.mark.parametrize(
    "stem, column", [("opb", "PROP_NOB"), ("utc", "WHATPROP")]
)
def test_expn_rejects_pandas_na_tokens(tmp_path, token, stem, column):
    expn = expn_tables()
    expn[stem] = expn[stem].astype({column: object})
    expn[stem].loc[0, column] = token
    with pytest.raises(ValueError, match=rf"{column}.*{token}.*dictionary"):
        load_detailed_items(hand_bundle(tmp_path, expn=expn))


#: Each EXPN property-number field, with the UCC of the record on unit 1
#: that row 0 of its table classes through OPB property 1, the current home.
PROPERTY_NUMBER_FIELDS = [
    ("opb", "PROP_NOB", 260112),
    ("utc", "WHATPROP", 260112),
    ("crb", "CRMPROPI", 230112),
    ("inb", "INSPRPY1", 220121),
]


@pytest.mark.parametrize("bad", [1.5, 0.0, -1.0, np.inf, -np.inf])
@pytest.mark.parametrize("stem, column, ucc", PROPERTY_NUMBER_FIELDS)
def test_expn_property_numbers_must_be_whole(tmp_path, stem, column, ucc, bad):
    """A fractional, nonpositive or nonfinite property number stops the
    loader; ``inf`` fails only the finite test."""
    expn = section_expn()
    expn[stem] = expn[stem].astype({column: float})
    expn[stem].loc[0, column] = bad
    with pytest.raises(
        ValueError,
        match=rf"{column}: property numbers must be whole numbers from 1 up",
    ):
        load_detailed_items(section_bundle(tmp_path, expn=expn))


@pytest.mark.parametrize("stem, column, ucc", PROPERTY_NUMBER_FIELDS)
def test_a_whole_float_property_number_loads_the_same(
    tmp_path, stem, column, ucc
):
    """Property number 1.0 links as 1 does. The edited row joins a record
    in every field, so a number read as no property would show."""
    expn = section_expn()
    original, _ = load_detailed_items(section_bundle(tmp_path, expn=expn))
    record = (original["NEWID"] == 1) & (original["UCC"] == ucc)
    assert original.loc[record, "expn_class"].tolist() == [CLASS["current"]]
    expn[stem] = expn[stem].astype({column: float})
    expn[stem].loc[0, column] = 1.0
    records, _ = load_detailed_items(section_bundle(tmp_path, expn=expn))
    pd.testing.assert_frame_equal(records, original)


def test_the_loader_keeps_the_utility_code(tmp_path):
    """``whatprop`` holds a utility record's WHATPROP code, so code 40
    stays apart from a property number that names the current home."""
    records, _ = load_detailed_items(hand_bundle(tmp_path))
    assert records["whatprop"].dtype == np.int8
    utility = records.loc[records["leaf"].isin(items.UTILITY_LEAVES)]
    codes = {
        (int(newid), int(ucc)): (EXPN_CLASSES[cls], int(code))
        for newid, ucc, cls, code in utility[
            ["NEWID", "UCC", "expn_class", "whatprop"]
        ].itertuples(index=False)
    }
    assert codes == {
        (1, 260112): ("current", 0),  # property 1, the current home
        (1, 260113): ("vacation", 0),  # property 3, a vacation home
        (2, 260111): ("current", 40),
        (2, 260112): ("not_owned_or_rented", 43),
        (2, 260114): ("rented_vacation", 42),
        (3, 260111): ("not_owned_or_rented", 43),
        (3, 260114): ("rented_vacation", 42),
    }
    others = records.loc[~records["leaf"].isin(items.UTILITY_LEAVES)]
    assert (others["whatprop"] == 0).all()


def test_utility_keys_must_agree_on_their_code(tmp_path):
    """Two UTC rows under one key, coded 40 and numbered for the current
    home, share a class but not a code, so the loader stops."""
    expn = expn_tables()
    expn["utc"] = pd.concat(
        [expn["utc"], expn["utc"].iloc[[0]].assign(WHATPROP=40)],
        ignore_index=True,
    )
    with pytest.raises(ValueError, match="different classes or codes"):
        load_detailed_items(hand_bundle(tmp_path, expn=expn))


def test_a_blank_code_reads_as_no_property(tmp_path):
    expn = expn_tables()
    for blank in ("", ".", " "):
        table = expn["utc"].astype(object)
        table.loc[0, "WHATPROP"] = blank
        records, _ = load_detailed_items(
            hand_bundle(tmp_path, expn={**expn, "utc": table})
        )
        electricity = records.loc[records["UCC"] == 260112, "expn_class"]
        assert CLASS["unknown"] in set(electricity)


def test_a_shelter_record_from_an_unexpected_section_stops_the_loader(
    tmp_path,
):
    """A property tax from a section no set names has no known property
    code, whether or not its dollars reproduce."""
    moved = [
        (*r[:3], "ZZZ", *r[4:]) if r[4] == 220211 and r[1] == 3 else r
        for r in RECORDS
    ]
    assert moved != RECORDS
    with pytest.raises(ValueError, match="ZZZ"):
        load_detailed_items(hand_bundle(tmp_path, records=moved))


def test_a_quarter_outside_the_checked_sets_stops_the_loader(tmp_path):
    fmli = hand_fmli(year=2025, quarter=2)
    with pytest.raises(ValueError, match="outside"):
        load_detailed_items(hand_bundle(tmp_path, fmli=fmli))


# --- Properties on seeded records ----------------------------------------
_POOL = {
    vintage: [
        (ucc, leaf)
        for leaf, uccs in table.items()
        if leaf not in ("FDXMAP", "TELEPH")
        for ucc in uccs
    ]
    for vintage, table in LEAF_UCCS.items()
}


def synthetic(
    seed: int,
    tenures=(1, 2, 3, 4, 5),
    n: int = 30,
    quarters=((2019, 3), (2024, 3)),
):
    """Units in ``quarters`` (by default 2019Q3 and 2024Q3), their records,
    and FMLI summaries that hold them, plus food away and telephone amounts
    no record carries."""
    rng = np.random.default_rng(seed)
    units = pd.DataFrame(
        {
            "NEWID": np.arange(1, n + 1),
            "CUTENURE": rng.choice(tenures, n),
            "ce_year": [quarters[i % len(quarters)][0] for i in range(n)],
            "ce_quarter": [quarters[i % len(quarters)][1] for i in range(n)],
        }
    )
    rows = []
    for unit in units.itertuples():
        pool = _POOL[items.vintage(unit.ce_year, unit.ce_quarter)]
        for _ in range(rng.integers(0, 12)):
            ucc, leaf = pool[rng.integers(len(pool))]
            cost = float(np.round(rng.uniform(1, 500), 2))
            rows.append(
                (
                    unit.ce_year,
                    unit.ce_quarter,
                    unit.NEWID,
                    ucc,
                    leaf,
                    cost,
                    int(rng.integers(len(EXPN_CLASSES))),
                    int(rng.integers(len(EXPN_CLASSES))),
                )
            )
    records = pd.DataFrame(
        rows,
        columns=[
            "ce_year",
            "ce_quarter",
            "NEWID",
            "UCC",
            "leaf",
            "amount",
            "expn_class",
            "expn_class_least",
        ],
    )
    records["leaf"] = pd.Categorical(records["leaf"], categories=items.LEAVES)
    for column in ("expn_class", "expn_class_least"):
        records[column] = records[column].astype(np.int8)
    totals = (
        records.groupby(["NEWID", "leaf"], observed=True)["amount"]
        .sum()
        .unstack(fill_value=0.0)
    )
    leaf = {
        name: (
            totals[name].reindex(units["NEWID"], fill_value=0.0).to_numpy()
            if name in totals
            else np.zeros(n)
        )
        for name in items.LEAVES
    }
    memo = {
        name: records.loc[records["UCC"].isin(uccs)]
        .groupby("NEWID")["amount"]
        .sum()
        .reindex(units["NEWID"], fill_value=0.0)
        .to_numpy()
        for name, uccs in items.MEMOS.items()
    }
    redesign = np.array(
        [
            items.vintage(year, quarter) == "C"
            for year, quarter in zip(units["ce_year"], units["ce_quarter"])
        ]
    )
    away_other = np.round(rng.uniform(0, 300, n), 2)
    telephone = np.round(rng.uniform(0, 200, n), 2)
    summaries = {
        "FDHOME": leaf["FDHOME"],
        "GROCER": leaf["GROCER"],
        "FDMAP": leaf["FDMAP"],
        "FDAWAY": away_other + leaf["FDMAP"],
        "FOOD": leaf["FDHOME"] + away_other + leaf["FDMAP"],
        "MRTINT": leaf["MRTINT"],
        "OWNDWE": leaf["MRTINT"] + leaf["PROPTX"] + leaf["MRPINS"],
        "RNTXRP": leaf["RNTXRP"],
        "RNTAPY": leaf["RNTAPY"],
        "RENDWE": leaf["RNTXRP"] + leaf["RNTAPY"],
        "OTHLOD": leaf["OTHLOD"],
        "SHELT": sum(
            leaf[k]
            for k in (
                "MRTINT",
                "PROPTX",
                "MRPINS",
                "RNTXRP",
                "RNTAPY",
                "OTHLOD",
            )
        ),
        "EMRTPNO": leaf["EMRTPNO"],
        "MRTPRNO": leaf["MRTPRNO"],
        "UTIL": sum(leaf[k] for k in items.UTILITY_LEAVES) + telephone,
        "TELEPH": telephone,
        "APPAR": np.zeros(n),
        **memo,
    }
    frame = units.copy()
    for name, total in summaries.items():
        pq, cq = pair(name)
        if name in ("FOOD", "FDHOME"):
            total = np.where(redesign, np.nan, total)
        if name == "GROCER":
            total = np.where(redesign, total, np.nan)
        frame[pq], frame[cq] = total / 4, total - total / 4
    for name, (pq, cq) in HOME_EQUITY_COLUMNS.items():
        frame[pq] = 0.0
        frame[cq] = (
            records.loc[records["UCC"].isin(HOME_EQUITY_UCCS[name])]
            .groupby("NEWID")["amount"]
            .sum()
            .reindex(units["NEWID"], fill_value=0.0)
            .to_numpy()
        )
    return frame, records


def dollars(frame, records, use) -> np.ndarray:
    """Each unit's dollars over the records ``use`` selects."""
    sums = records.loc[use].groupby("NEWID")["amount"].sum()
    return sums.reindex(frame["NEWID"], fill_value=0.0).to_numpy()


def steps_strategy():
    return st.builds(
        ItemSteps,
        pay=st.booleans(),
        other_lodging=st.booleans(),
        vacation=st.booleans(),
        home_equity=st.booleans(),
        cross_tenure=st.booleans(),
        current_residence=st.booleans(),
        former_home=st.booleans(),
        other_property=st.booleans(),
        renter_utilities=st.sampled_from(items.RENTER_UTILITY_RULES),
        food_at_home=st.sampled_from(items.FOOD_AT_HOME_RULES),
        apparel=st.sampled_from(items.APPAREL_RULES),
        **{
            field: st.sampled_from(allowed)
            for field, allowed in CODE_FIELDS.items()
        },
    )


def threshold_food(frame: pd.DataFrame) -> np.ndarray:
    """Each unit's food as the threshold reads it: 80 percent of ``GROCER``
    plus ``FDAWAY`` where ``GROCER`` has data, else ``FOOD``."""
    grocer = frame[list(pair("GROCER"))].notna().any(axis=1).to_numpy()
    return np.where(
        grocer,
        items.FOOD_AT_HOME_GROCERY_SHARE * kept(frame, "GROCER")
        + kept(frame, "FDAWAY"),
        kept(frame, "FOOD"),
    )


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1))
def test_all_off_reproduces_every_pair_exactly(seed):
    frame, records = synthetic(seed)
    out = build_detailed_items(frame, records, ItemSteps.all_off())
    for summary in items.WRITTEN:
        assert np.array_equal(kept(out, summary), kept(frame, summary))
    assert out["TELEPHPQ"].equals(frame["TELEPHPQ"])


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 2**32 - 1), steps_strategy())
def test_kept_and_removed_dollars_conserve_each_unit(seed, steps):
    frame, records = synthetic(seed)
    out = build_detailed_items(frame, records, steps)

    def shelter(f):
        return kept(f, "SHELT") + kept(f, "EMRTPNO") + kept(f, "MRTPRNO")

    np.testing.assert_allclose(
        shelter(frame) - shelter(out),
        out["item_removed_from_shelter"],
        atol=1e-6,
    )
    np.testing.assert_allclose(
        kept(frame, "UTIL") - kept(out, "UTIL"),
        out["item_removed_from_utilities"],
        atol=1e-6,
    )
    np.testing.assert_allclose(
        kept(frame, "FDAWAY") - kept(out, "FDAWAY"),
        out["item_removed_from_food"],
        atol=1e-6,
    )
    np.testing.assert_allclose(
        threshold_food(frame) - threshold_food(out),
        out["item_removed_from_food"] - out["item_food_at_home_change"],
        atol=1e-6,
    )
    # The removal columns hold what the records hold, unit by unit.
    tenure = frame.set_index("NEWID").loc[records["NEWID"], "CUTENURE"]
    reason = tag_records(records, tenure.to_numpy(dtype=float), steps)
    assert dollars(frame, records, reason > 0) == pytest.approx(
        sum(out[c] for c in items.REMOVED_COLUMNS).to_numpy(), abs=1e-6
    )
    for code, rule in enumerate(REASONS[1:], start=1):
        assert dollars(frame, records, reason == code) == pytest.approx(
            out[f"item_removed_{rule}"].to_numpy(), abs=1e-6
        )
    by_reason = sum(out[c] for c in items.REMOVED_COLUMNS)
    by_component = sum(out[c] for c in items.COMPONENT_REMOVED_COLUMNS)
    np.testing.assert_allclose(by_reason, by_component, atol=1e-6)
    assert np.array_equal(kept(out, "TELEPH"), kept(frame, "TELEPH"))
    for rule in RULES:
        if not getattr(steps, rule):
            assert (out[f"item_removed_{rule}"] == 0).all()


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 2**32 - 1), steps_strategy())
def test_turning_a_rule_off_retags_only_its_records(seed, steps):
    frame, records = synthetic(seed)
    tenure = frame.set_index("NEWID").loc[records["NEWID"], "CUTENURE"]
    tenure = tenure.to_numpy(dtype=float)
    on = tag_records(records, tenure, steps)
    assert set(np.unique(on)) <= set(range(len(REASONS)))
    for code, rule in enumerate(REASONS):
        if rule in ("kept",) or not getattr(steps, rule, False):
            continue
        off = tag_records(
            records, tenure, dataclasses.replace(steps, **{rule: False})
        )
        assert (off[on != code] == on[on != code]).all()
        # Its records keep or fall to a later rule.
        moved = off[on == code]
        assert ((moved == 0) | (moved > code)).all()


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1), steps_strategy())
def test_written_definitions_change_nothing_after_the_rules(seed, steps):
    steps = dataclasses.replace(
        steps, pay=True, other_lodging=True, vacation=True, home_equity=True
    )
    frame, records = synthetic(seed)
    out = build_detailed_items(frame, records, steps)
    pd.testing.assert_frame_equal(
        apply_bls_paper_definition(out), out, check_exact=True
    )


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1))
def test_written_rules_match_apply_except_the_two_vacation_fuels(seed):
    frame, records = synthetic(seed, tenures=(1, 2, 3, 4))
    steps = dataclasses.replace(
        ItemSteps.written_definition(), home_equity=True
    )
    ours = build_detailed_items(frame, records, steps)
    theirs = apply_bls_paper_definition(frame)
    owner = frame["CUTENURE"].isin([1, 2, 3]).to_numpy()
    fuel = {
        ucc: records.loc[records["UCC"] == ucc]
        .groupby("NEWID")["amount"]
        .sum()
        .reindex(frame["NEWID"], fill_value=0.0)
        .to_numpy()
        for ucc in (250913, 250914)
    }

    def shelter(f):
        return kept(f, "SHELT") + kept(f, "EMRTPNO") + kept(f, "MRTPRNO")

    np.testing.assert_allclose(shelter(ours), shelter(theirs), atol=1e-6)
    np.testing.assert_allclose(
        kept(ours, "FDAWAY"), kept(theirs, "FDAWAY"), atol=1e-6
    )
    np.testing.assert_allclose(
        kept(theirs, "UTIL") - kept(ours, "UTIL"),
        np.where(owner, fuel[250913], 0.0) + fuel[250914],
        atol=1e-6,
    )


@settings(max_examples=30, deadline=None)
@given(st.integers(0, 2**32 - 1))
def test_food_rule_writes_food_for_every_row(seed):
    frame, records = synthetic(seed)
    out = build_detailed_items(frame, records, ItemSteps.all_off())
    rule = build_detailed_items(
        frame,
        records,
        dataclasses.replace(ItemSteps.all_off(), food_at_home="from_2024q2"),
    )
    assert rule[["GROCERPQ", "GROCERCQ"]].isna().all().all()
    assert rule[["FOODPQ", "FOODCQ"]].notna().all().all()
    redesign = (frame["ce_year"] == 2024).to_numpy()

    def ucc_sum(ucc):
        return (
            records.loc[records["UCC"] == ucc]
            .groupby("NEWID")["amount"]
            .sum()
            .reindex(frame["NEWID"], fill_value=0.0)
            .to_numpy()
        )

    expected = np.where(
        redesign,
        0.8 * ucc_sum(790210) + ucc_sum(190904) + kept(out, "FDAWAY"),
        kept(frame, "FOOD"),
    )
    np.testing.assert_allclose(kept(rule, "FOOD"), expected, atol=1e-9)
    np.testing.assert_allclose(
        rule["item_food_at_home_change"],
        np.where(
            redesign,
            expected - (0.8 * kept(frame, "GROCER") + kept(out, "FDAWAY")),
            0.0,
        ),
        atol=1e-9,
    )


@settings(max_examples=30, deadline=None)
@given(st.integers(0, 2**32 - 1))
def test_grocery_only_rule_drops_190904_from_2023q2(seed):
    frame, records = synthetic(
        seed, quarters=((2019, 3), (2023, 3), (2024, 3))
    )
    off = build_detailed_items(frame, records, ItemSteps.all_off())
    rule = build_detailed_items(
        frame,
        records,
        dataclasses.replace(
            ItemSteps.all_off(), food_at_home="grocery_only_from_2023q2"
        ),
    )
    covered = (
        frame["ce_year"].to_numpy() * 10 + frame["ce_quarter"].to_numpy()
        >= 20232
    )
    assert covered.any() and not covered.all()

    def ucc_sum(ucc):
        return (
            records.loc[records["UCC"] == ucc]
            .groupby("NEWID")["amount"]
            .sum()
            .reindex(frame["NEWID"], fill_value=0.0)
            .to_numpy()
        )

    grocery = 0.8 * ucc_sum(790210)
    np.testing.assert_allclose(
        kept(rule, "FOOD"),
        np.where(covered, grocery + kept(off, "FDAWAY"), kept(frame, "FOOD")),
        atol=1e-9,
    )
    np.testing.assert_allclose(
        kept(rule, "FDHOME")[covered], grocery[covered], atol=1e-9
    )
    # The main rule leaves FMLI's food on the 2023Q2-2024Q1 rows.
    main = build_detailed_items(
        frame,
        records,
        dataclasses.replace(ItemSteps.all_off(), food_at_home="from_2024q2"),
    )
    middle = (frame["ce_year"] == 2023).to_numpy()
    np.testing.assert_allclose(
        kept(main, "FOOD")[middle], kept(frame, "FOOD")[middle], atol=1e-9
    )


def tagged(rows, steps=ItemSteps()) -> list[str]:
    """Reasons for hand records, each (UCC, leaf, class, CUTENURE)."""
    classes = np.array([CLASS[row[2]] for row in rows], dtype=np.int8)
    records = pd.DataFrame(
        {
            "UCC": [row[0] for row in rows],
            "leaf": pd.Categorical(
                [row[1] for row in rows], categories=items.LEAVES
            ),
            "expn_class": classes,
            "expn_class_least": classes,
        }
    )
    tenure = np.array([row[3] for row in rows], dtype=float)
    return [REASONS[code] for code in tag_records(records, tenure, steps)]


def test_rent_free_units_property_codes():
    coded = [
        (260114, "ELCTRC", "rented_vacation", 5),
        (260114, "ELCTRC", "rented_vacation", 1),
        (260111, "ELCTRC", "not_owned_or_rented", 5),
    ]
    # With the current-residence rule on or off, a rent-free unit's
    # 43-coded utility stays, and its 42-coded one follows its own switch.
    for current in (True, False):
        for rule, reason in (("vacation", "vacation"), ("current", "kept")):
            steps = ItemSteps(
                current_residence=current, rent_free_vacation=rule
            )
            assert tagged(coded, steps) == [reason, "vacation", "kept"]
    # A repair record coded for a property neither owned nor rented
    # (CRMPROPI 99) is a rent-free unit's own home, and another property
    # for an owner; its switch makes it another property for both.
    repair = [(230112, "MRPINS", "not_owned_or_rented", t) for t in (5, 1)]
    assert tagged(repair) == ["kept", "other_property"]
    other = ItemSteps(rent_free_unowned="other_property")
    assert tagged(repair, other) == ["other_property"] * 2
    # Cross-tenure rules never reach rent-free units.
    owner_coded = [(260112, "ELCTRC", "unknown", t) for t in (5, 4, 1)]
    assert tagged(owner_coded) == ["kept", "cross_tenure", "kept"]


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 2**32 - 1), steps_strategy())
def test_the_code_42_rules_nest(seed, steps):
    """Keeping code 42 removes no record that dropping it keeps, and only
    rent-free units' 42-coded records differ."""
    frame, records = synthetic(seed)
    tenure = frame.set_index("NEWID").loc[records["NEWID"], "CUTENURE"]
    tenure = tenure.to_numpy(dtype=float)
    kept_, dropped = (
        tag_records(
            records,
            tenure,
            dataclasses.replace(steps, rent_free_vacation=rule),
        )
        for rule in ("current", "vacation")
    )
    assert not ((kept_ > 0) & (dropped == 0)).any()
    column = (
        "expn_class_least"
        if steps.insurance_precedence == "least_current"
        else "expn_class"
    )
    coded = (tenure == 5) & (
        records[column].to_numpy() == CLASS["rented_vacation"]
    )
    assert coded[kept_ != dropped].all()


def test_rent_free_switches_reach_only_rent_free_units():
    rows = [
        (ucc, leaf, name, tenure)
        for ucc, leaf in ((260114, "ELCTRC"), (230112, "MRPINS"))
        for name in EXPN_CLASSES
        for tenure in (1, 2, 4, 5)
    ]
    main = tagged(rows)
    for field in ("rent_free_vacation", "rent_free_unowned"):
        changed = tagged(rows, ItemSteps(**{field: CODE_FIELDS[field][1]}))
        moved = [r for r, a, b in zip(rows, main, changed) if a != b]
        assert moved and all(row[3] == 5 for row in moved)


def test_no_property_code_switch_applies_the_cross_tenure_rule():
    rows = [
        (ucc, leaf, "none", tenure)
        for ucc, leaf in (
            (230144, "RNTXRP"),  # renters' repairs
            (230143, "MRPINS"),  # owners' repairs
            (270906, "WATRPS"),
            (270907, "WATRPS"),
        )
        for tenure in (1, 4, 5)
    ]
    assert tagged(rows) == ["kept"] * len(rows)
    changed = tagged(rows, ItemSteps(no_property_code="cross_tenure"))
    assert dict(zip([row[0::3] for row in rows], changed)) == {
        (230144, 1): "cross_tenure",
        (230144, 4): "kept",
        (230144, 5): "kept",
        (230143, 1): "kept",
        (230143, 4): "cross_tenure",
        (230143, 5): "kept",
        (270906, 1): "cross_tenure",  # septic tank cleaning (renter)
        (270906, 4): "kept",
        (270906, 5): "kept",
        (270907, 1): "kept",  # septic tank cleaning (owner)
        (270907, 4): "cross_tenure",
        (270907, 5): "kept",
    }


def test_an_unresolved_reference_leaves_only_under_the_property_code_rules():
    rows = [
        (220211, "PROPTX", "unknown", 1),
        (220211, "PROPTX", "none", 1),
        (260111, "ELCTRC", "unknown", 5),
        (800710, "RNTAPY", "unknown", 4),
    ]
    main = ["kept", "kept", "kept", "pay"]
    assert tagged(rows) == main
    drop = ItemSteps(unresolved_property="drop")
    # A record with no property reference ("none") is not unresolved.
    assert tagged(rows, drop) == [
        "other_property",
        "kept",
        "other_property",
        "pay",
    ]
    off = dataclasses.replace(drop, current_residence=False)
    assert tagged(rows, off) == main


def test_build_rejects_records_for_units_it_lacks():
    frame, records = synthetic(1)
    lacking = frame.loc[frame["NEWID"] != records["NEWID"].iloc[0]]
    with pytest.raises(ValueError, match="not in the frame"):
        build_detailed_items(lacking, records, ItemSteps())


# --- Clothing ------------------------------------------------------------
def apparel_mtbi(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["NEWID", "UCC", "COST"])


def apparel_fmli(*totals, other=None) -> pd.DataFrame:
    """FMLI's apparel summary, with ``OTHAPL`` where ``other`` gives it, as
    the files carry it through 2021Q1."""
    columns = {"APPAR": totals} | ({} if other is None else {"OTHAPL": other})
    return pd.DataFrame(
        {
            column: values
            for name, total in columns.items()
            for column, values in (
                (f"{name}PQ", [t / 4 for t in total]),
                (f"{name}CQ", [t - t / 4 for t in total]),
            )
        }
    )


NEWIDS = pd.Series([1, 2, 3], dtype=np.int64)
#: Before the break the ten and men's suits sit inside the summary and the
#: shirt codes outside it; luggage (430130) is not an apparel code.
EARLY = [
    (1, 360420, 40.0),
    (1, 430120, 15.0),
    (1, 360110, 100.0),
    (2, 380315, 25.0),
    (2, 380210, 60.0),
    (3, 430130, 99.0),
]
#: Each unit's dollars of the ten in :data:`EARLY`, by collection quarter.
OTHER = {(2021, 1): (15.0, 0.0, 0.0)}
#: From the break the ten and men's suits sit outside it.
LATE = [
    (1, 720110, 200.0),
    (1, 430120, 15.0),
    (2, 360110, 100.0),
    (2, 720310, 50.0),
    (3, 440900, 7.0),
    (3, 440900, -2.0),
]


@pytest.mark.parametrize(
    "rows, quarter, totals, outside",
    [
        (EARLY, (2021, 1), (115.0, 60.0, 0.0), {1: 40.0, 2: 25.0}),
        (LATE, (2021, 2), (200.0, 50.0, 0.0), {1: 15.0, 2: 100.0, 3: 5.0}),
    ],
)
def test_apparel_loader_splits_the_summary(rows, quarter, totals, outside):
    records, check = items._apparel_records(
        apparel_mtbi(rows),
        NEWIDS,
        apparel_fmli(*totals, other=OTHER.get(quarter)),
        "fmli",
        *quarter,
    )
    assert check["largest_unit_gap_dollars"] <= 1e-9
    other_gap = check["largest_other_apparel_gap_dollars"]
    if quarter < items.APPAREL_BREAK:
        assert other_gap <= 1e-9
    else:
        assert other_gap is None
    assert set(records["leaf"].astype(str)) == {APPAREL_LEAF}
    assert (records["expn_class"] == CLASS["none"]).all()
    assert records.groupby("NEWID")["amount"].sum().to_dict() == outside
    assert check["dollars_outside_summary"] == sum(outside.values())
    assert set(check["records_outside_summary"]) == {
        str(u) for u in apparel_uccs(*quarter)[1]
    }


def test_apparel_loader_accepts_a_quarter_with_nothing_outside():
    records, check = items._apparel_records(
        apparel_mtbi([(1, 720110, 5.0)]),
        NEWIDS,
        apparel_fmli(5.0, 0.0, 0.0),
        "fmli",
        2022,
        1,
    )
    assert len(records) == 0 and check["dollars_outside_summary"] == 0.0


@pytest.mark.parametrize(
    "rows, quarter, totals, match",
    [
        # The summary misses a unit's codes.
        (EARLY, (2021, 1), (115.01, 60.0, 0.0), "for 1 units"),
        # The early lists on a late file, and the reverse: the break is at
        # the collection quarter, so neither passes.
        (EARLY, (2021, 2), (115.0, 60.0, 0.0), "lists leave out"),
        (LATE, (2021, 1), (200.0, 50.0, 0.0), "lists leave out"),
        # A summary that still held the ten after the break would count
        # them twice.
        (LATE, (2021, 2), (215.0, 50.0, 0.0), "for 1 units"),
        ([(9, 720110, 1.0)], (2022, 1), (0.0, 0.0, 0.0), "unknown units"),
        ([(1, 720110, np.inf)], (2022, 1), (0.0, 0.0, 0.0), "finite"),
    ],
)
def test_apparel_loader_stops(rows, quarter, totals, match):
    with pytest.raises(ValueError, match=match):
        items._apparel_records(
            apparel_mtbi(rows),
            NEWIDS,
            apparel_fmli(*totals, other=OTHER.get(quarter)),
            "fmli",
            *quarter,
        )


def test_apparel_loader_needs_the_summary():
    with pytest.raises(ValueError, match="lacks APPARPQ"):
        items._apparel_records(
            apparel_mtbi(LATE), NEWIDS, pd.DataFrame(), "fmli", 2021, 2
        )


@pytest.mark.parametrize("column", ["APPARCQ", "OTHAPLPQ"])
def test_apparel_loader_rejects_nonnumeric_summary_text(column):
    fmli = apparel_fmli(115.0, 60.0, 0.0, other=(15.0, 0.0, 0.0))
    fmli[column] = fmli[column].astype(object)
    fmli.loc[2, column] = "bad summary"
    with pytest.raises(ValueError, match=rf"fmli: {column}.*numeric"):
        items._apparel_records(
            apparel_mtbi(EARLY), NEWIDS, fmli, "fmli", 2021, 1
        )


def test_apparel_loader_rejects_a_nan_gap():
    fmli = apparel_fmli(200.0, 50.0, 0.0)
    fmli.loc[2, ["APPARPQ", "APPARCQ"]] = [np.inf, -np.inf]
    with pytest.raises(ValueError, match="fmli:.*APPAR.*nonfinite gap"):
        items._apparel_records(
            apparel_mtbi(LATE), NEWIDS, fmli, "fmli", 2021, 2
        )


@pytest.mark.parametrize("blank", [np.nan, "", " "])
def test_apparel_loader_reads_missing_summary_cells_as_zero(blank):
    fmli = apparel_fmli(200.0, 50.0, 0.0)
    fmli = fmli.astype({"APPARPQ": object, "APPARCQ": object})
    fmli.loc[2, ["APPARPQ", "APPARCQ"]] = blank
    _, check = items._apparel_records(
        apparel_mtbi(LATE), NEWIDS, fmli, "fmli", 2021, 2
    )
    assert check["largest_unit_gap_dollars"] == 0.0


def test_before_the_break_the_ten_reproduce_other_apparel():
    """The ten are FMLI's OTHAPL on their own: a unit whose APPAR holds but
    whose OTHAPL misses them, or a file without OTHAPL, stops the loader."""

    def load(fmli):
        return items._apparel_records(
            apparel_mtbi(EARLY), NEWIDS, fmli, "fmli", 2021, 1
        )

    totals = (115.0, 60.0, 0.0)
    load(apparel_fmli(*totals, other=(15.0, 0.0, 0.0)))
    with pytest.raises(ValueError, match="FMLI's OTHAPL for 1 units"):
        load(apparel_fmli(*totals, other=(15.01, 0.0, 0.0)))
    with pytest.raises(ValueError, match="lacks OTHAPLPQ"):
        load(apparel_fmli(*totals))


def apparel_synthetic(seed: int, tenures=(1, 2, 3, 4, 5)):
    """:func:`synthetic` units in quarters on both sides of the break, with
    clothing summaries and the records outside them."""
    quarters = ((2019, 3), (2021, 1), (2021, 2), (2024, 3))
    frame, records = synthetic(seed, tenures=tenures, quarters=quarters)
    rng = np.random.default_rng([seed, 1])
    total = np.round(rng.uniform(0, 400, len(frame)), 2)
    frame["APPARPQ"], frame["APPARCQ"] = total / 4, total - total / 4
    # Some units' summary is missing, as FMLI leaves it.
    blank = rng.random(len(frame)) < 0.1
    frame.loc[blank, ["APPARPQ", "APPARCQ"]] = np.nan
    rows = []
    for unit in frame.itertuples():
        pool = apparel_uccs(unit.ce_year, unit.ce_quarter)[1]
        for _ in range(rng.integers(0, 4)):
            rows.append(
                {
                    "ce_year": unit.ce_year,
                    "ce_quarter": unit.ce_quarter,
                    "NEWID": unit.NEWID,
                    "UCC": int(pool[rng.integers(len(pool))]),
                    "leaf": APPAREL_LEAF,
                    "amount": float(np.round(rng.uniform(-20, 300), 2)),
                    "expn_class": np.int8(CLASS["none"]),
                    "expn_class_least": np.int8(CLASS["none"]),
                }
            )
    added = pd.DataFrame(rows, columns=records.columns)
    added["leaf"] = pd.Categorical(added["leaf"], categories=items.LEAVES)
    for column in ("expn_class", "expn_class_least"):
        added[column] = added[column].astype(np.int8)
    return frame, pd.concat([records, added], ignore_index=True), added


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1), steps_strategy())
def test_the_apparel_rule_moves_clothing_alone(seed, steps):
    """Each unit's clothing rises by its records the rule names, no more;
    the ten codes add nothing before 2021Q2; every other column holds."""
    frame, records, added = apparel_synthetic(seed)
    base = build_detailed_items(
        frame, records, dataclasses.replace(steps, apparel="fmli")
    )
    late = added["ce_year"] * 10 + added["ce_quarter"] >= 20212
    named = {
        "fmli": np.zeros(len(added), dtype=bool),
        "groupings": np.ones(len(added), dtype=bool),
        "ten_codes": (added["UCC"].isin(APPAREL_TEN_UCCS)).to_numpy(),
    }
    assert not (named["ten_codes"] & ~late.to_numpy()).any()
    for rule, use in named.items():
        out = build_detailed_items(
            frame, records, dataclasses.replace(steps, apparel=rule)
        )
        expected = dollars(frame, added, use)
        np.testing.assert_allclose(
            kept(out, "APPAR"),
            frame[["APPARPQ", "APPARCQ"]].fillna(0).sum(axis=1) + expected,
            atol=1e-9,
        )
        others = [c for c in out if c != "APPARCQ"]
        pd.testing.assert_frame_equal(
            out[others], base[others], check_exact=True
        )
        same = expected == 0
        pd.testing.assert_series_equal(
            out.loc[same, "APPARCQ"], frame.loc[same, "APPARCQ"]
        )
    assert base["APPARCQ"].equals(frame["APPARCQ"])
    np.testing.assert_allclose(
        base["item_apparel_outside_summary"],
        dollars(frame, added, np.ones(len(added), dtype=bool)),
        atol=1e-9,
    )


@settings(max_examples=20, deadline=None)
@given(st.integers(0, 2**32 - 1), steps_strategy())
def test_no_rule_removes_an_apparel_record(seed, steps):
    frame, records, added = apparel_synthetic(seed)
    tenure = frame.set_index("NEWID").loc[records["NEWID"], "CUTENURE"]
    reason = tag_records(records, tenure.to_numpy(dtype=float), steps)
    assert not reason[(records["leaf"] == APPAREL_LEAF).to_numpy()].any()


@pytest.mark.parametrize(
    "quarter, ucc", [((2019, 3), 430120), ((2022, 1), 360420)]
)
def test_an_apparel_record_the_summary_holds_stops_the_build(quarter, ucc):
    """A code its quarter's summary already sums, or one the quarter's lists
    don't hold, would count a dollar twice."""
    frame, records = synthetic(1, quarters=(quarter,))
    stray = records.iloc[[0]].assign(
        UCC=ucc,
        leaf=pd.Categorical([APPAREL_LEAF], categories=items.LEAVES),
    )
    with pytest.raises(AssertionError, match="inside FMLI's summary"):
        add_apparel(
            frame.assign(APPARPQ=0.0, APPARCQ=0.0),
            pd.concat([records, stray], ignore_index=True),
            "groupings",
        )
    with pytest.raises(ValueError, match="apparel must be one of"):
        add_apparel(frame, records, "all")


# --- The comparison script's gates ---------------------------------------
def apparel_gate_runs(monkeypatch, seed: int):
    """A run under each apparel rule, as the gate reads it, with the price
    factor and scale fixed and the components read from the columns."""
    from scripts import compare_ce_inkind_bls_shares as compare

    frame, records, _ = apparel_synthetic(seed)
    frame = frame.assign(
        inflation_factor=1.25,
        equiv_scale=compare.REFERENCE_RAW_SCALE,
        ce_weight=np.arange(1.0, len(frame) + 1),
        tenure_type="renter",
    )
    runs = {
        rule: add_apparel(frame, records, rule) for rule in items.APPAREL_RULES
    }

    def components(run):
        return pd.DataFrame(
            {
                "clothing": kept(run, "APPAR") * 5.0,
                "food": kept(run, "FDAWAY") * 5.0,
                "shelter": kept(run, "SHELT") * 5.0,
                "utilities": kept(run, "UTIL") * 5.0,
                "telephone": kept(run, "TELEPH") * 5.0,
                "internet": np.zeros(len(run)),
            }
        )

    monkeypatch.setattr(compare, "unit_components", components)
    return compare, runs, records


def test_the_apparel_gate_passes_what_the_rules_add(monkeypatch):
    compare, runs, records = apparel_gate_runs(monkeypatch, 4)
    out = compare.apparel_rule_check(runs, records, 2024)
    assert set(out) == {"groupings", "ten_codes"}
    assert out["groupings"]["units_with_added_clothing"] > 0
    for record in out.values():
        assert max(record["largest_unit_error_dollars"].values()) <= 1e-6


@pytest.mark.parametrize(
    "column, value, message",
    [
        ("ce_weight", 0.0, "changed survey weights"),
        ("tenure_type", "owner_with_mortgage", "changed tenure labels"),
    ],
)
def test_the_apparel_gate_rejects_changed_weights_or_tenure(
    monkeypatch, column, value, message
):
    compare, runs, records = apparel_gate_runs(monkeypatch, 4)
    runs["groupings"].loc[3, column] = value
    with pytest.raises(RuntimeError, match=message):
        compare.apparel_rule_check(runs, records, 2024)


def test_the_apparel_gate_holds_on_a_window_before_the_break(monkeypatch):
    """The 2019 and 2020 windows end before 2021Q2, so the ten codes select
    no record at all."""
    compare, runs, records = apparel_gate_runs(monkeypatch, 4)
    year, quarter = items.APPAREL_BREAK

    def early(table):
        key = table["ce_year"] * 10 + table["ce_quarter"]
        before = (key < year * 10 + quarter).to_numpy()
        return table.loc[before].reset_index(drop=True)

    runs = {rule: early(run) for rule, run in runs.items()}
    records = early(records)
    assert not records["UCC"].isin(items.APPAREL_TEN_UCCS).any()
    out = compare.apparel_rule_check(runs, records, 2020)
    assert out["groupings"]["units_with_added_clothing"] > 0
    assert out["ten_codes"]["units_with_added_clothing"] == 0


@pytest.mark.parametrize("rule", ["groupings", "ten_codes"])
@pytest.mark.parametrize(
    "column, piece", [("APPARCQ", "clothing"), ("SHELTCQ", "shelter")]
)
def test_the_apparel_gate_stops_on_a_dollar_it_does_not_expect(
    monkeypatch, rule, column, piece
):
    compare, runs, records = apparel_gate_runs(monkeypatch, 4)
    runs[rule] = runs[rule].copy()
    runs[rule].loc[3, column] = 1.0 + np.nan_to_num(runs[rule].loc[3, column])
    with pytest.raises(RuntimeError, match=f"{rule} apparel rule misses"):
        compare.apparel_rule_check(runs, records, 2024)
    runs[rule] = runs[rule].iloc[1:].reset_index(drop=True)
    with pytest.raises(RuntimeError, match="changed the sample"):
        compare.apparel_rule_check(runs, records, 2024)


def fixed_price(monkeypatch, compare):
    """Every run's units at one price factor and scale, with the components
    read from the columns as ``unit_components`` reads them."""

    def prepared(frame):
        return frame.assign(
            inflation_factor=1.25, equiv_scale=compare.REFERENCE_RAW_SCALE
        )

    def components(run):
        dollars_of = {
            "clothing": kept(run, "APPAR"),
            "food": _food_expenditure(run).to_numpy(dtype=float),
            "shelter": sum(
                kept(run, name) for name in ("SHELT", "EMRTPNO", "MRTPRNO")
            ),
            "utilities": kept(run, "UTIL") - kept(run, "TELEPH"),
            "telephone": kept(run, "TELEPH"),
            "internet": np.zeros(len(run)),
        }
        return pd.DataFrame({k: v * 5.0 for k, v in dollars_of.items()})

    monkeypatch.setattr(compare, "unit_components", components)
    return prepared


def moved(run, columns):
    """``run`` with a dollar more in one unit's ``columns``."""
    out = run.copy()
    for column in columns:
        out.loc[3, column] = 1.0 + np.nan_to_num(out.loc[3, column])
    return out


#: A dollar of clothing, and one of telephone with utilities held.
UNEXPECTED = {
    "clothing": ("APPARCQ",),
    "telephone": ("TELEPHCQ", "UTILCQ"),
}


@pytest.mark.parametrize("piece", ["none", *UNEXPECTED])
def test_the_item_gate_covers_clothing_and_telephone(monkeypatch, piece):
    from scripts import compare_ce_inkind_bls_shares as compare

    frame, records, _ = apparel_synthetic(5)
    prepared = fixed_price(monkeypatch, compare)

    def run(built, target, cpi, steps, policy):
        out = prepared(built)
        if steps == compare.MAIN_STEPS:
            out = moved(out, UNEXPECTED.get(piece, ()))
        return SimpleNamespace(expenditures=out)

    monkeypatch.setattr(compare, "with_home_internet_item_level", run)
    monkeypatch.setattr(compare, "sample_item_totals", lambda run: {})
    if piece == "none":
        check = compare.item_definition_check(frame, records, 2024, {})
        errors = check["largest_unit_error_dollars"]
        assert set(errors) >= {"clothing", "telephone", "internet"}
        return
    with pytest.raises(RuntimeError, match="item-level rules miss"):
        compare.item_definition_check(frame, records, 2024, {})


@pytest.mark.parametrize("piece", ["none", *UNEXPECTED])
def test_the_fmli_gate_covers_clothing_and_telephone(monkeypatch, piece):
    from scripts import compare_ce_inkind_bls_shares as compare

    frame, _, _ = apparel_synthetic(5)
    prepared = fixed_price(monkeypatch, compare)

    def run(window, target, cpi):
        out = prepared(window)
        if window is not frame:
            out = moved(out, UNEXPECTED.get(piece, ()))
        return SimpleNamespace(expenditures=out)

    monkeypatch.setattr(compare, "with_home_internet", run)
    monkeypatch.setattr(compare, "mtbi_record", lambda checks: {})
    if piece == "none":
        check = compare.definition_check(frame, 2024, {}, [])
        errors = check["largest_unit_error_dollars"]
        assert set(errors) >= {"clothing", "telephone", "internet"}
        return
    with pytest.raises(RuntimeError, match="definitions miss"):
        compare.definition_check(frame, 2024, {}, [])


@pytest.mark.parametrize("piece", ["none", *UNEXPECTED])
def test_the_written_gate_covers_clothing_and_telephone(monkeypatch, piece):
    from scripts import compare_ce_inkind_bls_shares as compare

    # Rent-free units keep the property codes' shield under any rules.
    frame, records, _ = apparel_synthetic(5, tenures=(1, 2, 3, 4))
    prepared = fixed_price(monkeypatch, compare)
    steps = dataclasses.replace(
        ItemSteps.written_definition(), home_equity=True
    )
    stage = moved(
        prepared(build_detailed_items(frame, records, steps)),
        UNEXPECTED.get(piece, ()),
    )
    written = prepared(apply_bls_paper_definition(frame))
    if piece == "none":
        check = compare.written_stage_check(
            stage, written, frame, records, 2024
        )
        errors = check["largest_unit_error_dollars"]
        assert set(errors) >= {"clothing", "telephone", "internet"}
        return
    with pytest.raises(RuntimeError, match="differs from"):
        compare.written_stage_check(stage, written, frame, records, 2024)


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1), steps_strategy())
def test_the_definition_gate_sums_the_removed_records(seed, steps):
    """The gate's own sums over the removed records match the columns the
    build reports, so the gate does not check the build against itself."""
    from scripts.compare_ce_inkind_bls_shares import (
        removed_dollars,
        unit_index,
    )

    frame, records = synthetic(seed)
    out = build_detailed_items(frame, records, steps)
    removed = removed_dollars(frame, records, steps, unit_index(frame))
    for piece, values in removed.items():
        np.testing.assert_allclose(
            values, out[f"item_removed_from_{piece}"], atol=1e-6
        )


def test_the_written_gate_reads_each_units_own_residuals():
    from scripts.compare_ce_inkind_bls_shares import (
        RESIDUAL_SUMMARIES,
        summary_residuals,
        unit_index,
    )

    frame, records = synthetic(3)
    index = unit_index(frame)
    for values in summary_residuals(frame, records, index).values():
        np.testing.assert_allclose(values, 0.0, atol=1e-9)
    for piece, summaries in RESIDUAL_SUMMARIES.items():
        for name in summaries:
            moved = frame.copy()
            moved.loc[4, pair(name)[1]] += 0.003
            residuals = summary_residuals(moved, records, index)
            expected = np.zeros(len(frame))
            expected[4] = 0.003
            np.testing.assert_allclose(residuals[piece], expected, atol=1e-9)
            for other in set(RESIDUAL_SUMMARIES) - {piece}:
                np.testing.assert_allclose(residuals[other], 0.0, atol=1e-9)


def test_the_all_off_gate_compares_every_implicate():
    """Errors that cancel in the mean over implicates still stop the run."""
    from scripts.compare_ce_inkind_bls_shares import (
        STAGES,
        all_rules_off_check,
    )
    from spm_calculator.ce_bls_shares import TENURES

    def record(*draws):
        return {stage: {t: 100.0 for t in TENURES} for stage in STAGES} | {
            "with_in_kind_by_implicate": [
                {t: draw for t in TENURES} for draw in draws
            ]
        }

    same = record(99.0, 101.0)
    assert all_rules_off_check(same, record(99.0, 101.0), 2024) == 0.0
    with pytest.raises(RuntimeError, match="implicate 0"):
        all_rules_off_check(same, record(98.0, 102.0), 2024)
    with pytest.raises(RuntimeError, match="implicate counts"):
        all_rules_off_check(same, record(99.0), 2024)


def test_the_grocery_gate_needs_all_four_quarters():
    from scripts.compare_ce_inkind_bls_shares import (
        GROCERY_QUARTERS,
        grocery_allocation_check,
    )

    checks = {
        q: {"grocery_allocation_gap_dollars": 0.004, "units": 10}
        for q in GROCERY_QUARTERS
    }
    later = {(2024, 2): {"grocery_allocation_gap_dollars": None, "units": 9}}
    record = grocery_allocation_check({**checks, **later})
    assert record["quarters"] == ["2023Q2", "2023Q3", "2023Q4", "2024Q1"]
    assert record["units"] == 40
    for quarter in GROCERY_QUARTERS:
        partial = {q: c for q, c in checks.items() if q != quarter}
        with pytest.raises(RuntimeError, match="grocery check covers"):
            grocery_allocation_check(partial)
    with pytest.raises(RuntimeError, match="lacks the grocery check"):
        grocery_allocation_check(
            {
                **checks,
                (2024, 1): {
                    "grocery_allocation_gap_dollars": None,
                    "units": 10,
                },
            }
        )


def code_42_records(rows) -> pd.DataFrame:
    """Records for the code-42 counts, each (NEWID, leaf, class, code)."""
    return pd.DataFrame(
        {
            "NEWID": [row[0] for row in rows],
            "leaf": pd.Categorical(
                [row[1] for row in rows], categories=items.LEAVES
            ),
            "expn_class": np.array([CLASS[row[2]] for row in rows], np.int8),
            "whatprop": np.array([row[3] for row in rows], np.int8),
        }
    )


#: Owners and renters 1-2, rent-free units 3-6, 8 and 9, student housing 7.
CODE_42_UNITS = pd.DataFrame(
    {"NEWID": range(1, 10), "CUTENURE": [1, 4, 5, 5, 5, 5, 6, 5, 5]}
)
#: Utility-section records of a shelter UCC (RNTXRP) carry WHATPROP codes
#: too, as 20 records coded 42 do in the 2014Q2-2025Q1 files; they aren't
#: utility records, so no count below includes them.
CODE_42_RECORDS = [
    (1, "ELCTRC", "rented_vacation", 42),
    (1, "NTLGAS", "rented_vacation", 42),
    (1, "MRPINS", "current", 0),
    (2, "ELCTRC", "current", 40),
    (3, "ELCTRC", "rented_vacation", 42),  # 42 alone among utilities
    (3, "NTLGAS", "rented_vacation", 42),
    (3, "RNTXRP", "not_owned_or_rented", 43),
    (3, "RNTXRP", "current", 40),
    (4, "ELCTRC", "rented_vacation", 42),  # 42 beside 43
    (4, "ELCTRC", "not_owned_or_rented", 43),
    (5, "WATRPS", "rented_vacation", 42),  # 42 beside 40
    (5, "ELCTRC", "current", 40),
    (6, "ELCTRC", "not_owned_or_rented", 43),  # 43 alone among utilities
    (6, "RNTXRP", "rented_vacation", 42),
    (8, "MRPINS", "current", 0),  # no utility record
    # 42 beside a property number for the current home, which isn't code
    # 40, and a repair coded for a property neither owned nor rented
    # (CRMPROPI 99), which isn't a utility.
    (9, "ELCTRC", "rented_vacation", 42),
    (9, "ELCTRC", "current", 0),
    (9, "MRPINS", "not_owned_or_rented", 0),
]


def test_the_code_42_counts():
    from scripts.compare_ce_inkind_bls_shares import (
        code_42_counts,
        code_42_record,
    )

    counts = code_42_counts(CODE_42_UNITS, code_42_records(CODE_42_RECORDS))

    def groups(all_, owners_and_renters, rent_free, student_housing):
        return {
            "all": all_,
            "owners_and_renters": owners_and_renters,
            "rent_free": rent_free,
            "student_housing": student_housing,
        }

    expected = {
        "unit_quarters": groups(9, 2, 6, 1),
        "unit_quarters_with_utility_records": groups(7, 2, 5, 0),
        "utility_records_coded_42": groups(7, 2, 5, 0),
        "unit_quarters_with_a_utility_record_coded_42": groups(5, 1, 4, 0),
        "rent_free_unit_quarters_with_a_utility_record_coded_42": {
            "no_utility_coded_43_or_40": 2,
            "a_utility_coded_43": 1,
            "a_utility_coded_40": 1,
            "utilities_coded_43_and_40": 0,
        },
    }
    assert counts == expected
    record = code_42_record({(2019, 3): counts, (2019, 2): counts})
    assert record["quarters"] == ["2019Q2", "2019Q3"]
    assert record["unit_quarters"] == groups(18, 4, 12, 2)
    split = record["rent_free_unit_quarters_with_a_utility_record_coded_42"]
    assert split["no_utility_coded_43_or_40"] == 4
    assert record["cutenure_groups"]["owners_and_renters"] == [1, 2, 3, 4]


def test_the_code_42_counts_stop_on_what_they_cannot_place():
    from scripts.compare_ce_inkind_bls_shares import code_42_counts

    records = code_42_records(CODE_42_RECORDS)
    # Code 42 on a record the loader didn't class a rented vacation home.
    mismatched = code_42_records([(2, "ELCTRC", "current", 42)])
    with pytest.raises(RuntimeError, match="disagree"):
        code_42_counts(CODE_42_UNITS, mismatched)
    with pytest.raises(RuntimeError, match="CUTENURE"):
        code_42_counts(CODE_42_UNITS.assign(CUTENURE=7), records)
    with pytest.raises(RuntimeError, match="not in"):
        code_42_counts(CODE_42_UNITS.iloc[1:], records)
    with pytest.raises(RuntimeError, match="NEWID repeats"):
        code_42_counts(
            pd.concat([CODE_42_UNITS, CODE_42_UNITS.iloc[[0]]]), records
        )


@pytest.mark.parametrize("bad", [1.5, np.inf, np.nan, *FINE_FRACTIONS])
@pytest.mark.parametrize("side", ["FMLI", "record"])
def test_the_code_42_counts_stop_on_a_newid_that_is_not_whole(side, bad):
    """A bare int64 cast reads NEWID 1.5 as unit 1, so unit 1's records
    would count against unit 1.5, or a record of unit 1.5 against unit 1;
    text read as a float would do the same with :data:`FINE_FRACTIONS`."""
    from scripts.compare_ce_inkind_bls_shares import code_42_counts

    units, records = CODE_42_UNITS, code_42_records(CODE_42_RECORDS)
    if side == "FMLI":
        units = units.assign(NEWID=units["NEWID"].replace(1, bad))
    else:
        records = records.assign(NEWID=records["NEWID"].replace(1, bad))
    match = f"{side} NEWIDs in the code-42 counts must be whole"
    with pytest.raises(RuntimeError, match=match):
        code_42_counts(units, records)


@pytest.mark.parametrize(
    "text, match",
    [
        (f"{BIG_UNIT + 1}", "records name units not in"),
        (f"{BIG_UNIT + 1}.0", "FMLI NEWIDs in the code-42 counts must be"),
    ],
)
def test_the_code_42_counts_read_newid_text_as_written(text, match):
    """Read by pandas' parser, the FMLI unit after :data:`BIG_UNIT`,
    written with a point, would meet :data:`BIG_UNIT`'s records; written in
    plain digits it stays its own unit, and with a point it is refused."""
    from scripts.compare_ce_inkind_bls_shares import code_42_counts

    units = CODE_42_UNITS.astype({"NEWID": object})
    units.loc[units["NEWID"] == 1, "NEWID"] = text
    records = code_42_records(CODE_42_RECORDS)
    records = records.assign(NEWID=records["NEWID"].replace(1, BIG_UNIT))
    with pytest.raises(RuntimeError, match=match):
        code_42_counts(units, records)


def test_the_code_42_counts_read_the_loaders_codes(tmp_path):
    """On the hand bundle the renter's and the rent-free unit's codes 42
    sit beside 43. The owner holds no code 42, so no count here reads its
    codes; test_the_loader_keeps_the_utility_code pins them."""
    from scripts.compare_ce_inkind_bls_shares import code_42_counts

    fmli = hand_bundle(tmp_path)
    records, _ = load_detailed_items(fmli)
    counts = code_42_counts(fmli, records)
    assert counts["utility_records_coded_42"] == {
        "all": 2,
        "owners_and_renters": 1,
        "rent_free": 1,
        "student_housing": 0,
    }
    split = counts["rent_free_unit_quarters_with_a_utility_record_coded_42"]
    assert split == {
        "no_utility_coded_43_or_40": 0,
        "a_utility_coded_43": 1,
        "a_utility_coded_40": 0,
        "utilities_coded_43_and_40": 0,
    }


def test_docs_code_42_counts_come_from_the_receipt():
    """The docs and the receipt's limitation cite the code-42 counts the
    receipt holds, so the committed JSON shows each one."""
    receipt = json.loads(COMPONENTS_RECEIPT.read_text())
    counts = receipt["item_level"]["utility_code_42_counts"]
    assert counts["quarters"][0] == "2014Q2"
    assert counts["quarters"][-1] == "2025Q1"
    assert len(counts["quarters"]) == 44
    units = counts["unit_quarters"]
    users = counts["unit_quarters_with_utility_records"]
    coded = counts["utility_records_coded_42"]
    with_42 = counts["unit_quarters_with_a_utility_record_coded_42"]
    split = counts["rent_free_unit_quarters_with_a_utility_record_coded_42"]
    # The docs' three groups of the 710 don't overlap.
    assert split["utilities_coded_43_and_40"] == 0
    assert (
        split["no_utility_coded_43_or_40"]
        + split["a_utility_coded_43"]
        + split["a_utility_coded_40"]
        == with_42["rent_free"]
    )
    per_1000 = {
        group: round(1000 * with_42[group] / units[group])
        for group in ("rent_free", "owners_and_renters")
    }
    page = (ROOT / "docs/ce-inkind-imputation.md").read_text()
    start = page.index("FMLI holds ")
    paragraph = " ".join(page[start : page.index("\n\n", start)].split())
    for text in (
        f"FMLI holds {units['all']:,} unit-quarters",
        f"{units['owners_and_renters']:,} owners and renters, "
        f"{units['rent_free']:,} rent-free units and "
        f"{units['student_housing']:,} in student housing",
        f"exist for {users['rent_free']:,} of the rent-free ones",
        f"Of the {coded['all']:,} utility records coded 42, rent-free units "
        f"hold {coded['rent_free']:,}",
        f"appears in {with_42['rent_free']:,} of the "
        f"{units['rent_free']:,} rent-free unit-quarters "
        f"({per_1000['rent_free']} in 1,000)",
        f"against {with_42['owners_and_renters']:,} of the "
        f"{units['owners_and_renters']:,} owners' and renters' "
        f"({per_1000['owners_and_renters']} in 1,000)",
        f"Of the {with_42['rent_free']:,}, "
        f"{split['no_utility_coded_43_or_40']:,} report no utility coded 43 "
        "or 40",
        f"{split['a_utility_coded_43']:,} report one coded 43 and "
        f"{split['a_utility_coded_40']:,} report one coded 40",
        "(`item_level.utility_code_42_counts`)",
    ):
        assert text in paragraph, text
    limitation = next(
        text
        for text in receipt["limitations"]
        if "item_level.utility_code_42_counts" in text
    )
    for text in (
        f"{with_42['rent_free']:,} of {units['rent_free']:,} rent-free "
        "unit-quarters report a utility coded 42",
        f"against {with_42['owners_and_renters']:,} of owners' and renters' "
        f"{units['owners_and_renters']:,}",
    ):
        assert text in limitation, text


# --- Committed receipts ---------------------------------------------------
def test_components_receipt_holds_the_item_level_runs():
    from scripts.compare_ce_inkind_bls_shares import (
        ALL_OFF_TOLERANCE,
        COUNTED_VARIANTS,
        CUMULATIVE,
        CUMULATIVE_ORDER,
        ITEM_RUNS,
        LEAVE_ONE_OUT,
        MAIN_RUN,
        RESIDUAL_SUMMARIES,
        STAGES,
        UNIT_TOLERANCE,
        UNMOVED_COMPONENTS,
    )
    from spm_calculator.ce_item_sample import ItemSamplePolicy

    receipt = json.loads(COMPONENTS_RECEIPT.read_text())
    assert receipt["schema_version"] == 5
    bundles = receipt["inputs"]["ce_bundles"]
    assert bundles and all(len(b["sha256"]) == 64 for b in bundles.values())
    replication = json.loads(REPLICATION_RECEIPT.read_text())
    assert bundles == replication["ce_bundles"]
    for path in (
        "spm_calculator/ce_detailed_items.py",
        "spm_calculator/ce_item_sample.py",
    ):
        assert path in receipt["code_sha256"]
    for run, (deflator, steps, policy) in ITEM_RUNS.items():
        record = receipt["runs"][run]
        assert record["deflator"] == deflator and record["item_level"]
        # The rules depart from BLS's written definitions, so no item-level
        # run carries the FMLI runs' flag.
        assert "bls_written_definitions" not in record
        assert record["item_steps"] == steps.to_dict()
        assert record["sample_policy"] == policy.to_dict()
    item = receipt["item_level"]
    assert item["main_run"] == MAIN_RUN
    assert set(item["leave_one_out"]) == set(LEAVE_ONE_OUT)
    assert sorted(item["leave_one_out_ranking"]) == sorted(LEAVE_ONE_OUT)
    for name in COUNTED_VARIANTS:
        counted = item["leave_one_out"][name]["years"].values()
        assert counted
        assert {y["records_tagged_unlike_main"] for y in counted} == {0}
    # The receipt is written with sorted keys, so the path's order is a
    # list of its own.
    order = item["cumulative"]["order"]
    assert order == list(CUMULATIVE_ORDER) == ["broad", *CUMULATIVE]
    # FMLI's 2023Q2-2024Q1 food at home already takes the main food rule.
    grocery = item["grocery_allocation_check"]
    assert grocery["quarters"] == ["2023Q2", "2023Q3", "2023Q4", "2024Q1"]
    assert grocery["units"] > 0
    assert grocery["largest_unit_gap_dollars"] <= grocery["tolerance_dollars"]
    assert grocery["tolerance_dollars"] == items.REPRODUCTION_TOLERANCE
    off = item["all_rules_off_check"]
    assert off["sample_policy"] == ItemSamplePolicy.package().to_dict()
    assert off["tolerance"] == ALL_OFF_TOLERANCE
    assert set(off["largest_relative_difference_from_fcsuti"]) == set(
        item["definition_check"]
    )
    assert (
        max(off["largest_relative_difference_from_fcsuti"].values())
        <= ALL_OFF_TOLERANCE
    )
    main = receipt["runs"][MAIN_RUN]["years"]
    for year, check in item["definition_check"].items():
        assert max(check["largest_unit_error_dollars"].values()) <= 1e-6
        assert set(check["largest_unit_error_dollars"]) == {
            "food",
            "clothing",
            "shelter",
            "utilities",
            "telephone",
            "internet",
        }
        assert check["mtbi_items"]["largest_unit_gap_dollars"] <= 0.005
        mtbi = check["mtbi_items"]
        # Every window holds quarters before 2021Q2, which carry OTHAPL.
        for gap in (
            "largest_unit_gap_dollars",
            "largest_other_apparel_gap_dollars",
        ):
            assert 0 <= mtbi["apparel"][gap] <= items.REPRODUCTION_TOLERANCE
        assert set(mtbi["linked_records"]) <= set(items.EXPN_SECTIONS)
        assert set(
            mtbi["shelter_and_utility_records_outside_expn_sections"]
        ) <= set(items.SHELTER_LEAVES + items.UTILITY_LEAVES)
        roles = check["member_roles"]
        # No code-3 unit in any pooled quarter, so leaving code 3 out moves
        # nothing.
        assert roles["code_3_units"] == 0
        assert roles["code_3_units_with_children_fmli"] == 0
        assert roles["code_3_units_with_children_by_role"] == 0
        written = item["written_stage_check"][year]
        assert written["tolerance_dollars"] == UNIT_TOLERANCE
        assert written["residual_summaries"] == {
            piece: list(names) for piece, names in RESIDUAL_SUMMARIES.items()
        }
        for piece, residual in written[
            "largest_unit_residual_dollars"
        ].items():
            assert (
                0
                <= residual
                <= items.REPRODUCTION_TOLERANCE
                * len(RESIDUAL_SUMMARIES[piece])
            )
        # Every unit sits within its bound: clothing, telephone and home
        # internet exactly, the other components within their reproduction
        # residuals.
        assert (
            max(written["largest_unit_excess_over_bound_dollars"].values())
            <= 0
        )
        for piece in UNMOVED_COMPONENTS:
            error = written["largest_unit_error_dollars"][piece]
            assert error <= UNIT_TOLERANCE
            fmli = receipt["definition_check"][year]
            assert fmli["largest_unit_error_dollars"][piece] <= UNIT_TOLERANCE
        stages = item["cumulative"]["years"][year]
        assert set(stages) == set(order)
        # Each stage's effect is over the stage before it on the path.
        for before, after in zip(order, order[1:]):
            for stage in STAGES:
                effect = stages[after]["effect_percent"][stage]
                for tenure, value in effect.items():
                    assert value == pytest.approx(
                        100
                        * (
                            stages[after][stage][tenure]
                            / stages[before][stage][tenure]
                            - 1
                        )
                    )
        final = stages[order[-1]]
        assert (
            final["without_in_kind"]
            == main[year]["without_in_kind"]["thresholds"]
        )
        for stage in STAGES:
            for name in LEAVE_ONE_OUT:
                variant = item["leave_one_out"][name]["years"][year]
                effect = variant["main_effect_percent"][stage]
                for tenure, value in effect.items():
                    assert value == pytest.approx(
                        100
                        * (final[stage][tenure] / variant[stage][tenure] - 1)
                    )


def test_components_receipt_holds_the_apparel_alternatives():
    """Both runs' clothing alternatives, each over its own run, with the
    unit-level gate behind them; the ten codes move no 2019-2021 cell."""
    from scripts.compare_ce_inkind_bls_shares import (
        DEFINITION_APPAREL,
        DEFINITION_RUN,
        MAIN_RUN,
        STAGES,
        UNIT_TOLERANCE,
    )

    receipt = json.loads(COMPONENTS_RECEIPT.read_text())
    item = receipt["item_level"]
    block = item["definition_run_apparel"]
    assert block["run"] == DEFINITION_RUN
    assert {k: v["apparel"] for k, v in block["variants"].items()} == (
        DEFINITION_APPAREL
    )
    runs = receipt["runs"]
    for year in item["definition_check"]:
        for run in (MAIN_RUN, DEFINITION_RUN):
            for record in item["apparel_rule_check"][year][run].values():
                assert (
                    max(record["largest_unit_error_dollars"].values())
                    <= UNIT_TOLERANCE
                )
        for name, variant in block["variants"].items():
            entry = variant["years"][year]
            base = runs[DEFINITION_RUN]["years"][year]
            for stage in STAGES:
                for tenure, value in entry["run_effect_percent"][
                    stage
                ].items():
                    assert value == pytest.approx(
                        100
                        * (
                            base[stage]["thresholds"][tenure]
                            / entry[stage][tenure]
                            - 1
                        ),
                        abs=1e-6,
                    )
                    if name == "apparel_ten_codes" and int(year) < 2022:
                        assert value == 0.0
        for stage in STAGES:
            if int(year) < 2022:
                effect = item["leave_one_out"]["apparel_ten_codes"]["years"][
                    year
                ]["main_effect_percent"][stage]
                assert set(effect.values()) == {0.0}


def test_a_row_whose_rule_reaches_no_record_says_so():
    from scripts.render_ce_inkind_bls_tables import (
        NO_RECORD_VARIANTS,
        _effect_cells,
    )
    from spm_calculator.ce_bls_shares import TENURES

    def entry(value, count):
        effect = {
            stage: {t: value for t in TENURES}
            for stage in ("without_in_kind", "with_in_kind")
        }
        return {
            "years": {
                "2024": {
                    "main_effect_percent": effect,
                    "records_tagged_unlike_main": count,
                }
            }
        }

    (name,) = NO_RECORD_VARIANTS
    assert _effect_cells(name, entry(0.0, 0), ["2024"]) == ["moves no record"]
    # A threshold can't move when no record's tag does.
    with pytest.raises(ValueError, match="moves a threshold"):
        _effect_cells(name, entry(1e-12, 0), ["2024"])
    # One retagged record is enough for the row to print its effects.
    for value in (0.0, 0.5):
        assert _effect_cells(name, entry(value, 1), ["2024"]) != [
            "moves no record"
        ]
    assert _effect_cells("pay_kept", entry(0.0, 0), ["2024"]) != [
        "moves no record"
    ]


def test_the_record_count_is_the_variants_retagged_records():
    from scripts.compare_ce_inkind_bls_shares import (
        COUNTED_VARIANTS,
        LEAVE_ONE_OUT,
        MAIN_SAMPLE,
        records_tagged_unlike,
    )
    from scripts.render_ce_inkind_bls_tables import NO_RECORD_VARIANTS

    assert COUNTED_VARIANTS == NO_RECORD_VARIANTS
    steps, policy = LEAVE_ONE_OUT["no_property_code_cross_tenure"]
    assert steps == ItemSteps(no_property_code="cross_tenure")
    assert policy == MAIN_SAMPLE
    base = pd.DataFrame(
        {
            "ce_year": 2024,
            "ce_quarter": 2,
            "NEWID": [21, 11, 31],
            "CUTENURE": [4, 1, 5],
        }
    )
    rows = [
        (230144, "RNTXRP", 21),  # a renter's
        (230144, "RNTXRP", 31),  # a rent-free unit's
        (230143, "MRPINS", 11),  # an owner's
        (270907, "WATRPS", 11),
    ]

    def table(rows):
        return pd.DataFrame(
            {
                "ce_year": 2024,
                "ce_quarter": 2,
                "NEWID": [row[2] for row in rows],
                "UCC": [row[0] for row in rows],
                "leaf": [row[1] for row in rows],
                "expn_class": items._CLASS["none"],
                "expn_class_least": items._CLASS["none"],
                "amount": 1.0,
            }
        )

    assert records_tagged_unlike(base, table(rows), steps) == 0
    moved_rows = [*rows, (230144, "RNTXRP", 11), (270907, "WATRPS", 21)]
    assert records_tagged_unlike(base, table(moved_rows), steps) == 2


def test_the_code_42_variant_changes_that_rule_alone():
    from scripts.compare_ce_inkind_bls_shares import (
        LEAVE_ONE_OUT,
        MAIN_SAMPLE,
        MAIN_STEPS,
    )

    assert MAIN_STEPS.rent_free_vacation == "current"
    assert LEAVE_ONE_OUT["rent_free_vacation_code_dropped"] == (
        ItemSteps(rent_free_vacation="vacation"),
        MAIN_SAMPLE,
    )
    # A rent-free unit's suffix-4 utility with a blank property code leaves
    # as a rented vacation home's under either setting.
    rows = [(260114, "ELCTRC", "unknown", 5)]
    for rule in items.RENT_FREE_VACATION_RULES:
        assert tagged(rows, ItemSteps(rent_free_vacation=rule)) == ["vacation"]


def test_docs_page_has_no_receipt_placeholders():
    """Each ``[receipt: name]`` placeholder must give way to its rendered
    table once the receipts are regenerated."""
    page = (ROOT / "docs/ce-inkind-imputation.md").read_text()
    assert "[receipt:" not in page


def test_uncertainty_receipt_holds_the_item_level_runs():
    from scripts.compare_ce_inkind_bls_shares import ITEM_RUNS

    receipt = json.loads(UNCERTAINTY_RECEIPT.read_text())
    assert receipt["schema_version"] == 5
    components = json.loads(COMPONENTS_RECEIPT.read_text())
    assert (
        receipt["inputs"]["ce_bundles"] == components["inputs"]["ce_bundles"]
    )
    assert set(ITEM_RUNS) <= set(receipt["runs"])
    check = receipt["checks"]["item_level_runs"]
    assert check["runs"] == list(ITEM_RUNS)
    assert (
        check["with_in_kind_largest_relative_gap"]
        <= (check["with_in_kind_tolerance"])
    )
    assert (
        check["all_rules_off_largest_relative_gap_from_fcsuti"]
        <= check["all_rules_off_tolerance"]
    )
    for path in (
        "spm_calculator/ce_detailed_items.py",
        "spm_calculator/ce_item_sample.py",
    ):
        assert path in receipt["code_sha256"]


def test_whole_ids_reject_fractional_bytes():
    with pytest.raises(ValueError, match="NEWID"):
        items.whole_ids(pd.Series([b"1.0000000000000001"]), "NEWID")


def test_whole_ids_check_arrow_decimals_exactly():
    pa = pytest.importorskip("pyarrow")
    dtype = pd.ArrowDtype(pa.decimal128(18, 16))
    values = pd.Series([Decimal("1.0000000000000001")], dtype=dtype)
    with pytest.raises(ValueError, match="NEWID"):
        items.whole_ids(values, "NEWID")


@pytest.mark.parametrize("column", ["QYEAR", "NEWID", "SEQNO", "ALCNO"])
@pytest.mark.parametrize("token", ["bad", "1.0000000000000001"])
def test_expn_rejects_broken_keys(tmp_path, column, token):
    tables = expn_tables()
    utc = tables["utc"]
    utc[column] = utc[column].astype(str)
    utc.loc[0, column] = token
    hand_bundle(tmp_path, expn=tables)
    with zipfile.ZipFile(tmp_path / "intrvw19.zip") as archive:
        with pytest.raises(ValueError, match=column):
            items.expn_classes(archive, 2019, 2019, 3)


@pytest.mark.parametrize(
    "column, token",
    [
        ("NEWID", "1.0000000000000001"),
        ("NEWID", "7728619602461188.0"),
        ("PROPTXCQ", "NULL"),
        ("PROPTXCQ", "NA"),
    ],
)
def test_bundle_rejects_broken_fmli_tokens(tmp_path, column, token):
    from spm_calculator.ce_threshold import load_ce_quarter

    fmli = hand_fmli().astype({column: object})
    fmli.loc[0 if column == "NEWID" else 2, column] = token
    hand_bundle(tmp_path, fmli=fmli)
    with pytest.raises(ValueError, match=column):
        frame = load_ce_quarter(2019, 3, tmp_path, allow_download=False)
        load_detailed_items(frame)


@pytest.mark.parametrize("missing", ["", " ", "."])
def test_expn_keeps_historical_missing_keys(tmp_path, missing):
    tables = expn_tables()
    utc = tables["utc"]
    extra = utc.iloc[:1].assign(ALCNO=missing)
    tables["utc"] = pd.concat([utc, extra], ignore_index=True)
    hand_bundle(tmp_path, expn=tables)
    with zipfile.ZipFile(tmp_path / "intrvw19.zip") as archive:
        classes, _ = items.expn_classes(archive, 2019, 2019, 3)
    assert len(classes["UTC"]) == len(utc)
