"""The grid builder against a fresh computation, on synthetic CE quarters.

``scripts/build_ce_choice_ratios.main`` runs for one threshold year on the
baseline, every single-choice cell and a few combinations, over synthetic
quarters whose owners without a mortgage are rare enough that replicate
weights empty them. The test then recomputes cells from scratch with
``spm_calculator.ce_choices`` and checks that:

1. each available cell holds its own fresh ratios bit for bit, so no cell
   is mis-keyed or aliased to another's window or sample;
2. a value is null exactly when it is thin or a replicate weight leaves it
   without a threshold, with the reasons in ``suppressed`` and
   ``no_standard_error``;
3. each standard error is the BRR standard error of fresh replicate draws;
4. the single-choice records repeat the grid;
5. a diagnostic run cannot overwrite the committed receipt.
"""

import functools
import json
import math
import sys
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
)
from spm_calculator.ce_replicates import (  # noqa: E402
    REPLICATE_WEIGHTS,
    STANDARD_BRR,
    replicate_variance,
    replicate_weight_matrix,
    reweight,
)
from spm_calculator.ce_threshold import TENURES  # noqa: E402
from spm_calculator.fcsuti_cpi import CPI_SERIES  # noqa: E402

TARGET = 2022
ROWS = 120
MIN_ROWS = 3
#: Single-choice cells, then combinations that thin and empty groups.
CELLS = [
    BASELINE,
    *single_choice_cells(),
    Cell(years="1", sample="two_children"),
    Cell(years="1", tenure="own_band"),
    Cell(years="1", band="40_60", tenure="own_band"),
    Cell(years="1", sample="two_children", tenure="rent_free_owners"),
    Cell(years="3", lag="0", price_index="cpi_u", sample="all_units"),
    Cell(years="5", lag="2", band="45_55", tenure="rent_free_renters"),
]


def quarter_frame(year: int, quarter: int, bundle: Path) -> pd.DataFrame:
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
    replicate = np.full((ROWS, len(REPLICATE_WEIGHTS)), np.nan)
    for row in range(ROWS):
        columns = rng.choice(len(REPLICATE_WEIGHTS), 22, replace=False)
        replicate[row, columns] = 2 * weights[row] * rng.uniform(0.9, 1.1, 22)
    for column, name in enumerate(REPLICATE_WEIGHTS):
        frame[name] = replicate[:, column]
    frame.attrs["source"] = {
        "bundle_path": str(bundle),
        "url": "synthetic",
        "member": "fmli.csv",
    }
    return frame


def cpi_document() -> dict:
    series = {}
    for offset, sid in enumerate(sorted(set(CPI_SERIES.values()))):
        rate = 0.03 + 0.004 * offset
        series[sid] = {
            str(year): 100.0 * (1 + rate) ** (year - 2010)
            for year in range(2010, 2027)
        }
    return {"series": series}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ce_choice_grid")
    bundle = folder / "synthetic.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("fmli.csv", "synthetic")
    cpi_path = folder / "cpi.json"
    cpi_path.write_text(json.dumps(cpi_document()))
    cpi = {
        sid: pd.Series({int(year): value for year, value in values.items()})
        for sid, values in cpi_document()["series"].items()
    }
    keep = set(builder.KEEP) | set(REPLICATE_WEIGHTS)
    raw = {}
    for quarter in builder.coverage_quarters():
        frame = quarter_frame(*quarter, bundle)
        raw[quarter] = frame[[c for c in frame.columns if c in keep]].copy()
        raw[quarter].attrs = {}
    base = builder.Grid(raw, cpi).estimate(TARGET, BASELINE)
    assert base is not None and base.unavailable is None
    archived = folder / "archived.json"
    archived.write_text(
        json.dumps(
            {
                "results": {
                    str(TARGET): {
                        "variants": {
                            "exclude_unresolved": {
                                "thresholds": {
                                    t: base.thresholds[t] for t in TENURES
                                },
                                "estimation": {
                                    "band_rows": base.diagnostics["band_rows"]
                                },
                            }
                        }
                    }
                }
            }
        )
    )
    output = folder / "grid.json"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            builder,
            "load_ce_quarter",
            lambda year, quarter, **_: quarter_frame(year, quarter, bundle),
        )
        patch.setattr(builder, "ARCHIVED_RECEIPT", archived)
        patch.setattr(builder, "CPI_INPUT", cpi_path)
        patch.setattr(builder, "TARGETS", (TARGET,))
        patch.setattr(builder, "all_cells", lambda: list(CELLS))
        patch.setattr(
            builder,
            "thin_values",
            functools.partial(thin_values, min_rows=MIN_ROWS),
        )
        patch.setattr(builder, "MIN_GROUP_ROWS", MIN_ROWS)
        patch.setattr(
            builder,
            "get_published_thresholds",
            lambda target: dict.fromkeys(TENURES, 30_000.0),
        )
        patch.setattr(
            sys,
            "argv",
            ["build", "--cache-dir", str(folder), "--output", str(output)],
        )
        builder.main()
    grid = json.loads(output.read_text())
    return grid, raw, cpi


def fresh(raw, cpi, cell: Cell, replicate=None):
    """A cell's estimate computed without the builder's caches."""
    frame = pd.concat(
        [raw[q] for q in cell_quarters(TARGET, cell)], ignore_index=True
    )
    if replicate is not None:
        frame = reweight(
            frame, replicate_weight_matrix(frame)[:, replicate]
        ).reset_index(drop=True)
    frame = frame[[c for c in frame.columns if c in builder.KEEP]]
    expenditures, _ = expenditures_for(frame, TARGET, cell, cpi)
    return estimate(expenditures, band=cell.band, tenure=cell.tenure)


