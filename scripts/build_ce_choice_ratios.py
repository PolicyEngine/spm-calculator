"""Build the grid of threshold ratios for five SPM threshold choices.

For each threshold year 2019-2025 and every combination of the options in
``spm_calculator.ce_choices`` (the number and lag of CE years, the price
index, the estimation sample, the percentile range and the tenure rule),
this runs the out-of-pocket CE replication and records each tenure's
threshold, and the band-weighted pooled threshold, over the replication's
own baseline. The baseline must reproduce the archived receipt
``spm_calculator/data/current/ce_replication_2019_2025.json`` (its three
tenure thresholds and band count) exactly, or the script stops.

For every available cell it also estimates each ratio's standard error from
the CE's 44 balanced-repeated-replication weights, rerunning the whole
replication (sample, CPI component weights, band and means) under each
replicate weight for both the cell and the baseline. A ratio ships only
with its standard error: in a listed cell, one that rests on too few
interviews, or that a replicate weight leaves without a threshold, is null
with its reason in ``suppressed``; a cell with no value left is unavailable,
with its reason in ``cells``. Every replicate weight must leave the baseline
with all four thresholds, or the script stops.

It reads the cached CE Interview bundles (2014Q2-2025Q1) and the packaged
CPI store, makes no network requests, and writes band counts and ratios,
no CE records. Writing the committed receipt needs every repository module
it loads, and the CPI, archived-receipt and published-threshold inputs it
reads, committed byte for byte; the modules and CE bundles unchanged for
the whole run; and no repository file loaded that the receipt does not
hash. These guards catch honest mistakes, not a process that edits files
and restores them during the run.

Run: uv run --no-sync python scripts/build_ce_choice_ratios.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
import warnings
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: The repository code the grid depends on: every module the builder loads
#: from this repository, which tests/test_build_ce_choice_ratios.py checks.
CODE_PATHS = (
    "spm_calculator/__init__.py",
    "spm_calculator/ce_choices.py",
    "spm_calculator/ce_threshold.py",
    "spm_calculator/fcsuti_cpi.py",
    "spm_calculator/equivalence_scale.py",
    "spm_calculator/ce_replicates.py",
    "spm_calculator/ce_decomposition.py",
    "spm_calculator/ce_bls_shares.py",
    "spm_calculator/ce_inkind_stage.py",
    "spm_calculator/ce_internet.py",
    "spm_calculator/published_thresholds.py",
    "scripts/replicate_current_ce.py",
    "scripts/build_ce_choice_ratios.py",
)


def head_blob(head: str, path: str) -> bytes | None:
    """The bytes ``path`` holds at commit ``head``, or None if it has none."""
    committed = subprocess.run(
        ["git", "cat-file", "blob", f"{head}:{path}"],
        cwd=ROOT,
        capture_output=True,
    )
    return committed.stdout if committed.returncode == 0 else None


def code_state() -> tuple[str, dict[str, str], list[str]]:
    """HEAD, the code's SHA-256s, and the paths whose bytes differ from HEAD's.

    Comparing bytes with HEAD's blobs, not ``git status``, catches files
    git is told to ignore or to assume unchanged.
    """
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    hashes, uncommitted = {}, []
    for path in CODE_PATHS:
        data = (ROOT / path).read_bytes() if (ROOT / path).exists() else None
        hashes[path] = (
            hashlib.sha256(data).hexdigest() if data is not None else None
        )
        if data is None or head_blob(head, path) != data:
            uncommitted.append(path)
    return head, hashes, uncommitted


# Read before the repository's modules load, so the hashes describe the
# code that runs.
STARTUP_CODE_STATE = code_state()

from scripts.replicate_current_ce import KEEP
from spm_calculator import ce_choices, published_thresholds
from spm_calculator.ce_choices import (
    BASELINE,
    CE_COVERAGE,
    CHOICES,
    MIN_GROUP_ROWS,
    POOLED,
    RENT_FREE_RECODE,
    TARGETS,
    Cell,
    all_cells,
    cell_quarters,
    estimate,
    expenditures_for,
    ratios,
    single_choice_cells,
    thin_values,
    window_covered,
)
from spm_calculator.ce_decomposition import BLS_FCSUTI_INDEX
from spm_calculator.ce_replicates import (
    REPLICATE_WEIGHTS,
    STANDARD_BRR,
    check_standard_brr,
    replicate_variance,
    replicate_weight_matrix,
    reweight,
)
from spm_calculator.ce_threshold import TENURES, load_ce_quarter
from spm_calculator.published_thresholds import get_published_thresholds

DATA = ROOT / "spm_calculator/data/current"
OUTPUT = DATA / "ce_choice_ratios_2019_2025.json"
ARCHIVED_RECEIPT = DATA / "ce_replication_2019_2025.json"
CPI_INPUT = ROOT / "spm_calculator/data/bls/cpi_annual.json"
THRESHOLD_SERIES = ROOT / "spm_calculator/data/bls/threshold_series.json"
#: Order of the four numbers each available cell holds.
RATIO_ORDER = (*TENURES, POOLED)
LIMITATIONS = [
    "Ratios come from the package's out-of-pocket replication, which sits up to about 2.8 percent from BLS's published thresholds (docs/current-ce-replication.md) and leaves out home internet and BLS's in-kind benefit imputations; a ratio measures that replication's response to a choice, not BLS's",
    "The replication deflates each interview with the annual average of its collection year and allocates 80 percent of the combined GROCER summary to food on redesigned files; BLS also applies an annual-average FCSUti CPI-U to quarterly spending, without saying which year's average each quarter gets (docs/bls-2026-correction.md), and allocates UCC 790210 alone",
    "The baseline price index is the replication's CE-weighted composite of CPI-U components, which stands in for BLS's FCSUti CPI-U; price_index_diagnostic reports the baseline under BLS's posted FCSUti index",
    "The cached CE files run from 2014Q2 to 2025Q1, so a two-year lag with five years is unavailable for 2019 and no lag is unavailable for 2025",
    "The all-units sample takes its CPI component weights from the units with children, as compute_fcsuti_weights_from_ce does, and counts every member of a childless unit as an adult",
    "Rent-free units (CUTENURE 5) enter only under the two rent-free tenure rules; student housing (CUTENURE 6) stays out under every rule, as in the baseline",
    "A tenure group with no units in the range it uses has no threshold, where the sealed replication's estimate_thresholds falls back to the pooled shelter mean; no value falls back to another rule",
    "Standard errors come from the CE's 44 BRR replicate weights, rerunning both a cell and the baseline under each replicate; they cover sampling error of the ratio, not the replication's approximations",
    "A ratio resting on fewer than min_group_rows interviews is null: every ratio rests on the band's interviews, a tenure ratio also on its group's in the range it uses, and under own bands the pooled ratio on every group's",
    "A ratio a replicate weight leaves without a threshold has no standard error, so it is null too",
    "In a listed cell, suppressed gives each null's reason and no_standard_error the first replicate that left a value without a threshold; a cell with no value left is unavailable, with its reason under cells",
    "Every replicate weight must leave the baseline with all four thresholds, since each ratio divides by them; the builder stops otherwise",
    "A cell is unavailable, with its reason under cells, when its window lies outside the cached files, its sample or band is empty, or none of its four values survives",
    "Combined effects are not products of single-choice effects, so the grid holds every combination",
]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def coverage_quarters() -> list[tuple]:
    first, last = CE_COVERAGE
    return [
        (year, quarter)
        for year in range(first[0], last[0] + 1)
        for quarter in (1, 2, 3, 4)
        if first <= (year, quarter) <= last
    ]


def normalization_key(cell: Cell) -> tuple:
    """The options that set a cell's sample frame."""
    tenure = cell.tenure if cell.tenure in RENT_FREE_RECODE else "bls"
    return (cell.years, cell.lag, cell.sample, tenure, cell.price_index)


