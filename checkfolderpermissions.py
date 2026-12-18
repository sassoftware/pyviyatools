#!/usr/bin/python
# -*- coding: utf-8 -*-
"""Validate explicit SAS Viya folder authorization rules against a six-column CSV.

The input file has NO header. Each row contains:
    folder_path, principalType, principal, type, objectUri_permissions,
    containerUri_permissions

Rules created by the SAS Viya CLI use these exact, independent URI forms:
    objectUri    = /folders/folders/<folder-id>/**
    containerUri = /folders/folders/<folder-id>

A blank permission column means no rule is expected for that target.
The script makes GET requests only; it does not change authorization rules.

Requires Python 3.7+ and sharedfunctions.py from pyviyatools on PYTHONPATH
(or alongside this script). Existing SAS CLI profile and credentials are used
by sharedfunctions.callrestapi().
"""

import argparse
import csv
import os
import sys
from collections import defaultdict
from urllib.parse import quote, urlsplit

if sys.version_info < (3, 7):
    sys.stderr.write("ERROR: Python 3.7 or later is required.\n")
    sys.exit(1)

# Import lazily via this small wrapper so --help works without credentials.
def rest_get(url, params=None, optional=False):
    from sharedfunctions import callrestapi

    try:
        response = callrestapi(
            url, "get", params=params or {}, stoponerror=0, noprint=1
        )
    except SystemExit as exc:
        raise RuntimeError("REST request failed: {}".format(url)) from exc
    except Exception as exc:
        raise RuntimeError("REST request failed: {}: {}".format(url, exc)) from exc
    if response is None and not optional:
        raise RuntimeError("No response to GET {}".format(url))
    return response


class ValidationError(Exception):
    pass


RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RESET = "\033[0m"
BAR = "=" * 76


def color(text, shade, enabled):
    return shade + text + RESET if enabled else text


def normalize_path(path):
    path = path.strip()
    if not path.startswith("/"):
        raise ValidationError("Folder path must start with '/': {!r}".format(path))
    return path.rstrip("/") or "/"


def permissions(value):
    if isinstance(value, str):
        pieces = value.split(",")
    elif isinstance(value, (list, tuple)):
        pieces = value
    elif value is None:
        pieces = []
    else:
        raise ValidationError("Invalid permissions value: {!r}".format(value))
    return frozenset(str(x).strip().lower() for x in pieces if str(x).strip())


def permission_text(items):
    return ",".join(sorted(items))


def row_key(path, attribute, principal_type, principal, rule_type):
    return (path, attribute, principal_type.lower(), principal, rule_type.lower())


def read_expected(filename):
    """Read the six-column, headerless CSV into unique expected rule keys."""
    expected = {}
    paths = []
    seen_paths = set()
    records = 0
    with open(filename, newline="", encoding="utf-8-sig") as handle:
        for row_number, row in enumerate(csv.reader(handle), 1):
            if not row or not any(cell.strip() for cell in row):
                continue
            if len(row) != 6:
                raise ValidationError(
                    "CSV row {} has {} columns; expected six (no header).".format(
                        row_number, len(row)
                    )
                )
            path = normalize_path(row[0])
            principal_type, principal, rule_type = (x.strip() for x in row[1:4])
            if not principal_type or not rule_type:
                raise ValidationError("CSV row {} lacks principalType or type".format(row_number))
            records += 1
            if path not in seen_paths:
                seen_paths.add(path)
                paths.append(path)
            for attribute, field in (("objectUri", row[4]), ("containerUri", row[5])):
                perms = permissions(field)
                if not perms:
                    continue
                key = row_key(path, attribute, principal_type, principal, rule_type)
                if key in expected and expected[key] != perms:
                    raise ValidationError(
                        "Conflicting permissions on CSV row {} for {}".format(row_number, key)
                    )
                if key in expected:
                    raise ValidationError("Duplicate rule on CSV row {} for {}".format(row_number, key))
                expected[key] = perms
    if not records:
        raise ValidationError("Input file contains no permission records")
    return expected, paths, records


