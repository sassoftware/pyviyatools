#!/usr/bin/python

import sys

# Require Python 3.7 or later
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
import os
import subprocess
from collections import defaultdict


# ============================================================
# CSV COLUMN POSITIONS (ZERO-BASED)
# ============================================================

# Adjust these to match your input CSV.
GROUP_ID_COLUMN = 0
MEMBER_ID_COLUMN = 3

# listgroupsandmembers.py output:
# groupid,groupname,grouptype,groupproviderid,
# memberid,membername,membertype,memberproviderid
OUTPUT_MEMBER_ID_COLUMN = 4


def load_expected_members(filename):
    """
    Read expected group memberships using column positions.
    """

    groups = defaultdict(set)
    skipped = 0
    total = 0

    with open(filename, newline="", encoding="utf-8-sig") as f:

        reader = csv.reader(f)

        # Skip CSV header
        next(reader, None)

        for row in reader:

            total += 1

            if len(row) <= max(GROUP_ID_COLUMN, MEMBER_ID_COLUMN):
                skipped += 1
                continue

            group_id = row[GROUP_ID_COLUMN].strip()
            member_id = row[MEMBER_ID_COLUMN].strip()

            if not group_id or not member_id:
                skipped += 1
                continue

            groups[group_id].add(member_id)

    return groups, total, skipped


def get_group_members(group_id):
    """
    Execute listgroupsandmembers.py and retrieve member IDs
    using a fixed column position.
    """

    command = [
        sys.executable,
        "./listgroupsandmembers.py",
        "--id",
        group_id
    ]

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

    reader = csv.reader(result.stdout.splitlines())

    # Skip output header
    next(reader, None)

    members = set()

    for row in reader:

        if len(row) <= OUTPUT_MEMBER_ID_COLUMN:
            continue

        member_id = row[OUTPUT_MEMBER_ID_COLUMN].strip()

        if member_id:
            members.add(member_id)

    return members


def show_progress(completed, total, group_id, status,
                  matched_count, missing_count):
    """
    Display progress after each group check.
    """

    percentage = (completed / total * 100) if total else 100

    bar_width = 30
    filled = int(bar_width * completed / total) if total else bar_width

    progress_bar = (
        "#" * filled +
        "-" * (bar_width - filled)
    )

    print(
        "[{}] {:6.2f}% ({}/{})".format(
            progress_bar,
            percentage,
            completed,
            total
        ),
        flush=True
    )

    print("  Group   : {}".format(group_id))
    print("  Status  : {}".format(status))

    print(
        "  Running : {} confirmed, {} missing".format(
            matched_count,
            missing_count
        )
    )

    print("-" * 72)


def main():

    parser = argparse.ArgumentParser(
        description="Check expected Viya group memberships"
    )

    parser.add_argument(
        "-f", "--file",
        required=True,
        help="Input CSV containing expected group memberships"
    )

    args = parser.parse_args()

    if not os.path.isfile(args.file):
        print("ERROR: Input file not found:", args.file)
        sys.exit(1)

    print()
    print("=" * 72)
    print("VIYA GROUP MEMBERSHIP CHECK")
    print("=" * 72)

    try:
        groups, total_rows, skipped = load_expected_members(args.file)

    except (OSError, ValueError) as error:
        print("ERROR:", error)
        sys.exit(1)

    total_groups = len(groups)
    total_memberships = sum(len(m) for m in groups.values())

    print()
    print("Input file              :", args.file)
    print("Input rows              :", total_rows)
    print("Skipped rows            :", skipped)
    print("Unique groups           :", total_groups)
    print("Expected memberships    :", total_memberships)

    print()
    print("-" * 72)
    print("CHECKING GROUP MEMBERSHIPS")
    print("-" * 72)

    checked_groups = 0
    successful_groups = 0
    failed_groups = 0

    matched_memberships = 0
    missing_memberships = []
    lookup_errors = []

    for group_id, expected_members in groups.items():

        checked_groups += 1

        print(
            "\nChecking group [{}/{}]: {}".format(
                checked_groups,
                total_groups,
                group_id
            ),
            flush=True
        )

        try:
            actual_members = get_group_members(group_id)

        except (OSError, RuntimeError, ValueError) as error:

            failed_groups += 1
            lookup_errors.append((group_id, str(error)))

            show_progress(
                checked_groups,
                total_groups,
                group_id,
                "ERROR",
                matched_memberships,
                len(missing_memberships)
            )

            continue

        successful_groups += 1

        missing = expected_members - actual_members
        matched = expected_members & actual_members

        matched_memberships += len(matched)

        for member_id in sorted(missing):
            missing_memberships.append((group_id, member_id))

        status = "MISSING" if missing else "OK"

        show_progress(
            checked_groups,
            total_groups,
            group_id,
            status,
            matched_memberships,
            len(missing_memberships)
        )

    print()
    print("=" * 72)
    print("GROUP MEMBERSHIP CHECK | SUMMARY")
    print("=" * 72)

    print()
    print("Groups in input         :", total_groups)
    print("Groups checked          :", checked_groups)
    print("Successful lookups      :", successful_groups)
    print("Failed lookups          :", failed_groups)

    print()
    print("Expected memberships    :", total_memberships)
    print("Confirmed memberships   :", matched_memberships)
    print("Missing memberships     :", len(missing_memberships))

    print()
    print("-" * 72)
    print("MISSING GROUP MEMBERSHIPS")
    print("-" * 72)

    if missing_memberships:

        print()
        print("{:<40} {}".format("GROUP ID", "MISSING MEMBER ID"))
        print("-" * 72)

        for group_id, member_id in missing_memberships:

            print(
                "{:<40} {}".format(
                    group_id,
                    member_id
                )
            )

    else:
        print()
        print("No missing memberships found.")

    if lookup_errors:

        print()
        print("-" * 72)
        print("GROUP LOOKUP ERRORS")
        print("-" * 72)

        for group_id, error in lookup_errors:

            print()
            print("Group :", group_id)
            print("Error :", error)

    print()
    print("=" * 72)

    if failed_groups:
        print("RESULT: INCOMPLETE - Some group lookups failed")
        sys.exit(2)

    elif missing_memberships:
        print("RESULT: FAILED - Missing group memberships detected")
        sys.exit(1)

    else:
        print("RESULT: PASSED - All expected memberships confirmed")
        sys.exit(0)


if __name__ == "__main__":
    main()
