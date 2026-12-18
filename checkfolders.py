#!/usr/bin/python

import sys

# ============================================================
# Python version validation
# ============================================================

if sys.version_info < (3, 7):
    print("ERROR: Python 3.7 or later is required.")
    sys.exit(1)


import argparse
import csv
import json
import subprocess

from collections import deque


# ============================================================
# Configuration
# ============================================================

DEFAULT_INPUT_FILE = "QA - Folder Security.csv"

SEPARATOR = "=" * 76
SUB_SEPARATOR = "-" * 76


# ============================================================
# Terminal colours
# ============================================================

RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RESET = "\033[0m"


# ============================================================
# Helper functions
# ============================================================

def normalize_path(path):
    """Remove trailing slashes while preserving root."""

    path = path.strip()

    if not path.startswith("/"):
        path = "/" + path

    return path.rstrip("/") or "/"


def is_under_root(path, root):
    """Check whether a folder belongs to the selected root."""

    return path == root or path.startswith(root.rstrip("/") + "/")


def is_folder(item):
    """Identify folder objects using their URI."""

    return (
        isinstance(item, dict)
        and isinstance(item.get("uri"), str)
        and item["uri"].startswith("/folders/folders/")
    )


def run_command(command):
    """Execute a command and return parsed JSON."""

    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True
        )

        output = result.stdout.strip()

        if not output:
            print("\nERROR: SAS Viya CLI returned empty output.")

            if result.stderr:
                print("STDERR:", result.stderr)

            sys.exit(1)

        try:
            data = json.loads(output)

            if not isinstance(data, dict):
                print("\nERROR: Unexpected JSON response structure.")
                sys.exit(1)

            return data

        except json.JSONDecodeError as e:

            print("\nERROR: Invalid JSON returned by SAS Viya CLI.")
            print("Command:", " ".join(command))
            print("JSON parsing error:", e)

            print("\n--- RAW CLI OUTPUT ---")
            print(output[:3000])
            print("--- END OUTPUT ---")

            if result.stderr:
                print("\nSTDERR:")
                print(result.stderr)

            sys.exit(1)

    except FileNotFoundError:
        print("ERROR: SAS Viya CLI was not found.")
        sys.exit(1)

    except subprocess.CalledProcessError as e:
        print("\nERROR: SAS Viya CLI command failed.")
        print("Command:", " ".join(command))
        print("STDOUT:", e.stdout)
        print("STDERR:", e.stderr)
        sys.exit(1)


# ============================================================
# Read input CSV
# ============================================================

def read_input_file(filename):

    expected_folders = []

    try:
        with open(
            filename,
            "r",
            newline="",
            encoding="utf-8-sig"
        ) as f:

            reader = csv.reader(f)

            # Skip header
            next(reader, None)

            for row in reader:

                if not row:
                    continue

                folder_path = row[0].strip()

                if folder_path:
                    expected_folders.append(
                        normalize_path(folder_path)
                    )

    except FileNotFoundError:
        print("ERROR: Input file not found:", filename)
        sys.exit(1)

    if not expected_folders:
        print("ERROR: No folder paths found in input file.")
        sys.exit(1)

    return expected_folders


# ============================================================
# Retrieve folder members
# ============================================================

def list_folder_members(folder_path, recursive=False):

    command = [
        "sas-viya",
        "folders",
        "list-members",
        "--path",
        folder_path
    ]

    if recursive:
        command.append("--recursive")

    return run_command(command)


# ============================================================
# Discover existing folders
# ============================================================

def discover_folders(root_path):

    print("Retrieving folders from SAS Viya...")

    # Retrieve recursive listing
    data = list_folder_members(
        root_path,
        recursive=True
    )

    # Handle both missing and null items
    items = data.get("items") or []

    if not isinstance(items, list):
        print("ERROR: Unexpected items structure in CLI response.")
        sys.exit(1)

    recursive_folders = [
        item for item in items
        if is_folder(item)
    ]

    print(
        "Folder objects returned:",
        len(recursive_folders)
    )

    # Reconstruct full paths by traversing the hierarchy

    print("Resolving full folder paths...")

    existing_folders = {root_path}

    queue = deque([root_path])

    visited = set()

    while queue:

        current_path = queue.popleft()

        if current_path in visited:
            continue

        visited.add(current_path)

        data = list_folder_members(
            current_path,
            recursive=False
        )

        # Handle items:null and items:[]
        folder_items = data.get("items") or []

        if not isinstance(folder_items, list):
            print(
                "\nERROR: Unexpected items structure for folder:",
                current_path
            )
            sys.exit(1)

        for item in folder_items:

            if not is_folder(item):
                continue

            folder_name = item.get("name")

            if not folder_name:
                continue

            child_path = normalize_path(
                current_path.rstrip("/") + "/" + folder_name
            )

            if child_path not in existing_folders:

                existing_folders.add(child_path)

                queue.append(child_path)

        print(
            "\rFolders discovered: {:<8}".format(
                len(existing_folders)
            ),
            end="",
            flush=True
        )

    print()

    return existing_folders


