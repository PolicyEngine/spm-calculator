"""Tests for the member-file estimation sample with rent-free units."""

from __future__ import annotations

import dataclasses
import zipfile

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from spm_calculator import ce_bls_sample as sample
from spm_calculator.ce_bls_sample import (
    ADULTS_COLUMN,
    CHILDREN_COLUMN,
    GROCER_APPROXIMATION,
    ITEM_FOOD_APPROXIMATION,
    POOLED_ONLY,
    SAMPLE_LABELS,
    BlsSamplePolicy,
    bls_sample_normalizer,
    build_bls_sample,
    load_member_roles,
    prepare_out_of_pocket_bls,
)
from spm_calculator.ce_bls_shares import TENURES
from spm_calculator.ce_detailed_items import REPORT_COLUMNS, ItemSteps
from spm_calculator.ce_inkind_stage import prepare_out_of_pocket
from spm_calculator.ce_replicates import replicate_estimates
from tests.test_ce_inkind import ce_frame, flat_cpi


def with_roles(frame: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Member-role counts: up to one child per unit counted as an adult
    (a minor spouse or partner)."""
    rng = np.random.default_rng(seed)
    out = frame.copy()
    minors = rng.integers(0, 2, len(out)) * (out["PERSLT18"] > 0)
    out[CHILDREN_COLUMN] = out["PERSLT18"] - minors
    out[ADULTS_COLUMN] = out["FAM_SIZE"] - out[CHILDREN_COLUMN]
    return out


def mixed_frame(seed: int, n: int = 80) -> pd.DataFrame:
    """Synthetic CE rows with every tenure code and some child-free units."""
    frame = ce_frame(seed, n)
    rng = np.random.default_rng(seed + 1)
    frame["CUTENURE"] = rng.choice([1, 2, 3, 4, 5, 6], n)
    frame.loc[rng.random(n) < 0.15, "PERSLT18"] = 0
    return with_roles(frame, seed)


def test_package_policy_reproduces_prepare_out_of_pocket():
    frame = mixed_frame(3)
    reference = prepare_out_of_pocket(
        frame, 2023, youth_policy="exclude_unresolved", cpi_series=flat_cpi()
    )
    ours = prepare_out_of_pocket_bls(
        frame, 2023, policy=BlsSamplePolicy.package(), cpi_series=flat_cpi()
    )
    assert ours.result["thresholds"] == reference.result["thresholds"]
    shared = [c for c in reference.expenditures if c != "tenure_type"]
    pd.testing.assert_frame_equal(
        ours.expenditures[shared],
        reference.expenditures[shared],
        check_exact=True,
    )
    assert list(ours.expenditures["tenure_type"]) == list(
        reference.expenditures["tenure_type"]
    )


@settings(max_examples=30, deadline=None)
@given(
    st.integers(0, 2**32 - 1),
    st.sampled_from(sample.UNIT_RULES),
    st.sampled_from(sample.TENURE5_POLICIES),
    st.sampled_from(sample.TENURE3_POLICIES),
)
def test_sample_labels_counts_and_order(seed, unit_rule, tenure5, tenure3):
    frame = mixed_frame(seed)
    policy = BlsSamplePolicy(unit_rule, tenure5, tenure3)
    built, diagnostics = build_bls_sample(frame, policy)
    assert set(built["tenure_type"]) <= set(SAMPLE_LABELS)
    assert (built["num_adults"] >= 1).all()
    assert (built["num_children"] >= 1).all()
    assert (
        built["num_adults"] + built["num_children"] == built["FAM_SIZE"]
    ).all()
    # Rows keep the input's order, and CUTENURE stays.
    positions = pd.Index(frame["NEWID"]).get_indexer(built["NEWID"])
    assert (np.diff(positions) > 0).all()
    assert built["CUTENURE"].isin([1, 2, 3, 4, 5]).all()
    assert not (built["CUTENURE"] == 6).any()
    if tenure5 == "exclude":
        assert not (built["CUTENURE"] == 5).any()
    else:
        assert (
            built.loc[built["CUTENURE"] == 5, "tenure_type"] == tenure5
        ).all()
    if tenure3 == "exclude":
        assert not (built["CUTENURE"] == 3).any()
    if unit_rule == "member_file":
        expected = frame.set_index("NEWID").loc[
            built["NEWID"], CHILDREN_COLUMN
        ]
        assert built["num_children"].tolist() == expected.tolist()
    assert diagnostics["included"]["rows"] == len(built)


def test_pooled_only_units_join_the_band_but_no_tenure_mean():
    run = prepare_out_of_pocket_bls(
        mixed_frame(5, n=200),
        2023,
        policy=BlsSamplePolicy(tenure5=POOLED_ONLY),
        cpi_series=flat_cpi(),
    )
    expenditures = run.expenditures
    estimation = run.result["estimation"]
    pooled = int((expenditures["tenure_type"] == POOLED_ONLY).sum())
    included = run.result["sample"]["included_by_tenure"][POOLED_ONLY]
    assert pooled == included["rows"] > 0
    assert set(estimation["tenures"]) == set(TENURES)
    # The band by the estimator's own rule: pooled-only units sit in it but
    # in no tenure's row count.
    values = expenditures["fcsuti_2a2c"].to_numpy(dtype=float)
    weights = expenditures["ce_weight"].to_numpy(dtype=float)
    order = np.argsort(values, kind="stable")
    cumulative = np.cumsum(weights[order])
    cdf = (cumulative - weights[order] / 2) / cumulative[-1]
    band = expenditures.iloc[order[(cdf >= 0.47) & (cdf <= 0.53)]]
    assert len(band) == estimation["band_rows"]
    for tenure in TENURES:
        assert estimation["tenures"][tenure]["rows"] == int(
            (band["tenure_type"] == tenure).sum()
        )


def test_member_rule_needs_consistent_role_counts():
    frame = mixed_frame(7)
    with pytest.raises(ValueError, match="missing required columns"):
        build_bls_sample(frame.drop(columns=[ADULTS_COLUMN]))
    broken = frame.copy()
    broken.loc[0, ADULTS_COLUMN] += 1
    with pytest.raises(ValueError, match="FAM_SIZE members"):
        build_bls_sample(broken)
    too_many = frame.copy()
    too_many.loc[0, CHILDREN_COLUMN] = too_many.loc[0, "PERSLT18"] + 1
    too_many.loc[0, ADULTS_COLUMN] = (
        too_many.loc[0, "FAM_SIZE"] - too_many.loc[0, CHILDREN_COLUMN]
    )
    with pytest.raises(ValueError):
        build_bls_sample(too_many)


def test_policies_validate():
    with pytest.raises(ValueError):
        BlsSamplePolicy(unit_rule="census")
    with pytest.raises(ValueError):
        BlsSamplePolicy(tenure5="owner_with_mortgage")
    with pytest.raises(ValueError):
        BlsSamplePolicy(tenure6="renter")
    with pytest.raises(TypeError):
        build_bls_sample(mixed_frame(1), policy="member_file")


def memi_bundle(tmp_path, fmli: pd.DataFrame, memi: pd.DataFrame):
    bundle = tmp_path / "intrvw19.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("intrvw19/fmli193.csv", fmli.to_csv(index=False))
        archive.writestr("intrvw19/memi193.csv", memi.to_csv(index=False))
    fmli.attrs["source"] = {
        "bundle_path": str(bundle),
        "member": "intrvw19/fmli193.csv",
    }
    return fmli


def roles_fixture():
    """Unit 1: a 17-year-old reference person, her partner and a baby.
    Unit 2: two parents, a child, an unrelated 16-year-old and a member
    with no age."""
    fmli = pd.DataFrame(
        {"NEWID": [1, 2], "FAM_SIZE": [3, 5], "PERSLT18": [2, 2]}
    )
    memi = pd.DataFrame(
        {
            "NEWID": [1, 1, 1, 2, 2, 2, 2, 2],
            "AGE": ["17", "19", "1", "40", "38", "6", "16", "."],
            "CU_CODE": [1, 0, 3, 1, 2, 3, 9, 8],
        }
    )
    return fmli, memi


def test_member_roles_count_partners_as_adults(tmp_path):
    fmli, memi = roles_fixture()
    roles, check = load_member_roles(memi_bundle(tmp_path, fmli, memi))
    assert roles[ADULTS_COLUMN].tolist() == [2, 3]
    assert roles[CHILDREN_COLUMN].tolist() == [1, 2]
    assert check["members_without_age"] == 1
    assert check["units_with_counts_unlike_fmli"] == 1


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda m: m.assign(CU_CODE=m["CU_CODE"].replace(8, 11)), "0-9"),
        (lambda m: m.assign(CU_CODE=m["CU_CODE"].replace(2, 1)), "reference"),
        (lambda m: m.iloc[:-1], "FAM_SIZE"),
    ],
)
def test_member_roles_reject_malformed_files(tmp_path, change, message):
    fmli, memi = roles_fixture()
    with pytest.raises(ValueError, match=message):
        load_member_roles(memi_bundle(tmp_path, fmli, change(memi)))


def test_item_level_frames_carry_their_rules():
    frame = mixed_frame(9)
    items = frame.assign(**{column: 0.0 for column in REPORT_COLUMNS})
    with pytest.raises(ValueError, match="item_steps"):
        prepare_out_of_pocket_bls(items, 2023, cpi_series=flat_cpi())
    with pytest.raises(ValueError, match="did not make"):
        prepare_out_of_pocket_bls(
            frame, 2023, item_steps=ItemSteps(), cpi_series=flat_cpi()
        )
    run = prepare_out_of_pocket_bls(
        items, 2023, item_steps=ItemSteps(), cpi_series=flat_cpi()
    )
    notes = run.result["construction"]["approximations"]
    assert ITEM_FOOD_APPROXIMATION in notes
    assert GROCER_APPROXIMATION not in notes
    assert set(run.result) >= {
        "target_year",
        "methodology_config",
        "methodology_id",
        "thresholds",
        "construction",
        "estimation",
        "sample",
    }
    config = run.result["methodology_config"]
    assert config["item_steps"] == ItemSteps().to_dict()
    assert config["sample_policy"] == BlsSamplePolicy().to_dict()
    fmli_food = prepare_out_of_pocket_bls(
        items,
        2023,
        item_steps=dataclasses.replace(ItemSteps(), food_at_home="fmli"),
        cpi_series=flat_cpi(),
    )
    assert (
        GROCER_APPROXIMATION
        in (fmli_food.result["construction"]["approximations"])
    )
    assert fmli_food.result["methodology_id"] != run.result["methodology_id"]


def test_replicates_select_the_sample_through_the_hook():
    frame = mixed_frame(11)
    weights = np.column_stack([frame["FINLWT21"].to_numpy()] * 3)
    policy = BlsSamplePolicy.package()
    hooked = replicate_estimates(
        frame,
        2023,
        weights=weights,
        cpi_series=flat_cpi(),
        normalize=bls_sample_normalizer(policy),
    )
    default = replicate_estimates(
        frame,
        2023,
        weights=weights,
        youth_policy="exclude_unresolved",
        cpi_series=flat_cpi(),
    )
    assert hooked.without == default.without
    main = replicate_estimates(
        frame,
        2023,
        weights=weights,
        cpi_series=flat_cpi(),
        normalize=bls_sample_normalizer(),
    )
    run = prepare_out_of_pocket_bls(frame, 2023, cpi_series=flat_cpi())
    assert all(r == run.result["thresholds"] for r in main.without)
