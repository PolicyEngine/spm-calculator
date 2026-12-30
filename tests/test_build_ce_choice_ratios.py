"""The grid builder against an independent computation, on synthetic CE data.

``scripts/build_ce_choice_ratios.main`` runs for one threshold year on the
baseline, every single-choice cell and a few combinations, over synthetic
quarters. Owners without a mortgage are rare enough that replicate weights
empty them in some one-year windows, and units with exactly two children
never count in the first replicate, so every two-children cell loses that
draw for all four values. The test derives each cell from scratch with
``spm_calculator.ce_choices``, without the builder's caches, and checks that
every cell matches:

1. which cells are available, and why the others are not;
2. each shipped ratio, bit for bit, so no cell is mis-keyed or aliased to
   another's window or sample;
3. which values are null, and the reasons in ``suppressed`` and
   ``no_standard_error``;
4. each standard error, the BRR standard error of the cell's replicate
   draws;
5. the single-choice records, including cells a replicate made unavailable.

Further tests check that the builder stops when a replicate weight leaves
the baseline without a threshold, that only committed code can write the
receipt, under any name for it, links that lead nowhere yet included, that
code changing during a run stops it, that it compiles its modules from
source, restarting only from its own command line, and how it writes: in
the directory opened at the start, with the usual permissions, without
the working directory, reporting the entry it replaced.
"""

import functools
import hashlib
import importlib.util
import json
import marshal
import math
import os
import re
import signal
import stat
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.build_ce_choice_ratios as builder  # noqa: E402
from spm_calculator.ce_choices import (  # noqa: E402
    BASELINE,
    POOLED,
    Cell,
    cell_quarters,
    estimate,
    expenditures_for,
    ratios,
    single_choice_cells,
    thin_values,
    window_covered,
)
from spm_calculator.ce_replicates import (  # noqa: E402
    REPLICATE_WEIGHTS,
    replicate_weight_matrix,
    reweight,
)
from spm_calculator.ce_threshold import TENURES  # noqa: E402
from spm_calculator.fcsuti_cpi import CPI_SERIES  # noqa: E402

TARGET = 2022
ROWS = 120
MIN_ROWS = 3
ORDER = (*TENURES, POOLED)
#: Single-choice cells, then combinations that thin and empty groups.
CELLS = [
    BASELINE,
    *single_choice_cells(),
    Cell(years="1", sample="two_children"),
    Cell(years="1", tenure="own_band"),
    Cell(years="1", band="40_60", tenure="own_band"),
    Cell(years="1", band="30_36"),
    Cell(years="1", band="30_36", sample="all_units"),
    Cell(years="3", lag="0", price_index="cpi_u", sample="all_units"),
    Cell(years="5", lag="2", band="45_55", tenure="rent_free_renters"),
]


def two_children(frame: pd.DataFrame) -> pd.Series:
    return frame["PERSLT18"] == 2


def owners_without_mortgage(frame: pd.DataFrame) -> pd.Series:
    return frame["CUTENURE"] == 2