def find_folder_ids(paths):
    """Resolve each distinct path through the Viya folders REST endpoint."""
    result = {}
    missing = []
    for index, path in enumerate(paths, 1):
        # Encode spaces, #, ?, etc.; the slash in a content path is retained.
        url = "/folders/folders/@item?path=" + quote(path, safe="/")
        data = rest_get(url, optional=True)
        if data is None:
            missing.append(path)
        elif isinstance(data, dict) and isinstance(data.get("id"), str) and data["id"]:
            result[path] = data["id"]
        else:
            raise ValidationError("Invalid folder lookup response for {}: {!r}".format(path, data))
        sys.stdout.write("\rResolving folders: {}/{}".format(index, len(paths)))
        sys.stdout.flush()
    if paths:
        print()
    return result, missing


def relative_next_link(href):
    """Convert API next link to a relative URL understood by callrestapi()."""
    parsed = urlsplit(href)
    if parsed.scheme or parsed.netloc:
        # Full external URLs would be unsafe to prefix with the configured base URL.
        from sharedfunctions import getbaseurl
        base = urlsplit(getbaseurl())
        if (parsed.scheme, parsed.netloc) != (base.scheme, base.netloc):
            raise ValidationError("Pagination URL differs from current Viya server")
    path = parsed.path
    if not path.startswith("/authorization/rules"):
        raise ValidationError("Unexpected authorization pagination URL: {}".format(href))
    return path + ("?" + parsed.query if parsed.query else "")


def get_rules(page_size):
    """Read all pages, preferring 'next' links and supporting start/limit paging."""
    items = []
    start = 0
    next_url = None
    visited = set()
    while True:
        if next_url:
            request_url = next_url
            request_params = None
        else:
            request_url = "/authorization/rules"
            request_params = {"start": start, "limit": page_size}
        marker = (request_url, tuple(sorted((request_params or {}).items())))
        if marker in visited:
            raise ValidationError("Repeated authorization pagination URL/offset")
        visited.add(marker)
        data = rest_get(request_url, request_params)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValidationError("Unexpected authorization rules API response")
        batch = data["items"]
        items.extend(batch)
        links = data.get("links") or []
        if not isinstance(links, list):
            raise ValidationError("Unexpected authorization links format")
        href = next((link.get("href") or link.get("uri") for link in links
                     if isinstance(link, dict) and link.get("rel") == "next"), None)
        if href:
            next_url = relative_next_link(href)
            continue
        next_url = None
        # API 'count' may refer either to the current page or to the total,
        # depending on deployment/version. Never let it truncate a full page.
        # Continue until a short or empty page (or explicit next link above).
        if len(batch) < page_size:
            break
        start = len(items)
    return items


def collect_actual(rules, folder_ids):
    """Match only exact URI attribute/target pairs for the CSV's folders."""
    target_to_path = {}
    for path, folder_id in folder_ids.items():
        folder_uri = "/folders/folders/" + folder_id
        target_to_path[("objectUri", folder_uri + "/**")] = path
        target_to_path[("containerUri", folder_uri)] = path

    actual = defaultdict(list)
    disabled = 0
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        if rule.get("enabled") is False:
            disabled += 1
            continue
        for attribute in ("objectUri", "containerUri"):
            target = rule.get(attribute)
            path = target_to_path.get((attribute, target))
            if path is None:
                continue
            key = row_key(
                path, attribute, str(rule.get("principalType") or ""),
                str(rule.get("principal") or ""), str(rule.get("type") or "")
            )
            actual[key].append((permissions(rule.get("permissions")), rule.get("id")))
    return actual, disabled


