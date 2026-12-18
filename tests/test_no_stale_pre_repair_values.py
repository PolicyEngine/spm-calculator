"""Prevent superseded pre-repair benchmark values from returning."""

import re
import subprocess

BANNED_MARKERS = (
    "1." + "35%",
    "41," + "099.57",
    "34," + "250.70",
    "40," + "791.72",
    "-0.6%" + " to -2.4",
    "biased low" + " in 2022",
)

# Exact lines where a banned string is a current figure, not a pre-repair
# one. The embedded replication paper's table of sample steps reports a
# range of -1.35 to -0.20 percent for one step. Each exemption covers one
# line: a second copy fails test_each_allowed_line_appears_once.
ALLOWED_LINES = {
    ("web/public/paper/web/index.html", "<td>-1." + "35% to -0.20%</td>"),
}


def _marker_pattern(marker: str) -> str:
    escaped = re.escape(marker)
    if marker[0].isdigit():
        return rf"(^|[^0-9]){escaped}"
    return escaped


def _git_grep(*args: str) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", "grep", "-n", "-I", *args],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode in (0, 1), result.stderr
    return result


def _unexpected(stdout: str) -> list[str]:
    hits = []
    for line in stdout.splitlines():
        path, _, rest = line.partition(":")
        _, _, text = rest.partition(":")
        if (path, text.strip()) not in ALLOWED_LINES:
            hits.append(line)
    return hits


def test_tracked_repository_has_no_stale_pre_repair_markers():
    """Search every tracked text file, including generated artifacts."""
    found = {}
    for marker in BANNED_MARKERS:
        result = _git_grep("-E", "-e", _marker_pattern(marker), "--", ".")
        if unexpected := _unexpected(result.stdout):
            found[marker] = unexpected
    assert not found, "Found superseded markers:\n" + "\n".join(
        f"{marker!r}: {line}"
        for marker, lines in found.items()
        for line in lines
    )


def _line_texts(stdout: str) -> list[str]:
    return [
        line.partition(":")[2].partition(":")[2].strip()
        for line in stdout.splitlines()
    ]


def _copies(stdout: str, text: str) -> int:
    return _line_texts(stdout).count(text)


def test_each_allowed_line_appears_once():
    """Drop an exemption once its line is gone; never let it cover two."""
    for path, text in ALLOWED_LINES:
        result = _git_grep("-F", "-e", text, "--", path)
        copies = _copies(result.stdout, text)
        assert copies == 1, (
            f"{path} has {copies} copies of {text!r}; each entry in "
            "ALLOWED_LINES exempts exactly one"
        )


def test_copies_counts_every_matching_line():
    path, text = next(iter(ALLOWED_LINES))
    one = f"{path}:1319:{text}\n"
    assert _copies(one, text) == 1
    assert _copies(one + f"{path}:1326:  {text}\n", text) == 2
    assert _copies(f"{path}:1319:<td>-0.20%</td>\n", text) == 0


def test_unexpected_ignores_only_exact_allowed_lines():
    path, text = next(iter(ALLOWED_LINES))
    assert _unexpected(f"{path}:1319:{text}\n") == []
    assert _unexpected(f"{path}:1:<td>1.{35}% stale</td>\n") != []
    assert _unexpected(f"docs/other.md:4:{text}\n") != []