def quarter_frame(
    year: int, quarter: int, bundle: Path, outside_first=two_children
) -> pd.DataFrame:
    """A synthetic CE quarter; ``outside_first`` rows skip replicate 1."""
    rng = np.random.default_rng(year * 10 + quarter)
    children = rng.integers(0, 4, ROWS)
    adults = rng.integers(1, 3, ROWS)
    codes = rng.choice([1, 2, 4, 5, 6], ROWS, p=[0.39, 0.12, 0.39, 0.06, 0.04])
    weights = rng.uniform(500, 5000, ROWS)
    frame = pd.DataFrame(
        {
            "NEWID": (np.arange(1, ROWS + 1) * 10 + 1)
            + (year * 10 + quarter) * 100_000,
            "CUTENURE": codes,
            "PERSLT18": children,
            "FAM_SIZE": children + adults,
            "ce_year": year,
            "ce_quarter": quarter,
            "FINLWT21": weights,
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
            frame[f"{name}{q}"] = rng.uniform(0, scale, ROWS)
    # Each row counts in 22 of the 44 replicates, at about twice its weight.
    skip = np.asarray(outside_first(frame))
    replicate = np.full((ROWS, len(REPLICATE_WEIGHTS)), np.nan)
    for row in range(ROWS):
        pool = np.arange(1 if skip[row] else 0, len(REPLICATE_WEIGHTS))
        columns = rng.choice(pool, 22, replace=False)
        replicate[row, columns] = 2 * weights[row] * rng.uniform(0.9, 1.1, 22)
    for column, name in enumerate(REPLICATE_WEIGHTS):
        frame[name] = replicate[:, column]
    # As load_ce_quarter does: the file the cache name led to, and the
    # bundle year that gives that name.
    frame.attrs["source"] = {
        "bundle_path": str(bundle.resolve()),
        "bundle_year": BUNDLE_YEAR,
        "url": "synthetic",
        "member": "fmli.csv",
    }
    return frame


#: Every synthetic quarter comes from this bundle year's cache file.
BUNDLE_YEAR = 2014
BUNDLE = builder.cached_bundle_name(BUNDLE_YEAR)


def cpi_document() -> dict:
    series = {}
    for offset, sid in enumerate(sorted(set(CPI_SERIES.values()))):
        rate = 0.03 + 0.004 * offset
        series[sid] = {
            str(year): 100.0 * (1 + rate) ** (year - 2010)
            for year in range(2010, 2027)
        }
    return {"series": series}


def cpi_series() -> dict:
    return {
        sid: pd.Series({int(year): value for year, value in values.items()})
        for sid, values in cpi_document()["series"].items()
    }


def raw_quarters(bundle: Path, outside_first=two_children) -> dict:
    keep = set(builder.KEEP) | set(REPLICATE_WEIGHTS)
    raw = {}
    for quarter in builder.coverage_quarters():
        frame = quarter_frame(*quarter, bundle, outside_first)
        raw[quarter] = frame[[c for c in frame.columns if c in keep]].copy()
        raw[quarter].attrs = {}
    return raw


def build(
    folder: Path,
    cells,
    outside_first=two_children,
    argv=(),
    min_rows=None,
    target=TARGET,
    cache_dir=None,
    output=None,
    linked=False,
    archived_edit=None,
):
    """Run ``main()`` on synthetic quarters in ``folder``; return the grid.

    The quarters come from ``folder``'s bundle (``linked``: a link to a
    file named ``data.zip``), and the builder hashes the bundles in
    ``cache_dir`` (``folder`` by default). The archived receipt holds the
    baseline the builder will compute, changed by ``archived_edit``.
    """
    bundle = folder / BUNDLE
    stored = folder / "store" / "data.zip" if linked else bundle
    stored.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(stored, "w") as archive:
        archive.writestr("fmli.csv", "synthetic")
    if linked:
        bundle.symlink_to(stored)
    cpi_path = folder / "cpi.json"
    cpi_path.write_text(json.dumps(cpi_document()))
    raw = raw_quarters(bundle, outside_first)
    base = builder.Grid(raw, cpi_series()).estimate(target, BASELINE)
    assert base is not None and base.unavailable is None
    record = {
        "thresholds": {t: base.thresholds[t] for t in TENURES},
        "estimation": {"band_rows": base.diagnostics["band_rows"]},
    }
    if archived_edit:
        archived_edit(record)
    archived = folder / "archived.json"
    archived.write_text(
        json.dumps(
            {
                "results": {
                    str(target): {"variants": {"exclude_unresolved": record}}
                }
            }
        )
    )
    series = folder / "threshold_series.json"
    series.write_text("{}")
    output = output or folder / "grid.json"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            builder,
            "load_ce_quarter",
            lambda year, quarter, **_: quarter_frame(
                year, quarter, bundle, outside_first
            ),
        )
        patch.setattr(builder, "ARCHIVED_RECEIPT", archived)
        patch.setattr(builder, "CPI_INPUT", cpi_path)
        patch.setattr(builder, "THRESHOLD_SERIES", series)
        patch.setattr(builder, "TARGETS", (target,))
        patch.setattr(builder, "loaded_threshold_series", lambda: {})
        patch.setattr(builder, "all_cells", lambda: list(cells))
        patch.setattr(
            builder,
            "single_choice_cells",
            lambda: [c for c in single_choice_cells() if c in cells],
        )
        patch.setattr(
            builder,
            "thin_values",
            functools.partial(thin_values, min_rows=min_rows or MIN_ROWS),
        )
        patch.setattr(builder, "MIN_GROUP_ROWS", min_rows or MIN_ROWS)
        patch.setattr(
            builder,
            "get_published_thresholds",
            lambda target: dict.fromkeys(TENURES, 30_000.0),
        )
        patch.setattr(
            sys,
            "argv",
            [
                "build",
                "--cache-dir",
                str(cache_dir or folder),
                "--output",
                str(output),
                *argv,
            ],
        )
        builder.main()
    return (json.loads(output.read_text()) if output.exists() else None), raw


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    return build(tmp_path_factory.mktemp("ce_choice_grid"), CELLS)


def fresh(raw, cell: Cell, replicate=None):
    """A cell's estimate computed without the builder's caches."""
    frame = pd.concat(
        [raw[q] for q in cell_quarters(TARGET, cell)], ignore_index=True
    )
    if replicate is not None:
        frame = reweight(
            frame, replicate_weight_matrix(frame)[:, replicate]
        ).reset_index(drop=True)
    frame = frame[[c for c in frame.columns if c in builder.KEEP]]
    expenditures, _ = expenditures_for(frame, TARGET, cell, cpi_series())
    return estimate(expenditures, band=cell.band, tenure=cell.tenure)


def joined(*parts) -> str | None:
    return "; ".join(p for p in parts if p) or None


def no_standard_error_text(lost: dict) -> str:
    """'renter and pooled have no standard error (replicate 5: ...)'."""
    groups: dict[str, list[str]] = {}
    for name in ORDER:
        if name in lost:
            groups.setdefault(lost[name], []).append(name)
    parts = []
    for reason, names in groups.items():
        if len(names) == 1:
            parts.append(f"{names[0]} has no standard error ({reason})")
        else:
            listed = ", ".join(names[:-1]) + " and " + names[-1]
            parts.append(f"{listed} have no standard error ({reason})")
    return "; ".join(parts)


@pytest.fixture(scope="module")
def expected(run):
    """Each cell's entry, reasons and standard errors, derived from scratch."""
    _, raw = run
    base = fresh(raw, BASELINE)
    bases = [fresh(raw, BASELINE, r) for r in range(len(REPLICATE_WEIGHTS))]
    out = {}
    for cell in CELLS:
        if not window_covered(cell_quarters(TARGET, cell)):
            out[cell.key] = {"window": True}
            continue
        result = fresh(raw, cell)
        if result.unavailable:
            out[cell.key] = {"unavailable": result.unavailable}
            continue
        band_rows = result.diagnostics["band_rows"]
        rows = {t: result.diagnostics["tenures"][t]["rows"] for t in TENURES}
        thin, why = thin_values(cell.tenure, band_rows, rows, MIN_ROWS)
        if thin >= set(ORDER):
            out[cell.key] = {"unavailable": why}
            continue
        full = ratios(result, base)
        shipped = [name for name in ORDER if name not in thin]
        assert all(full[name] is not None for name in shipped), cell.key
        draws = {name: [] for name in shipped}
        lost: dict[str, str] = {}
        for r, replicate_base in enumerate(bases):
            draw = fresh(raw, cell, r)
            values = {} if draw.unavailable else ratios(draw, replicate_base)
            for name in shipped:
                if name in lost:
                    continue
                if values.get(name) is not None:
                    draws[name].append(values[name])
                    continue
                if draw.unavailable:
                    reason = draw.unavailable
                elif name == POOLED:
                    reason = (
                        "a tenure group in the band has no units in its own "
                        "range"
                    )
                else:
                    reason = f"no {name} units in the range it uses"
                lost[name] = f"replicate {r + 1}: {reason}"
        lost_text = no_standard_error_text(lost) if lost else None
        if set(lost) == set(shipped):
            out[cell.key] = {"unavailable": joined(why, lost_text)}
            continue
        values = [
            None if name in thin or name in lost else full[name]
            for name in ORDER
        ]
        out[cell.key] = {
            "cell": values,
            # Standard BRR: the mean squared deviation of the 44 draws.
            "standard_errors": [
                None
                if value is None
                else math.sqrt(
                    sum((draw - value) ** 2 for draw in draws[name])
                    / len(REPLICATE_WEIGHTS)
                )
                for name, value in zip(ORDER, values)
            ],
            "diagnostics": [band_rows, *(rows[t] for t in TENURES)],
            "suppressed": joined(why, lost_text),
            "no_standard_error": lost or None,
            "draws": draws,
        }
    return out


def test_the_run_exercises_every_kind_of_missing_value(run, expected):
    grid, _ = run
    assert grid["min_group_rows"] == MIN_ROWS
    listed = [e for e in expected.values() if "cell" in e]
    shipped = [v for e in listed for v in e["cell"] if v is not None]
    assert len(shipped) > 20
    # A thin value, a value that lost a draw beside ones that shipped, and
    # a single-choice cell that lost all four values on the first draw.
    assert any(e["suppressed"] and not e["no_standard_error"] for e in listed)
    assert any(e["no_standard_error"] for e in listed)
    lost_all = expected[Cell(sample="two_children").key]["unavailable"]
    assert "no standard error (replicate 1: " in lost_all


def test_every_cell_matches_an_independent_computation(run, expected):
    grid, _ = run
    target = str(TARGET)
    assert set(grid["cells"][target]) == set(expected)
    for key, want in expected.items():
        entry = grid["cells"][target][key]
        if "window" in want:
            assert entry["unavailable"].startswith("window "), key
            continue
        if "unavailable" in want:
            assert entry == {"unavailable": want["unavailable"]}, key
            for section in (
                "cell_standard_errors",
                "suppressed",
                "no_standard_error",
            ):
                assert key not in grid[section][target], (section, key)
            continue
        assert entry == want["cell"], key
        assert grid["cell_diagnostics"][target][key] == want["diagnostics"]
        assert grid["suppressed"][target].get(key) == want["suppressed"], key
        assert (
            grid["no_standard_error"][target].get(key)
            == want["no_standard_error"]
        ), key
        errors = grid["cell_standard_errors"][target][key]
        assert len(errors) == len(want["standard_errors"]) == 4, key
        for name, value in zip(ORDER, want["standard_errors"]):
            if value is not None:
                assert len(want["draws"][name]) == len(REPLICATE_WEIGHTS)
        for name, got, value in zip(ORDER, errors, want["standard_errors"]):
            if value is None:
                assert got is None, (key, name)
            else:
                assert got == pytest.approx(value, rel=1e-9), (key, name)
                if key != BASELINE.key:
                    assert got > 0, (key, name)


def test_single_choice_records_repeat_the_grid(run):
    grid, _ = run
    target = str(TARGET)
    for cell in single_choice_cells():
        record = grid["single_choice"][cell.key]["years"][target]
        entry = grid["cells"][target][cell.key]
        if isinstance(entry, dict):
            assert record == {"unavailable": entry["unavailable"]}
            continue
        band_rows, *rows = grid["cell_diagnostics"][target][cell.key]
        want = {
            "ratios": dict(zip(ORDER, entry)),
            "standard_errors": dict(
                zip(ORDER, grid["cell_standard_errors"][target][cell.key])
            ),
            "band_rows": band_rows,
            "group_rows": dict(zip(TENURES, rows)),
        }
        if cell.key in grid["suppressed"][target]:
            want["suppressed"] = grid["suppressed"][target][cell.key]
        if cell.key in grid["no_standard_error"][target]:
            want["no_standard_error"] = grid["no_standard_error"][target][
                cell.key
            ]
        assert record == want, cell.key


def test_wider_bands_never_hold_fewer_rows(run):
    grid, _ = run
    diagnostics = grid["cell_diagnostics"][str(TARGET)]
    for narrow, wide in (("47_53", "45_55"), ("45_55", "40_60")):
        a = Cell(band=narrow).key
        b = Cell(band=wide).key
        assert a in diagnostics and b in diagnostics
        assert all(x <= y for x, y in zip(diagnostics[a], diagnostics[b]))


def test_the_receipt_records_every_input(run):
    grid, _ = run
    assert set(grid["code_sha256"]) == set(builder.CODE_PATHS)
    for section in (
        "cpi_input",
        "archived_receipt",
        "published_thresholds_input",
    ):
        assert len(grid[section]["sha256"]) == 64, section


def test_a_cell_thin_in_every_value_is_unavailable_for_that_reason(tmp_path):
    # Eight interviews thin every value of this cell but none of the
    # baseline's, so the cell is unavailable before any replicate runs.
    cell = Cell(years="1", sample="two_children", band="30_36")
    grid, raw = build(
        tmp_path, [BASELINE, cell], argv=["--skip-standard-errors"], min_rows=8
    )
    result = fresh(raw, cell)
    rows = {t: result.diagnostics["tenures"][t]["rows"] for t in TENURES}
    thin, why = thin_values(
        cell.tenure, result.diagnostics["band_rows"], rows, min_rows=8
    )
    assert thin >= set(ORDER)
    assert grid["cells"][str(TARGET)][cell.key] == {"unavailable": why}


def test_a_replicate_baseline_without_a_threshold_stops_the_build(
    tmp_path,
):
    with pytest.raises(RuntimeError, match="replicate 1 baseline lacks"):
        build(tmp_path, [BASELINE], outside_first=owners_without_mortgage)
    assert not (tmp_path / "grid.json").exists()


def test_the_grid_must_list_the_baseline_first(tmp_path):
    with pytest.raises(RuntimeError) as error:
        build(
            tmp_path,
            [Cell(years="3"), BASELINE],
            argv=["--skip-standard-errors"],
        )
    assert str(error.value) == "The grid must list the baseline first"
    assert not (tmp_path / "grid.json").exists()


def test_a_full_sample_baseline_without_a_threshold_stops_the_build(
    tmp_path, monkeypatch
):
    def estimate_without_renters(frame, **kwargs):
        return estimate(frame.loc[frame["tenure_type"] != "renter"], **kwargs)

    def remove_renters_after_archiving(_record):
        monkeypatch.setattr(builder, "estimate", estimate_without_renters)

    with pytest.raises(RuntimeError) as error:
        build(
            tmp_path,
            [BASELINE],
            argv=["--skip-standard-errors"],
            archived_edit=remove_renters_after_archiving,
        )
    assert str(error.value) == f"{TARGET}: baseline lacks a threshold"
    assert not (tmp_path / "grid.json").exists()


def test_a_missing_threshold_for_a_value_that_is_not_thin_stops_the_build(
    tmp_path, monkeypatch
):
    cell = Cell(band="40_60")

    def ratios_without_renter(cell_estimate, baseline_estimate):
        values = ratios(cell_estimate, baseline_estimate)
        if cell_estimate.thresholds != baseline_estimate.thresholds:
            values["renter"] = None
        return values

    monkeypatch.setattr(builder, "ratios", ratios_without_renter)
    with pytest.raises(RuntimeError) as error:
        build(tmp_path, [BASELINE, cell], argv=["--skip-standard-errors"])
    assert str(error.value) == (
        f"{TARGET} {cell.key}: ['renter'] have no threshold but are not suppressed"
    )
    assert not (tmp_path / "grid.json").exists()


def test_a_baseline_ratio_other_than_exactly_one_stops_the_build(
    tmp_path, monkeypatch
):
    def ratios_with_offset(*args):
        return {**ratios(*args), "renter": math.nextafter(1.0, math.inf)}

    monkeypatch.setattr(builder, "ratios", ratios_with_offset)
    with pytest.raises(RuntimeError) as error:
        build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert str(error.value) == f"{TARGET}: baseline ratio is not exactly 1"
    assert not (tmp_path / "grid.json").exists()


def nudge_renter(record):
    record["thresholds"]["renter"] += 0.01


def nudge_band_rows(record):
    record["estimation"]["band_rows"] += 1


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (nudge_renter, "renter differs from the archived receipt"),
        (nudge_band_rows, "baseline band rows changed"),
    ],
)
def test_a_baseline_unlike_the_archived_receipt_stops_the_build(
    tmp_path, edit, message
):
    with pytest.raises(RuntimeError, match=message):
        build(
            tmp_path,
            [BASELINE],
            argv=["--skip-standard-errors"],
            archived_edit=edit,
        )
    assert not (tmp_path / "grid.json").exists()


def test_code_that_changes_during_a_run_stops_it(tmp_path, monkeypatch):
    head, hashes, _ = builder.STARTUP_CODE_STATE
    monkeypatch.setattr(builder, "code_state", lambda: ("0" * 40, hashes, []))
    with pytest.raises(RuntimeError, match="changed during the run"):
        build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert not (tmp_path / "grid.json").exists()
    changed = {**hashes, builder.CODE_PATHS[0]: "0" * 64}
    monkeypatch.setattr(builder, "code_state", lambda: (head, changed, []))
    with pytest.raises(RuntimeError, match="changed during the run"):
        build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert not (tmp_path / "grid.json").exists()


@pytest.fixture
def receipt(tmp_path, monkeypatch):
    """A stand-in receipt path; loading CE data before a refusal fails."""
    path = tmp_path / "ce_choice_ratios_2019_2025.json"
    path.write_text("{}")
    monkeypatch.setattr(builder, "OUTPUT", path)

    def no_data(*args, **kwargs):
        raise AssertionError("the builder loaded data before refusing")

    monkeypatch.setattr(builder, "load_ce_quarter", no_data)
    return path


#: The parser's refusal of a diagnostic grid aimed at the receipt.
DIAGNOSTIC_REFUSAL = (
    "error: --skip-standard-errors writes a diagnostic grid; give an "
    "--output other than the committed receipt\n"
)