# ============================================================
# Compare folders
# ============================================================

def compare_folders(expected, existing):

    expected_set = set(expected)
    existing_set = set(existing)

    matching = sorted(expected_set & existing_set)

    missing = sorted(expected_set - existing_set)

    unexpected = sorted(existing_set - expected_set)

    return matching, missing, unexpected


# ============================================================
# Display results
# ============================================================

def print_results(
    filename,
    root_path,
    expected,
    existing,
    matching,
    missing,
    unexpected,
    show_all=False
):

    print()
    print(SEPARATOR)
    print("SAS VIYA FOLDER CHECK")
    print(SEPARATOR)

    print()
    print("Input file          :", filename)
    print("Root folder         :", root_path)
    print("Comparison mode     : Exact folder path")
    print("Execution mode      : Read-only")

    print()
    print(SUB_SEPARATOR)
    print("FOLDER COMPARISON SUMMARY")
    print(SUB_SEPARATOR)

    print(
        "{:<30} {:>8}".format(
            "Folders in input file:",
            len(expected)
        )
    )

    print(
        "{:<30} {:>8}".format(
            "Folders in Viya:",
            len(existing)
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            GREEN,
            "Matching folders:",
            len(matching),
            RESET
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            RED if missing else GREEN,
            "Missing from Viya:",
            len(missing),
            RESET
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            YELLOW if unexpected else GREEN,
            "Not defined in input:",
            len(unexpected),
            RESET
        )
    )

    # --------------------------------------------------------
    # Missing folders
    # --------------------------------------------------------

    print()
    print(SUB_SEPARATOR)
    print("MISSING FOLDERS")
    print(SUB_SEPARATOR)

    if missing:

        for folder in missing:
            print(
                "{}  [MISSING]  {}{}".format(
                    RED,
                    folder,
                    RESET
                )
            )

    else:
        print("{}  None{}".format(GREEN, RESET))

    # --------------------------------------------------------
    # Unexpected folders
    # --------------------------------------------------------

    print()
    print(SUB_SEPARATOR)
    print("FOLDERS NOT DEFINED IN INPUT")
    print(SUB_SEPARATOR)

    if unexpected:

        for folder in unexpected:
            print(
                "{}  [EXTRA]    {}{}".format(
                    YELLOW,
                    folder,
                    RESET
                )
            )

    else:
        print("{}  None{}".format(GREEN, RESET))

    # --------------------------------------------------------
    # Matching folders
    # --------------------------------------------------------

    if show_all:

        print()
        print(SUB_SEPARATOR)
        print("MATCHING FOLDERS")
        print(SUB_SEPARATOR)

        if matching:

            for folder in matching:
                print(
                    "{}  [OK]       {}{}".format(
                        GREEN,
                        folder,
                        RESET
                    )
                )

        else:
            print("  None")

    # --------------------------------------------------------
    # Final status
    # --------------------------------------------------------

    print()
    print(SEPARATOR)

    if missing:

        print(
            "{}RESULT: DISCREPANCIES FOUND{}".format(
                RED,
                RESET
            )
        )

    elif unexpected:

        print(
            "{}RESULT: EXTRA FOLDERS FOUND{}".format(
                YELLOW,
                RESET
            )
        )

    else:

        print(
            "{}RESULT: ALL FOLDERS MATCH{}".format(
                GREEN,
                RESET
            )
        )

    print()
    print(
        "Total discrepancies: {}".format(
            len(missing) + len(unexpected)
        )
    )

    print(SEPARATOR)
    print()