def test_the_run_exercises_thin_lost_and_shipped_values(run):
    grid, _, _ = run
    cells = grid["cells"][str(TARGET)]
    assert set(cells) == {cell.key for cell in CELLS}
    shipped = [
        v for entry in cells.values() if isinstance(entry, list) for v in entry
    ]
    assert sum(v is not None for v in shipped) > 20
    assert grid["suppressed"][str(TARGET)]
    assert grid["no_standard_error"][str(TARGET)]
    assert grid["min_group_rows"] == MIN_ROWS


def test_each_cell_holds_its_own_fresh_ratios(run):
    grid, raw, cpi = run
    target = str(TARGET)
    base = fresh(raw, cpi, BASELINE)
    for cell in CELLS:
        entry = grid["cells"][target][cell.key]
        result = fresh(raw, cpi, cell)
        if isinstance(entry, dict):
            assert entry["unavailable"]
            continue
        expected = ratios(result, base)
        band_rows, *rows = grid["cell_diagnostics"][target][cell.key]
        assert band_rows == result.diagnostics["band_rows"]
        assert rows == [
            result.diagnostics["tenures"][t]["rows"] for t in TENURES
        ]
        thin, why = thin_values(
            cell.tenure, band_rows, dict(zip(TENURES, rows)), MIN_ROWS
        )
        lost = grid["no_standard_error"][target].get(cell.key, {})
        assert not thin & set(lost)
        for name, value in zip(grid["ratio_order"], entry):
            if name in thin or name in lost:
                assert value is None, (cell.key, name)
            else:
                assert value == expected[name], (cell.key, name)
        reason = grid["suppressed"][target].get(cell.key)
        if why is None and not lost:
            assert reason is None
        else:
            assert reason.startswith(why or "")
            for name in lost:
                assert name in reason and "no standard error" in reason


def test_standard_errors_are_fresh_brr_standard_errors(run):
    grid, raw, cpi = run
    target = str(TARGET)
    lost_keys = list(grid["no_standard_error"][target])
    listed = [
        cell
        for cell in CELLS
        if isinstance(grid["cells"][target][cell.key], list)
    ]
    # Every cell with a lost draw, and three that lost none.
    checked = [c for c in listed if c.key in lost_keys] + [
        c for c in listed if c.key not in lost_keys and c != BASELINE
    ][:3]
    bases = [fresh(raw, cpi, BASELINE, r) for r in range(44)]
    for cell in checked:
        draws = [
            ratios(fresh(raw, cpi, cell, r), bases[r])
            if not fresh(raw, cpi, cell, r).unavailable
            else {}
            for r in range(44)
        ]
        entry = dict(zip(grid["ratio_order"], grid["cells"][target][cell.key]))
        errors = dict(
            zip(
                grid["ratio_order"],
                grid["cell_standard_errors"][target][cell.key],
            )
        )
        lost = grid["no_standard_error"][target].get(cell.key, {})
        for name in grid["ratio_order"]:
            values = [d.get(name) for d in draws]
            if name in lost:
                first = next(i for i, v in enumerate(values) if v is None)
                assert lost[name].startswith(f"replicate {first + 1}: ")
                continue
            if entry[name] is None:
                assert errors[name] is None
                continue
            assert None not in values, (cell.key, name)
            expected = math.sqrt(
                replicate_variance(entry[name], values, STANDARD_BRR)
            )
            assert errors[name] == pytest.approx(expected, rel=1e-12)
            assert errors[name] > 0


def test_single_choice_records_repeat_the_grid(run):
    grid, _, _ = run
    target = str(TARGET)
    for cell in single_choice_cells():
        record = grid["single_choice"][cell.key]["years"][target]
        entry = grid["cells"][target][cell.key]
        if isinstance(entry, dict):
            assert record == {"unavailable": entry["unavailable"]}
            continue
        order = grid["ratio_order"]
        assert [record["ratios"][k] for k in order] == entry
        errors = grid["cell_standard_errors"][target][cell.key]
        assert [record["standard_errors"][k] for k in order] == errors
        assert record.get("suppressed") == grid["suppressed"][target].get(
            cell.key
        )
        assert record.get("no_standard_error") == (
            grid["no_standard_error"][target].get(cell.key)
        )
        band_rows, *rows = grid["cell_diagnostics"][target][cell.key]
        assert record["band_rows"] == band_rows
        assert record["group_rows"] == dict(zip(TENURES, rows))


def test_wider_bands_never_hold_fewer_rows(run):
    grid, _, _ = run
    diagnostics = grid["cell_diagnostics"][str(TARGET)]
    for narrow, wide in (("47_53", "45_55"), ("45_55", "40_60")):
        a = Cell(band=narrow).key
        b = Cell(band=wide).key
        if a in diagnostics and b in diagnostics:
            assert all(x <= y for x, y in zip(diagnostics[a], diagnostics[b]))


def test_a_diagnostic_run_cannot_overwrite_the_receipt(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["build", "--skip-standard-errors"])
    with pytest.raises(SystemExit):
        builder.main()
    assert "--output" in capsys.readouterr().err
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build",
            "--skip-standard-errors",
            "--output",
            str(builder.OUTPUT),
        ],
    )
    with pytest.raises(SystemExit):
        builder.main()


def test_pooled_is_in_the_ratio_order():
    assert builder.RATIO_ORDER == (*TENURES, POOLED)