def plain(text):
    """``text`` without the colour codes Python adds when colour is forced.

    FORCE_COLOR or PYTHON_COLORS=1 colours tracebacks from 3.13,
    argparse's usage line on 3.14 and its errors from 3.15, even on a pipe.
    """
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_only_committed_code_writes_the_receipt(receipt, monkeypatch):
    head, hashes, _ = builder.STARTUP_CODE_STATE
    monkeypatch.setattr(
        builder,
        "STARTUP_CODE_STATE",
        (head, hashes, ["spm_calculator/ce_choices.py"]),
    )
    alias = receipt.with_name(receipt.name.upper())
    for argv in (["build"], ["build", "--output", str(alias)]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(RuntimeError, match="committed first"):
            builder.main()
    assert receipt.read_text() == "{}"


def test_only_committed_inputs_write_the_receipt(receipt, monkeypatch):
    head, hashes, _ = builder.STARTUP_CODE_STATE
    monkeypatch.setattr(builder, "STARTUP_CODE_STATE", (head, hashes, []))
    real = builder.head_blob
    for path in (
        builder.CPI_INPUT,
        builder.ARCHIVED_RECEIPT,
        builder.THRESHOLD_SERIES,
    ):
        name = path.relative_to(builder.ROOT).as_posix()
        monkeypatch.setattr(
            builder,
            "head_blob",
            lambda h, p, name=name: b"{}" if p == name else real(h, p),
        )
        monkeypatch.setattr(sys, "argv", ["build"])
        with pytest.raises(
            RuntimeError, match=f"inputs committed first: {name}"
        ):
            builder.main()
    assert receipt.read_text() == "{}"


def past_the_input_checks(*_, **__):
    """Fail fast, instead of building from the real CE files."""
    raise AssertionError("the build got past its input checks")


def test_a_published_series_the_package_did_not_load_stops_the_build(
    receipt, tmp_path, monkeypatch
):
    monkeypatch.setattr(builder, "loaded_threshold_series", lambda: {"x": 1})
    monkeypatch.setattr(builder, "load_ce_quarter", past_the_input_checks)
    monkeypatch.setattr(
        sys, "argv", ["build", "--output", str(tmp_path / "other.json")]
    )
    with pytest.raises(RuntimeError, match="differs from the one the package"):
        builder.main()


def test_an_unhashed_repository_module_stops_the_receipt(receipt, monkeypatch):
    # An untracked package can shadow a hashed module of the same name.
    head, hashes, _ = builder.STARTUP_CODE_STATE
    monkeypatch.setattr(builder, "STARTUP_CODE_STATE", (head, hashes, []))
    shadow = "spm_calculator/ce_choices/__init__.py"
    monkeypatch.setattr(
        builder,
        "loaded_repository_modules",
        lambda: {*builder.CODE_PATHS, shadow},
    )
    monkeypatch.setattr(sys, "argv", ["build"])
    with pytest.raises(
        RuntimeError, match=re.escape(f"{shadow} (loaded, not hashed)")
    ):
        builder.main()
    assert receipt.read_text() == "{}"


def test_a_hashed_module_loaded_from_elsewhere_stops_the_receipt(
    receipt, monkeypatch
):
    # Another checkout on the import path would supply code the receipt
    # does not hash.
    head, hashes, _ = builder.STARTUP_CODE_STATE
    monkeypatch.setattr(builder, "STARTUP_CODE_STATE", (head, hashes, []))
    moved = "spm_calculator/ce_choices.py"
    monkeypatch.setattr(
        builder,
        "loaded_repository_modules",
        lambda: set(builder.CODE_PATHS) - {moved},
    )
    monkeypatch.setattr(sys, "argv", ["build"])
    with pytest.raises(
        RuntimeError,
        match=re.escape(f"{moved} (hashed, not loaded from this repository)"),
    ):
        builder.main()
    assert receipt.read_text() == "{}"


def test_a_module_loaded_during_the_run_stops_the_receipt(
    receipt, tmp_path, monkeypatch
):
    # Treat the synthetic inputs as committed so the build can reach both
    # module checks without using the real inputs or writing the real receipt.
    head, hashes, _ = builder.STARTUP_CODE_STATE
    code_state = (head, hashes, [])
    monkeypatch.setattr(builder, "STARTUP_CODE_STATE", code_state)
    monkeypatch.setattr(builder, "STARTUP_READS_NO_BYTECODE", True)
    monkeypatch.setattr(builder, "STARTUP_PRELOADED", [])
    monkeypatch.setattr(builder, "code_state", lambda: code_state)
    monkeypatch.setattr(builder, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(
        builder, "head_blob", lambda head, path: (tmp_path / path).read_bytes()
    )
    hashed = set(builder.CODE_PATHS)
    late = "spm_calculator/late_import.py"
    loaded = iter([hashed, hashed | {late}])
    monkeypatch.setattr(
        builder, "loaded_repository_modules", lambda: next(loaded)
    )

    with pytest.raises(RuntimeError) as error:
        build(tmp_path, [BASELINE], output=receipt)
    assert str(error.value) == (
        "The committed receipt needs the builder to load exactly its hashed "
        f"code: {late} (loaded, not hashed)"
    )
    assert receipt.read_text() == "{}"


def test_a_published_series_in_another_order_stops_the_build(
    tmp_path, monkeypatch
):
    # Later segments win the years they share, so order changes thresholds.
    document = json.loads(builder.THRESHOLD_SERIES.read_bytes())
    entry = document["series"][document["default_series"]]
    assert len(entry["segments"]) > 1
    entry["segments"] = dict(reversed(entry["segments"].items()))
    monkeypatch.setattr(builder, "loaded_threshold_series", lambda: document)
    monkeypatch.setattr(builder, "load_ce_quarter", past_the_input_checks)
    monkeypatch.setattr(
        sys, "argv", ["build", "--output", str(tmp_path / "other.json")]
    )
    with pytest.raises(RuntimeError, match="differs from the one the package"):
        builder.main()


def test_a_bundle_not_hashed_before_the_run_stops_it(tmp_path):
    other = tmp_path / "cache"
    other.mkdir()
    with pytest.raises(RuntimeError, match="as hashed when the run started"):
        build(
            tmp_path,
            [BASELINE],
            argv=["--skip-standard-errors"],
            cache_dir=other,
        )
    assert not (tmp_path / "grid.json").exists()


def test_the_write_stays_in_the_directory_named_at_the_start(
    tmp_path, monkeypatch
):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    link = tmp_path / "link"
    link.symlink_to(first)
    real = builder.sha256

    def retarget(path):
        # Point the output's directory elsewhere once the run is under way.
        if link.resolve() == first.resolve():
            link.unlink()
            link.symlink_to(second)
        return real(path)

    monkeypatch.setattr(builder, "sha256", retarget)
    build(
        tmp_path,
        [BASELINE],
        argv=["--skip-standard-errors"],
        output=link / "grid.json",
    )
    assert (first / "grid.json").exists()
    assert not (second / "grid.json").exists()


def test_a_failed_write_leaves_no_staging_file(tmp_path, monkeypatch):
    def refuse(source, target, **_):
        raise IsADirectoryError(target)

    monkeypatch.setattr(builder.os, "replace", refuse)
    with pytest.raises(IsADirectoryError):
        build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert not list(tmp_path.glob(".grid.json*"))
    assert not (tmp_path / "grid.json").exists()


def test_an_output_that_becomes_the_receipt_stops_the_build(
    tmp_path, monkeypatch
):
    answers = iter([False, True])
    monkeypatch.setattr(builder, "is_receipt", lambda *_: next(answers))
    with pytest.raises(RuntimeError, match="names the committed receipt now"):
        build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert not (tmp_path / "grid.json").exists()


def test_the_write_replaces_a_link_instead_of_following_it(tmp_path):
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("{}")
    (tmp_path / "grid.json").symlink_to(elsewhere)
    build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert elsewhere.read_text() == "{}"
    assert not (tmp_path / "grid.json").is_symlink()


def test_a_bundle_that_changes_during_a_run_stops_it(tmp_path, monkeypatch):
    real, seen = builder.sha256, set()

    def changing(path):
        if path.suffix == ".zip" and path in seen:
            return "0" * 64
        seen.add(path)
        return real(path)

    monkeypatch.setattr(builder, "sha256", changing)
    with pytest.raises(RuntimeError, match=f"bundle {BUNDLE} changed"):
        build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert not (tmp_path / "grid.json").exists()


def test_a_window_outside_the_cached_files_is_unavailable_for_that_reason(
    tmp_path,
):
    # The synthetic quarters run 2014Q2-2025Q1, as the cached files do, so
    # no lag's 2025 window ends in 2026Q1, past them.
    cell = Cell(lag="0")
    grid, _ = build(
        tmp_path,
        [BASELINE, cell],
        argv=["--skip-standard-errors"],
        target=2025,
    )
    want = {
        "unavailable": "window 2021Q2-2026Q1 lies outside the cached CE "
        "files (2014Q2-2025Q1)"
    }
    assert grid["cells"]["2025"][cell.key] == want
    assert grid["single_choice"][cell.key]["years"]["2025"] == want
    for section in ("cell_standard_errors", "suppressed", "no_standard_error"):
        assert cell.key not in grid[section].get("2025", {}), section


def test_a_diagnostic_run_cannot_overwrite_the_receipt(
    receipt, monkeypatch, capsys
):
    alias = receipt.with_name(receipt.name.upper())
    link = receipt.with_name("linked.json")
    os.link(receipt, link)
    for output in (None, receipt, alias, link):
        argv = ["build", "--skip-standard-errors"]
        if output is not None:
            argv += ["--output", str(output)]
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit):
            builder.main()
        assert plain(capsys.readouterr().err).endswith(DIAGNOSTIC_REFUSAL)
    assert receipt.read_text() == "{}"


def test_code_state_compares_the_bytes_with_head():
    head, hashes, uncommitted = builder.code_state()
    assert set(hashes) == set(builder.CODE_PATHS)
    assert len(head) == 40
    assert isinstance(uncommitted, list)


def test_pooled_is_in_the_ratio_order():
    assert builder.RATIO_ORDER == ORDER


def test_the_hashed_code_covers_every_repository_module_the_builder_loads():
    # A fresh interpreter, so modules other tests load do not count; every
    # repository file it loads counts, tracked or not.
    script = (
        "import scripts.build_ce_choice_ratios as b\n"
        "print('\\n'.join(sorted(b.loaded_repository_modules())))\n"
    )
    loaded = set(
        subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    )
    assert loaded == set(builder.CODE_PATHS), sorted(
        loaded ^ set(builder.CODE_PATHS)
    )


def test_the_bundle_name_is_the_one_the_loader_opens(tmp_path):
    from spm_calculator.ce_threshold import download_ce_bundle

    with zipfile.ZipFile(tmp_path / BUNDLE, "w") as archive:
        archive.writestr("fmli.csv", "synthetic")
    found = download_ce_bundle(
        BUNDLE_YEAR, cache_dir=tmp_path, allow_download=False
    )
    assert found.name == BUNDLE


def test_linked_bundles_are_recorded_under_their_cache_names(tmp_path):
    # Two cache names can lead to files of one name; each keeps its own.
    other = tmp_path / "other" / "data.zip"
    other.parent.mkdir()
    with zipfile.ZipFile(other, "w") as archive:
        archive.writestr("fmli.csv", "other")
    (tmp_path / builder.cached_bundle_name(BUNDLE_YEAR + 1)).symlink_to(other)
    grid, _ = build(
        tmp_path, [BASELINE], argv=["--skip-standard-errors"], linked=True
    )
    stored = tmp_path / "store" / "data.zip"
    assert grid["source_bundles"] == {
        BUNDLE: {
            "sha256": builder.sha256(stored),
            "url": "synthetic",
            "size_bytes": stored.stat().st_size,
        }
    }
    assert {q["bundle"] for q in grid["source_quarters"].values()} == {BUNDLE}


def test_a_bundle_link_changed_during_the_run_stops_it(tmp_path, monkeypatch):
    # The link moves to another bundle the run hashed, under another name.
    other = tmp_path / "other" / "data.zip"
    other.parent.mkdir()
    with zipfile.ZipFile(other, "w") as archive:
        archive.writestr("fmli.csv", "other")
    (tmp_path / builder.cached_bundle_name(BUNDLE_YEAR + 1)).symlink_to(other)
    real = builder.sha256

    def retarget(path):
        digest = real(path)
        if path == other.resolve():
            (tmp_path / BUNDLE).unlink()
            (tmp_path / BUNDLE).symlink_to(other)
        return digest

    monkeypatch.setattr(builder, "sha256", retarget)
    with pytest.raises(RuntimeError, match="as hashed when the run started"):
        build(
            tmp_path, [BASELINE], argv=["--skip-standard-errors"], linked=True
        )
    assert not (tmp_path / "grid.json").exists()


def test_a_bundle_link_changed_after_loading_stops_the_build(
    tmp_path, monkeypatch
):
    link = tmp_path / BUNDLE
    other = tmp_path / "store" / "other.zip"
    code_state = builder.code_state

    def retarget_after_loading():
        # The final code check runs after every quarter has been loaded.
        # Keep both files byte-identical so only the link check can fail.
        other.write_bytes(link.read_bytes())
        link.unlink()
        link.symlink_to(other)
        return code_state()

    monkeypatch.setattr(builder, "code_state", retarget_after_loading)
    with pytest.raises(RuntimeError) as error:
        build(
            tmp_path, [BASELINE], argv=["--skip-standard-errors"], linked=True
        )
    assert str(error.value) == f"CE bundle {BUNDLE} changed during the run"
    assert not (tmp_path / "grid.json").exists()


@pytest.mark.parametrize("to_receipts", [False, True])
def test_an_output_directory_made_at_the_start_keeps_the_write(
    receipt, tmp_path, monkeypatch, to_receipts
):
    # A missing output directory is made when the run starts; a link put
    # at its name later cannot take the write elsewhere. When the link
    # leads to the receipt's directory, the output's path names the receipt
    # at the end, so the diagnostic grid stops instead.
    fresh, moved = tmp_path / "fresh", tmp_path / "moved"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = receipt.parent if to_receipts else elsewhere
    real = builder.sha256

    def swap(path):
        if not fresh.is_symlink():
            if fresh.exists():
                fresh.rename(moved)
            fresh.symlink_to(target)
        return real(path)

    monkeypatch.setattr(builder, "sha256", swap)
    folder = tmp_path / "data"
    folder.mkdir()
    run = functools.partial(
        build,
        folder,
        [BASELINE],
        argv=["--skip-standard-errors"],
        output=fresh / receipt.name,
    )
    if to_receipts:
        with pytest.raises(RuntimeError, match="names the committed receipt"):
            run()
        assert not (moved / receipt.name).exists()
    else:
        run()
        assert (moved / receipt.name).exists()
    assert receipt.read_text() == "{}"
    assert not (elsewhere / receipt.name).exists()


@pytest.mark.parametrize(
    "layout",
    [
        "receipt to output",
        "receipt to output, relative",
        "receipt to output, in another normalization",
        "output to receipt",
    ],
)
def test_a_link_to_a_missing_file_names_the_receipt(
    receipt, tmp_path, monkeypatch, capsys, layout
):
    # A dangling link at the receipt's path would serve the grid written
    # through it, and a link to a receipt not built yet names it too. APFS
    # gives one entry its name in either Unicode normalization.
    receipt.unlink()
    name = "grïd.json" if "normalization" in layout else "grid.json"
    output = tmp_path / "elsewhere" / unicodedata.normalize("NFC", name)
    output.parent.mkdir()
    if layout == "receipt to output":
        receipt.symlink_to(output)
    elif layout == "receipt to output, relative":
        receipt.symlink_to(Path("elsewhere") / output.name)
    elif layout == "receipt to output, in another normalization":
        receipt.symlink_to(
            output.with_name(unicodedata.normalize("NFD", output.name))
        )
    else:
        output.symlink_to(receipt)
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build",
            "--skip-standard-errors",
            "--cache-dir",
            str(cache),
            "--output",
            str(output),
        ],
    )
    with pytest.raises(SystemExit):
        builder.main()
    assert plain(capsys.readouterr().err).endswith(DIAGNOSTIC_REFUSAL)
    assert not receipt.exists() and not output.exists()


