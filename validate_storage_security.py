#!/usr/bin/env python3
"""Read-only audit of the commands in PRE-Migration - QA - Storage Security.txt.
Checks directory existence, exact POSIX mode (including special bits), UID/GID,
and required NFSv4 allow ACEs using nfs4_getfacl. Never changes permissions.
Requires Python 3.9+ and nfs4-acl-tools on the machine with the NFS mount.
"""
import argparse
import csv
import grp
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
SOURCE_ROOT = Path('/kwl')
ACE_PATTERN = re.compile(r'^([ADUL]):([^:]*):([^:]+):([A-Za-z]+)$')

# Console-report colours follow the other folder validation utilities.
RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
RESET = '\033[0m'
BAR = '=' * 76
STATUS_COLOURS = {'PASS': GREEN, 'FAIL': RED, 'ERROR': RED, 'SKIP': YELLOW}
CHECK_FIELDS = ('exists', 'owner', 'group', 'mode', 'nfs4_acl')
CHECK_LABELS = ('Existence', 'Owner', 'Group', 'POSIX mode', 'NFSv4 ACL')


def color(text, shade, enabled):
    return shade + str(text) + RESET if enabled else str(text)


def format_statuses(row, use_color):
    return ' '.join('{}={}'.format(
        key, color(row[key], STATUS_COLOURS[row[key]], use_color)
    ) for key in CHECK_FIELDS)


def print_summary(declared_count, rows, passed, failures, errors, use_color):
    """Format the existing audit outcomes; do not alter their classification."""
    audited = len(rows)
    print('\n' + BAR)
    print('validate_storage_security.py - Storage security validation')
    print(BAR)
    print('SCOPE')
    print('  Declared directories:          {:>7,}'.format(declared_count))
    print('  Recursive-scope directories:   {:>7,}'.format(audited - declared_count))
    print('  Total directories audited:     {:>7,}'.format(audited))
    print('-' * 76)
    print('RESULTS')
    for label, count, shade in (
        ('[PASS]  Fully passed', passed, GREEN),
        ('[FAIL]  With mismatches', failures, RED),
        ('[ERROR] With errors', errors, RED),
    ):
        print('  {} {}'.format(color('{:<29}'.format(label), shade, use_color),
                             color('{:>7,}'.format(count), shade, use_color)))
    print('-' * 76)
    print('CHECK DETAILS                  PASS     FAIL    ERROR     SKIP')
    for field, label in zip(CHECK_FIELDS, CHECK_LABELS):
        counts = {status: sum(row[field] == status for row in rows)
                  for status in STATUS_COLOURS}
        values = ' '.join(color('{:>8,}'.format(counts[status]), shade, use_color)
                          for status, shade in (
                              ('PASS', GREEN), ('FAIL', RED),
                              ('ERROR', RED), ('SKIP', YELLOW)))
        print('  {:<23} {}'.format(label, values))
    print('-' * 76)
    if errors:
        result, shade = 'RESULT: VALIDATION ERRORS FOUND', RED
    elif failures:
        result, shade = 'RESULT: DISCREPANCIES FOUND', RED
    else:
        result, shade = 'RESULT: ALL APPLICABLE CHECKS PASSED', GREEN
    print(color(result, shade, use_color))
    print('Read-only check; additional NFSv4 ACEs are not flagged as errors.')
class SpecificationError(Exception):
    pass
