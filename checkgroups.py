#!/usr/bin/python

import sys

# ============================================================
# PYTHON VERSION CHECK
# ============================================================

if sys.version_info < (3, 7):
    print(
        "ERROR: Python 3.7 or later is required. "
        "Detected Python {}.{}.{}".format(
            sys.version_info.major,
            sys.version_info.minor,
            sys.version_info.micro
        ),
        file=sys.stderr
    )
    sys.exit(1)


import argparse
import csv
import io
import os
import subprocess


# ============================================================
# CONFIGURATION
# ============================================================

# Input CSV columns (zero-based)
INPUT_GROUP_ID_COLUMN = 0
INPUT_GROUP_NAME_COLUMN = 1

# listgroupsandmembers.py output columns (zero-based)
OUTPUT_GROUP_ID_COLUMN = 0
OUTPUT_GROUP_NAME_COLUMN = 1

PROGRESS_BAR_WIDTH = 30


# ============================================================
# LOAD EXPECTED GROUPS
# ============================================================

def load_expected_groups(filename):

    groups = {}
    total_rows = 0
    skipped_rows = 0

    with open(filename, newline="", encoding="utf-8-sig") as f:

        reader = csv.reader(f)

        # Skip header
        next(reader, None)

        for row in reader:

            total_rows += 1

            if len(row) <= max(
                INPUT_GROUP_ID_COLUMN,
                INPUT_GROUP_NAME_COLUMN
            ):
                skipped_rows += 1
                continue

            group_id = row[INPUT_GROUP_ID_COLUMN].strip()
            group_name = row[INPUT_GROUP_NAME_COLUMN].strip()

            if not group_id:
                skipped_rows += 1
                continue

            if group_id in groups and groups[group_id] != group_name:
                raise ValueError(
                    "Conflicting names for group ID '{}': "
                    "'{}' and '{}'".format(
                        group_id, groups[group_id], group_name
                    )
                )

            groups[group_id] = group_name

    return groups, total_rows, skipped_rows


# ============================================================
# RETRIEVE EXISTING VIYA GROUPS
# ============================================================

def get_existing_groups():

    command = [
        sys.executable,
        "./listgroupsandmembers.py"
    ]

    print()
    print("Retrieving existing Viya groups...", flush=True)

    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True
    )

    if result.returncode != 0:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Command failed"
        )

    groups = {}

    reader = csv.reader(io.StringIO(result.stdout))

    # Skip output header
    next(reader, None)

    for row in reader:

        if len(row) <= max(
            OUTPUT_GROUP_ID_COLUMN,
            OUTPUT_GROUP_NAME_COLUMN
        ):
            continue

        group_id = row[OUTPUT_GROUP_ID_COLUMN].strip()
        group_name = row[OUTPUT_GROUP_NAME_COLUMN].strip()

        if not group_id:
            continue

        # Multiple rows may exist for the same group
        # because each row can represent a membership.

        if group_id in groups and groups[group_id] != group_name:
            raise ValueError(
                "Inconsistent names returned for group ID '{}': "
                "'{}' and '{}'".format(
                    group_id, groups[group_id], group_name
                )
            )

        groups[group_id] = group_name

    return groups


# ============================================================
# PROGRESS INDICATOR
# ============================================================

def show_progress(completed, total, group_id, status):

    percentage = (completed / total * 100) if total else 100

    filled = (
        int(PROGRESS_BAR_WIDTH * completed / total)
        if total else PROGRESS_BAR_WIDTH
    )

    progress_bar = (
        "#" * filled +
        "-" * (PROGRESS_BAR_WIDTH - filled)
    )

    print(
        "[{}] {:6.2f}% ({}/{})  {} : {}".format(
            progress_bar,
            percentage,
            completed,
            total,
            status,
            group_id
        ),
        flush=True
    )


