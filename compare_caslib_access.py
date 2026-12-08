#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# applyconditionalrules.py
#
# Export current CASLIB access and compare it with an expected-access CSV.
#
# CHANGE HISTORY:
# 08DEC2026 Initial release (AI assisted)
#
#
# USAGE NOTES:
# Python 3.7 or later is required.
# The distinct CASLIB names to export are read from column 1 of the CSV file input.
# For each CASLIB, the script runs the equivalent of:
#
#    ./listcaslibsandeffectiveaccess.py --noheader --name "$caslib" --operator eq
#
# Expected-access CSV format
#--------------------------
# The existing headerless, three-column format is supported directly:
#
#    "Formats","SASAdministrators","readInfo,select,...,manageAccess"
#    "Public","*","readInfo,select,limitedPromote"
#
# The columns are CASLIB name, group ID, and a comma-separated list
# of permissions, without a header row. Identities in this format are
# treated as groups. Rows whose third column is empty are intentionally ignored
# for comparison, but their CASLIB names are still included in the export.
#
# For backwards compatibility, a named-column format is also accepted when it
# has CASLIB and identity/group headers plus individual permission columns.
#
#
# Copyright 2026, SAS Institute Inc., Cary, NC, USA.  All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations

import argparse
import csv
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Set, Tuple

# Check minimum required Python version
MIN_PYTHON_VERSION = (3, 7)

if sys.version_info < MIN_PYTHON_VERSION:
    print(
        "\n\033[1;31mERROR: Unsupported Python version.\033[0m\n"
        f" -> Current Python version : {sys.version.split()[0]}\n"
        f" -> Minimum required version: {MIN_PYTHON_VERSION[0]}.{MIN_PYTHON_VERSION[1]}\n"
        "\nPlease upgrade Python to version 3.7 or later.\n"
    )
    sys.exit(1)

PERMISSIONS: Tuple[str, ...] = (
    "readInfo",
    "select",
    "limitedPromote",
    "promote",
    "createTable",
    "dropTable",
    "deleteSource",
    "insert",
    "update",
    "delete",
    "alterTable",
    "alterCaslib",
    "manageAccess",
)

ACTUAL_COLUMNS: Tuple[str, ...] = (
    "server",
    "caslib",
    "identity",
    "identityType",
    *PERMISSIONS,
)

HEADING_RE = re.compile(r"^=====\s*(.*?)\s*=====$")


class CompareError(Exception):
    """A user-facing operational or input error."""


def normalise_name(value: str) -> str:
    """Normalise a header/name for case- and punctuation-insensitive matching."""
    return re.sub(r"[^a-z0-9]", "", value.casefold())


PERMISSION_BY_NORMALISED_NAME = {
    normalise_name(permission): permission for permission in PERMISSIONS
}

CASLIB_HEADER_ALIASES = {
    "caslib",
    "caslibname",
    "library",
    "libraryname",
}

IDENTITY_HEADER_ALIASES = {
    "identity",
    "identityname",
    "group",
    "groupname",
    "customgroup",
    "customgroupname",
    "principal",
    "principalname",
}

IDENTITY_TYPE_HEADER_ALIASES = {
    "identitytype",
    "principaltype",
    "type",
}


@dataclass(frozen=True)
class ExpectedKey:
    caslib: str
    identity: str
    identity_type: str


@dataclass
class ExpectedEntry:
    caslib: str
    identity: str
    identity_type: str
    permissions: Set[str] = field(default_factory=set)
    rows: List[int] = field(default_factory=list)


@dataclass
class ActualEntry:
    server: str
    caslib: str
    identity: str
    identity_type: str
    values: Dict[str, str]
    line_number: int

    @property
    def grants(self) -> Set[str]:
        return {
            permission
            for permission, value in self.values.items()
            if value.casefold().startswith("grant")
        }

    @property
    def direct_denies(self) -> Set[str]:
        return {
            permission
            for permission, value in self.values.items()
            if value.casefold() == "denydirect"
        }


@dataclass(frozen=True)
class Difference:
    category: str
    server: str
    caslib: str
    identity: str
    identity_type: str
    permission: str
    actual_value: str


def access_command(access_script: Path, caslib: str) -> List[str]:
    """Build the command used to retrieve one CASLIB's effective access."""
    if access_script.suffix.casefold() == ".py":
        return [
            sys.executable,
            str(access_script),
            "--noheader",
            "--name",
            caslib,
            "--operator",
            "eq",
        ]
    return [
        str(access_script),
        "--noheader",
        "--name",
        caslib,
        "--operator",
        "eq",
    ]


