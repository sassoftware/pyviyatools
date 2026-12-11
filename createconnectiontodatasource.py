#!/usr/bin/python
# -*- coding: utf-8 -*-
#
# createconnectiontodatasource.py
#
# Create a path-based data connection using the Data Connections API.
#
# Creates a connection definition configured for the selected Compute context
# and CAS server. The user can connect it later through the UI.
#
# Copyright © 2026, SAS Institute Inc., Cary, NC, USA. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the License); you may not use
# this file except in compliance with the License. You may obtain a copy of the
# License at http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
# WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
# License for the specific language governing permissions and limitations
# under the License.
# History
# 2026-06-10: Initial version

import argparse
from difflib import get_close_matches
from urllib.parse import quote

from sharedfunctions import callrestapi

CONNECTOR_TYPE_ALIASES = {
    "path": ("path_dnfs", "dnfs"),
}


def get_single_item(result, description):
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raise RuntimeError("The Data Connections API returned an invalid " + description + " response.")

    items = result["items"]
    if len(items) != 1:
        raise RuntimeError(
            "Expected one " + description + ", but found " + str(len(items)) + "."
        )
    return items[0]


def get_named_item(result, name, description):
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raise RuntimeError("The API returned an invalid " + description + " response.")

    matches = [
        item for item in result["items"]
        if isinstance(item, dict) and item.get("name") == name
    ]
    if not matches:
        available = [
            str(item.get("name", "<unnamed>"))
            for item in result["items"]
            if isinstance(item, dict)
        ]
        suggestions = get_close_matches(name, available, n=1, cutoff=0.6)
        suggestion = (
            " Did you mean '" + suggestions[0] + "'?" if suggestions else ""
        )
        raise ValueError(
            description.capitalize() + " '" + name + "' was not found."
            + suggestion + " Available: " + ", ".join(available) + "."
        )
    if len(matches) > 1:
        raise RuntimeError(
            description.capitalize() + " '" + name + "' matched "
            + str(len(matches)) + " resources."
        )
    return matches[0]


