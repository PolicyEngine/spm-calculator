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
hash. So that every module compiles from the source it hashes, the script
restarts itself under ``python -B`` with an empty bytecode cache before it
loads any, and only a run that reads no bytecode, and that loaded no hashed
module before the builder hashed it, writes the receipt. These
guards catch honest mistakes, not a process that edits files and restores
them during the run.

Run: uv run --no-sync python scripts/build_ce_choice_ratios.py
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import hashlib
import json
import math
import os
import platform
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import warnings
import zipfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

#: Holds the empty bytecode cache a run made when it restarted itself, for
#: the restarted run to check and remove.
FRESH_BYTECODE_CACHE = "SPM_CALCULATOR_CE_CHOICE_RATIOS_PYCACHE"


def reads_no_bytecode() -> bool:
    """Whether every module imported from now on compiles its source.

    Python runs a module's cached bytecode when the cache records the
    source's size and modification second, so an edit that keeps both
    leaves bytecode that runs in place of the hashed source. With writing
    off and an empty cache directory, Python has no bytecode to read.
    """
    if not sys.dont_write_bytecode or sys.pycache_prefix is None:
        return False
    try:
        return not os.listdir(sys.pycache_prefix)
    except OSError:
        return False


def remove_empty_directory(path: str) -> None:
    """Remove the directory ``path`` if it exists and is empty."""
    with contextlib.suppress(OSError):
        os.rmdir(path)


#: The interpreter's short options, as CPython's getopt reads them: those in
#: the second string take a value, the rest of the option or the next word.
PLAIN_FLAGS, VALUE_FLAGS = "bBdEhiIOPqRsStuvVx?", "cmWX"


def started_as_this_script() -> bool:
    """Whether the interpreter's command line runs this file, with its args.

    Only then does rerunning that command line rerun the builder alone. A
    host that runs the builder as ``__main__``, such as ``runpy`` or
    IPython's ``%run``, has a command line of its own, which would rerun
    the host. The interpreter's options are read left to right, as
    CPython's getopt reads them; a command line read any other way counts
    as a host's.
    """
    words, at, module = sys.orig_argv[1:], 0, None
    while at < len(words) and module is None:
        word = words[at]
        if word == "--":
            at += 1
            break
        if not word.startswith("-") or word == "-":
            break
        at += 1
        if word.startswith("--"):
            # The other long options print help and exit.
            if word != "--check-hash-based-pycs" or at == len(words):
                return False
            at += 1
            continue
        for place, flag in enumerate(word[1:], start=2):
            if flag not in PLAIN_FLAGS + VALUE_FLAGS:
                return False
            if flag in VALUE_FLAGS:
                value = word[place:]
                if not value:
                    if at == len(words):
                        return False
                    value, at = words[at], at + 1
                if flag == "c":
                    return False
                if flag == "m":
                    # -m ends the interpreter's options.
                    module = value
                break
    spec = globals().get("__spec__")
    if module is not None:
        if spec is None or module != spec.name:
            return False
    else:
        if spec is not None or at == len(words) or words[at] == "-":
            return False
        try:
            if not os.path.samefile(words[at], __file__):
                return False
        except OSError:
            return False
        at += 1
    return words[at:] == sys.argv[1:]


def restart_without_bytecode() -> str | None:
    """Rerun this script under ``python -B -X pycache_prefix=<empty dir>``.

    Run before any repository module loads; a run that already reads no
    bytecode goes on as it is. The restarted run stops, instead of
    restarting again, if Python could still read bytecode; otherwise it
    goes on and returns the directory, for startup to remove once it has
    checked it (an exit before then removes it too). A run that its
    command line did not start, such as one inside another program, goes
    on as it is too, and only a run that reads no bytecode writes the
    receipt.
    """
    made = os.environ.pop(FRESH_BYTECODE_CACHE, None)
    if made is not None and made == sys.pycache_prefix:
        atexit.register(remove_empty_directory, made)
    if reads_no_bytecode():
        return made if made == sys.pycache_prefix else None
    if made is not None:
        raise SystemExit(
            "The builder restarted without cached bytecode, but Python can "
            "still read some; run it under python -B with an empty "
            "PYTHONPYCACHEPREFIX"
        )
    if not started_as_this_script():
        return None
    prefix = tempfile.mkdtemp(prefix="build_ce_choice_ratios-pycache-")
    os.environ[FRESH_BYTECODE_CACHE] = prefix
    # The first -X pycache_prefix given wins, so this one overrides any
    # the run was started with, and the PYTHONPYCACHEPREFIX variable.
    os.execv(
        sys.executable,
        [
            sys.executable,
            "-B",
            "-X",
            f"pycache_prefix={prefix}",
            *sys.orig_argv[1:],
        ],
    )


RESTART_CACHE = restart_without_bytecode() if __name__ == "__main__" else None
# Read before any module loads, numpy and pandas included, so the hashes
# describe the code that runs, and so a run that might read cached bytecode
# in place of that code cannot write the receipt.
STARTUP_READS_NO_BYTECODE = reads_no_bytecode()
if RESTART_CACHE is not None:
    # Checked and empty: -B keeps Python from writing there, and a missing
    # cache holds no bytecode either, so removing it before the imports
    # leaves nothing behind even if a signal ends the run during them.
    remove_empty_directory(RESTART_CACHE)
    atexit.unregister(remove_empty_directory)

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