@pytest.fixture
def committed(receipt, tmp_path, monkeypatch):
    """Treat this checkout's code and the synthetic inputs as committed."""
    head, hashes, _ = builder.STARTUP_CODE_STATE
    code_state = (head, hashes, [])
    monkeypatch.setattr(builder, "STARTUP_CODE_STATE", code_state)
    monkeypatch.setattr(builder, "STARTUP_READS_NO_BYTECODE", True)
    monkeypatch.setattr(builder, "STARTUP_PRELOADED", [])
    monkeypatch.setattr(builder, "code_state", lambda: code_state)
    monkeypatch.setattr(builder, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(
        builder, "head_blob", lambda head, path: (tmp_path / path).read_bytes()
    )
    monkeypatch.setattr(
        builder, "loaded_repository_modules", lambda: set(builder.CODE_PATHS)
    )
    return receipt


def test_a_committed_build_that_could_read_bytecode_stops(
    committed, tmp_path, monkeypatch
):
    # A run that did not restart itself, such as an import that calls
    # main(), may run cached bytecode in place of the code it hashes.
    monkeypatch.setattr(builder, "STARTUP_READS_NO_BYTECODE", False)
    with pytest.raises(RuntimeError, match="compiled from its source"):
        build(tmp_path, [BASELINE], output=committed)
    assert committed.read_text() == "{}"


def test_a_hashed_module_loaded_before_the_builder_stops_the_receipt(
    committed, tmp_path, monkeypatch
):
    # A program that loaded a hashed module before the builder hashed the
    # files may run that module from bytecode, or from before the checkout
    # changed.
    early = "spm_calculator/ce_choices.py"
    monkeypatch.setattr(builder, "STARTUP_PRELOADED", [early])
    with pytest.raises(RuntimeError) as error:
        build(tmp_path, [BASELINE], output=committed)
    assert str(error.value) == (
        "The committed receipt needs the builder to load its hashed modules "
        f"after hashing them, but these loaded first: {early}; run python "
        "scripts/build_ce_choice_ratios.py"
    )
    assert committed.read_text() == "{}"


@pytest.mark.parametrize(
    ("first", "early"),
    [
        ("", set()),
        (
            "import spm_calculator.ce_choices",
            {"spm_calculator/__init__.py", "spm_calculator/ce_choices.py"},
        ),
    ],
)
def test_the_builder_notes_the_hashed_modules_loaded_before_it(first, early):
    # A fresh interpreter, so only the modules loaded here count.
    script = (
        f"{first}\n"
        "import json, scripts.build_ce_choice_ratios as b\n"
        "print(json.dumps(b.STARTUP_PRELOADED))\n"
    )
    preloaded = json.loads(
        subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    assert early <= set(preloaded) <= set(builder.CODE_PATHS)
    assert bool(preloaded) is bool(early)
    assert "scripts/build_ce_choice_ratios.py" not in preloaded


def test_a_hard_linked_output_reports_the_receipt_it_replaced(
    committed, tmp_path, capsys
):
    # The build replaces the receipt's entry; the hard link keeps the old
    # bytes, so the success line names the receipt beside the new digest.
    link = tmp_path / "linked.json"
    os.link(committed, link)
    build(tmp_path, [BASELINE], output=link)
    saved = re.search(
        r"^Saved (.+) sha256=([0-9a-f]{64}) ", capsys.readouterr().out, re.M
    )
    assert saved is not None
    assert saved.group(1) == str(committed)
    assert saved.group(2) == hashlib.sha256(committed.read_bytes()).hexdigest()
    assert link.read_text() == "{}"


def test_the_receipt_goes_to_the_directory_open_before_the_check(
    committed, tmp_path, monkeypatch
):
    # The receipt's directory is opened before the check that the output
    # names the receipt and kept through the write, so a link changed
    # after the check cannot take the receipt elsewhere.
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    receipts = tmp_path / "receipts"
    receipts.symlink_to(first)
    receipt = receipts / committed.name
    receipt.write_text("{}")
    monkeypatch.setattr(builder, "OUTPUT", receipt)
    real = builder.is_receipt

    def check_then_retarget(*arguments):
        answer = real(*arguments)
        if receipts.resolve() == first.resolve():
            receipts.unlink()
            receipts.symlink_to(second)
        return answer

    monkeypatch.setattr(builder, "is_receipt", check_then_retarget)
    build(tmp_path, [BASELINE], output=receipt)
    assert "git_head" in json.loads((first / committed.name).read_text())
    assert not (second / committed.name).exists()


def two_receipt_directories(tmp_path, monkeypatch):
    """Receipts in ``first`` and ``second``, and a link ``receipts`` to
    ``first`` that the receipt's path leads through; returns all three."""
    first, second = tmp_path / "first", tmp_path / "second"
    name = builder.OUTPUT.name
    for folder in (first, second):
        folder.mkdir()
        (folder / name).write_text("{}")
    receipts = tmp_path / "receipts"
    receipts.symlink_to(first)
    monkeypatch.setattr(builder, "OUTPUT", receipts / name)
    return first, second, receipts


def test_the_receipt_check_looks_in_the_directory_opened_for_it(
    receipt, tmp_path, monkeypatch, capsys
):
    # The receipt's directory, a link, moves after both directories open
    # and before the check; the check still finds the receipt the build
    # would write, in the directory opened for it, at the output's name.
    first, second, receipts = two_receipt_directories(tmp_path, monkeypatch)
    real, opened = builder.open_directory, []

    def open_then_retarget(path, held):
        opened.append(real(path, held))
        if len(opened) == 2:
            receipts.unlink()
            receipts.symlink_to(second)
        return opened[-1]

    monkeypatch.setattr(builder, "open_directory", open_then_retarget)
    cache = tmp_path / "cache"
    cache.mkdir()
    output = first / receipt.name
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build",
            "--skip-standard-errors",
            "--cache-dir",
            str(cache),
            "--output",
            str(output),
        ],
    )
    with pytest.raises(SystemExit):
        builder.main()
    assert plain(capsys.readouterr().err).endswith(DIAGNOSTIC_REFUSAL)
    assert output.read_text() == "{}"