# ============================================================
# Main
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description=(
            "Compare expected folder paths against "
            "folders in SAS Viya."
        )
    )

    parser.add_argument(
        "-f",
        "--file",
        default=DEFAULT_INPUT_FILE,
        help="Input CSV file"
    )

    parser.add_argument(
        "--show-all",
        action="store_true",
        help="Include matching folders in the report"
    )

    args = parser.parse_args()

    print()
    print("checkfoldersecurity.py running...")

    # Read input file
    expected_folders = read_input_file(args.file)

    # First data row defines the root folder
    root_path = expected_folders[0]

    print("Input file:", args.file)
    print("Root folder:", root_path)

    # Only compare folders under selected root
    scoped_folders = [
        folder
        for folder in expected_folders
        if is_under_root(folder, root_path)
    ]

    excluded_count = (
        len(expected_folders) - len(scoped_folders)
    )

    if excluded_count:
        print(
            "Input folders outside root excluded:",
            excluded_count
        )

    # Retrieve existing folders
    existing_folders = discover_folders(root_path)

    # Compare
    matching, missing, unexpected = compare_folders(
        scoped_folders,
        existing_folders
    )

    # Report
    print_results(
        args.file,
        root_path,
        set(scoped_folders),
        existing_folders,
        matching,
        missing,
        unexpected,
        args.show_all
    )

    # Exit codes
    if missing or unexpected:
        sys.exit(2)

    sys.exit(0)


if __name__ == "__main__":
    main()#!/usr/bin/env python3

import sys

# ============================================================
# Python version validation
# ============================================================

if sys.version_info < (3, 7):
    print("ERROR: Python 3.7 or later is required.")
    sys.exit(1)


import argparse
import csv
import json
import subprocess

from collections import deque


# ============================================================
# Configuration
# ============================================================

DEFAULT_INPUT_FILE = "QA - Folder Security.csv"

SEPARATOR = "=" * 76
SUB_SEPARATOR = "-" * 76


# ============================================================
# Terminal colours
# ============================================================

RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RESET = "\033[0m"


# ============================================================
# Helper functions
# ============================================================

def normalize_path(path):
    """Remove trailing slashes while preserving root."""

    path = path.strip()

    if not path.startswith("/"):
        path = "/" + path

    return path.rstrip("/") or "/"


def is_under_root(path, root):
    """Check whether a folder belongs to the selected root."""

    return path == root or path.startswith(root.rstrip("/") + "/")


def is_folder(item):
    """Identify folder objects using their URI."""

    return (
        isinstance(item, dict)
        and isinstance(item.get("uri"), str)
        and item["uri"].startswith("/folders/folders/")
    )


def run_command(command):
    """Execute a command and return parsed JSON."""

    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True
        )

        output = result.stdout.strip()

        if not output:
            print("\nERROR: SAS Viya CLI returned empty output.")

            if result.stderr:
                print("STDERR:", result.stderr)

            sys.exit(1)

        try:
            data = json.loads(output)

            if not isinstance(data, dict):
                print("\nERROR: Unexpected JSON response structure.")
                sys.exit(1)

            return data

        except json.JSONDecodeError as e:

            print("\nERROR: Invalid JSON returned by SAS Viya CLI.")
            print("Command:", " ".join(command))
            print("JSON parsing error:", e)

            print("\n--- RAW CLI OUTPUT ---")
            print(output[:3000])
            print("--- END OUTPUT ---")

            if result.stderr:
                print("\nSTDERR:")
                print(result.stderr)

            sys.exit(1)

    except FileNotFoundError:
        print("ERROR: SAS Viya CLI was not found.")
        sys.exit(1)

    except subprocess.CalledProcessError as e:
        print("\nERROR: SAS Viya CLI command failed.")
        print("Command:", " ".join(command))
        print("STDOUT:", e.stdout)
        print("STDERR:", e.stderr)
        sys.exit(1)


# ============================================================
# Read input CSV
# ============================================================

def read_input_file(filename):

    expected_folders = []

    try:
        with open(
            filename,
            "r",
            newline="",
            encoding="utf-8-sig"
        ) as f:

            reader = csv.reader(f)

            # Skip header
            next(reader, None)

            for row in reader:

                if not row:
                    continue

                folder_path = row[0].strip()

                if folder_path:
                    expected_folders.append(
                        normalize_path(folder_path)
                    )

    except FileNotFoundError:
        print("ERROR: Input file not found:", filename)
        sys.exit(1)

    if not expected_folders:
        print("ERROR: No folder paths found in input file.")
        sys.exit(1)

    return expected_folders


