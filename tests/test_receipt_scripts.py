"""The receipt scripts start when Python runs each one as a file."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "script",
    [
        "compare_ce_inkind_bls_shares.py",
        "tabulate_ce_internet_uccs.py",
        "estimate_ce_replicate_uncertainty.py",
        "render_ce_inkind_bls_tables.py",
        "render_ce_replicate_tables.py",
    ],
)
def test_receipt_script_imports_as_a_file(tmp_path, script):
    """Run as a file, a script has its own folder on ``sys.path`` and not
    the repository, so it must add the repository before it imports another
    script. Every module-level import runs; ``main`` doesn't."""
    probe = (
        "import runpy, sys\n"
        "path = sys.argv[1]\n"
        "sys.path[0] = path.rsplit('/', 1)[0]\n"
        "runpy.run_path(path, run_name='receipt_script')\n"
    )
    environment = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, "-B", "-c", probe, str(ROOT / "scripts" / script)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr
