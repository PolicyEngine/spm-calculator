"""BLS threshold workbook column labels, footnote markers included.

On 2026-09-24 BLS added footnote 5 to the 2025 column of its rolling
``spm_thresholds.xlsx``, so the header reads ``2025 5``. The parser read
that as a year and crashed, and the weekly drift check reported the crash
as drift (issue #48).
"""

import openpyxl
import pytest

from scripts.build_threshold_series import (
    MEASURES,
    TENURES,
    column_label,
    parse_workbook,
)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        (2018, "2018"),
        (2018.0, "2018"),
        ("2024", "2024"),
        ("2025 5", "2025"),
        (" 2025  5 ", "2025"),
        ("2019 Published", "2019 Published"),
        ("2019 Revised", "2019 Revised"),
        ("2019 Revised 4", "2019 Revised"),
    ],
)
def test_column_label_drops_a_trailing_footnote_number(label, expected):
    assert column_label(label) == expected


@pytest.mark.parametrize(
    "label",
    [
        "2025a",
        "2025-5",
        "2025 123",
        "2025 Preliminary",
        "25",
        "Total",
        2018.5,
        "2024 Revised",
        "2024 Revised 4",
        "2020 Published",
        "\uff12\uff10\uff12\uff15 5",
        "2025 \uff15",
    ],
)
def test_column_label_rejects_any_other_header(label):
    with pytest.raises(ValueError, match="unexpected workbook column label"):
        column_label(label)


def _workbook(path, labels):
    """Write a one-sheet workbook laid out like BLS's, with known values."""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Housing Tenure and Data Type", *labels])
    for tenure_index, tenure in enumerate(TENURES):
        for measure_index, measure in enumerate(MEASURES):
            sheet.append(
                [
                    f"{tenure} {measure}",
                    *[
                        1000 * (tenure_index + 1) + 10 * measure_index + column
                        for column in range(len(labels))
                    ],
                ]
            )
    workbook.save(path)
    return path


def test_parse_workbook_reads_a_footnoted_2025_column(tmp_path):
    path = _workbook(
        tmp_path / "thresholds.xlsx",
        ["2018", "2019 Published", "2019 Revised", "2024", "2025 5"],
    )

    published, revised = parse_workbook(path)

    assert set(published) == {"2018", "2019"}
    assert set(revised) == {"2019", "2024", "2025"}
    assert published["2019"]["renter"]["threshold"] == 3001
    assert revised["2019"]["renter"]["threshold"] == 3002
    assert revised["2025"]["renter"]["threshold"] == 3004
    assert revised["2025"]["owner_with_mortgage"]["standard_error"] == 1014


def test_parse_workbook_fails_loudly_on_an_unknown_column(tmp_path):
    path = _workbook(
        tmp_path / "thresholds.xlsx", ["2024", "2025 Preliminary"]
    )

    with pytest.raises(
        ValueError,
        match="unexpected workbook column label: '2025 Preliminary'",
    ):
        parse_workbook(path)


@pytest.mark.parametrize(
    "labels",
    [
        ["2024", "2025 5", "2025"],
        ["2025", "2025 5"],
        ["2018", "2019", "2019 Revised"],
        ["2019 Published", "2019 Revised", "2019 Revised 4"],
    ],
)
def test_parse_workbook_rejects_two_columns_for_one_year(tmp_path, labels):
    """A stale column beside a changed one must not hide the change."""
    path = _workbook(tmp_path / "thresholds.xlsx", labels)

    with pytest.raises(ValueError, match="both hold the revised"):
        parse_workbook(path)


def test_parse_workbook_rejects_a_year_in_non_ascii_digits(tmp_path):
    """Fullwidth digits would read as 2025 in the drift checker's int()."""
    path = _workbook(
        tmp_path / "thresholds.xlsx", ["2025 5", "\uff12\uff10\uff12\uff15 5"]
    )

    with pytest.raises(ValueError, match="unexpected workbook column label"):
        parse_workbook(path)


def test_a_plain_2019_column_alone_is_the_revised_series(tmp_path):
    path = _workbook(tmp_path / "thresholds.xlsx", ["2018", "2019", "2020"])

    published, revised = parse_workbook(path)

    assert set(published) == {"2018"}
    assert set(revised) == {"2019", "2020"}
    assert revised["2019"]["renter"]["threshold"] == 3001
