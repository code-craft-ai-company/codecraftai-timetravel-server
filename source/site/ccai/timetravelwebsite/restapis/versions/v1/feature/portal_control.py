"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.portal_control
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Portal control API (server spec S5.2), backed by PortalDiscoveryService and
               PortalControlService (pod remote control, decision D18/D28).

    A command the pod refuses answers 502, a pod that does not answer in time 504.  The bulk
    endpoints answer per-portal results instead.
"""

import re
import uuid

from typing import Any, Dict, List, Optional

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.exceptions import BadRequest, HTTPException, NotFound
from ccai.webworks.routing.request import Request

from ccai.timetravelwebsite.restapis.versions.v1.apiutils import (
    REMOTE_CONTROL_ERRORS, REQUIRE_AUTHENTICATED, json_object, path_text, path_uuid, remote_control_failure
)
from ccai.timetravelwebsite.services import get_site_services


CAPTURE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class PortalControlAPI(RestBlueprint):
    base_path = "/api/v1/processes"
    tags = ["Portal Control v1"]
    version = "1.0"
    access_policy = REQUIRE_AUTHENTICATED


def _require_controllable(process_id: uuid.UUID) -> None:
    """
        :raises NotFound: When there is no such process.
        :raises HTTPException: 409 when the process has no remote control address.
    """
    process = get_site_services().process_registry().get_process(process_id)
    if process is None:
        raise NotFound("Process not found")
    if not process.remote_control_address:
        raise HTTPException(409, "The process has no remote control address.")
    return


def _portal_names(body: Dict[str, Any]) -> List[str]:
    names = body.get("portal_names")
    if not isinstance(names, list) or len(names) == 0 or not all(isinstance(n, str) and n for n in names):
        raise BadRequest("Field 'portal_names' must be a non-empty list of portal names.")
    return names


@PortalControlAPI.read(leaf="{id}/portals")
def list_portals(request: Request) -> Dict[str, Any]:
    """
        Discover the process's portals from its pod (and record them).
    """
    process_id = path_uuid(request, "id", what="Process")
    _require_controllable(process_id)
    try:
        portals = get_site_services().portal_discovery().discover(process_id)
    except REMOTE_CONTROL_ERRORS as xcpt:
        raise remote_control_failure(xcpt) from xcpt
    rtnval = {
        "process_id": str(process_id),
        "total": len(portals),
        "portals": [{"name": p.name, "active": p.is_active} for p in portals],
    }
    return rtnval


@PortalControlAPI.create(leaf="{id}/portals/activate")
def activate_portals(request: Request) -> Dict[str, Any]:
    """
        Activate several portals.  Body ``{portal_names}``; answers ``{results: {name: bool}}``.
    """
    process_id = path_uuid(request, "id", what="Process")
    names = _portal_names(json_object(request))
    _require_controllable(process_id)
    results = get_site_services().portal_control().activate_portals(process_id, names)
    rtnval = {"process_id": str(process_id), "results": results}
    return rtnval


@PortalControlAPI.create(leaf="{id}/portals/deactivate")
def deactivate_portals(request: Request) -> Dict[str, Any]:
    """
        Deactivate several portals.  Body ``{portal_names}``; answers ``{results: {name: bool}}``.
    """
    process_id = path_uuid(request, "id", what="Process")
    names = _portal_names(json_object(request))
    _require_controllable(process_id)
    results = get_site_services().portal_control().deactivate_portals(process_id, names)
    rtnval = {"process_id": str(process_id), "results": results}
    return rtnval


@PortalControlAPI.create(leaf="{id}/portals/{name}/activate")
def activate_portal(request: Request) -> Dict[str, Any]:
    """
        Activate one portal.  Optional body ``{expression?, once?, capture_id?}`` (pod F5.1).
    """
    process_id = path_uuid(request, "id", what="Process")
    portal_name = path_text(request, "name")
    body = json_object(request, allow_empty=True)

    expression: Optional[str] = body.get("expression")
    if expression is not None and not isinstance(expression, str):
        raise BadRequest("Field 'expression' must be a string.")
    once = body.get("once")
    if once is not None and not isinstance(once, bool):
        raise BadRequest("Field 'once' must be a boolean.")
    capture_id = body.get("capture_id")
    if capture_id is not None and (not isinstance(capture_id, str) or not CAPTURE_ID_PATTERN.match(capture_id)):
        raise BadRequest("Field 'capture_id' must match ^[A-Za-z0-9_-]{1,64}$.")

    _require_controllable(process_id)
    try:
        get_site_services().portal_control().activate_portal(
            process_id, portal_name, expression=expression, once=once, capture_id=capture_id
        )
    except REMOTE_CONTROL_ERRORS as xcpt:
        raise remote_control_failure(xcpt) from xcpt
    rtnval = {"process_id": str(process_id), "name": portal_name, "active": True}
    return rtnval


@PortalControlAPI.create(leaf="{id}/portals/{name}/deactivate")
def deactivate_portal(request: Request) -> Dict[str, Any]:
    """
        Deactivate one portal.
    """
    process_id = path_uuid(request, "id", what="Process")
    portal_name = path_text(request, "name")
    _require_controllable(process_id)
    try:
        get_site_services().portal_control().deactivate_portal(process_id, portal_name)
    except REMOTE_CONTROL_ERRORS as xcpt:
        raise remote_control_failure(xcpt) from xcpt
    rtnval = {"process_id": str(process_id), "name": portal_name, "active": False}
    return rtnval