def get_connector_type(result, requested_type):
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raise RuntimeError("The Data Connections API returned an invalid connector type response.")

    items = result["items"]
    requested_type = requested_type.casefold()
    candidate_names = (requested_type,) + CONNECTOR_TYPE_ALIASES.get(requested_type, ())
    for candidate_name in candidate_names:
        matches = [
            item for item in items
            if isinstance(item, dict)
            and candidate_name in (
                str(item.get("name", "")).casefold(),
                str(item.get("sasName", "")).casefold(),
            )
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise RuntimeError(
                "More than one connector type matches '" + candidate_name + "'."
            )

    available_types = [
        "{} (sasName: {})".format(
            item.get("name", "<unnamed>"), item.get("sasName", "<none>")
        )
        for item in items
        if isinstance(item, dict)
    ]
    available = ", ".join(available_types) if available_types else "none"
    raise RuntimeError(
        "Connector type '" + requested_type + "' (checked "
        + ", ".join(candidate_names)
        + ") was not found by name or SAS name. Available connector types: "
        + available + "."
    )


def get_resource_id(result, description):
    if not isinstance(result, dict) or not result.get("id"):
        raise RuntimeError("The API returned an invalid " + description + ".")
    return result["id"]


parser = argparse.ArgumentParser(
    description="Create a path-based data connection for SAS and CAS destinations."
)
parser.add_argument(
    "-t", "--type", choices=["path"], default="path",
    help="Connection type; path creates a path/dnfs connection."
)
parser.add_argument(
    "-n", "--name", required=True,
    help="Connection short name and Compute libname (maximum 8 characters, no whitespace)."
)
parser.add_argument(
    "-l", "--label", required=True,
    help="Connection label and CAS library name."
)
parser.add_argument(
    "-d", "--description", default="Created by pyviyatools",
    help="Connection description."
)
parser.add_argument(
    "-s", "--scope", choices=["global", "user"], default="global",
    help="Connection scope (default: global)."
)
parser.add_argument(
    "--add-connected", action="store_true", default=False,
    help="Automatically reconnect a shared global connection when applicable."
)
parser.add_argument(
    "-p", "--location", required=True,
    help="File system location for the path connection."
)
parser.add_argument(
    "--cas-server", default="cas-shared-default",
    help="CAS server for the CAS library (for example, cas-shared-default; default: cas-shared-default)."
)
parser.add_argument(
    "--compute-context", nargs="+", default=["SAS Studio compute context"],
    metavar="CONTEXT",
    help="One or more Compute context destinations (default: SAS Studio compute context)."
)
args = parser.parse_args()

if len(args.name) > 8:
    parser.error("Connection short name must be no more than 8 characters.")
if any(character.isspace() for character in args.name):
    parser.error("Connection short name must not contain whitespace.")
if args.add_connected and args.scope != "global":
    parser.error("--add-connected can only be used with --scope global.")

connections_result = callrestapi(
    "/dataConnections/connections?limit=10000",
    "get",
)
if not isinstance(connections_result, dict) or not isinstance(
    connections_result.get("items"), list
):
    raise RuntimeError("The Data Connections API returned an invalid connections response.")
for existing_connection in connections_result["items"]:
    if (
        isinstance(existing_connection, dict)
        and existing_connection.get("name") == args.name
        and existing_connection.get("label") == args.label
    ):
        parser.error(
            "A data connection with name {!r} and label {!r} already exists.".format(
                args.name,
                args.label,
            )
        )

connector_type_result = callrestapi(
    "/dataConnections/connectorTypes?limit=10000",
    "get",
)
connector_type = get_connector_type(connector_type_result, args.type)
connector_type_id = connector_type.get("id")
if not connector_type_id:
    raise RuntimeError("The matching connector type does not contain an id.")

connector_target_id = connector_type.get("defaultConnectorTargetId")
if not connector_target_id:
    targets_result = callrestapi(
        "/dataConnections/connectorTargets?filter=eq(connectorTypeId, '"
        + connector_type_id + "')",
        "get",
    )
    target = get_single_item(targets_result, "connector target")
    connector_target_id = target.get("id")
    if not connector_target_id:
        raise RuntimeError("The matching connector target does not contain an id.")

compute_contexts = callrestapi("/compute/contexts?limit=10000", "get")
try:
    for compute_context in args.compute_context:
        get_named_item(compute_contexts, compute_context, "compute context")
except ValueError as error:
    parser.error(str(error))
cas_servers = callrestapi("/casManagement/servers?limit=10000", "get")
try:
    get_named_item(cas_servers, args.cas_server, "CAS server")
except ValueError as error:
    parser.error(str(error))

data = {
    "name": args.name,
    "label": args.label,
    "description": args.description,
    "connectorTargetId": connector_target_id,
    "connectorTypeId": connector_type_id,
    "options": {"path": args.location},
    "properties": {
        "BASIC_RECONNECT_SHARE_CONNECTION": args.add_connected,
        "BASIC_SCOPE_GLOBAL_CONNECTION": args.scope == "global",
        "BASIC_SCOPE_PERSONAL_CONNECTION": args.scope == "user",
        "BASIC_SCOPE_SESSION_CONNECTION": False,
        "LOCATION_PATHDNS_BASE_ENABLED": True,
        "LOCATION_PATHDNS_BASE_NAME": args.name,
        "LOCATION_PATHDNS_DNFS_SRCTYPE_ENABLED": False,
        "LOCATION_PATHDNS_ORC_ENABLED": False,
        "LOCATION_PATHDNS_ORC_NAME": "",
        "LOCATION_PATHDNS_PARQUET_ENABLED": False,
        "LOCATION_PATHDNS_PARQUET_NAME": "",
    },
    "methodContextResources": {
        "engine": {context: args.name for context in args.compute_context},
        "connector": {args.cas_server: args.label},
    },
}

connection = callrestapi(
    "/dataConnections/connections",
    "post",
    acceptType="application/vnd.sas.data.connection+json",
    contentType="application/vnd.sas.data.connection+json",
    data=data,
)
connection_id = get_resource_id(connection, "created connection")
connection_uri = "/dataConnections/connections/" + quote(str(connection_id), safe="")

print("NOTE: data connection created: " + connection_uri)
print(data)
print(
    "NOTE: destinations selected: Compute contexts '{}', CAS server '{}'. "
    "Connect the connection in the UI when ready.".format(
        ", ".join(args.compute_context),
        args.cas_server,
    )
)