# ============================================================
# Retrieve folder members
# ============================================================

def list_folder_members(folder_path, recursive=False):

    command = [
        "sas-viya",
        "folders",
        "list-members",
        "--path",
        folder_path
    ]

    if recursive:
        command.append("--recursive")

    return run_command(command)


# ============================================================
# Discover existing folders
# ============================================================

def discover_folders(root_path):

    print("Retrieving folders from SAS Viya...")

    # Retrieve recursive listing
    data = list_folder_members(
        root_path,
        recursive=True
    )

    # Handle both missing and null items
    items = data.get("items") or []

    if not isinstance(items, list):
        print("ERROR: Unexpected items structure in CLI response.")
        sys.exit(1)

    recursive_folders = [
        item for item in items
        if is_folder(item)
    ]

    print(
        "Folder objects returned:",
        len(recursive_folders)
    )

    # Reconstruct full paths by traversing the hierarchy

    print("Resolving full folder paths...")

    existing_folders = {root_path}

    queue = deque([root_path])

    visited = set()

    while queue:

        current_path = queue.popleft()

        if current_path in visited:
            continue

        visited.add(current_path)

        data = list_folder_members(
            current_path,
            recursive=False
        )

        # Handle items:null and items:[]
        folder_items = data.get("items") or []

        if not isinstance(folder_items, list):
            print(
                "\nERROR: Unexpected items structure for folder:",
                current_path
            )
            sys.exit(1)

        for item in folder_items:

            if not is_folder(item):
                continue

            folder_name = item.get("name")

            if not folder_name:
                continue

            child_path = normalize_path(
                current_path.rstrip("/") + "/" + folder_name
            )

            if child_path not in existing_folders:

                existing_folders.add(child_path)

                queue.append(child_path)

        print(
            "\rFolders discovered: {:<8}".format(
                len(existing_folders)
            ),
            end="",
            flush=True
        )

    print()

    return existing_folders


# ============================================================
# Compare folders
# ============================================================

def compare_folders(expected, existing):

    expected_set = set(expected)
    existing_set = set(existing)

    matching = sorted(expected_set & existing_set)

    missing = sorted(expected_set - existing_set)

    unexpected = sorted(existing_set - expected_set)

    return matching, missing, unexpected


# ============================================================
# Display results
# ============================================================

def print_results(
    filename,
    root_path,
    expected,
    existing,
    matching,
    missing,
    unexpected,
    show_all=False
):

    print()
    print(SEPARATOR)
    print("SAS VIYA FOLDER SECURITY CHECK")
    print(SEPARATOR)

    print()
    print("Input file          :", filename)
    print("Root folder         :", root_path)
    print("Comparison mode     : Exact folder path")
    print("Execution mode      : Read-only")

    print()
    print(SUB_SEPARATOR)
    print("FOLDER COMPARISON SUMMARY")
    print(SUB_SEPARATOR)

    print(
        "{:<30} {:>8}".format(
            "Folders in input file:",
            len(expected)
        )
    )

    print(
        "{:<30} {:>8}".format(
            "Folders in Viya:",
            len(existing)
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            GREEN,
            "Matching folders:",
            len(matching),
            RESET
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            RED if missing else GREEN,
            "Missing from Viya:",
            len(missing),
            RESET
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            YELLOW if unexpected else GREEN,
            "Not defined in input:",
            len(unexpected),
            RESET
        )
    )

    # --------------------------------------------------------
    # Missing folders
    # --------------------------------------------------------

    print()
    print(SUB_SEPARATOR)
    print("MISSING FOLDERS")
    print(SUB_SEPARATOR)

    if missing:

        for folder in missing:
            print(
                "{}  [MISSING]  {}{}".format(
                    RED,
                    folder,
                    RESET
                )
            )

    else:
        print("{}  None{}".format(GREEN, RESET))

    # --------------------------------------------------------
    # Unexpected folders
    # --------------------------------------------------------

    print()
    print(SUB_SEPARATOR)
    print("FOLDERS NOT DEFINED IN INPUT")
    print(SUB_SEPARATOR)

    if unexpected:

        for folder in unexpected:
            print(
                "{}  [EXTRA]    {}{}".format(
                    YELLOW,
                    folder,
                    RESET
                )
            )

    else:
        print("{}  None{}".format(GREEN, RESET))

    # --------------------------------------------------------
    # Matching folders
    # --------------------------------------------------------

    if show_all:

        print()
        print(SUB_SEPARATOR)
        print("MATCHING FOLDERS")
        print(SUB_SEPARATOR)

        if matching:

            for folder in matching:
                print(
                    "{}  [OK]       {}{}".format(
                        GREEN,
                        folder,
                        RESET
                    )
                )

        else:
            print("  None")

    # --------------------------------------------------------
    # Final status
    # --------------------------------------------------------

    print()
    print(SEPARATOR)

    if missing:

        print(
            "{}RESULT: DISCREPANCIES FOUND{}".format(
                RED,
                RESET
            )
        )

    elif unexpected:

        print(
            "{}RESULT: EXTRA FOLDERS FOUND{}".format(
                YELLOW,
                RESET
            )
        )

    else:

        print(
            "{}RESULT: ALL FOLDERS MATCH{}".format(
                GREEN,
                RESET
            )
        )

    print()
    print(
        "Total discrepancies: {}".format(
            len(missing) + len(unexpected)
        )
    )

    print(SEPARATOR)
    print()