def test_the_end_check_looks_in_the_directory_opened_for_the_receipt(
    tmp_path, monkeypatch
):
    # During the run the receipt the build holds becomes a link to the
    # output, and the receipt's path moves to another directory; the
    # output names the held receipt, so the diagnostic grid stops.
    first, second, receipts = two_receipt_directories(tmp_path, monkeypatch)
    held = first / builder.OUTPUT.name
    output = tmp_path / "out" / "grid.json"
    output.parent.mkdir()
    code_state = builder.code_state

    def retarget_at_the_end():
        # The final code check runs after the grid is built.
        held.unlink()
        held.symlink_to(output)
        receipts.unlink()
        receipts.symlink_to(second)
        return code_state()

    monkeypatch.setattr(builder, "code_state", retarget_at_the_end)
    with pytest.raises(RuntimeError, match="names the committed receipt now"):
        build(
            tmp_path,
            [BASELINE],
            argv=["--skip-standard-errors"],
            output=output,
        )
    assert not output.exists()


def test_the_end_check_follows_the_receipts_path_too(tmp_path, monkeypatch):
    # The receipt's path, through a link to the first directory, moves
    # during the run to the second, where the diagnostic grid goes; the
    # grid would land at the receipt's path, so it stops, though the held
    # receipt is elsewhere.
    first, second, receipts = two_receipt_directories(tmp_path, monkeypatch)
    output = second / builder.OUTPUT.name
    output.unlink()
    code_state = builder.code_state

    def retarget_at_the_end():
        receipts.unlink()
        receipts.symlink_to(second)
        return code_state()

    monkeypatch.setattr(builder, "code_state", retarget_at_the_end)
    with pytest.raises(RuntimeError, match="names the committed receipt now"):
        build(
            tmp_path,
            [BASELINE],
            argv=["--skip-standard-errors"],
            output=output,
        )
    assert not output.exists()
    assert (first / builder.OUTPUT.name).read_text() == "{}"