def parse_spec(filename):
    """Validate and parse the supported commands; do not execute any of them."""
    directives = []
    directories = set()
    with open(filename, encoding='utf-8-sig') as handle:
        for line_number, line in enumerate(handle, 1):
            try:
                tokens = shlex.split(line, comments=True)
            except ValueError as exc:
                raise SpecificationError(f'line {line_number}: {exc}') from exc
            if not tokens:
                continue
            command, *args = tokens
            if command not in {'mkdir', 'chown', 'chgrp', 'chmod', 'nfs4_setfacl'}:
                raise SpecificationError(f'line {line_number}: unsupported command {command!r}')
            if command == 'mkdir':
                if len(args) != 2 or args[0] != '-p':
                    raise SpecificationError(f'line {line_number}: expected mkdir -p PATH')
                path = args[1]
                value, recursive = None, False
            elif command == 'nfs4_setfacl':
                if args.count('-a') != 1 or any(x not in {'-R', '-a'} for x in args if x.startswith('-')):
                    raise SpecificationError(f'line {line_number}: unsupported nfs4_setfacl syntax')
                pos = args.index('-a')
                if pos + 1 >= len(args):
                    raise SpecificationError(f'line {line_number}: missing ACE after -a')
                value = args[pos + 1]
                remaining = args[:pos] + args[pos + 2:]
                recursive = '-R' in remaining
                remaining = [x for x in remaining if x != '-R']
                if len(remaining) != 1 or not ACE_PATTERN.fullmatch(value):
                    raise SpecificationError(f'line {line_number}: invalid ACL directive')
                path = remaining[0]
            else:
                recursive = '-R' in args
                remaining = [x for x in args if x != '-R']
                if len(remaining) != 2:
                    raise SpecificationError(f'line {line_number}: expected {command} VALUE [-R] PATH')
                value, path = remaining
                if command == 'chmod' and not re.fullmatch('[0-7]{3,4}', value):
                    raise SpecificationError(f'line {line_number}: invalid octal mode {value!r}')
            directory = Path(path)
            if (not directory.is_absolute() or '..' in directory.parts or
                    directory != SOURCE_ROOT and SOURCE_ROOT not in directory.parents):
                raise SpecificationError(f'line {line_number}: unexpected path {path!r} (expected /kwl/...)')
            if command == 'mkdir':
                directories.add(directory)
            directives.append((line_number, command, directory, value, recursive))
    if not directories:
        raise SpecificationError('No mkdir entries were found')
    missing = [(n, str(path)) for n, cmd, path, _, _ in directives
               if cmd != 'mkdir' and path not in directories]
    if missing:
        raise SpecificationError(f'Security directive target not declared by mkdir: {missing[:5]}')
    return directives, directories
def applies(target, path, recursive):
    return path == target or (recursive and target in path.parents)
def expected_for(path, directives):
    # Later commands override earlier chmod/chown/chgrp; -R applies to descendants.
    expected = {'chown': None, 'chgrp': None, 'chmod': None, 'acl': set()}
    for _, command, target, value, recursive in directives:
        if applies(target, path, recursive):
            if command == 'nfs4_setfacl':
                expected['acl'].add(normalize_ace(value))
            elif command in ('chown', 'chgrp', 'chmod'):
                expected[command] = value
    return expected
def identity_id(name, kind):
    if name.isdecimal():
        return int(name)
    try:
        return pwd.getpwnam(name).pw_uid if kind == 'user' else grp.getgrnam(name).gr_gid
    except KeyError as exc:
        raise LookupError(f'Cannot resolve expected {kind} {name!r} via local NSS') from exc
def principal_id(principal):
    # nfs4_getfacl can present a numeric group with or without an NFS domain.
    local_name = principal.split('@', 1)[0]
    if local_name.isdecimal():
        return str(int(local_name))
    # Do not assume arbitrary domain-qualified names equal a numeric GID.
    try:
        return str(grp.getgrnam(local_name).gr_gid)
    except KeyError:
        return principal
def normalize_ace(ace):
    match = ACE_PATTERN.fullmatch(ace.strip())
    if not match:
        return None
    action, flags, principal, permissions = match.groups()
    # Flag and permission characters are sets, not ordered sequences. Case matters.
    return (action, ''.join(sorted(set(flags))), principal_id(principal),
            ''.join(sorted(set(permissions))))
def display_ace(ace):
    return ':'.join(ace)
