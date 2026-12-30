"""Tests for the member-file estimation sample with rent-free units."""

from __future__ import annotations

import dataclasses
import zipfile

import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from spm_calculator import ce_item_sample as sample
from spm_calculator.ce_bls_shares import TENURES
from spm_calculator.ce_detailed_items import (
    APPAREL_RULES,
    FOOD_AT_HOME_RULES,
    REPORT_COLUMNS,
    ItemSteps,
)
from spm_calculator.ce_inkind_stage import (
    prepare_out_of_pocket,
    replicate_with_in_kind,
)
from spm_calculator.ce_item_sample import (
    ADULTS_COLUMN,
    CHILDREN_COLUMN,
    GROCER_APPROXIMATION,
    ITEM_APPAREL_APPROXIMATIONS,
    ITEM_FOOD_APPROXIMATIONS,
    POOLED_ONLY,
    SAMPLE_LABELS,
    ItemSamplePolicy,
    build_item_sample,
    item_sample_normalizer,
    load_member_roles,
    prepare_item_out_of_pocket,
)
from spm_calculator.ce_replicates import replicate_estimates, reweight
from tests.test_ce_inkind import ce_frame, flat_cpi
from tests.test_ce_replicates import (
    half_sample_weights,
    in_kind_tables,
    trending_cpi,
)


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
    ours = prepare_item_out_of_pocket(
        frame, 2023, policy=ItemSamplePolicy.package(), cpi_series=flat_cpi()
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
    policy = ItemSamplePolicy(unit_rule, tenure5, tenure3)
    built, diagnostics = build_item_sample(frame, policy)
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
    run = prepare_item_out_of_pocket(
        mixed_frame(5, n=200),
        2023,
        policy=ItemSamplePolicy(tenure5=POOLED_ONLY),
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
        build_item_sample(frame.drop(columns=[ADULTS_COLUMN]))
    broken = frame.copy()
    broken.loc[0, ADULTS_COLUMN] += 1
    with pytest.raises(ValueError, match="FAM_SIZE members"):
        build_item_sample(broken)
    too_many = frame.copy()
    too_many.loc[0, CHILDREN_COLUMN] = too_many.loc[0, "PERSLT18"] + 1
    too_many.loc[0, ADULTS_COLUMN] = (
        too_many.loc[0, "FAM_SIZE"] - too_many.loc[0, CHILDREN_COLUMN]
    )
    with pytest.raises(ValueError):
        build_item_sample(too_many)


def test_policies_validate():
    with pytest.raises(ValueError):
        ItemSamplePolicy(unit_rule="census")
    with pytest.raises(ValueError):
        ItemSamplePolicy(tenure5="owner_with_mortgage")
    with pytest.raises(ValueError):
        ItemSamplePolicy(tenure6="renter")
    with pytest.raises(TypeError):
        build_item_sample(mixed_frame(1), policy="member_file")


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
    """Unit 1: a 17-year-old reference person, their 17-year-old partner
    and a baby. Unit 2: two parents, a child, an unrelated 16-year-old and a
    member with no age. Unit 3: a 17-year-old alone. Units 2 and 3 report
    tenure code 3."""
    fmli = pd.DataFrame(
        {
            "NEWID": [1, 2, 3],
            "FAM_SIZE": [3, 5, 1],
            "PERSLT18": [3, 2, 1],
            "CUTENURE": [4, 3, 3],
        }
    )
    memi = pd.DataFrame(
        {
            "NEWID": [3, 1, 1, 1, 2, 2, 2, 2, 2],
            "AGE": ["17", "17", "17", "1", "40", "38", "6", "16", "."],
            "CU_CODE": [1, 1, 0, 3, 1, 2, 3, 9, 8],
        }
    )
    return fmli, memi


@pytest.mark.parametrize("missing_age", [".", "", " "])
def test_member_roles_count_partners_as_adults(tmp_path, missing_age):
    fmli, memi = roles_fixture()
    memi["AGE"] = memi["AGE"].replace({".": missing_age, "6": "6.0"})
    roles, check = load_member_roles(memi_bundle(tmp_path, fmli, memi))
    assert roles[ADULTS_COLUMN].tolist() == [2, 3, 1]
    assert roles[CHILDREN_COLUMN].tolist() == [1, 2, 0]
    assert check["members_without_age"] == 1
    assert check["units_with_counts_unlike_fmli"] == 2
    # Code 3 by each count, before any sample rule.
    assert check["code_3_units"] == 2
    assert check["code_3_units_with_children_fmli"] == 2
    assert check["code_3_units_with_children_by_role"] == 1


@pytest.mark.parametrize("role", sample.ADULT_ROLES)
def test_each_adult_role_counts_a_minor_as_an_adult(tmp_path, role):
    """Every role in the adult rule matters: a 17-year-old spouse or
    partner is an adult, and any other 17-year-old a child."""
    fmli = pd.DataFrame(
        {"NEWID": [1], "FAM_SIZE": [2], "PERSLT18": [1], "CUTENURE": [4]}
    )
    if role == 1:
        memi = pd.DataFrame(
            {"NEWID": [1, 1], "AGE": ["17", "40"], "CU_CODE": [1, 8]}
        )
    else:
        memi = pd.DataFrame(
            {"NEWID": [1, 1], "AGE": ["40", "17"], "CU_CODE": [1, role]}
        )
    roles, _ = load_member_roles(memi_bundle(tmp_path, fmli, memi))
    assert roles[CHILDREN_COLUMN].tolist() == [0]
    child = memi.assign(CU_CODE=[1, 3], AGE=["40", "17"])
    roles, _ = load_member_roles(memi_bundle(tmp_path, fmli, child))
    assert roles[CHILDREN_COLUMN].tolist() == [1]


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda m: m.assign(CU_CODE=m["CU_CODE"].replace(8, 11)), "0-9"),
        (lambda m: m.assign(CU_CODE=m["CU_CODE"].replace(2, 1)), "reference"),
        (lambda m: m.iloc[:-1], "FAM_SIZE"),
        (lambda m: m.assign(AGE=m["AGE"].replace("6", "6a")), "AGE"),
        (lambda m: m.assign(AGE=m["AGE"].replace("6", "6.5")), "AGE"),
        (lambda m: m.assign(AGE=m["AGE"].replace("6", "-6")), "AGE"),
        (lambda m: m.assign(AGE=m["AGE"].replace("6", "inf")), "AGE"),
    ],
)
def test_member_roles_reject_malformed_files(tmp_path, change, message):
    fmli, memi = roles_fixture()
    with pytest.raises(ValueError, match=message):
        load_member_roles(memi_bundle(tmp_path, fmli, change(memi)))