def compare(expected, actual):
    """Consume matching rules one-for-one; report mismatches and extras distinctly."""
    ok, missing, mismatch, extra = [], [], [], []
    remaining = {key: list(values) for key, values in actual.items()}
    for key in sorted(expected):
        wanted = expected[key]
        candidates = remaining.get(key, [])
        found_index = next((i for i, (perms, _) in enumerate(candidates) if perms == wanted), None)
        if found_index is not None:
            candidates.pop(found_index)
            ok.append((key, wanted))
        elif candidates:
            got, rule_id = candidates.pop(0)
            mismatch.append((key, wanted, got, rule_id))
        else:
            missing.append((key, wanted))
    for key, values in remaining.items():
        for perms, rule_id in values:
            extra.append((key, perms, rule_id))
    extra.sort(key=lambda value: value[0])
    return ok, missing, mismatch, extra


def format_rule(key, perms):
    path, attribute, principal_type, principal, rule_type = key
    return "{} | {} | {}:{} | {} | {}".format(
        path, attribute, principal_type, principal, rule_type, permission_text(perms)
    )


def print_report(filename, records, paths, folder_ids, missing_folders,
                 total_rules, disabled, results, show_all, use_color):
    ok, missing, mismatch, extra = results
    print(BAR)
    print("checkfolderpermissions.py - SAS Viya folder authorization validation")
    print(BAR)
    print("Input file:            {}".format(filename))
    print("CSV rows:              {}".format(records))
    print("Folders in CSV:        {}".format(len(paths)))
    print("Folders resolved:      {}".format(len(folder_ids)))
    print("Folders not found:     {}".format(len(missing_folders)))
    print("Authorization rules:   {} ({} disabled ignored)".format(total_rules, disabled))
    print("Expected rules:        {}".format(sum(map(len, (ok, missing, mismatch)))))
    print("Matching rules:        {}".format(len(ok)))
    print("Missing rules:         {}".format(len(missing)))
    print("Permission mismatches: {}".format(len(mismatch)))
    print("Unexpected rules:      {}".format(len(extra)))
    print("-" * 76)

    for path in sorted(missing_folders):
        print(color("[MISSING FOLDER] " + path, RED, use_color))
    for key, perms in missing:
        print(color("[MISSING] " + format_rule(key, perms), RED, use_color))
    for key, wanted, got, rule_id in mismatch:
        print(color("[MISMATCH] " + format_rule(key, wanted) +
                    " | actual: " + permission_text(got) +
                    (" | id: " + str(rule_id) if rule_id else ""), RED, use_color))
    for key, perms, rule_id in extra:
        print(color("[EXTRA] " + format_rule(key, perms) +
                    (" | id: " + str(rule_id) if rule_id else ""), YELLOW, use_color))
    if show_all:
        for key, perms in ok:
            print(color("[OK] " + format_rule(key, perms), GREEN, use_color))
    print("-" * 76)
    if missing_folders or missing or mismatch or extra:
        print(color("RESULT: DISCREPANCIES FOUND", RED, use_color))
        return 2
    print(color("RESULT: ALL RULES MATCH", GREEN, use_color))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check explicit Viya folder permissions against a headerless six-column CSV."
    )
    parser.add_argument("-f", "--file", default="QA - Folder Security (Perms).csv",
                        help="Input permissions CSV (default: %(default)s)")
    parser.add_argument("--page-size", type=int, default=500,
                        help="Authorization REST pagination size (default: 500)")
    parser.add_argument("--show-all", action="store_true", help="Show matching rules too")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    args = parser.parse_args(argv)
    if args.page_size < 1:
        parser.error("--page-size must be a positive integer")
    use_color = not args.no_color and sys.stdout.isatty() and not os.getenv("NO_COLOR")
    try:
        expected, paths, records = read_expected(args.file)
        folder_ids, missing_folders = find_folder_ids(paths)
        print("Retrieving authorization rules...")
        rules = get_rules(args.page_size)
        actual, disabled = collect_actual(rules, folder_ids)
        results = compare(expected, actual)
        return print_report(args.file, records, paths, folder_ids, missing_folders,
                            len(rules), disabled, results, args.show_all, use_color)
    except (OSError, ValidationError, RuntimeError, ValueError, ImportError) as exc:
        print(color("ERROR: " + str(exc), RED, use_color), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
