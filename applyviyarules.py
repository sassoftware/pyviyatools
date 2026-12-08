#!/usr/bin/python
# -*- coding: utf-8 -*-
#
# applyviyarules.py - AI assisted
#
# Reads in a CSV file, converts it to json format and imports into Viya 
#
# Change History
#
# 12Apr23  Initial development
# 08Dec26  !!! COMPLETE REWRITE OF SCRIPT !!! (earlier change history removed)
#          Upgrades:
#          + Rules are now filtered more reliably using json compare, replacing grep
#          + --check argument has been added to validate applied rules without making changes (this will replace compareviyarules.py)
#          + User-friendly results of rule application and/or checking are now returned
#          + Python version check
#
# Format of input csv file is 6 columns
# Column 1: Object URI
# Column 2: Principal type ["group" | "user"]
# Column 3: Principal id [<groupID> | <userID>]
# Column 4: Access grant type ["grant" | "prohibit")
# Column 5: Applicable permissions ["read","delete","add","create","remove","secure","update"]
# Column 6: Rule's status ["true" | "false"]
# Column 7: Rule's condition, if applicable.
#           This column must either be left blank OR contain a VALID SpEL condition.
#           Use of an invalid condition will see the rule not be created in Viya.
#           If unsure of a conditions validity, test it using the Viya EVM Rules interface.
#           (NGMTS-30861)
#
# For example:
# "/scoreExecution/executions/**","group","role_developer","grant","read,delete,create,secure,update",True,""
#
# Copyright 2023, SAS Institute Inc., Cary, NC, USA.  All Rights Reserved.
#
#  Licensed under the Apache License, Version 2.0 (the License);
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
#
import argparse
import csv
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime

# Check minimum required Python version
MIN_PYTHON_VERSION = (3, 2)

if sys.version_info < MIN_PYTHON_VERSION:
    print(
        "\n\033[1;31mERROR: Unsupported Python version.\033[0m\n"
        f" -> Current Python version : {sys.version.split()[0]}\n"
        f" -> Minimum required version: {MIN_PYTHON_VERSION[0]}.{MIN_PYTHON_VERSION[1]}\n"
        "\nPlease upgrade Python to version 3.2 or later.\n"
    )
    sys.exit(1)

FIELDS = ('objectUri', 'principalType', 'principal', 'setting', 'permissions', 'enabled', 'condition')


def normalized_type(value):
    value = str(value or '').strip().lower()
    return value[12:] if value.startswith('conditional ') else value


def key(rule):
    perms = rule.get('permissions', [])
    if isinstance(perms, str):
        perms = perms.strip().strip('[]').replace(',', ' ').split()
    return (str(rule.get('objectUri') or '').strip(),
            str(rule.get('principalType') or '').strip().lower(),
            str(rule.get('principal') or '').strip(),
            normalized_type(rule.get('setting', rule.get('type', ''))),
            frozenset(str(p).strip().lower() for p in perms if str(p).strip()),
            str(rule.get('enabled', 'true')).strip().lower(),
            str(rule.get('condition') or '').strip())


