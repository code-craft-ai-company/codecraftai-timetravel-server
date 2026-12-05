"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.trace_config
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Trace configuration API (server spec S5.3), backed by TraceConfigService (pod
               commands get_configuration / update_configuration, decision D18/D28).
"""

import dataclasses

from typing import Any, Dict

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.exceptions import BadRequest, HTTPException, NotFound
from ccai.webworks.routing.request import Request

from ccai.timetravelwebsite.restapis.versions.v1.apiutils import (
    REMOTE_CONTROL_ERRORS, REQUIRE_AUTHENTICATED, json_object, path_uuid, remote_control_failure
)
from ccai.timetravelwebsite.services import get_site_services


TRACE_CONFIG_FIELDS = ("trace_calls", "trace_lines", "trace_variables", "record_inner_portals")


class TraceConfigAPI(RestBlueprint):
    base_path = "/api/v1/processes"
    tags = ["Trace Configuration v1"]
    version = "1.0"
    access_policy = REQUIRE_AUTHENTICATED


def _require_controllable(process_id) -> None:
    process = get_site_services().process_registry().get_process(process_id)
    if process is None:
        raise NotFound("Process not found")
    if not process.remote_control_address:
        raise HTTPException(409, "The process has no remote control address.")
    return


@TraceConfigAPI.read(leaf="{id}/trace-config")
def get_trace_config(request: Request) -> Dict[str, Any]:
    """
        The trace configuration the pod reports.
    """
    process_id = path_uuid(request, "id", what="Process")
    _require_controllable(process_id)
    try:
        config = get_site_services().trace_config().get_config(process_id)
    except REMOTE_CONTROL_ERRORS as xcpt:
        raise remote_control_failure(xcpt) from xcpt
    rtnval = {"process_id": str(process_id), "configuration": dataclasses.asdict(config)}
    return rtnval


@TraceConfigAPI.update(leaf="{id}/trace-config")
def update_trace_config(request: Request) -> Dict[str, Any]:
    """
        Update the pod's trace configuration.  Body: any of ``trace_calls``, ``trace_lines``,
        ``trace_variables``, ``record_inner_portals`` (booleans).  Answers the configuration
        the pod confirms.
    """
    process_id = path_uuid(request, "id", what="Process")
    body = json_object(request)

    unknown = sorted(set(body) - set(TRACE_CONFIG_FIELDS))
    if unknown:
        raise BadRequest(f"Unknown trace configuration fields: {', '.join(unknown)}. "
                         f"Supported: {', '.join(TRACE_CONFIG_FIELDS)}.")
    if not body:
        raise BadRequest(f"Give at least one of: {', '.join(TRACE_CONFIG_FIELDS)}.")
    for name, value in body.items():
        if not isinstance(value, bool):
            raise BadRequest(f"Field '{name}' must be a boolean.")

    _require_controllable(process_id)
    try:
        config = get_site_services().trace_config().update_config(process_id, **body)
    except REMOTE_CONTROL_ERRORS as xcpt:
        raise remote_control_failure(xcpt) from xcpt
    rtnval = {"process_id": str(process_id), "configuration": dataclasses.asdict(config)}
    return rtnval