@pytest.mark.parametrize("token", ["NA", "NaN", "NULL"])
def test_member_roles_reject_pandas_na_tokens(tmp_path, token):
    fmli, memi = roles_fixture()
    memi["AGE"] = memi["AGE"].replace(".", token)
    with pytest.raises(
        ValueError, match="AGE must be blank or a whole number"
    ):
        load_member_roles(memi_bundle(tmp_path, fmli, memi))


def test_item_level_frames_carry_their_rules():
    frame = mixed_frame(9)
    items = frame.assign(**{column: 0.0 for column in REPORT_COLUMNS})
    with pytest.raises(ValueError, match="item_steps"):
        prepare_item_out_of_pocket(items, 2023, cpi_series=flat_cpi())
    with pytest.raises(ValueError, match="did not make"):
        prepare_item_out_of_pocket(
            frame, 2023, item_steps=ItemSteps(), cpi_series=flat_cpi()
        )
    run = prepare_item_out_of_pocket(
        items, 2023, item_steps=ItemSteps(), cpi_series=flat_cpi()
    )
    notes = run.result["construction"]["approximations"]
    assert ITEM_FOOD_APPROXIMATIONS[ItemSteps().food_at_home] in notes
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
    assert config["sample_policy"] == ItemSamplePolicy().to_dict()
    fmli_food = prepare_item_out_of_pocket(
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


@pytest.mark.parametrize("food", ["fmli", "from_2024q2"])
@pytest.mark.parametrize("rule", APPAREL_RULES)
def test_each_apparel_rule_carries_its_own_note(rule, food):
    frame = mixed_frame(9)
    items = frame.assign(**{column: 0.0 for column in REPORT_COLUMNS})
    run = prepare_item_out_of_pocket(
        items,
        2023,
        item_steps=ItemSteps(apparel=rule, food_at_home=food),
        cpi_series=flat_cpi(),
    )
    notes = run.result["construction"]["approximations"]
    held = [n for n in ITEM_APPAREL_APPROXIMATIONS.values() if n in notes]
    assert held == (
        [] if rule == "fmli" else [ITEM_APPAREL_APPROXIMATIONS[rule]]
    )


@pytest.mark.parametrize(
    "rule", [r for r in FOOD_AT_HOME_RULES if r != "fmli"]
)
def test_each_food_rule_carries_its_own_note(rule):
    """The construction note describes the food rule the run used, UCC
    190904 and the files it covers included."""
    frame = mixed_frame(9)
    items = frame.assign(**{column: 0.0 for column in REPORT_COLUMNS})
    run = prepare_item_out_of_pocket(
        items,
        2023,
        item_steps=dataclasses.replace(ItemSteps(), food_at_home=rule),
        cpi_series=flat_cpi(),
    )
    notes = run.result["construction"]["approximations"]
    held = [n for n in ITEM_FOOD_APPROXIMATIONS.values() if n in notes]
    assert held == [ITEM_FOOD_APPROXIMATIONS[rule]]
    assert GROCER_APPROXIMATION not in notes
    assert ("without UCC 190904" in held[0]) == rule.startswith("grocery_only")
    assert ("2024Q2 and later files" in held[0]) == (rule == "from_2024q2")
    assert ("every file" in held[0]) == (rule == "all_quarters")


def test_every_food_rule_but_fmlis_has_a_note():
    assert set(ITEM_FOOD_APPROXIMATIONS) == set(FOOD_AT_HOME_RULES) - {"fmli"}


@settings(
    max_examples=6,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(st.integers(0, 10_000))
def test_replicates_reweight_the_hooked_sample(seed):
    """Each replicate builds its sample from its own reweighted frame, in
    both stages: a hook that received the full-sample frame would give
    every replicate the full sample's thresholds."""
    frame = mixed_frame(seed, n=240)
    tables = in_kind_tables(frame, seed)
    weights = half_sample_weights(frame, seed, 2)
    cpi = trending_cpi()
    policy = ItemSamplePolicy()
    estimates = replicate_estimates(
        frame,
        2023,
        tables,
        weights=weights,
        cpi_series=cpi,
        normalize=item_sample_normalizer(policy),
    )
    for position in range(3):
        sample_frame = (
            frame
            if position == 0
            else reweight(frame, weights[:, position - 1])
        )
        run = prepare_item_out_of_pocket(
            sample_frame, 2023, policy=policy, cpi_series=cpi
        )
        assert estimates.without[position] == run.result["thresholds"]
        for implicate, table in enumerate(tables):
            assert (
                estimates.with_stage[implicate][position]
                == replicate_with_in_kind(run, table)["thresholds"]
            )
    assert estimates.without[1] != estimates.without[0]


def test_replicates_select_the_sample_through_the_hook():
    frame = mixed_frame(11)
    weights = np.column_stack([frame["FINLWT21"].to_numpy()] * 3)
    policy = ItemSamplePolicy.package()
    hooked = replicate_estimates(
        frame,
        2023,
        weights=weights,
        cpi_series=flat_cpi(),
        normalize=item_sample_normalizer(policy),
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
        normalize=item_sample_normalizer(),
    )
    run = prepare_item_out_of_pocket(frame, 2023, cpi_series=flat_cpi())
    assert all(r == run.result["thresholds"] for r in main.without)


@pytest.mark.parametrize("side", ["fmli", "memi"])
def test_member_roles_reject_fractional_units(tmp_path, side):
    fmli, memi = roles_fixture()
    frame = fmli if side == "fmli" else memi
    frame["NEWID"] = frame["NEWID"].astype(str).replace("1", "1.5")
    with pytest.raises(ValueError, match="NEWID"):
        load_member_roles(memi_bundle(tmp_path, fmli, memi))