# ============================================================
# Main
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description=(
            "Compare expected folder paths against "
            "folders in SAS Viya."
        )
    )

    parser.add_argument(
        "-f",
        "--file",
        default=DEFAULT_INPUT_FILE,
        help="Input CSV file"
    )

    parser.add_argument(
        "--show-all",
        action="store_true",
        help="Include matching folders in the report"
    )

    args = parser.parse_args()

    print()
    print("checkfoldersecurity.py running...")

    # Read input file
    expected_folders = read_input_file(args.file)

    # First data row defines the root folder
    root_path = expected_folders[0]

    print("Input file:", args.file)
    print("Root folder:", root_path)

    # Only compare folders under selected root
    scoped_folders = [
        folder
        for folder in expected_folders
        if is_under_root(folder, root_path)
    ]

    excluded_count = (
        len(expected_folders) - len(scoped_folders)
    )

    if excluded_count:
        print(
            "Input folders outside root excluded:",
            excluded_count
        )

    # Retrieve existing folders
    existing_folders = discover_folders(root_path)

    # Compare
    matching, missing, unexpected = compare_folders(
        scoped_folders,
        existing_folders
    )

    # Report
    print_results(
        args.file,
        root_path,
        set(scoped_folders),
        existing_folders,
        matching,
        missing,
        unexpected,
        args.show_all
    )

    # Exit codes
    if missing or unexpected:
        sys.exit(2)

    sys.exit(0)


if __name__ == "__main__":
    main()#!/usr/bin/env python3

import sys

# ============================================================
# Python version validation
# ============================================================

if sys.version_info < (3, 7):
    print("ERROR: Python 3.7 or later is required.")
    sys.exit(1)


import argparse
import csv
import json
import subprocess

from collections import deque


# ============================================================
# Configuration
# ============================================================

DEFAULT_INPUT_FILE = "QA - Folder Security.csv"

SEPARATOR = "=" * 76
SUB_SEPARATOR = "-" * 76


# ============================================================
# Terminal colours
# ============================================================

RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RESET = "\033[0m"


# ============================================================
# Helper functions
# ============================================================

def normalize_path(path):
    """Remove trailing slashes while preserving root."""

    path = path.strip()

    if not path.startswith("/"):
        path = "/" + path

    return path.rstrip("/") or "/"


def is_under_root(path, root):
    """Check whether a folder belongs to the selected root."""

    return path == root or path.startswith(root.rstrip("/") + "/")


def is_folder(item):
    """Identify folder objects using their URI."""

    return (
        isinstance(item, dict)
        and isinstance(item.get("uri"), str)
        and item["uri"].startswith("/folders/folders/")
    )


