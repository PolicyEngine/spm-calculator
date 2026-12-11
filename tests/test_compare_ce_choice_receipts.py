"""Compare receipt files through the same command used for a rebuild."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/compare_ce_choice_receipts.py"


@pytest.fixture
def compare(tmp_path):
    def run(first, second):
        left = tmp_path / "A.json"
        right = tmp_path / "B.json"
        left.write_text(json.dumps(first), encoding="utf-8")
        right.write_text(json.dumps(second), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(left), str(right)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )

    return run


def test_identical_receipts(compare):
    receipt = {"cells": {"2025": {"baseline": [1.0, 1.0]}}}
    result = compare(receipt, receipt)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_ignores_build_date_and_runtime(compare):
    cells = {"2025": {"baseline": [1.0, 1.0]}}
    result = compare(
        {"generated_on": "2026-11-01", "runtime_seconds": 1, "cells": cells},
        {"cells": cells, "runtime_seconds": 2, "generated_on": "2026-11-02"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_reports_changed_ratio(compare):
    result = compare(
        {"cells": {"2025": {"alternative": [1.0, 1.1]}}},
        {"cells": {"2025": {"alternative": [1.0, 1.2]}}},
    )
    assert result.returncode == 1, result.stderr
    assert (
        result.stdout == '$["cells"]["2025"]["alternative"][1]: A=1.1 B=1.2\n'
    )


def test_reports_missing_key(compare):
    result = compare({"runtime": {"runtime_seconds": None}}, {"runtime": {}})
    assert result.returncode == 1, result.stderr
    assert (
        result.stdout
        == '$["runtime"]["runtime_seconds"]: A=null B=<missing>\n'
    )


def test_reports_type_change(compare):
    result = compare({"schema_version": 1}, {"schema_version": True})
    assert result.returncode == 1, result.stderr
    assert result.stdout == '$["schema_version"]: A=1 B=true\n'