# ============================================================
# MAIN
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description="Validate Viya group IDs and names"
    )

    parser.add_argument(
        "-f", "--file",
        required=True,
        help="Input CSV containing expected group IDs and names"
    )

    args = parser.parse_args()

    if not os.path.isfile(args.file):
        print("ERROR: Input file not found:", args.file)
        sys.exit(1)

    print()
    print("=" * 72)
    print("VIYA GROUP ID AND NAME CHECK")
    print("=" * 72)

    try:
        expected_groups, total_rows, skipped = load_expected_groups(
            args.file
        )

    except (OSError, ValueError, csv.Error) as error:
        print("ERROR:", error)
        sys.exit(2)

    print()
    print("Input file              :", args.file)
    print("Input rows              :", total_rows)
    print("Skipped rows            :", skipped)
    print("Unique expected groups  :", len(expected_groups))

    try:
        actual_groups = get_existing_groups()

    except (OSError, RuntimeError, ValueError, csv.Error) as error:
        print("ERROR retrieving Viya groups:", error)
        sys.exit(2)

    print("Existing Viya groups    :", len(actual_groups))

    print()
    print("-" * 72)
    print("CHECKING GROUP IDS AND NAMES")
    print("-" * 72)

    checked = 0
    matched = 0

    missing_groups = []
    name_mismatches = []

    total_groups = len(expected_groups)

    for group_id, expected_name in expected_groups.items():

        checked += 1

        if group_id not in actual_groups:

            missing_groups.append(
                (group_id, expected_name)
            )

            status = "MISSING"

        else:

            actual_name = actual_groups[group_id]

            if expected_name == actual_name:

                matched += 1
                status = "OK"

            else:

                name_mismatches.append(
                    (group_id, expected_name, actual_name)
                )

                status = "NAME MISMATCH"

        show_progress(
            checked,
            total_groups,
            group_id,
            status
        )

    # ========================================================
    # SUMMARY
    # ========================================================

    print()
    print("=" * 72)
    print("VIYA GROUP VALIDATION | SUMMARY")
    print("=" * 72)

    print()
    print("Expected groups         :", total_groups)
    print("Groups checked          :", checked)
    print("Groups matched          :", matched)
    print("Missing group IDs       :", len(missing_groups))
    print("Group name mismatches   :", len(name_mismatches))

    # ========================================================
    # MISSING GROUPS
    # ========================================================

    print()
    print("-" * 72)
    print("MISSING GROUP IDS")
    print("-" * 72)

    if missing_groups:

        print()
        print("{:<40} {}".format(
            "GROUP ID",
            "EXPECTED GROUP NAME"
        ))

        print("-" * 72)

        for group_id, expected_name in missing_groups:

            print("{:<40} {}".format(
                group_id,
                expected_name
            ))

    else:

        print()
        print("No missing group IDs found.")

    # ========================================================
    # NAME MISMATCHES
    # ========================================================

    print()
    print("-" * 72)
    print("GROUP NAME MISMATCHES")
    print("-" * 72)

    if name_mismatches:

        for group_id, expected_name, actual_name in name_mismatches:

            print()
            print("Group ID      :", group_id)
            print("Expected name :", expected_name)
            print("Actual name   :", actual_name)

    else:

        print()
        print("No group name mismatches found.")

    print()
    print("=" * 72)

    if missing_groups or name_mismatches:

        print(
            "RESULT: FAILED - Group configuration discrepancies detected"
        )
        sys.exit(1)

    else:

        print(
            "RESULT: PASSED - All expected group IDs and names confirmed"
        )
        sys.exit(0)


if __name__ == "__main__":
    main()#!/usr/bin/env python3

import sys

# ============================================================
# PYTHON VERSION CHECK
# ============================================================

if sys.version_info < (3, 7):
    print(
        "ERROR: Python 3.7 or later is required. "
        "Detected Python {}.{}.{}".format(
            sys.version_info.major,
            sys.version_info.minor,
            sys.version_info.micro
        ),
        file=sys.stderr
    )
    sys.exit(1)


import argparse
import csv
import io
import os
import subprocess


# ============================================================
# CONFIGURATION
# ============================================================

# Input CSV columns (zero-based)
INPUT_GROUP_ID_COLUMN = 0
INPUT_GROUP_NAME_COLUMN = 1

# listgroupsandmembers.py output columns (zero-based)
OUTPUT_GROUP_ID_COLUMN = 0
OUTPUT_GROUP_NAME_COLUMN = 1

PROGRESS_BAR_WIDTH = 30


# ============================================================
# LOAD EXPECTED GROUPS
# ============================================================

def load_expected_groups(filename):

    groups = {}
    total_rows = 0
    skipped_rows = 0

    with open(filename, newline="", encoding="utf-8-sig") as f:

        reader = csv.reader(f)

        # Skip header
        next(reader, None)

        for row in reader:

            total_rows += 1

            if len(row) <= max(
                INPUT_GROUP_ID_COLUMN,
                INPUT_GROUP_NAME_COLUMN
            ):
                skipped_rows += 1
                continue

            group_id = row[INPUT_GROUP_ID_COLUMN].strip()
            group_name = row[INPUT_GROUP_NAME_COLUMN].strip()

            if not group_id:
                skipped_rows += 1
                continue

            if group_id in groups and groups[group_id] != group_name:
                raise ValueError(
                    "Conflicting names for group ID '{}': "
                    "'{}' and '{}'".format(
                        group_id, groups[group_id], group_name
                    )
                )

            groups[group_id] = group_name

    return groups, total_rows, skipped_rows


# ============================================================
# RETRIEVE EXISTING VIYA GROUPS
# ============================================================

