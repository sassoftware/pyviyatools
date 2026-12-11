#!/usr/bin/python
# -*- coding: utf-8 -*-
#
# createconnectiontodatasource.py
#
# Create a path-based data connection using the Data Connections API.
#
# This creates the connection definition only. Creating SAS and CAS libraries
# requires a connection job and active compute/CAS session resource URIs.
# The API spec does not define a connected-on-startup property.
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

import argparse

from sharedfunctions import callrestapi


def get_single_item(result, description):
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raise RuntimeError("The Data Connections API returned an invalid " + description + " response.")

    items = result["items"]
    if len(items) != 1:
        raise RuntimeError(
            "Expected one " + description + ", but found " + str(len(items)) + "."
        )
    return items[0]


parser = argparse.ArgumentParser(
    description="Create a path-based data connection."
)
parser.add_argument(
    "-t", "--type", choices=["path"], default="path",
    help="Connection type (default: path)."
)
parser.add_argument(
    "-n", "--name", required=True,
    help="Connection short name (maximum 8 characters)."
)
parser.add_argument(
    "-l", "--label", required=True,
    help="Connection long/display name."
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
    "-p", "--location", required=True,
    help="File system location for the path connection."
)
parser.add_argument(
    "--connector-target-id",
    help="Override the connector type's default target."
)
args = parser.parse_args()

if len(args.name) > 8:
    parser.error("Connection short name must be no more than 8 characters.")

connector_type_result = callrestapi(
    "/dataConnections/connectorTypes?filter=eq(name, '" + args.type + "')",
    "get",
)
connector_type = get_single_item(connector_type_result, "connector type")
connector_type_id = connector_type.get("id")
if not connector_type_id:
    raise RuntimeError("The matching connector type does not contain an id.")

if args.connector_target_id:
    connector_target = callrestapi(
        "/dataConnections/connectorTargets/" + args.connector_target_id,
        "get",
    )
    if not isinstance(connector_target, dict):
        raise RuntimeError("The Data Connections API returned an invalid connector target.")
    if connector_target.get("connectorTypeId") != connector_type_id:
        raise ValueError(
            "Connector target '" + args.connector_target_id
            + "' does not belong to connector type '" + args.type + "'."
        )
    connector_target_id = args.connector_target_id
else:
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

data = {
    "name": args.name,
    "label": args.label,
    "description": args.description,
    "connectorTargetId": connector_target_id,
    "connectorTypeId": connector_type_id,
    "options": {"path": args.location},
    "properties": {
        "BASIC_SCOPE_GLOBAL_CONNECTION": args.scope == "global"
    },
}

callrestapi(
    "/dataConnections/connections",
    "post",
    acceptType="application/vnd.sas.data.connection+json",
    contentType="application/vnd.sas.data.connection+json",
    data=data,
)

print("NOTE: data connection created with the following parameters")
print(data)