def export_current_access(
    caslibs: Sequence[str],
    output_file: Path,
    access_script: Path,
) -> int:
    """Run the access script for each CASLIB and atomically write the snapshot."""
    if not caslibs:
        raise CompareError("Expected-access CSV contains no CASLIB names to export")

    if not access_script.is_file():
        raise CompareError(f"Access script not found: {access_script}")

    try:
        output_file.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CompareError(
            f"Unable to create output directory {output_file.parent}: {exc}"
        ) from exc

    temp_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=output_file.parent,
            prefix=f".{output_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as outfile:
            temp_name = outfile.name

            for caslib in caslibs:
                print(f"Exporting current access: {caslib}", file=sys.stderr)
                command = access_command(access_script, caslib)

                try:
                    result = subprocess.run(
                        command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        check=False,
                    )
                except OSError as exc:
                    raise CompareError(
                        f"Unable to run the access script for CASLIB {caslib!r}: {exc}"
                    ) from exc

                if result.returncode != 0:
                    detail = result.stderr.strip() or result.stdout.strip()
                    suffix = f"\n{detail}" if detail else ""
                    raise CompareError(
                        f"Access export failed for CASLIB {caslib!r} "
                        f"(exit {result.returncode}).{suffix}"
                    )

                outfile.write(f"===== {caslib} =====\n")
                outfile.write(result.stdout)
                if result.stdout and not result.stdout.endswith(("\n", "\r")):
                    outfile.write("\n")
                outfile.write("\n")

            outfile.flush()
            os.fsync(outfile.fileno())

        os.replace(temp_name, output_file)
        temp_name = None
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    print(f"Current CASLIB access written to: {output_file}", file=sys.stderr)
    return len(caslibs)


def find_header(
    normalised_headers: Mapping[str, str], aliases: Set[str], description: str
) -> str:
    for alias in aliases:
        if alias in normalised_headers:
            return normalised_headers[alias]
    raise CompareError(f"Expected-access CSV has no {description} column")


