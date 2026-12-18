#!/usr/bin/python
# -*- coding: utf-8 -*-
#
# listgroupsandmembers.py
# January 2019
#
# Change History:
# 29APR2026 - Added filters for group/user and type of group/user
# 18DEC2026 - Enables script to return group details of groups that have no members
#
# Usage:
# listgroupsandmembers.py [--noheader] [-e] [-d]
#
# Examples:
#
# 1. Return list of all groups and all their members
#        ./listgroupsandmembers.py
#
# 2. Return list of all groups and all their members, including email
#    address for members
#        ./listgroupsandmembers.py -e
#
# 3. Return list of groups and members that are just groups (not users)
#       ./listgroupsandmembers.py --id SASAdministrators --type group
#
# 4. Return list of users in a and members that have been pushed by scim
#       ./listgroupsandmembers.py --id SASAdministrators --type user --source scim
#
# Copyright © 2020, SAS Institute Inc., Cary, NC, USA.  All Rights Reserved.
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

# Import Python modules
from __future__ import unicode_literals
import argparse
import sys
from sharedfunctions import callrestapi

# Define exception handler so that we only output trace info from errors when in debug mode
def exception_handler(exception_type, exception, traceback, debug_hook=sys.excepthook):
    if debug:
        debug_hook(exception_type, exception, traceback)
    else:
        print (exception_type.__name__, exception)

sys.excepthook = exception_handler

parser = argparse.ArgumentParser()
parser.add_argument("--id", help="Subset based on group id containing a string",default=None )
parser.add_argument("--name", help="Subset based on name containing a string",default=None )
parser.add_argument("--type", help="Subset based on type containing a string",choices=['user','group'],default=None )
parser.add_argument("--source", help="Subset based on providerId containing a string",choices=['local','scim','ldap'],default=None )
parser.add_argument("--noheader", action='store_true', help="Do not print the header row")
parser.add_argument("-e","--email", action='store_true', help="Show email addresses for users")
parser.add_argument("-d","--debug", action='store_true', help="Debug")

args = parser.parse_args()
noheader=args.noheader
debug=args.debug
show_email=args.email
idval=args.id
nameval=args.name
mtype=args.type
gtype=args.source


# create filter - id, name
filtercond=[]
if idval!=None: filtercond.append('contains(id,"'+idval+'")')
if nameval!=None: filtercond.append('contains(name,"'+nameval+'")')
delimiter = ','

completefilter = 'and('+delimiter.join(filtercond)+')'

# create filter - user, group, source
filtercond2=[]
if gtype!=None: filtercond2.append('eq(providerId,"'+gtype+'")')
if mtype=='user':
    filtercond2.append('eq(type,"user"))')
    groupfilter =  '&filter=and('+delimiter.join(filtercond2)
elif mtype=='group':
    filtercond2.append('eq(type,"group"))')
    groupfilter =  '&filter=and('+delimiter.join(filtercond2)
else:
    groupfilter = ""

# Print header row unless noheader argument was specified
if not noheader:
    if show_email:
        print('groupid,groupname,grouptype,groupproviderid,memberid,membername,membertype,memberproviderid,email')
    else:
        print('groupid,groupname,grouptype,groupproviderid,memberid,membername,membertype,memberproviderid')


endpoint='/identities/groups?limit=10000&filter='+completefilter
method='get'

if debug: print("ENDPOINT ==> "+endpoint)

#make the rest call
groupslist_result_json=callrestapi(endpoint,method)

if debug:
    print(groupslist_result_json)
    print('groupslist_result_json is a '+type(groupslist_result_json).__name__+' object') #groupslist_result_json is a dict object

groups = groupslist_result_json['items']

for group in groups:
    groupid=group['id']
    groupname=group['name']
    grouptype=group['type']
    groupproviderid=group['providerId']

    if groupid!="": # Skip groups with empty id (this has been seen at least once at a customer site), because we cannot fetch their members.

        # List the members of this group and apply filter if set
        endpoint='/identities/groups/'+groupid+'/members?limit=10000'+groupfilter
        method='get'
        members_result_json=callrestapi(endpoint,method)
        if debug:
            print(members_result_json)
            print('members_result_json is a '+type(members_result_json).__name__+' object') #members_result_json is a dict object

        members=members_result_json.get('items') or []

        # Output group information even when there are no members
        if not members:
            output=(groupid+','+groupname+','+grouptype+','+groupproviderid + ',,,,')

            if show_email:
                output += ','

            print(output)

        for member in members:
            memberid=member['id']
            membername=member['name']
            membertype=member['type']
            memberproviderid=member['providerId']
            user_email_string=''
            output=groupid+','+groupname+','+grouptype+','+groupproviderid+','+memberid+',"'+membername+'",'+membertype+','+memberproviderid

            if show_email:
                output=output+','


            if membertype=='user' and show_email:

                # List the members of this group
                endpoint='/identities/users/'+memberid+'?limit=10000'
                method='get'
                user_details_json=callrestapi(endpoint,method)
                if debug:
                    print(user_details_json)
                    print('user_details_json is a '+type(user_details_json).__name__+' object') #user_details_json is a dict object

                if 'emailAddresses' in user_details_json:
                    user_emails=user_details_json['emailAddresses']
                    user_email_string=''

                    for email in user_emails:
                        email_address=email['value']
                        if user_email_string!='':
                            user_email_string=user_email_string+';'
                        user_email_string=user_email_string+email_address

                    output=output+user_email_string

            print(output)