def test_the_default_output_is_the_receipt_whatever_a_link_does(
    tmp_path, monkeypatch, capsys
):
    # Without --output the builder opens the receipt's directory once, so a
    # link that moves right after the open cannot make the default
    # destination a diagnostic one.
    first, second, receipts = two_receipt_directories(tmp_path, monkeypatch)
    real, opened = builder.open_directory, []

    def open_then_retarget(path, held):
        opened.append(real(path, held))
        receipts.unlink()
        receipts.symlink_to(second)
        return opened[-1]

    monkeypatch.setattr(builder, "open_directory", open_then_retarget)
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(
        sys,
        "argv",
        ["build", "--skip-standard-errors", "--cache-dir", str(cache)],
    )
    with pytest.raises(SystemExit):
        builder.main()
    assert plain(capsys.readouterr().err).endswith(DIAGNOSTIC_REFUSAL)
    assert len(opened) == 1
    for folder in (first, second):
        assert (folder / builder.OUTPUT.name).read_text() == "{}"


@pytest.mark.parametrize(
    ("links", "exists", "named"),
    [
        (40, False, True),
        (40, True, True),
        (41, False, False),
        (41, True, False),
    ],
)
def test_the_receipt_check_follows_as_many_links_as_linux(
    tmp_path, monkeypatch, links, exists, named
):
    # Linux follows 40 symbolic links in one lookup, so a chain of 40 at the
    # receipt's path leads to the output, and a chain of 41 leads nowhere.
    receipts, out = tmp_path / "receipts", tmp_path / "out"
    receipts.mkdir()
    out.mkdir()
    output = out / "grid.json"
    if exists:
        output.write_text("{}")
    chain = [receipts / builder.OUTPUT.name] + [
        receipts / f"link{number}" for number in range(1, links)
    ]
    for link, target in zip(chain, [*chain[1:], output]):
        link.symlink_to(target.name if target.parent == receipts else target)
    monkeypatch.setattr(builder, "OUTPUT", chain[0])
    held = [
        os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        for folder in (out, receipts)
    ]
    try:
        assert (
            builder.is_receipt(held[0], output.name, held[1], output) is named
        )
    finally:
        for directory in held:
            os.close(directory)


def test_renaming_the_output_directory_after_staging_keeps_the_write(
    tmp_path, monkeypatch
):
    out, moved = tmp_path / "out", tmp_path / "moved"
    real = os.replace

    def rename_then_replace(source, target, **within):
        if out.exists():
            out.rename(moved)
        return real(source, target, **within)

    monkeypatch.setattr(builder.os, "replace", rename_then_replace)
    build(
        tmp_path,
        [BASELINE],
        argv=["--skip-standard-errors"],
        output=out / "grid.json",
    )
    assert "git_head" in json.loads((moved / "grid.json").read_text())
    assert not list(moved.glob(".grid.json*"))


def test_the_write_does_not_use_the_working_directory(tmp_path, monkeypatch):
    # A working directory the builder may search but not read, or could
    # not return to, must not fail the write that ends a long run.
    out, here = tmp_path / "out", tmp_path / "here"
    out.mkdir()
    here.mkdir()
    monkeypatch.chdir(here)

    def move(*_):
        raise AssertionError("the write changed the working directory")

    monkeypatch.setattr(builder.os, "fchdir", move)
    directory = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
    here.chmod(0o311)
    try:
        builder.write_in(directory, "grid.json", "{}\n")
    finally:
        here.chmod(0o755)
        os.close(directory)
    assert os.listdir(out) == ["grid.json"]
    assert (out / "grid.json").read_text() == "{}\n"


def test_the_output_gets_the_usual_permissions(tmp_path):
    previous = os.umask(0o022)
    try:
        build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    finally:
        os.umask(previous)
    assert stat.S_IMODE((tmp_path / "grid.json").stat().st_mode) == 0o644


def test_a_long_name_leaves_room_for_its_staging_name(tmp_path):
    # The staging name adds 14 bytes to the name, as mkstemp's did, so the
    # longest name that leaves that room is written.
    try:
        limit = os.pathconf(tmp_path, "PC_NAME_MAX")
    except (OSError, ValueError):
        pytest.skip("the file system does not report its name limit")
    name = "g" * (limit - 14 - len(".json")) + ".json"
    directory = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        builder.write_in(directory, name, "{}\n")
    finally:
        os.close(directory)
    assert os.listdir(tmp_path) == [name]


def test_a_bundle_spelled_in_another_case_is_the_one_the_loader_opens(
    tmp_path,
):
    # On a case-insensitive file system the loader opens intrvw14.zip
    # through an entry spelled INTRVW14.zip, so the build goes on.
    entry = BUNDLE.removesuffix(".zip").upper() + ".zip"
    (tmp_path / entry).write_bytes(b"")
    if not (tmp_path / BUNDLE).exists():
        pytest.skip("this file system tells names apart by case")
    grid, _ = build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert entry in os.listdir(tmp_path)
    assert grid["source_bundles"][BUNDLE]["sha256"] == builder.sha256(
        tmp_path / entry
    )


def test_only_the_bundles_the_loader_opens_are_hashed(tmp_path, monkeypatch):
    # The builder names each bundle as the loader does, on any file system,
    # so another zip in the cache, even a broken link, is neither hashed
    # nor opened.
    (tmp_path / "unrelated.zip").write_bytes(b"not a bundle")
    (tmp_path / "broken.zip").symlink_to(tmp_path / "missing.zip")
    real, hashed = builder.sha256, []

    def record(path):
        hashed.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(builder, "sha256", record)
    grid, _ = build(tmp_path, [BASELINE], argv=["--skip-standard-errors"])
    assert set(hashed) == {BUNDLE}
    assert set(grid["source_bundles"]) == {BUNDLE}


def test_the_hashed_bundles_are_the_ones_the_loader_tries(
    tmp_path, monkeypatch
):
    from spm_calculator import ce_threshold

    tried = []

    def missing(bundle_year, **_):
        tried.append(bundle_year)
        raise FileNotFoundError(bundle_year)

    monkeypatch.setattr(ce_threshold, "download_ce_bundle", missing)
    for quarter in builder.coverage_quarters():
        tried.clear()
        with pytest.raises(FileNotFoundError):
            ce_threshold.load_ce_quarter(
                *quarter, cache_dir=tmp_path, allow_download=False
            )
        assert tuple(tried) == builder.bundle_years(*quarter), quarter