def has_required_ace(required, actual_aces):
    """Ignore only an extra inherited (I) flag; require exact ACE permissions."""
    action, flags, principal, permissions = required
    for a_action, a_flags, a_principal, a_permissions in actual_aces:
        if (action == a_action and principal == a_principal and
                permissions == a_permissions and
                set(flags).issubset(a_flags) and set(a_flags) - set(flags) <= {'I'}):
            return True
    return False
def get_aces(directory, executable, timeout):
    try:
        # Do not use -R: it can scan extremely large directory trees.
        result = subprocess.run([executable, str(directory)], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'nfs4_getfacl failed: {exc}') from exc
    if result.returncode != 0:
        raise RuntimeError(f'nfs4_getfacl exit {result.returncode}: '
                           f'{result.stderr.strip() or result.stdout.strip()}')
    aces = set()
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        normalized = normalize_ace(line)
        if normalized is None:
            raise RuntimeError(f'Cannot parse nfs4_getfacl ACE line: {line!r}')
        aces.add(normalized)
    return aces
def audit_directory(spec_path, actual_path, expected, executable, timeout):
    row = {'directory': str(spec_path), 'actual_path': str(actual_path),
           'exists': 'PASS', 'owner': 'SKIP', 'group': 'SKIP',
           'mode': 'SKIP', 'nfs4_acl': 'SKIP', 'details': []}
    try:
        info = actual_path.lstat()  # Never mistake a symlink for the expected directory.
    except FileNotFoundError:
        row['exists'] = 'FAIL'
        row['details'].append('Directory is missing')
        return row
    except OSError as exc:
        row['exists'] = 'ERROR'
        row['details'].append(f'Cannot stat directory: {exc}')
        return row
    if not stat.S_ISDIR(info.st_mode):
        row['exists'] = 'FAIL'
        row['details'].append('Path is not a real directory (symlinks are not accepted)')
        return row
    for key, field, actual, kind in (
        ('chown', 'owner', info.st_uid, 'user'),
        ('chgrp', 'group', info.st_gid, 'group'),
    ):
        if expected[key] is None:
            row[field] = 'SKIP'
            continue
        try:
            wanted = identity_id(expected[key], kind)
            row[field] = 'PASS' if actual == wanted else 'FAIL'
            if actual != wanted:
                row['details'].append(f'{field}: expected {expected[key]} (ID {wanted}), got ID {actual}')
        except LookupError as exc:
            row[field] = 'ERROR'
            row['details'].append(str(exc))
    if expected['chmod'] is not None:
        wanted_mode = int(expected['chmod'], 8)
        actual_mode = stat.S_IMODE(info.st_mode)
        row['mode'] = 'PASS' if actual_mode == wanted_mode else 'FAIL'
        if actual_mode != wanted_mode:
            row['details'].append(f'mode: expected {wanted_mode:04o}, got {actual_mode:04o}')
    if expected['acl']:
        if not executable:
            row['nfs4_acl'] = 'ERROR'
            row['details'].append('nfs4_getfacl executable unavailable; install nfs4-acl-tools')
        else:
            try:
                actual_aces = get_aces(actual_path, executable, timeout)
                missing = {ace for ace in expected['acl']
                           if not has_required_ace(ace, actual_aces)}
                row['nfs4_acl'] = 'FAIL' if missing else 'PASS'
                if missing:
                    row['details'].append('Missing NFSv4 ACE(s): ' +
                                          ', '.join(display_ace(a) for a in sorted(missing)))
            except RuntimeError as exc:
                row['nfs4_acl'] = 'ERROR'
                row['details'].append(str(exc))
    return row