def load_expected_access(
    path: Path,
    groups_only: bool,
    skip_sasapp: bool,
) -> Tuple[List[str], Dict[ExpectedKey, ExpectedEntry]]:
    """Return ordered CASLIB names and non-empty expected permission rows."""
    if not path.is_file():
        raise CompareError(f"Expected-access CSV not found: {path}")

    try:
        infile = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise CompareError(f"Unable to open expected-access CSV {path}: {exc}") from exc

    with infile:
        try:
            rows = [
                (row_number, row)
                for row_number, row in enumerate(csv.reader(infile), start=1)
                if row and any(cell.strip() for cell in row)
            ]
        except csv.Error as exc:
            raise CompareError(f"Malformed expected-access CSV {path}: {exc}") from exc

    if not rows:
        raise CompareError(f"Expected-access CSV contains no rows: {path}")

    entries: Dict[ExpectedKey, ExpectedEntry] = {}
    caslibs: List[str] = []
    seen_caslibs: Set[str] = set()

    def add_caslib(row_number: int, caslib: str) -> None:
        if not caslib:
            raise CompareError(
                f"Expected-access CSV row {row_number} has no CASLIB name in column 1"
            )
        key = caslib.casefold()
        if key not in seen_caslibs:
            seen_caslibs.add(key)
            caslibs.append(caslib)

    def add_entry(
        row_number: int,
        caslib: str,
        identity: str,
        identity_type: str,
        permissions: Set[str],
    ) -> None:
        # Deliberately ignore placeholder/documentation rows such as
        # "ACLReporting","*","" before validating the other fields.
        if not permissions:
            return
        if not caslib or not identity:
            raise CompareError(
                f"Expected-access CSV row {row_number} has permissions but "
                "is missing its CASLIB or identity/group name"
            )

        identity_type = identity_type or "group"
        if groups_only and identity_type.casefold() != "group":
            return
        if skip_sasapp and identity.casefold() == "sasapp":
            return

        key = ExpectedKey(
            caslib.casefold(), identity.casefold(), identity_type.casefold()
        )
        entry = entries.get(key)
        if entry is None:
            entry = ExpectedEntry(caslib, identity, identity_type)
            entries[key] = entry
        entry.permissions.update(permissions)
        entry.rows.append(row_number)

    first_row = rows[0][1]
    first_normalised = {normalise_name(cell) for cell in first_row if cell.strip()}
    has_named_caslib = bool(first_normalised & CASLIB_HEADER_ALIASES)
    has_named_identity = bool(first_normalised & IDENTITY_HEADER_ALIASES)
    has_named_permission = bool(
        first_normalised & set(PERMISSION_BY_NORMALISED_NAME)
    )
    named_column_format = (
        has_named_caslib and has_named_identity and has_named_permission
    )

    if not named_column_format:
        # Existing format: no header, exactly three columns per row:
        # CASLIB, identity/group, comma-separated permission names.
        for row_number, row in rows:
            if len(row) != 3:
                raise CompareError(
                    f"Expected-access CSV row {row_number} has {len(row)} columns; "
                    "the headerless format requires exactly 3: CASLIB, identity, "
                    "and comma-separated permissions"
                )

            caslib, identity, permission_text = (cell.strip() for cell in row)
            add_caslib(row_number, caslib)
            permissions: Set[str] = set()
            unknown_permissions: List[str] = []
            for raw_permission in permission_text.split(","):
                raw_permission = raw_permission.strip()
                if not raw_permission:
                    continue
                permission = PERMISSION_BY_NORMALISED_NAME.get(
                    normalise_name(raw_permission)
                )
                if permission is None:
                    unknown_permissions.append(raw_permission)
                else:
                    permissions.add(permission)

            if unknown_permissions:
                raise CompareError(
                    f"Expected-access CSV row {row_number} contains unknown "
                    f"permission(s): {', '.join(unknown_permissions)}"
                )

            add_entry(row_number, caslib, identity, "group", permissions)
        return caslibs, entries

    # Optional named-column format retained for compatibility.
    headers = first_row
    normalised_headers: Dict[str, str] = {}
    for header in headers:
        normalised = normalise_name(header)
        if normalised and normalised not in normalised_headers:
            normalised_headers[normalised] = header

    caslib_header = find_header(
        normalised_headers, CASLIB_HEADER_ALIASES, "CASLIB"
    )
    identity_header = find_header(
        normalised_headers, IDENTITY_HEADER_ALIASES, "identity/group"
    )
    identity_type_header = next(
        (
            normalised_headers[alias]
            for alias in IDENTITY_TYPE_HEADER_ALIASES
            if alias in normalised_headers
        ),
        None,
    )
    permission_headers = {
        PERMISSION_BY_NORMALISED_NAME[normalised]: original
        for normalised, original in normalised_headers.items()
        if normalised in PERMISSION_BY_NORMALISED_NAME
    }
    header_indexes = {header: index for index, header in enumerate(headers)}

    for row_number, row in rows[1:]:
        if len(row) > len(headers):
            raise CompareError(
                f"Expected-access CSV row {row_number} has {len(row)} columns; "
                f"the header defines {len(headers)}"
            )
        padded = row + [""] * (len(headers) - len(row))
        values = {
            header: padded[index].strip()
            for header, index in header_indexes.items()
        }
        permissions = {
            permission
            for permission, header in permission_headers.items()
            if values[header]
        }
        add_caslib(row_number, values[caslib_header])
        add_entry(
            row_number,
            values[caslib_header],
            values[identity_header],
            values[identity_type_header] if identity_type_header else "group",
            permissions,
        )

    return caslibs, entries


def load_actual_results(
    path: Path,
    groups_only: bool,
    skip_sasapp: bool,
) -> List[ActualEntry]:
    """Parse the headed, headerless CSV snapshot produced by the export step."""
    if not path.is_file():
        raise CompareError(f"Current-access output not found: {path}")

    entries: List[ActualEntry] = []
    current_heading: Optional[str] = None

    try:
        infile = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise CompareError(f"Unable to open current-access output {path}: {exc}") from exc

    with infile:
        for line_number, raw_line in enumerate(infile, start=1):
            line = raw_line.rstrip("\r\n")
            if not line.strip():
                continue

            heading_match = HEADING_RE.match(line.strip())
            if heading_match:
                current_heading = heading_match.group(1)
                continue

            try:
                fields = next(csv.reader([line]))
            except csv.Error as exc:
                raise CompareError(
                    f"Malformed CSV in current-access output at line {line_number}: {exc}"
                ) from exc

            if len(fields) != len(ACTUAL_COLUMNS):
                raise CompareError(
                    f"Current-access output line {line_number} has {len(fields)} "
                    f"columns; expected {len(ACTUAL_COLUMNS)}. Line: {line!r}"
                )

            record = dict(zip(ACTUAL_COLUMNS, (field.strip() for field in fields)))
            caslib = record["caslib"] or current_heading or ""
            identity = record["identity"]
            identity_type = record["identityType"]

            if not caslib or not identity or not identity_type:
                raise CompareError(
                    f"Current-access output line {line_number} is missing CASLIB, "
                    "identity, or identityType"
                )

            if groups_only and identity_type.casefold() != "group":
                continue
            if skip_sasapp and identity.casefold() == "sasapp":
                continue

            entries.append(
                ActualEntry(
                    server=record["server"],
                    caslib=caslib,
                    identity=identity,
                    identity_type=identity_type,
                    values={permission: record[permission] for permission in PERMISSIONS},
                    line_number=line_number,
                )
            )

    return entries