class Grid:
    """Window frames, expenditures and estimates for one replicate weight.

    ``replicate`` None uses the full-sample weight ``FINLWT21``.
    """

    def __init__(self, raw: dict, cpi: dict, replicate=None):
        self.raw, self.cpi, self.replicate = raw, cpi, replicate
        self.windows, self.frames = {}, {}

    def window(self, target: int, cell: Cell):
        quarters = tuple(cell_quarters(target, cell))
        if not window_covered(quarters):
            return None
        if quarters not in self.windows:
            frame = pd.concat(
                [self.raw[q] for q in quarters], ignore_index=True
            )
            if self.replicate is not None:
                frame = reweight(
                    frame, replicate_weight_matrix(frame)[:, self.replicate]
                ).reset_index(drop=True)
            self.windows[quarters] = frame[
                [c for c in frame.columns if c in KEEP]
            ]
        return self.windows[quarters]

    def estimate(self, target: int, cell: Cell):
        ce = self.window(target, cell)
        if ce is None:
            return None
        key = (target, *normalization_key(cell))
        if key not in self.frames:
            self.frames[key] = expenditures_for(ce, target, cell, self.cpi)
        frame, _ = self.frames[key]
        return estimate(frame, band=cell.band, tenure=cell.tenure)

    def clear(self):
        self.windows.clear()
        self.frames.clear()