def get_existing_groups():

    command = [
        sys.executable,
        "./listgroupsandmembers.py"
    ]

    print()
    print("Retrieving existing Viya groups...", flush=True)

    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True
    )

    if result.returncode != 0:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Command failed"
        )

    groups = {}

    reader = csv.reader(io.StringIO(result.stdout))

    # Skip output header
    next(reader, None)

    for row in reader:

        if len(row) <= max(
            OUTPUT_GROUP_ID_COLUMN,
            OUTPUT_GROUP_NAME_COLUMN
        ):
            continue

        group_id = row[OUTPUT_GROUP_ID_COLUMN].strip()
        group_name = row[OUTPUT_GROUP_NAME_COLUMN].strip()

        if not group_id:
            continue

        # Multiple rows may exist for the same group
        # because each row can represent a membership.

        if group_id in groups and groups[group_id] != group_name:
            raise ValueError(
                "Inconsistent names returned for group ID '{}': "
                "'{}' and '{}'".format(
                    group_id, groups[group_id], group_name
                )
            )

        groups[group_id] = group_name

    return groups


# ============================================================
# PROGRESS INDICATOR
# ============================================================

def show_progress(completed, total, group_id, status):

    percentage = (completed / total * 100) if total else 100

    filled = (
        int(PROGRESS_BAR_WIDTH * completed / total)
        if total else PROGRESS_BAR_WIDTH
    )

    progress_bar = (
        "#" * filled +
        "-" * (PROGRESS_BAR_WIDTH - filled)
    )

    print(
        "[{}] {:6.2f}% ({}/{})  {} : {}".format(
            progress_bar,
            percentage,
            completed,
            total,
            status,
            group_id
        ),
        flush=True
    )


# ============================================================
# MAIN
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description="Validate Viya group IDs and names"
    )

    parser.add_argument(
        "-f", "--file",
        required=True,
        help="Input CSV containing expected group IDs and names"
    )

    args = parser.parse_args()

    if not os.path.isfile(args.file):
        print("ERROR: Input file not found:", args.file)
        sys.exit(1)

    print()
    print("=" * 72)
    print("VIYA GROUP ID AND NAME CHECK")
    print("=" * 72)

    try:
        expected_groups, total_rows, skipped = load_expected_groups(
            args.file
        )

    except (OSError, ValueError, csv.Error) as error:
        print("ERROR:", error)
        sys.exit(2)

    print()
    print("Input file              :", args.file)
    print("Input rows              :", total_rows)
    print("Skipped rows            :", skipped)
    print("Unique expected groups  :", len(expected_groups))

    try:
        actual_groups = get_existing_groups()

    except (OSError, RuntimeError, ValueError, csv.Error) as error:
        print("ERROR retrieving Viya groups:", error)
        sys.exit(2)

    print("Existing Viya groups    :", len(actual_groups))

    print()
    print("-" * 72)
    print("CHECKING GROUP IDS AND NAMES")
    print("-" * 72)

    checked = 0
    matched = 0

    missing_groups = []
    name_mismatches = []

    total_groups = len(expected_groups)

    for group_id, expected_name in expected_groups.items():

        checked += 1

        if group_id not in actual_groups:

            missing_groups.append(
                (group_id, expected_name)
            )

            status = "MISSING"

        else:

            actual_name = actual_groups[group_id]

            if expected_name == actual_name:

                matched += 1
                status = "OK"

            else:

                name_mismatches.append(
                    (group_id, expected_name, actual_name)
                )

                status = "NAME MISMATCH"

        show_progress(
            checked,
            total_groups,
            group_id,
            status
        )

    # ========================================================
    # SUMMARY
    # ========================================================

    print()
    print("=" * 72)
    print("VIYA GROUP VALIDATION | SUMMARY")
    print("=" * 72)

    print()
    print("Expected groups         :", total_groups)
    print("Groups checked          :", checked)
    print("Groups matched          :", matched)
    print("Missing group IDs       :", len(missing_groups))
    print("Group name mismatches   :", len(name_mismatches))

    # ========================================================
    # MISSING GROUPS
    # ========================================================

    print()
    print("-" * 72)
    print("MISSING GROUP IDS")
    print("-" * 72)

    if missing_groups:

        print()
        print("{:<40} {}".format(
            "GROUP ID",
            "EXPECTED GROUP NAME"
        ))

        print("-" * 72)

        for group_id, expected_name in missing_groups:

            print("{:<40} {}".format(
                group_id,
                expected_name
            ))

    else:

        print()
        print("No missing group IDs found.")

    # ========================================================
    # NAME MISMATCHES
    # ========================================================

    print()
    print("-" * 72)
    print("GROUP NAME MISMATCHES")
    print("-" * 72)

    if name_mismatches:

        for group_id, expected_name, actual_name in name_mismatches:

            print()
            print("Group ID      :", group_id)
            print("Expected name :", expected_name)
            print("Actual name   :", actual_name)

    else:

        print()
        print("No group name mismatches found.")

    print()
    print("=" * 72)

    if missing_groups or name_mismatches:

        print(
            "RESULT: FAILED - Group configuration discrepancies detected"
        )
        sys.exit(1)

    else:

        print(
            "RESULT: PASSED - All expected group IDs and names confirmed"
        )
        sys.exit(0)


if __name__ == "__main__":
    main()
