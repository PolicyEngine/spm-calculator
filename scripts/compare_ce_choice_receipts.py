"""Compare CE choice ratio receipts, ignoring their date and elapsed time."""

import argparse
import json
from itertools import zip_longest
from pathlib import Path

IGNORED_FIELDS = {"generated_on", "runtime_seconds"}
MISSING = object()


def differences(left, right, path="$"):
    if type(left) is not type(right):
        yield path, left, right
    elif isinstance(left, dict):
        keys = left.keys() | right.keys()
        if path == "$":
            keys -= IGNORED_FIELDS
        for key in sorted(keys):
            yield from differences(
                left.get(key, MISSING),
                right.get(key, MISSING),
                f"{path}[{json.dumps(key)}]",
            )
    elif isinstance(left, list):
        for i, (first, second) in enumerate(
            zip_longest(left, right, fillvalue=MISSING)
        ):
            yield from differences(first, second, f"{path}[{i}]")
    elif left != right:
        yield path, left, right


def describe(value):
    if value is MISSING:
        return "<missing>"
    if isinstance(value, dict):
        return "<object>"
    if isinstance(value, list):
        return "<array>"
    return json.dumps(value)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path, metavar="A.json")
    parser.add_argument("second", type=Path, metavar="B.json")
    args = parser.parse_args()

    left = json.loads(args.first.read_text(encoding="utf-8"))
    right = json.loads(args.second.read_text(encoding="utf-8"))
    status = 0
    for path, first, second in differences(left, right):
        print(f"{path}: A={describe(first)} B={describe(second)}")
        status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