# A hashed module a program loaded before the builder may hold other code
# than the file hashed now, from bytecode or from before the checkout
# changed, so it stops the receipt.
STARTUP_PRELOADED = sorted(
    loaded_repository_modules()
    & (set(CODE_PATHS) - {"scripts/build_ce_choice_ratios.py"})
)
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


#: The most symbolic links :func:`places` follows in one chain of names,
#: Linux's limit for a lookup.
MAX_LINKS = 40


def name_key(name: str) -> str:
    """``name`` with case and Unicode normalization folded.

    Case-insensitive file systems ignore case, and APFS ignores Unicode
    normalization, so one entry answers to every spelling with this key;
    the key folds both on every file system.
    """
    return unicodedata.normalize(
        "NFD", unicodedata.normalize("NFD", name).casefold()
    )


def directory_place(path: str, directory: int | None) -> tuple:
    """The directory ``path`` names, relative to the open ``directory``.

    An existing directory counts by its identity; a missing one by its
    nearest existing ancestor's and the keys of the names below it.
    """
    below: list[str] = []
    while True:
        try:
            info = os.stat(path or ".", dir_fd=directory)
        except OSError:
            parent, part = os.path.split(path)
            if parent == path:
                return (path, *below)
            below.insert(0, name_key(part))
            path = parent
        else:
            return (info.st_dev, info.st_ino, *below)


def places(name: str, directory: int | None = None) -> set[tuple]:
    """Each entry ``name`` leads through, following symbolic links.

    An entry counts by its directory and its name's key, whether or not it
    exists, and by its own identity when it does, so another spelling, a
    hard link or a symbolic link, even a dangling one, shares a place with
    the entry it leads to. It follows up to ``MAX_LINKS`` links in the
    chain of names, recording the name the last of them leads to, and
    joins each relative target to the path so far. Unlike the kernel, it
    does not count links inside the directories on the way toward the
    limit, and a chain whose joined path outgrows the system's path limit
    stops early; the receipt's own path holds neither. ``name`` is
    relative to the open ``directory``, or to the working directory when
    that is None.
    """
    found = set()
    path = name
    for _ in range(MAX_LINKS + 1):
        head, tail = os.path.split(path)
        found.add(("name", *directory_place(head, directory), name_key(tail)))
        try:
            info = os.lstat(path, dir_fd=directory)
            found.add(("entry", info.st_dev, info.st_ino))
            if not stat.S_ISLNK(info.st_mode):
                break
            path = os.path.join(head, os.readlink(path, dir_fd=directory))
        except OSError:
            break
    return found


def is_receipt(
    directory: int, name: str, receipt_dir: int, path: Path
) -> bool:
    """Whether ``name`` in the open ``directory``, which ``path`` names,
    names the receipt.

    Case- and normalization-insensitive file systems, hard links and
    symbolic links give the receipt's entry other names. ``name`` names
    the receipt when it leads through a place the receipt's name leads
    through, even if the file there does not exist yet: a link to a
    receipt not yet built, or a dangling link at the receipt's path that
    leads to ``name``. Each side is looked up two ways, through the
    directory opened for it, which the write goes through, and by its path
    as that resolves now, and a match either way counts. A link can still
    redirect the receipt's path between this check and replacement.
    """
    output = places(name, directory) | places(str(path))
    receipt = places(OUTPUT.name, receipt_dir) | places(str(OUTPUT))
    return not output.isdisjoint(receipt)