def iter_directories(declared, directives, mount_root, recursive):
    all_paths = set(declared)
    if recursive:
        roots = sorted(declared, key=lambda p: (len(p.parts), str(p)))
        for root in roots:
            # Descendants are only in scope if at least one recursive directive
            # covers them. This option audits directories, not regular files.
            if not any(flag and command != 'mkdir' and applies(target, root, flag)
                       for _, command, target, _, flag in directives):
                continue
            actual_root = mount_root.joinpath(*root.relative_to(SOURCE_ROOT).parts)
            if not actual_root.is_dir() or actual_root.is_symlink():
                continue
            def onerror(exc):
                raise RuntimeError(f'Cannot walk {exc.filename}: {exc}')
            for parent, names, _ in os.walk(actual_root, followlinks=False, onerror=onerror):
                for name in names:
                    child = Path(parent) / name
                    if child.is_symlink():
                        continue
                    candidate = SOURCE_ROOT / child.relative_to(mount_root)
                    if any(flag and command != 'mkdir' and applies(target, candidate, flag)
                           for _, command, target, _, flag in directives):
                        all_paths.add(candidate)
    return sorted(all_paths, key=str)
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec', type=Path,
                        default=Path(__file__).with_name('PRE-Migration - QA - Storage Security.txt'),
                        help='Input security command text file (default: beside this script)')
    parser.add_argument('--mount-root', type=Path, default=SOURCE_ROOT,
                        help='Actual location of /kwl (default: /kwl)')
    parser.add_argument('--recursive', action='store_true',
                        help='Also audit descendant directories covered by -R rules (can be slow)')
    parser.add_argument('--acl-command', default='nfs4_getfacl',
                        help='Path or name of nfs4_getfacl (for testing or nonstandard installs)')
    parser.add_argument('--timeout', type=float, default=30,
                        help='Maximum seconds per ACL read (default: 30)')
    parser.add_argument('--csv-report', type=Path, help='Write one CSV row per checked directory')
    parser.add_argument('--verbose', action='store_true', help='Print PASS rows too')
    parser.add_argument('--no-color', action='store_true', help='Disable ANSI colours in console output')
    args = parser.parse_args(argv)
    use_color = not args.no_color and sys.stdout.isatty() and not os.getenv('NO_COLOR')
    if not args.mount_root.is_absolute() or args.timeout <= 0:
        parser.error('--mount-root must be absolute and --timeout must be positive')
    try:
        directives, declared = parse_spec(args.spec)
        paths = iter_directories(declared, directives, args.mount_root, args.recursive)
    except (OSError, RuntimeError, SpecificationError) as exc:
        print(f'Specification/traversal error: {exc}', file=sys.stderr)
        return 2
    executable = shutil.which(args.acl_command)
    rows = []
    for path in paths:
        expected = expected_for(path, directives)
        actual = args.mount_root.joinpath(*path.relative_to(SOURCE_ROOT).parts)
        row = audit_directory(path, actual, expected, executable, args.timeout)
        rows.append(row)
        if args.verbose or any(row[k] in ('FAIL', 'ERROR') for k in
                               ('exists', 'owner', 'group', 'mode', 'nfs4_acl')):
            statuses = format_statuses(row, use_color)
            print(f'{path} | {statuses}')
            for detail in row['details']:
                print(f'  - {detail}')
    if args.csv_report:
        try:
            with args.csv_report.open('w', newline='', encoding='utf-8') as handle:
                writer = csv.DictWriter(handle, fieldnames=('directory', 'actual_path',
                    'exists', 'owner', 'group', 'mode', 'nfs4_acl', 'details'))
                writer.writeheader()
                for row in rows:
                    writer.writerow({**row, 'details': ' | '.join(row['details'])})
        except OSError as exc:
            print(f'Cannot write CSV report: {exc}', file=sys.stderr)
            return 2
    fields = ('exists', 'owner', 'group', 'mode', 'nfs4_acl')
    failures = sum(any(row[k] == 'FAIL' for k in fields) for row in rows)
    errors = sum(any(row[k] == 'ERROR' for k in fields) for row in rows)
    passed = len(rows) - len([row for row in rows if any(
        row[k] in ('FAIL', 'ERROR') for k in fields)])
    print_summary(len(declared), rows, passed, failures, errors, use_color)
    if errors:
        return 2
    return 1 if failures else 0
if __name__ == '__main__':
    sys.exit(main())