def write_csv(path, rows, header=None):
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL)
        if header:
            writer.writerow(header)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description='Apply Viya authorization rules')
    parser.add_argument('-f', '--file', required=True)
    parser.add_argument('--check', action='store_true', help='Read-only comparison and discrepancy report')
    args = parser.parse_args()
    runtime = datetime.now().strftime('%Y%m%d_%H%M%S')
    directory = 'applyviyarules_results'
    os.makedirs(directory, exist_ok=True)
    print('\napplyviyarules.py running...')
    requested = []
    with open(args.file, newline='', encoding='utf-8-sig') as source:
        for line, row in enumerate(csv.reader(source), 1):
            if not row or not any(cell.strip() for cell in row):
                continue
            if len(row) != 7:
                raise ValueError(f'Input line {line}: expected 7 fields, got {len(row)}')
            requested.append(dict(zip(FIELDS, row)))
    print("Retrieving Viya environment's current rules...")
    existing_path = os.path.join(directory, 'existing_rules_' + runtime + '.json')
    with open(existing_path, 'w', encoding='utf-8') as out:
        result = subprocess.run(['./listrules.py', '-o', 'json', '--limit', '20000'],
                                stdout=out, stderr=subprocess.PIPE, text=True)
    if result.returncode:
        raise RuntimeError('listrules.py failed: ' + result.stderr)
    with open(existing_path, encoding='utf-8') as source:
        payload = json.load(source)
    if not isinstance(payload, dict) or not isinstance(payload.get('items'), list):
        raise ValueError('Expected JSON object with items array')
    if 'count' in payload and len(payload['items']) < int(payload['count']):
        raise ValueError('Incomplete listrules results')
    existing_keys = {key(r) for r in payload['items'] if isinstance(r, dict)}
    missing, seen, present = [], set(), 0
    for rule in requested:
        signature = key(rule)
        if signature in existing_keys:
            present += 1
        elif signature not in seen:
            missing.append(rule)
            seen.add(signature)
    standard, conditional, unsupported = [], [], []
    for rule in missing:
        if normalized_type(rule['setting']) not in ('grant', 'prohibit'):
            unsupported.append(rule)
        elif rule['condition'].strip():
            conditional.append(rule)
        else:
            standard.append(rule)
    items = ([('REQUIRES APPLICATION', r) for r in standard] +
             [('CONDITIONAL - REQUIRES APPLICATION', r) for r in conditional] +
             [('UNSUPPORTED SETTING', r) for r in unsupported])
    report = os.path.join(directory, 'rule_discrepancies_' + runtime + '.csv')
    write_csv(report, [(status,) + tuple(rule[f] for f in FIELDS) for status, rule in items],
              ('Status',) + FIELDS)
    if args.check:
        print('=' * 72)
        print(' VIYA AUTHORIZATION RULE CHECK | READ ONLY')
        print('=' * 72)
        print(f'  Rules in input file            : {len(requested)}')
        print(f'  Already present in Viya        : {present}')
        print(f'  Standard rules to be applied   : {len(standard)}')
        print(f'  Conditional rules to be applied: {len(conditional)}')
        print(f'  Unsupported rule settings      : {len(unsupported)}')
        print('-' * 72)
        if not items:
            print('  No discrepancies found.')
        for number, (status, rule) in enumerate(items, 1):
            print(f'\n  [{number}] {status}')
            print('      Object URI  : ' + rule['objectUri'])
            print('      Principal   : {} ({})'.format(rule['principal'] or '(none)', rule['principalType']))
            print('      Setting     : ' + rule['setting'])
            print('      Permissions : ' + rule['permissions'])
            print('      Enabled     : ' + rule['enabled'])
            if rule['condition']:
                print('      Condition   : ' + rule['condition'])
        print('\n' + '-' * 72)
        print('  RESULT: CHECK ONLY - No authorization rules changed.')
        print('  Report: ' + report)
        print('=' * 72)
        return
    if standard:
        from sharedfunctions import getclicommand
        operations = [{'op': 'add', 'value': {
            'description': 'Created by applyviyarules.py',
            'objectUri': r['objectUri'], 'principalType': r['principalType'],
            'principal': r['principal'], 'type': normalized_type(r['setting']),
            'permissions': [p.strip() for p in r['permissions'].split(',') if p.strip()],
            'enabled': r['enabled'], 'condition': r['condition']}} for r in standard]
        path = os.path.join(directory, 'rulesapplied_' + runtime + '.json')
        with open(path, 'w', encoding='utf-8') as out:
            json.dump(operations, out, indent=2)
        subprocess.run(shlex.split(getclicommand()) +
                       ['authorization', 'create-rules', '--file', path], check=True)
    if conditional:
        path = os.path.join(directory, 'conditional_rules_' + runtime + '.csv')
        write_csv(path, [tuple(r[f] for f in FIELDS) for r in conditional])
        subprocess.run(['./applyconditionalrules.py', '-f', path], check=True)
    print(f'Completed: {present} already present, {len(standard)} standard and '
          f'{len(conditional)} conditional rules requiring application.')
    print('Report: ' + report)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        sys.exit(1)