def compare_access(
    expected: Mapping[ExpectedKey, ExpectedEntry],
    actual: Sequence[ActualEntry],
) -> List[Difference]:
    """Compare expected grants with actual grants and direct denies."""
    differences: List[Difference] = []

    # Compare each server independently so duplicate CASLIB names on different
    # CAS servers cannot hide one another's discrepancies.
    actual_by_server_key: MutableMapping[
        Tuple[str, ExpectedKey], List[ActualEntry]
    ] = defaultdict(list)
    servers_by_caslib: MutableMapping[str, Set[str]] = defaultdict(set)

    for entry in actual:
        key = ExpectedKey(
            entry.caslib.casefold(),
            entry.identity.casefold(),
            entry.identity_type.casefold(),
        )
        actual_by_server_key[(entry.server.casefold(), key)].append(entry)
        servers_by_caslib[entry.caslib.casefold()].add(entry.server)

    # Merge duplicate actual rows for the same server/principal by permission.
    merged_actual: Dict[Tuple[str, ExpectedKey], ActualEntry] = {}
    for compound_key, rows in actual_by_server_key.items():
        first = rows[0]
        merged_values: Dict[str, str] = {}
        for permission in PERMISSIONS:
            values = [row.values[permission] for row in rows if row.values[permission]]
            # Preserve the strongest useful signal: direct deny, then grant,
            # then any remaining value.
            direct_deny = next(
                (value for value in values if value.casefold() == "denydirect"), None
            )
            grant = next(
                (value for value in values if value.casefold().startswith("grant")),
                None,
            )
            merged_values[permission] = direct_deny or grant or (values[0] if values else "")
        merged_actual[compound_key] = ActualEntry(
            server=first.server,
            caslib=first.caslib,
            identity=first.identity,
            identity_type=first.identity_type,
            values=merged_values,
            line_number=first.line_number,
        )

    matched_actual_keys: Set[Tuple[str, ExpectedKey]] = set()

    for expected_key, expected_entry in expected.items():
        servers = sorted(servers_by_caslib.get(expected_key.caslib, set()), key=str.casefold)
        if not servers:
            for permission in sorted(
                expected_entry.permissions, key=PERMISSIONS.index
            ):
                differences.append(
                    Difference(
                        "missing grant",
                        "",
                        expected_entry.caslib,
                        expected_entry.identity,
                        expected_entry.identity_type,
                        permission,
                        "CASLIB not returned",
                    )
                )
            continue

        for server in servers:
            compound_key = (server.casefold(), expected_key)
            actual_entry = merged_actual.get(compound_key)
            if actual_entry is None:
                for permission in sorted(
                    expected_entry.permissions, key=PERMISSIONS.index
                ):
                    differences.append(
                        Difference(
                            "missing grant",
                            server,
                            expected_entry.caslib,
                            expected_entry.identity,
                            expected_entry.identity_type,
                            permission,
                            "identity not returned",
                        )
                    )
                continue

            matched_actual_keys.add(compound_key)
            actual_grants = actual_entry.grants

            for permission in sorted(
                expected_entry.permissions - actual_grants, key=PERMISSIONS.index
            ):
                differences.append(
                    Difference(
                        "missing grant",
                        actual_entry.server,
                        actual_entry.caslib,
                        actual_entry.identity,
                        actual_entry.identity_type,
                        permission,
                        actual_entry.values[permission] or "not granted",
                    )
                )

            for permission in sorted(
                actual_grants - expected_entry.permissions, key=PERMISSIONS.index
            ):
                differences.append(
                    Difference(
                        "unexpected grant",
                        actual_entry.server,
                        actual_entry.caslib,
                        actual_entry.identity,
                        actual_entry.identity_type,
                        permission,
                        actual_entry.values[permission],
                    )
                )

            for permission in sorted(
                actual_entry.direct_denies, key=PERMISSIONS.index
            ):
                differences.append(
                    Difference(
                        "explicit deny",
                        actual_entry.server,
                        actual_entry.caslib,
                        actual_entry.identity,
                        actual_entry.identity_type,
                        permission,
                        actual_entry.values[permission],
                    )
                )

    # A principal with actual access but no non-empty expected row is
    # undocumented. Report its grants/direct denies rather than silently
    # treating it as compliant.
    for compound_key, actual_entry in merged_actual.items():
        if compound_key in matched_actual_keys:
            continue
        if compound_key[1] in expected:
            # This expected identity belongs to a CASLIB that was not returned
            # for this server in an unusual mixed-server result; it was already
            # handled above.
            continue

        relevant_permissions = actual_entry.grants | actual_entry.direct_denies
        if not relevant_permissions:
            continue
        for permission in sorted(relevant_permissions, key=PERMISSIONS.index):
            differences.append(
                Difference(
                    "undocumented principal",
                    actual_entry.server,
                    actual_entry.caslib,
                    actual_entry.identity,
                    actual_entry.identity_type,
                    permission,
                    actual_entry.values[permission],
                )
            )

    category_order = {
        "missing grant": 0,
        "unexpected grant": 1,
        "explicit deny": 2,
        "undocumented principal": 3,
    }
    return sorted(
        differences,
        key=lambda item: (
            category_order[item.category],
            item.server.casefold(),
            item.caslib.casefold(),
            item.identity.casefold(),
            PERMISSIONS.index(item.permission),
        ),
    )