def open_directory(path: Path, held: contextlib.ExitStack) -> int:
    """Open the directory ``path`` names, to close when ``held`` closes."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    held.callback(os.close, descriptor)
    return descriptor


def write_in(
    directory: int,
    name: str,
    text: str,
    *,
    before_replace: Callable[[], None] | None = None,
) -> None:
    """Write ``text`` to ``name`` in the open ``directory``.

    The text goes to a new file, created exclusively there with the usual
    permissions (0644 under the default umask) and renamed over ``name``:
    a link at either name cannot carry the write elsewhere, and a failure
    leaves nothing behind. Every step names its file relative to the open
    directory and none uses the working directory, so a link made later
    or a rename of the directory cannot move the write, and a working
    directory the builder cannot read does not stop it.
    """
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    for _ in range(100):
        # Eight characters, as mkstemp uses, so the staging name is no
        # longer than mkstemp's would be.
        staging = f".{name}.{os.urandom(4).hex()}.tmp"
        try:
            descriptor = os.open(staging, flags, 0o666, dir_fd=directory)
        except FileExistsError:
            continue
        break
    else:
        raise FileExistsError(f"No free staging name for {name}")
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
        if before_replace is not None:
            before_replace()
        # os.replace takes these though os.supports_dir_fd lists only
        # os.rename, the name CPython files renameat under.
        os.replace(staging, name, src_dir_fd=directory, dst_dir_fd=directory)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(staging, dir_fd=directory)
        raise


def cached_bundle_name(bundle_year: int) -> str:
    """The cache file name ``load_ce_quarter`` opens for a bundle year."""
    return f"intrvw{bundle_year % 100:02d}.zip"


def bundle_years(year: int, quarter: int) -> tuple[int, ...]:
    """The bundle years ``load_ce_quarter`` tries for a quarter, in order.

    A first quarter ships in the previous year's bundle, with the year's
    own bundle's overlap file as a fallback.
    """
    return (year - 1, year) if quarter == 1 else (year,)


def file_identity(path) -> tuple[int, int] | None:
    """The device and inode of the file ``path`` leads to, or None."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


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
    output.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as held:
        # Open the destination's directory, made if needed, and the
        # receipt's now, before any check, and make every later check and
        # the write through these handles, so a link made or changed later
        # cannot move the write.
        receipt_dir = open_directory(OUTPUT.parent, held)
        if args.output is None:
            # One open, so a link changed between two opens cannot make
            # the default destination look like another file.
            output_dir, committed = receipt_dir, True
        else:
            output_dir = open_directory(output.parent, held)
            committed = is_receipt(
                output_dir, output.name, receipt_dir, output
            )
        if args.skip_standard_errors and committed:
            parser.error(
                "--skip-standard-errors writes a diagnostic grid; give an "
                "--output other than the committed receipt"
            )
        if committed:
            # Another name for the receipt names it too; write the receipt
            # itself.
            build_grid(
                args, OUTPUT, receipt_dir, OUTPUT.name, committed, receipt_dir
            )
        else:
            build_grid(
                args, output, output_dir, output.name, committed, receipt_dir
            )


def build_grid(
    args: argparse.Namespace,
    output: Path,
    output_dir: int,
    output_name: str,
    committed: bool,
    receipt_dir: int,
) -> None:
    """Build the grid and write it to ``output_name`` in ``output_dir``.

    ``output`` is the path the run reports; ``committed`` says whether it
    writes the receipt, which lives in the open ``receipt_dir``.
    """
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
        if not STARTUP_READS_NO_BYTECODE:
            raise RuntimeError(
                "The committed receipt needs every module compiled from its "
                "source; run python scripts/build_ce_choice_ratios.py"
            )
        if STARTUP_PRELOADED:
            raise RuntimeError(
                "The committed receipt needs the builder to load its hashed "
                "modules after hashing them, but these loaded first: "
                + ", ".join(STARTUP_PRELOADED)
                + "; run python scripts/build_ce_choice_ratios.py"
            )

    # Hash every bundle the loader can open before any quarter is parsed,
    # so the digests describe the bytes the parse reads, and note the file
    # each cache name names then, through any link. The names are the ones
    # the loader opens, so on a case-insensitive file system an entry
    # spelled in another case counts as the file the loader reads through
    # it. A quarter must come from the file its bundle's cache name named
    # at the start, so a link made or changed later stops the build, and
    # the receipt names bundles by cache name.
    cache_dir = args.cache_dir.resolve()
    cached = {}
    for bundle_year in sorted(
        {
            year
            for quarter in coverage_quarters()
            for year in bundle_years(*quarter)
        }
    ):
        bundle = cached_bundle_name(bundle_year)
        target = (cache_dir / bundle).resolve()
        if target.is_file():
            cached[bundle] = (target, file_identity(target), sha256(target))
    raw, bundles, members = {}, {}, {}
    keep = set(KEEP) | set(REPLICATE_WEIGHTS)
    for quarter in coverage_quarters():
        frame = load_ce_quarter(
            *quarter, cache_dir=cache_dir, allow_download=False
        )
        source = frame.attrs["source"]
        bundle = cached_bundle_name(source["bundle_year"])
        target, identity, digest = cached.get(bundle, (None, None, None))
        if (
            identity is None
            or file_identity(source["bundle_path"]) != identity
        ):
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
        target, identity, _ = cached[bundle]
        if (
            file_identity(cache_dir / bundle) != identity
            or sha256(target) != record["sha256"]
        ):
            raise RuntimeError(f"CE bundle {bundle} changed during the run")
    if committed and (gaps := module_coverage_gaps()):
        raise RuntimeError(
            "The committed receipt needs the builder to load exactly its "
            "hashed code: " + ", ".join(gaps)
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

    def check_destination() -> None:
        if is_receipt(output_dir, output_name, receipt_dir, output):
            raise RuntimeError(
                f"{output} names the committed receipt now; give another --output"
            )

    # output names the entry this replaces: the receipt itself when
    # --output gave another name for it, such as a hard link, which keeps
    # its old bytes.
    write_in(
        output_dir,
        output_name,
        text,
        before_replace=None if committed else check_destination,
    )
    print(
        f"Saved {output} sha256="
        f"{hashlib.sha256(text.encode()).hexdigest()} "
        f"in {time.time() - started:.0f}s",
        flush=True,
    )


if __name__ == "__main__":
    main()