def run_command(command):
    """Execute a command and return parsed JSON."""

    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True
        )

        output = result.stdout.strip()

        if not output:
            print("\nERROR: SAS Viya CLI returned empty output.")

            if result.stderr:
                print("STDERR:", result.stderr)

            sys.exit(1)

        try:
            data = json.loads(output)

            if not isinstance(data, dict):
                print("\nERROR: Unexpected JSON response structure.")
                sys.exit(1)

            return data

        except json.JSONDecodeError as e:

            print("\nERROR: Invalid JSON returned by SAS Viya CLI.")
            print("Command:", " ".join(command))
            print("JSON parsing error:", e)

            print("\n--- RAW CLI OUTPUT ---")
            print(output[:3000])
            print("--- END OUTPUT ---")

            if result.stderr:
                print("\nSTDERR:")
                print(result.stderr)

            sys.exit(1)

    except FileNotFoundError:
        print("ERROR: SAS Viya CLI was not found.")
        sys.exit(1)

    except subprocess.CalledProcessError as e:
        print("\nERROR: SAS Viya CLI command failed.")
        print("Command:", " ".join(command))
        print("STDOUT:", e.stdout)
        print("STDERR:", e.stderr)
        sys.exit(1)


# ============================================================
# Read input CSV
# ============================================================

def read_input_file(filename):

    expected_folders = []

    try:
        with open(
            filename,
            "r",
            newline="",
            encoding="utf-8-sig"
        ) as f:

            reader = csv.reader(f)

            # Skip header
            next(reader, None)

            for row in reader:

                if not row:
                    continue

                folder_path = row[0].strip()

                if folder_path:
                    expected_folders.append(
                        normalize_path(folder_path)
                    )

    except FileNotFoundError:
        print("ERROR: Input file not found:", filename)
        sys.exit(1)

    if not expected_folders:
        print("ERROR: No folder paths found in input file.")
        sys.exit(1)

    return expected_folders


# ============================================================
# Retrieve folder members
# ============================================================

def list_folder_members(folder_path, recursive=False):

    command = [
        "sas-viya",
        "folders",
        "list-members",
        "--path",
        folder_path
    ]

    if recursive:
        command.append("--recursive")

    return run_command(command)


# ============================================================
# Discover existing folders
# ============================================================

def discover_folders(root_path):

    print("Retrieving folders from SAS Viya...")

    # Retrieve recursive listing
    data = list_folder_members(
        root_path,
        recursive=True
    )

    # Handle both missing and null items
    items = data.get("items") or []

    if not isinstance(items, list):
        print("ERROR: Unexpected items structure in CLI response.")
        sys.exit(1)

    recursive_folders = [
        item for item in items
        if is_folder(item)
    ]

    print(
        "Folder objects returned:",
        len(recursive_folders)
    )

    # Reconstruct full paths by traversing the hierarchy

    print("Resolving full folder paths...")

    existing_folders = {root_path}

    queue = deque([root_path])

    visited = set()

    while queue:

        current_path = queue.popleft()

        if current_path in visited:
            continue

        visited.add(current_path)

        data = list_folder_members(
            current_path,
            recursive=False
        )

        # Handle items:null and items:[]
        folder_items = data.get("items") or []

        if not isinstance(folder_items, list):
            print(
                "\nERROR: Unexpected items structure for folder:",
                current_path
            )
            sys.exit(1)

        for item in folder_items:

            if not is_folder(item):
                continue

            folder_name = item.get("name")

            if not folder_name:
                continue

            child_path = normalize_path(
                current_path.rstrip("/") + "/" + folder_name
            )

            if child_path not in existing_folders:

                existing_folders.add(child_path)

                queue.append(child_path)

        print(
            "\rFolders discovered: {:<8}".format(
                len(existing_folders)
            ),
            end="",
            flush=True
        )

    print()

    return existing_folders


# ============================================================
# Compare folders
# ============================================================

def compare_folders(expected, existing):

    expected_set = set(expected)
    existing_set = set(existing)

    matching = sorted(expected_set & existing_set)

    missing = sorted(expected_set - existing_set)

    unexpected = sorted(existing_set - expected_set)

    return matching, missing, unexpected


# ============================================================
# Display results
# ============================================================