def print_report(
    differences: Sequence[Difference],
    expected_count: int,
    actual_count: int,
    caslib_count: int,
) -> None:
    counts = defaultdict(int)
    for difference in differences:
        counts[difference.category] += 1

    print("\nCASLIB access comparison")
    print("========================")
    print(f"CASLIBs exported:         {caslib_count}")
    print(f"Expected principals:      {expected_count}")
    print(f"Actual principals:        {actual_count}")
    print(f"Missing grants:           {counts['missing grant']}")
    print(f"Unexpected grants:        {counts['unexpected grant']}")
    print(f"Explicit direct denies:   {counts['explicit deny']}")
    print(f"Undocumented access rows: {counts['undocumented principal']}")
    print(f"Total issues:             {len(differences)}")

    if not differences:
        print("\nResult: PASS - current CASLIB access matches expected access.")
        return

    print("\nDetails")
    print("-------")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        (
            "Issue",
            "Server",
            "CASLIB",
            "Identity",
            "Identity Type",
            "Permission",
            "Actual Value",
        )
    )
    for item in differences:
        writer.writerow(
            (
                item.category,
                item.server,
                item.caslib,
                item.identity,
                item.identity_type,
                item.permission,
                item.actual_value,
            )
        )

    print("\nResult: FAIL - CASLIB access differences were found.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Export current CASLIB effective access, then compare it with an "
            "expected-access CSV."
        )
    )
    parser.add_argument(
        "expected_access",
        type=Path,
        help=(
            "Headerless three-column expected-access CSV; distinct CASLIB names "
            "from column 1 are exported and compared"
        ),
    )
    parser.add_argument(
        "--current-output",
        type=Path,
        default=Path("current_caslib_perms.txt"),
        help=(
            "Path for the generated current-access snapshot "
            "(default: current_caslib_perms.txt)"
        ),
    )
    parser.add_argument(
        "--access-script",
        type=Path,
        default=Path("./listcaslibsandeffectiveaccess.py"),
        help=(
            "Path to listcaslibsandeffectiveaccess.py "
            "(default: ./listcaslibsandeffectiveaccess.py)"
        ),
    )
    parser.add_argument(
        "--groups-only",
        action="store_true",
        help="Compare group identities only; ignore user identities",
    )
    parser.add_argument(
        "--skip-sasapp",
        action="store_true",
        help="Ignore the sasapp identity (case-insensitive)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        caslibs, expected = load_expected_access(
            args.expected_access,
            groups_only=args.groups_only,
            skip_sasapp=args.skip_sasapp,
        )
        caslib_count = export_current_access(
            caslibs=caslibs,
            output_file=args.current_output,
            access_script=args.access_script,
        )
        actual = load_actual_results(
            args.current_output,
            groups_only=args.groups_only,
            skip_sasapp=args.skip_sasapp,
        )
        differences = compare_access(expected, actual)
        print_report(
            differences,
            expected_count=len(expected),
            actual_count=len(actual),
            caslib_count=caslib_count,
        )
        return 1 if differences else 0
    except CompareError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
