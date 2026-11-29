"""Tests for the item-level food, shelter and utilities build.

Synthetic records only: a hand-built 2019Q3 bundle for the loader, and
seeded random records for the build's properties.
"""

from __future__ import annotations

import dataclasses
import json
import zipfile
from pathlib import Path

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
    EXPN_CLASSES,
    LEAF_UCCS,
    REASONS,
    ItemSteps,
    build_detailed_items,
    load_detailed_items,
    pair,
    tag_records,
)
from spm_calculator.ce_threshold import _sum_pair

ROOT = Path(__file__).resolve().parent.parent
COMPONENTS_RECEIPT = (
    ROOT
    / "spm_calculator/data/current/ce_inkind_bls_components_2019_2025.json"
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


def test_steps_validate_and_name_the_main_run():
    main = ItemSteps()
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
    (3, 3, 1, "MIS", 800710, 600.0),  # rent as pay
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
    "OTHFLS", "TELEPH", "WATRPS", "UTILOWN", "UTILRNT",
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
        "rnt": table([(1, 4, 1, 2), (2, 1, 1, 1)], ["SAMP_UN"]),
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
    assert all(link["unlinked"] == 0 for link in check["links"].values())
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
    blind = tag_records(
        records.assign(
            expn_class=np.full(len(records), CLASS["none"], dtype=np.int8)
        ),
        tenure,
        steps,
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


def test_a_ucc_the_sets_miss_stops_the_loader(tmp_path):
    fmli = hand_fmli()
    fmli.loc[0, "PROPTXCQ"] += 5.0
    fmli.loc[0, "OWNDWECQ"] += 5.0
    fmli.loc[0, "SHELTCQ"] += 5.0
    with pytest.raises(ValueError, match="miss FMLI summaries"):
        load_detailed_items(hand_bundle(tmp_path, fmli=fmli))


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
        ],
    )
    records["leaf"] = pd.Categorical(records["leaf"], categories=items.LEAVES)
    records["expn_class"] = records["expn_class"].astype(np.int8)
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


def test_rent_free_units_keep_their_own_home_utilities():
    records = pd.DataFrame(
        {
            "UCC": [260114, 260114, 260111],
            "leaf": pd.Categorical(["ELCTRC"] * 3, categories=items.LEAVES),
            "expn_class": np.array(
                [
                    CLASS["rented_vacation"],
                    CLASS["rented_vacation"],
                    CLASS["not_owned_or_rented"],
                ],
                dtype=np.int8,
            ),
        }
    )
    # The rent-free override and shield hold with the current-residence
    # rule on or off.
    for current in (True, False):
        steps = dataclasses.replace(ItemSteps(), current_residence=current)
        reasons = tag_records(records, np.array([5.0, 1.0, 5.0]), steps)
        assert list(reasons) == [0, REASONS.index("vacation"), 0]
    # A repair record coded for a property neither owned nor rented
    # (CRMPROPI 99) is a rent-free unit's own home, and another property
    # for an owner.
    repair = pd.DataFrame(
        {
            "UCC": [230112, 230112],
            "leaf": pd.Categorical(["MRPINS"] * 2, categories=items.LEAVES),
            "expn_class": np.array(
                [CLASS["not_owned_or_rented"]] * 2, dtype=np.int8
            ),
        }
    )
    reasons = tag_records(repair, np.array([5.0, 1.0]), ItemSteps())
    assert list(reasons) == [0, REASONS.index("other_property")]
    # Cross-tenure rules never reach rent-free units.
    owner_coded = records.assign(
        UCC=[260112, 260112, 260112],
        expn_class=np.array([CLASS["unknown"]] * 3, dtype=np.int8),
    )
    reasons = tag_records(owner_coded, np.array([5.0, 4.0, 1.0]), ItemSteps())
    assert list(reasons) == [0, REASONS.index("cross_tenure"), 0]


def test_build_rejects_records_for_units_it_lacks():
    frame, records = synthetic(1)
    lacking = frame.loc[frame["NEWID"] != records["NEWID"].iloc[0]]
    with pytest.raises(ValueError, match="not in the frame"):
        build_detailed_items(lacking, records, ItemSteps())


# --- Committed receipts ---------------------------------------------------
def test_components_receipt_holds_the_item_level_runs():
    from scripts.compare_ce_inkind_bls_shares import (
        ALL_OFF_TOLERANCE,
        CUMULATIVE,
        CUMULATIVE_ORDER,
        ITEM_RUNS,
        LEAVE_ONE_OUT,
        MAIN_RUN,
        RESIDUAL_SUMMARIES,
        STAGES,
        UNIT_TOLERANCE,
    )
    from spm_calculator.ce_bls_sample import BlsSamplePolicy

    receipt = json.loads(COMPONENTS_RECEIPT.read_text())
    assert receipt["schema_version"] == 5
    for path in (
        "spm_calculator/ce_detailed_items.py",
        "spm_calculator/ce_bls_sample.py",
    ):
        assert path in receipt["code_sha256"]
    for run, (deflator, steps, policy) in ITEM_RUNS.items():
        record = receipt["runs"][run]
        assert record["deflator"] == deflator and record["item_level"]
        assert record["item_steps"] == steps.to_dict()
        assert record["sample_policy"] == policy.to_dict()
    item = receipt["item_level"]
    assert item["main_run"] == MAIN_RUN
    assert set(item["leave_one_out"]) == set(LEAVE_ONE_OUT)
    assert sorted(item["leave_one_out_ranking"]) == sorted(LEAVE_ONE_OUT)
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
    assert off["sample_policy"] == BlsSamplePolicy.package().to_dict()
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
        assert check["mtbi_items"]["largest_unit_gap_dollars"] <= 0.005
        for section in items.FULLY_LINKED:
            assert check["mtbi_items"]["links"][section]["unlinked"] == 0
        written = item["written_stage_check"][year]
        assert written["tolerance_dollars"] == UNIT_TOLERANCE
        assert written["residual_summaries"] == RESIDUAL_SUMMARIES
        # Every unit sits within its bound: home internet exactly, the other
        # components within their reproduction residuals.
        assert (
            max(written["largest_unit_excess_over_bound_dollars"].values())
            <= 0
        )
        assert (
            written["largest_unit_error_dollars"]["internet"] <= UNIT_TOLERANCE
        )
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


def test_docs_page_has_no_receipt_placeholders():
    """Each ``[receipt: name]`` placeholder must give way to its rendered
    table once the receipts are regenerated."""
    page = (ROOT / "docs/ce-inkind-imputation.md").read_text()
    assert "[receipt:" not in page


def test_uncertainty_receipt_holds_the_item_level_runs():
    from scripts.compare_ce_inkind_bls_shares import ITEM_RUNS

    receipt = json.loads(UNCERTAINTY_RECEIPT.read_text())
    assert receipt["schema_version"] == 5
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
        "spm_calculator/ce_bls_sample.py",
    ):
        assert path in receipt["code_sha256"]