def test_the_builder_compiles_its_modules_from_source(tmp_path):
    # Bytecode for a hashed module that records its source's size and
    # modification second, as a same-size edit within that second leaves,
    # in the cache Python is told to read.
    source = ROOT / "spm_calculator/ce_choices.py"
    cache = tmp_path / "pycache"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "pycache_prefix", str(cache))
        stale = Path(importlib.util.cache_from_source(str(source)))
    info = source.stat()
    code = compile(
        "raise SystemExit('stale bytecode ran')", str(source), "exec"
    )
    stale.parent.mkdir(parents=True)
    stale.write_bytes(
        importlib.util.MAGIC_NUMBER
        + (0).to_bytes(4, "little")
        + (int(info.st_mtime) & 0xFFFFFFFF).to_bytes(4, "little")
        + (info.st_size & 0xFFFFFFFF).to_bytes(4, "little")
        + marshal.dumps(code)
    )
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    env = {
        name: value
        for name, value in os.environ.items()
        if name != builder.FRESH_BYTECODE_CACHE
    }
    env |= {
        "PYTHONPYCACHEPREFIX": str(cache),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(scratch),
    }
    done = subprocess.run(
        [sys.executable, "scripts/build_ce_choice_ratios.py", "--help"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert plain(done.stdout).startswith("usage:")
    # The restarted run removed the empty cache it read from.
    assert not list(scratch.iterdir())


def test_a_restarted_run_ended_by_a_signal_leaves_no_cache(tmp_path):
    # The restarted run removes its empty cache once startup has checked
    # it, so SIGTERM, which skips exit handlers, leaves nothing behind. A
    # host gives the builder the restarted run's settings and ends itself
    # by SIGTERM once the builder has started. It also prints what startup
    # found, from the builder's globals: the check must come before the
    # removal, or every restarted run would count as one that might read
    # bytecode and could not write the receipt.
    cache = tmp_path / "pycache"
    cache.mkdir()
    host = (
        "import os, runpy, signal, sys\n"
        "sys.argv = sys.argv[1:]\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "except SystemExit as stop:\n"
        "    tb = stop.__traceback__\n"
        "    while 'RESTART_CACHE' not in tb.tb_frame.f_globals:\n"
        "        tb = tb.tb_next\n"
        "    found = tb.tb_frame.f_globals\n"
        "    print(repr((found['STARTUP_READS_NO_BYTECODE'],\n"
        "                found['RESTART_CACHE'])))\n"
        "finally:\n"
        "    sys.stdout.flush()\n"
        "    os.kill(os.getpid(), signal.SIGTERM)\n"
    )
    env = {
        name: value
        for name, value in os.environ.items()
        if name != "PYTHONPYCACHEPREFIX"
    }
    env[builder.FRESH_BYTECODE_CACHE] = str(cache)
    done = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            f"pycache_prefix={cache}",
            "-c",
            host,
            "scripts/build_ce_choice_ratios.py",
            "--help",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == -signal.SIGTERM, done.stderr
    output = plain(done.stdout)
    assert output.startswith("usage:")
    assert output.splitlines()[-1] == repr((True, str(cache)))
    assert not cache.exists()


def test_a_restarted_run_removes_its_cache_before_the_imports(tmp_path):
    # The restarted run checks and removes its cache before numpy and
    # pandas load, which take seconds to compile from source, so a signal
    # during them leaves nothing behind. The stand-in numpy fails either
    # way, saying whether the cache was still there.
    cache = tmp_path / "pycache"
    cache.mkdir()
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "numpy.py").write_text(
        "import os, sys\n"
        "if os.path.exists(sys.pycache_prefix):\n"
        "    raise ImportError('the cache is still there')\n"
        "raise ImportError('numpy stands in')\n"
    )
    env = {
        name: value
        for name, value in os.environ.items()
        if name != "PYTHONPYCACHEPREFIX"
    }
    env[builder.FRESH_BYTECODE_CACHE] = str(cache)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(stub), *filter(None, [env.get("PYTHONPATH")])]
    )
    done = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            f"pycache_prefix={cache}",
            "scripts/build_ce_choice_ratios.py",
            "--help",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1, done.stderr
    errors = plain(done.stderr).splitlines()
    assert errors[-1] == "ImportError: numpy stands in", done.stderr
    assert not cache.exists()


def test_a_restarted_run_that_could_read_bytecode_stops(monkeypatch):
    def no_restart(*_):
        raise AssertionError("the builder restarted again")

    monkeypatch.setattr(builder.os, "execv", no_restart)
    monkeypatch.setenv(builder.FRESH_BYTECODE_CACHE, "/nonexistent")
    monkeypatch.setattr(sys, "pycache_prefix", None)
    with pytest.raises(SystemExit, match="can still read some"):
        builder.restart_without_bytecode()


SCRIPT = str(ROOT / "scripts/build_ce_choice_ratios.py")
#: Another file in the repository, standing in for a host's script.
OTHER_SCRIPT = str(ROOT / "scripts/replicate_current_ce.py")
MODULE = "scripts.build_ce_choice_ratios"


@pytest.mark.parametrize(
    ("command", "arguments", "module", "restarts"),
    [
        (["python", SCRIPT, "--help"], ["--help"], False, True),
        (
            ["python", "-B", "-X", "dev", "-Wignore", "-bX", "utf8", SCRIPT],
            [],
            False,
            True,
        ),
        (["python", "-m", MODULE, "--help"], ["--help"], True, True),
        # CPython's getopt reads these as the same runs.
        (["python", "--", SCRIPT, "--help"], ["--help"], False, True),
        (
            ["python", "-B", "--", SCRIPT, "--", "-c"],
            ["--", "-c"],
            False,
            True,
        ),
        (
            ["python", "--check-hash-based-pycs", "always", SCRIPT],
            [],
            False,
            True,
        ),
        (["python", "-X", "--", SCRIPT], [], False, True),
        (["python", f"-m{MODULE}", "--help"], ["--help"], True, True),
        (["python", "-Bm", MODULE, "--help"], ["--help"], True, True),
        (["python", f"-Bm{MODULE}", "-m", "x"], ["-m", "x"], True, True),
        # Command lines of a host that runs the builder as __main__, which
        # a restart would rerun.
        (["python", "host.py", SCRIPT, "--help"], ["--help"], False, False),
        (["python", "-c", "run()", SCRIPT], [], False, False),
        (["python", "-Bc", "run()", SCRIPT], [], False, False),
        (
            ["python", "-m", "ipykernel_launcher", "-f", "k.json"],
            [],
            False,
            False,
        ),
        (["python", "-X", SCRIPT], [], False, False),
        (["python", SCRIPT, "--output", "x.json"], ["--help"], False, False),
        # A host's own module or script, given the builder's arguments:
        # runpy.run_module, runpy.run_path, IPython's %run.
        (["python", "-m", "host", "--help"], ["--help"], True, False),
        (["python", "-m", "host", "--help"], ["--help"], False, False),
        (["python", OTHER_SCRIPT, "--help"], ["--help"], False, False),
        (["python", OTHER_SCRIPT], [], False, False),
        (["python", SCRIPT, "--help"], ["--help"], True, False),
        (["python", "-", "--help"], ["--help"], False, False),
        # Options CPython would refuse, or that need a value they lack.
        (["python", "-Z", SCRIPT], [], False, False),
        (["python", "--unknown", SCRIPT], [], False, False),
        (["python", "-m"], [], True, False),
        (["python"], [], False, False),
    ],
)
def test_only_the_builders_own_command_line_restarts_it(
    monkeypatch, command, arguments, module, restarts
):
    monkeypatch.setattr(sys, "orig_argv", command)
    monkeypatch.setattr(sys, "argv", [SCRIPT, *arguments])
    if not module:
        monkeypatch.setattr(builder, "__spec__", None)
    assert builder.started_as_this_script() is restarts


def test_a_program_that_runs_the_builder_is_not_restarted(tmp_path):
    # Restarting would rerun the program's own command line: here one that
    # hands the builder its arguments, as coverage or pdb do.
    host = (
        "import runpy, sys\n"
        "print('host started', flush=True)\n"
        "sys.argv = sys.argv[1:]\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in (builder.FRESH_BYTECODE_CACHE, "PYTHONPYCACHEPREFIX")
    }
    env |= {"PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(scratch)}
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            host,
            "scripts/build_ce_choice_ratios.py",
            "--help",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.count("host started") == 1, done.stdout
    assert "usage:" in plain(done.stdout)
    assert not list(scratch.iterdir())


def test_receipt_moves_during_serialization(tmp_path, monkeypatch):
    first, second, receipts = two_receipt_directories(tmp_path, monkeypatch)
    output = second / builder.OUTPUT.name
    output.unlink()
    dumps = builder.json.dumps

    def retarget(document, **kwargs):
        text = dumps(document, **kwargs)
        if kwargs.get("allow_nan") is False:
            receipts.unlink()
            receipts.symlink_to(second)
        return text

    monkeypatch.setattr(builder.json, "dumps", retarget)
    with pytest.raises(RuntimeError, match="names the committed receipt now"):
        build(
            tmp_path,
            [BASELINE],
            argv=["--skip-standard-errors"],
            output=output,
        )
    assert not output.exists()
    assert not list(second.glob(".*.tmp"))
    assert (first / builder.OUTPUT.name).read_text() == "{}"