def unavailable_reason(target: int, cell: Cell, result) -> str | None:
    if result is None:
        quarters = cell_quarters(target, cell)
        return (
            f"window {quarters[0][0]}Q{quarters[0][1]}-"
            f"{quarters[-1][0]}Q{quarters[-1][1]} lies outside the cached "
            f"CE files ({CE_COVERAGE[0][0]}Q{CE_COVERAGE[0][1]}-"
            f"{CE_COVERAGE[1][0]}Q{CE_COVERAGE[1][1]})"
        )
    return result.unavailable


def is_receipt(directory: int, name: str) -> bool:
    """Whether ``name`` in the open ``directory`` is the committed receipt.

    Case-insensitive file systems and hard links give one file several
    names, so the check folds case and compares file identity too.
    """
    try:
        here = os.path.samestat(os.fstat(directory), os.stat(OUTPUT.parent))
    except OSError:
        here = False
    if here and name.casefold() == OUTPUT.name.casefold():
        return True
    try:
        return os.path.samestat(
            os.stat(name, dir_fd=directory), os.stat(OUTPUT)
        )
    except OSError:
        return False


def write_in(directory: int, name: str, text: str) -> None:
    """Write ``text`` to ``name`` in the open ``directory``.

    The text goes to a new file, created exclusively there and renamed over
    ``name``: a link at either name cannot carry the write elsewhere, a
    failure leaves nothing behind, and working inside the open directory
    keeps a link made later from moving the write.
    """
    previous = os.open(".", os.O_RDONLY)
    os.fchdir(directory)
    try:
        descriptor, staging = tempfile.mkstemp(
            dir=".", prefix=f".{name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(descriptor, "w") as handle:
                handle.write(text)
            os.replace(staging, name)
        except BaseException:
            Path(staging).unlink(missing_ok=True)
            raise
    finally:
        os.fchdir(previous)
        os.close(previous)


def cached_bundle_name(bundle_year: int) -> str:
    """The cache file name ``load_ce_quarter`` opens for a bundle year."""
    return f"intrvw{bundle_year % 100:02d}.zip"


def read_input(path: Path) -> tuple[bytes, str]:
    """A file's bytes and their SHA-256, so the digest describes what ran."""
    data = path.read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def loaded_threshold_series() -> dict:
    """The threshold-series document ``get_published_thresholds`` reads.

    ``published_thresholds`` parses it once, when it loads, so comparing it
    with the hashed bytes ties the digest to the values used.
    """
    return published_thresholds._threshold_data()


def loaded_repository_modules() -> set[str]:
    """Repository files of the loaded modules, outside any virtualenv.

    A file here that ``CODE_PATHS`` lacks, such as an untracked package
    shadowing a hashed module, ran without a digest in the receipt.
    """
    loaded = set()
    for module in list(sys.modules.values()):
        name = getattr(module, "__file__", None)
        if not name:
            continue
        path = Path(name).resolve()
        if ROOT in path.parents and "site-packages" not in path.parts:
            loaded.add(path.relative_to(ROOT).as_posix())
    return loaded


def module_coverage_gaps() -> list[str]:
    """How the loaded repository modules differ from ``CODE_PATHS``.

    The receipt's digests describe the code that ran only when the builder
    loads exactly the hashed files, each from this repository.
    """
    loaded, hashed = loaded_repository_modules(), set(CODE_PATHS)
    return [
        f"{path} (loaded, not hashed)" for path in sorted(loaded - hashed)
    ] + [
        f"{path} (hashed, not loaded from this repository)"
        for path in sorted(hashed - loaded)
    ]


def no_standard_error_reason(lost: dict[str, str]) -> str:
    """'renter and pooled have no standard error (replicate 5: ...)'."""
    by_reason: dict[str, list[str]] = {}
    for key in RATIO_ORDER:
        if key in lost:
            by_reason.setdefault(lost[key], []).append(key)
    parts = []
    for reason, keys in by_reason.items():
        names = (
            keys[0]
            if len(keys) == 1
            else ", ".join(keys[:-1]) + " and " + keys[-1]
        )
        verb = "has" if len(keys) == 1 else "have"
        parts.append(f"{names} {verb} no standard error ({reason})")
    return "; ".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path.home() / ".cache/spm-calculator/ce-pumd",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Where to write the grid (default: the committed receipt)",
    )
    parser.add_argument(
        "--skip-standard-errors",
        action="store_true",
        help=(
            "Leave out the replicate-weight standard errors (diagnostic; "
            "needs an --output other than the committed receipt)"
        ),
    )
    args = parser.parse_args()
    output = OUTPUT if args.output is None else args.output
    # Open the destination's directory now, creating it if needed, and make
    # every later check and the write through that handle, so a link made
    # or changed later cannot move the write.
    output.parent.mkdir(parents=True, exist_ok=True)
    output_dir = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
    output_name = output.name
    committed = is_receipt(output_dir, output_name)
    if committed:
        # A link to the receipt names it too; write the receipt itself.
        os.close(output_dir)
        output_dir = os.open(OUTPUT.parent, os.O_RDONLY | os.O_DIRECTORY)
        output_name = OUTPUT.name
    if args.skip_standard_errors and committed:
        parser.error(
            "--skip-standard-errors writes a diagnostic grid; give an "
            "--output other than the committed receipt"
        )
    git_head, code_sha256, uncommitted = STARTUP_CODE_STATE
    if committed and uncommitted:
        raise RuntimeError(
            "The committed receipt needs its code committed first: "
            + ", ".join(uncommitted)
        )
    started = time.time()
    as_of = datetime.now(timezone.utc).date().isoformat()
    warnings.simplefilter("ignore", pd.errors.PerformanceWarning)

    cpi_bytes, cpi_sha256 = read_input(CPI_INPUT)
    cpi = {
        sid: pd.Series({int(year): value for year, value in values.items()})
        for sid, values in json.loads(cpi_bytes)["series"].items()
    }
    archived_bytes, archived_sha256 = read_input(ARCHIVED_RECEIPT)
    archived = json.loads(archived_bytes)
    # get_published_thresholds answers from the document its module parsed
    # when it loaded; it must be the one these bytes hold, in the same key
    # order, since later segments win the years segments share.
    series_bytes, series_sha256 = read_input(THRESHOLD_SERIES)
    if json.dumps(json.loads(series_bytes)) != json.dumps(
        loaded_threshold_series()
    ):
        raise RuntimeError(
            "The published threshold series on disk differs from the one "
            "the package loaded; rebuild"
        )
    published_by_target = {
        target: get_published_thresholds(target) for target in TARGETS
    }
    if committed:
        # The receipt names its inputs by path at git_head, so the bytes it
        # read must be the ones committed there.
        read = {
            CPI_INPUT: cpi_bytes,
            ARCHIVED_RECEIPT: archived_bytes,
            THRESHOLD_SERIES: series_bytes,
        }
        stale = [
            str(path)
            if not path.resolve().is_relative_to(ROOT)
            else path.resolve().relative_to(ROOT).as_posix()
            for path, data in read.items()
            if not path.resolve().is_relative_to(ROOT)
            or head_blob(git_head, path.resolve().relative_to(ROOT).as_posix())
            != data
        ]
        if stale:
            raise RuntimeError(
                "The committed receipt needs its inputs committed first: "
                + ", ".join(stale)
            )
        if gaps := module_coverage_gaps():
            raise RuntimeError(
                "The committed receipt needs the builder to load exactly "
                "its hashed code: " + ", ".join(gaps)
            )

    # Hash every cached bundle before any quarter is parsed, so the digests
    # describe the bytes the parse reads, and note the file each cache name
    # names then, through any link. A quarter must come from the file its
    # bundle's cache name named at the start, so a link made or changed
    # later stops the build, and the receipt names bundles by cache name.
    cache_dir = args.cache_dir.resolve()
    cached = {}
    for entry in sorted(cache_dir.glob("*.zip")):
        target = entry.resolve()
        cached[entry.name] = (target, sha256(target))
    raw, bundles, members = {}, {}, {}
    keep = set(KEEP) | set(REPLICATE_WEIGHTS)
    for quarter in coverage_quarters():
        frame = load_ce_quarter(
            *quarter, cache_dir=cache_dir, allow_download=False
        )
        source = frame.attrs["source"]
        bundle = cached_bundle_name(source["bundle_year"])
        target, digest = cached.get(bundle, (None, None))
        if Path(source["bundle_path"]).resolve() != target:
            raise RuntimeError(
                f"{quarter[0]}Q{quarter[1]} came from "
                f"{source['bundle_path']}, not from {cache_dir / bundle} as "
                "hashed when the run started"
            )
        if bundle not in bundles:
            bundles[bundle] = {
                "sha256": digest,
                "url": source["url"],
                "size_bytes": target.stat().st_size,
            }
        with zipfile.ZipFile(target) as archive:
            member_sha = hashlib.sha256(
                archive.read(source["member"])
            ).hexdigest()
        members[f"{quarter[0]}Q{quarter[1]}"] = {
            "bundle": bundle,
            "member": source["member"],
            "sha256": member_sha,
            "rows": len(frame),
        }
        raw[quarter] = frame[[c for c in frame.columns if c in keep]].copy()
        raw[quarter].attrs = {}
        check_standard_brr(replicate_weight_matrix(raw[quarter]))
    print(f"Loaded {len(raw)} CE quarters", flush=True)

    full = Grid(raw, cpi)
    cells = all_cells()
    if cells[0] != BASELINE:
        raise RuntimeError("The grid must list the baseline first")
    grid, diagnostics, baseline_record = {}, {}, {}
    suppressed = {str(target): {} for target in TARGETS}
    for target in TARGETS:
        base = full.estimate(target, BASELINE)
        expected = archived["results"][str(target)]["variants"][
            "exclude_unresolved"
        ]
        if (
            base is None
            or base.unavailable
            or None in base.thresholds.values()
        ):
            raise RuntimeError(f"{target}: baseline lacks a threshold")
        for tenure in TENURES:
            if base.thresholds[tenure] != expected["thresholds"][tenure]:
                raise RuntimeError(
                    f"{target}: baseline {tenure} differs from the "
                    "archived receipt"
                )
        if (
            base.diagnostics["band_rows"]
            != expected["estimation"]["band_rows"]
        ):
            raise RuntimeError(f"{target}: baseline band rows changed")
        published = published_by_target[target]
        baseline_record[str(target)] = {
            "thresholds": base.thresholds,
            "band_rows": base.diagnostics["band_rows"],
            "tenure_mix": base.diagnostics["tenure_mix"],
            "archived_receipt_match": True,
            "published": published,
            "gap_percent_from_published": {
                t: 100 * (base.thresholds[t] / published[t] - 1)
                for t in TENURES
            },
        }
        year_cells, year_diagnostics = {}, {}
        for cell in cells:
            result = full.estimate(target, cell)
            reason = unavailable_reason(target, cell, result)
            if reason is not None:
                year_cells[cell.key] = {"unavailable": reason}
                continue
            ratio = ratios(result, base)
            groups = result.diagnostics["tenures"]
            band_rows = result.diagnostics["band_rows"]
            year_diagnostics[cell.key] = [
                band_rows,
                *(groups[t]["rows"] for t in TENURES),
            ]
            thin, why = thin_values(
                cell.tenure,
                band_rows,
                {t: groups[t]["rows"] for t in TENURES},
            )
            missing = {k for k in RATIO_ORDER if ratio[k] is None}
            if not missing <= thin:
                # An empty group rests on 0 interviews, so it is thin.
                raise RuntimeError(
                    f"{target} {cell.key}: {sorted(missing - thin)} have no "
                    "threshold but are not suppressed"
                )
            if thin >= set(RATIO_ORDER):
                year_cells[cell.key] = {"unavailable": why}
                continue
            year_cells[cell.key] = [
                None if k in thin else ratio[k] for k in RATIO_ORDER
            ]
            if why is not None:
                suppressed[str(target)][cell.key] = why
        if year_cells[BASELINE.key] != [1.0] * len(RATIO_ORDER):
            raise RuntimeError(f"{target}: baseline ratio is not exactly 1")
        grid[str(target)] = year_cells
        diagnostics[str(target)] = year_diagnostics
        full.clear()
        available = sum(isinstance(v, list) for v in year_cells.values())
        print(
            f"{target}: {available} of {len(cells)} cells available "
            f"({time.time() - started:.0f}s)",
            flush=True,
        )

    # BLS's posted FCSUti index in place of the composite, baseline only.
    bls_index = pd.Series(
        {year: float(level) for year, level in BLS_FCSUTI_INDEX.items()}
    )
    bls_cpi = {sid: bls_index for sid in cpi}
    bls_grid = Grid(raw, bls_cpi)
    price_index_diagnostic = {}
    for target in TARGETS:
        base = full.estimate(target, BASELINE)
        posted = bls_grid.estimate(target, BASELINE)
        price_index_diagnostic[str(target)] = ratios(posted, base)
        full.clear()
        bls_grid.clear()

    standard_errors = {str(target): {} for target in TARGETS}
    no_standard_error = {str(target): {} for target in TARGETS}
    if not args.skip_standard_errors:
        # Draws for each value that ships, and why a value lost one.
        draws = {
            (str(target), key): {
                name: []
                for name, value in zip(RATIO_ORDER, entry)
                if value is not None
            }
            for target in TARGETS
            for key, entry in grid[str(target)].items()
            if isinstance(entry, list)
        }
        lost: dict[tuple, dict[str, str]] = {}
        for replicate in range(len(REPLICATE_WEIGHTS)):
            replicate_grid = Grid(raw, cpi, replicate)
            for target in TARGETS:
                base = replicate_grid.estimate(target, BASELINE)
                if (
                    base is None
                    or base.unavailable
                    or None in base.thresholds.values()
                ):
                    raise RuntimeError(
                        f"{target}: replicate {replicate + 1} baseline "
                        "lacks a threshold"
                    )
                for cell in cells:
                    key = (str(target), cell.key)
                    if key not in draws:
                        continue
                    gone = lost.get(key, {})
                    if len(gone) == len(draws[key]):
                        continue
                    result = replicate_grid.estimate(target, cell)
                    if result is None or result.unavailable:
                        why = result.unavailable if result else "window"
                        values = {}
                    else:
                        values = ratios(result, base)
                    for name, collected in draws[key].items():
                        if name in gone:
                            continue
                        if values.get(name) is None:
                            if values:
                                why = (
                                    f"no {name} units in the range it uses"
                                    if name != POOLED
                                    else "a tenure group in the band has "
                                    "no units in its own range"
                                )
                            gone[name] = f"replicate {replicate + 1}: {why}"
                        else:
                            collected.append(values[name])
                    if gone:
                        lost[key] = gone
                replicate_grid.clear()
            print(
                f"Replicate {replicate + 1}/{len(REPLICATE_WEIGHTS)} "
                f"({time.time() - started:.0f}s)",
                flush=True,
            )
        lost_values = 0
        # Each value stops collecting at its first lost draw, so this counts
        # values, not draws.
        for (target, key), collected in draws.items():
            entry = dict(zip(RATIO_ORDER, grid[target][key]))
            gone = lost.get((target, key), {})
            if gone:
                # No ratio ships without its standard error.
                lost_values += len(gone)
                for name in gone:
                    entry[name] = None
                reason = no_standard_error_reason(gone)
                if all(value is None for value in entry.values()):
                    grid[target][key] = {
                        "unavailable": "; ".join(
                            filter(None, [suppressed[target].get(key), reason])
                        )
                    }
                    suppressed[target].pop(key, None)
                    continue
                grid[target][key] = [entry[name] for name in RATIO_ORDER]
                no_standard_error[target][key] = {
                    name: gone[name] for name in RATIO_ORDER if name in gone
                }
                suppressed[target][key] = "; ".join(
                    filter(None, [suppressed[target].get(key), reason])
                )
            standard_errors[target][key] = [
                None
                if entry[name] is None
                else math.sqrt(
                    replicate_variance(
                        entry[name], collected[name], STANDARD_BRR
                    )
                )
                for name in RATIO_ORDER
            ]
        print(f"{lost_values} values lost a replicate draw", flush=True)

    # Single-choice records, built after the standard errors so a cell a
    # replicate failure made unavailable reads that way here too.
    single = {}
    for cell in single_choice_cells():
        years = {}
        for target in map(str, TARGETS):
            entry = grid[target][cell.key]
            if isinstance(entry, dict):
                years[target] = {"unavailable": entry["unavailable"]}
                continue
            record = {
                "ratios": dict(zip(RATIO_ORDER, entry)),
                "band_rows": diagnostics[target][cell.key][0],
                "group_rows": dict(
                    zip(TENURES, diagnostics[target][cell.key][1:])
                ),
            }
            se = standard_errors[target].get(cell.key)
            if se is not None:
                record["standard_errors"] = dict(zip(RATIO_ORDER, se))
            if cell.key in suppressed[target]:
                record["suppressed"] = suppressed[target][cell.key]
            if cell.key in no_standard_error[target]:
                record["no_standard_error"] = no_standard_error[target][
                    cell.key
                ]
            years[target] = record
        single[cell.key] = {
            "changed": cell.changed[0],
            "option": getattr(cell, cell.changed[0]),
            "years": years,
        }

    if code_state()[:2] != (git_head, code_sha256):
        raise RuntimeError(
            "The hashed code or HEAD changed during the run; rebuild"
        )
    for bundle, record in bundles.items():
        target = cached[bundle][0]
        if (cache_dir / bundle).resolve() != target or sha256(
            target
        ) != record["sha256"]:
            raise RuntimeError(f"CE bundle {bundle} changed during the run")
    if committed and (gaps := module_coverage_gaps()):
        raise RuntimeError(
            "The committed receipt needs the builder to load exactly its "
            "hashed code: " + ", ".join(gaps)
        )
    if not committed and is_receipt(output_dir, output_name):
        raise RuntimeError(
            f"{output} names the committed receipt now; give another --output"
        )
    document = {
        "schema_version": 1,
        "generated_by": "scripts/build_ce_choice_ratios.py",
        "generated_on": as_of,
        "git_head": git_head,
        "classification": "research_sensitivity_ratios",
        "method": (
            "Each cell's ratio is the out-of-pocket CE replication's "
            "threshold under that cell's options over its threshold under "
            "the baseline options, for the same threshold year and tenure; "
            "the pooled ratio does the same for the band-weighted mean of "
            "the three tenure thresholds. A consumer multiplies BLS's "
            "published threshold by the ratio, so the baseline cell, whose "
            "ratio is exactly 1, reproduces BLS."
        ),
        "code_sha256": code_sha256,
        "runtime": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "pandas": pd.__version__,
        },
        "cpi_input": {
            "path": "spm_calculator/data/bls/cpi_annual.json",
            "sha256": cpi_sha256,
        },
        "archived_receipt": {
            "path": "spm_calculator/data/current/ce_replication_2019_2025.json",
            "sha256": archived_sha256,
        },
        "published_thresholds_input": {
            "path": "spm_calculator/data/bls/threshold_series.json",
            "sha256": series_sha256,
        },
        "source_bundles": bundles,
        "source_quarters": members,
        "targets": list(TARGETS),
        "choices": [
            {
                "key": choice.key,
                "label": choice.label,
                "default": choice.default,
                "options": [
                    {"value": option.value, "label": option.label}
                    for option in choice.options
                ],
            }
            for choice in CHOICES
        ],
        "key_order": [choice.key for choice in CHOICES],
        "ratio_order": list(RATIO_ORDER),
        "diagnostic_order": ["band_rows", *TENURES],
        "baseline_key": BASELINE.key,
        "baseline": baseline_record,
        "cells": grid,
        "cell_diagnostics": diagnostics,
        "cell_standard_errors": standard_errors,
        "min_group_rows": MIN_GROUP_ROWS,
        "suppressed": suppressed,
        "no_standard_error": no_standard_error,
        "single_choice": single,
        "price_index_diagnostic": {
            "note": "Baseline thresholds deflated by BLS's posted FCSUti CPI-U (spm_calculator.ce_decomposition.BLS_FCSUTI_INDEX) over the baseline deflated by the replication's composite; not a grid option",
            "ratios": price_index_diagnostic,
        },
        "limitations": LIMITATIONS,
        "module": ce_choices.__name__,
        "runtime_seconds": round(time.time() - started),
    }
    text = json.dumps(document, indent=1, sort_keys=True, allow_nan=False)
    text += "\n"
    write_in(output_dir, output_name, text)
    os.close(output_dir)
    print(
        f"Saved {output} sha256="
        f"{hashlib.sha256(text.encode()).hexdigest()} "
        f"in {time.time() - started:.0f}s",
        flush=True,
    )


if __name__ == "__main__":
    main()