def print_results(
    filename,
    root_path,
    expected,
    existing,
    matching,
    missing,
    unexpected,
    show_all=False
):

    print()
    print(SEPARATOR)
    print("SAS VIYA FOLDER SECURITY CHECK")
    print(SEPARATOR)

    print()
    print("Input file          :", filename)
    print("Root folder         :", root_path)
    print("Comparison mode     : Exact folder path")
    print("Execution mode      : Read-only")

    print()
    print(SUB_SEPARATOR)
    print("FOLDER COMPARISON SUMMARY")
    print(SUB_SEPARATOR)

    print(
        "{:<30} {:>8}".format(
            "Folders in input file:",
            len(expected)
        )
    )

    print(
        "{:<30} {:>8}".format(
            "Folders in Viya:",
            len(existing)
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            GREEN,
            "Matching folders:",
            len(matching),
            RESET
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            RED if missing else GREEN,
            "Missing from Viya:",
            len(missing),
            RESET
        )
    )

    print(
        "{}{:<30} {:>8}{}".format(
            YELLOW if unexpected else GREEN,
            "Not defined in input:",
            len(unexpected),
            RESET
        )
    )

    # --------------------------------------------------------
    # Missing folders
    # --------------------------------------------------------

    print()
    print(SUB_SEPARATOR)
    print("MISSING FOLDERS")
    print(SUB_SEPARATOR)

    if missing:

        for folder in missing:
            print(
                "{}  [MISSING]  {}{}".format(
                    RED,
                    folder,
                    RESET
                )
            )

    else:
        print("{}  None{}".format(GREEN, RESET))

    # --------------------------------------------------------
    # Unexpected folders
    # --------------------------------------------------------

    print()
    print(SUB_SEPARATOR)
    print("FOLDERS NOT DEFINED IN INPUT")
    print(SUB_SEPARATOR)

    if unexpected:

        for folder in unexpected:
            print(
                "{}  [EXTRA]    {}{}".format(
                    YELLOW,
                    folder,
                    RESET
                )
            )

    else:
        print("{}  None{}".format(GREEN, RESET))

    # --------------------------------------------------------
    # Matching folders
    # --------------------------------------------------------

    if show_all:

        print()
        print(SUB_SEPARATOR)
        print("MATCHING FOLDERS")
        print(SUB_SEPARATOR)

        if matching:

            for folder in matching:
                print(
                    "{}  [OK]       {}{}".format(
                        GREEN,
                        folder,
                        RESET
                    )
                )

        else:
            print("  None")

    # --------------------------------------------------------
    # Final status
    # --------------------------------------------------------

    print()
    print(SEPARATOR)

    if missing:

        print(
            "{}RESULT: DISCREPANCIES FOUND{}".format(
                RED,
                RESET
            )
        )

    elif unexpected:

        print(
            "{}RESULT: EXTRA FOLDERS FOUND{}".format(
                YELLOW,
                RESET
            )
        )

    else:

        print(
            "{}RESULT: ALL FOLDERS MATCH{}".format(
                GREEN,
                RESET
            )
        )

    print()
    print(
        "Total discrepancies: {}".format(
            len(missing) + len(unexpected)
        )
    )

    print(SEPARATOR)
    print()


# ============================================================
# Main
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description=(
            "Compare expected folder paths against "
            "folders in SAS Viya."
        )
    )

    parser.add_argument(
        "-f",
        "--file",
        default=DEFAULT_INPUT_FILE,
        help="Input CSV file"
    )

    parser.add_argument(
        "--show-all",
        action="store_true",
        help="Include matching folders in the report"
    )

    args = parser.parse_args()

    print()
    print("checkfoldersecurity.py running...")

    # Read input file
    expected_folders = read_input_file(args.file)

    # First data row defines the root folder
    root_path = expected_folders[0]

    print("Input file:", args.file)
    print("Root folder:", root_path)

    # Only compare folders under selected root
    scoped_folders = [
        folder
        for folder in expected_folders
        if is_under_root(folder, root_path)
    ]

    excluded_count = (
        len(expected_folders) - len(scoped_folders)
    )

    if excluded_count:
        print(
            "Input folders outside root excluded:",
            excluded_count
        )

    # Retrieve existing folders
    existing_folders = discover_folders(root_path)

    # Compare
    matching, missing, unexpected = compare_folders(
        scoped_folders,
        existing_folders
    )

    # Report
    print_results(
        args.file,
        root_path,
        set(scoped_folders),
        existing_folders,
        matching,
        missing,
        unexpected,
        args.show_all
    )

    # Exit codes
    if missing or unexpected:
        sys.exit(2)

    sys.exit(0)


if __name__ == "__main__":
    main()
