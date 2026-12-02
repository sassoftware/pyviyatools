#!/usr/bin/python
# -*- coding: utf-8 -*-
#
# getposixgroups.py
#
# 01JUN2021 - Initial commit
# 20MAY2026 - Added arguments:
#              --custom: switch whether custom (local) groups shall be retrieved as well
#              --limit: limits the number of objects retrieved from the server
# 30NOV2026 - Revised logic and structure of script.
#             Added argument: --type: enables filtering of search based on group type
#
# Returns the posix attributes of a group or all groups
#
# Copyright © 2018, SAS Institute Inc., Cary, NC, USA.  All Rights Reserved.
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
import sys
from sharedfunctions import printresult, callrestapi

parser = argparse.ArgumentParser(
    description="Display POSIX attributes for a group or groups"
)
parser.add_argument("-g", "--group", help="Enter the group id", default="all")
parser.add_argument("-c", "--custom", action="store_true",help="Include local (custom) groups. Ignored when --type is specified.")
parser.add_argument("-t", "--type", choices=["ldap", "local", "scim", "all"], default="all",help="Restrict groups to a provider type")
parser.add_argument("-l", "--limit", type=int, default=1000,help="Maximum number of groups to return (default: 1000)")
parser.add_argument("-d", "--debug", action="store_true", help="Debug")
parser.add_argument("-o", "--output",choices=["csv", "json", "simple", "simplejson"],default="simplejson",help="Output style")
args = parser.parse_args()


def rest_get(endpoint):
    if args.debug:
        print(endpoint)
    return callrestapi(endpoint, "get")


def get_posix_gid(group_id):
    """Return the POSIX GID, or None when the group has no POSIX identifier."""
    endpoint = "/identities/groups/" + group_id + "/identifier"

    if args.debug:
        print(endpoint)
    result = callrestapi(endpoint,"get",stoponerror=0,noprint=1)

    if not isinstance(result, dict):
        return None
    return result.get("gid")


def build_groups_endpoint():
    endpoint = "/identities/groups/?"
    # If -t is specified, return all groups
    if "-t" in sys.argv or "--type" in sys.argv:
        args.custom = False
        pass

    if args.type != "all":
        endpoint += "filter=eq(providerId,\"{}\")&".format(args.type)
    elif args.custom:
        endpoint += "filter=eq(providerId,\"local\")&"
    else:
        endpoint += ""

    endpoint += "limit={}&sortBy=id".format(args.limit)
    print(endpoint)
    print("\nRunning... (this may take <60s)\n")
    return endpoint


if args.group == "all":
    groups_result = rest_get(build_groups_endpoint())
    groups = groups_result.get("items", [])

    # Keep the original response object because printresult expects an items array.
    # Groups without POSIX identifiers are retained, with gid left empty.
    for group_entry in groups:
        gid = get_posix_gid(group_entry["id"])
        group_entry["gid"] = gid

    cols = ["id", "gid", "name", "state", "providerId"]
    printresult(groups_result, args.output, cols)

else:
    gid = get_posix_gid(args.group)
    if gid is None:
        print("POSIX/GID value not found for: " + args.group)
        sys.exit(0)

    # Retrieve group metadata as well, so single-group output is consistent
    # with all-groups output and honours --type where requested.
    filters = []
    if args.type != "all":
        filters.append('eq(providerId,"{}")'.format(args.type))
    filters.append('eq(id,"{}")'.format(args.group))

    if len(filters) == 2:
        filter_expr = "and({},{})".format(filters[0], filters[1])
    else:
        filter_expr = filters[0]

    endpoint = "/identities/groups/?filter={}&limit={}&sortBy=id".format(filter_expr, args.limit)
    group_result = rest_get(endpoint)
    groups = group_result.get("items", [])

    if not groups:
        print("Group not found: " + args.group)
        sys.exit(0)

    groups[0]["gid"] = gid
    cols = ["id", "gid", "name", "state", "providerId"]
    printresult(group_result, args.output, cols)
