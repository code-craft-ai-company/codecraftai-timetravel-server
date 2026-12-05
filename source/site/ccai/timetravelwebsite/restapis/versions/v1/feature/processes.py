"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.processes
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Process management API (server spec S5.1), backed by ProcessRegistry and
               MetadataRefreshService.

    Pod registration, unregistration and heartbeat (S1.1-S1.3) are served by
    :mod:`ccai.timetravelwebsite.restapis.versions.v1.feature.registration`.
"""

from typing import Any, Dict

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.exceptions import BadRequest, HTTPException, NotFound
from ccai.webworks.routing.request import Request

from ccai.timetravelserver.persistence.models import RegisteredProcess
from ccai.timetravelserver.registration.process_registry import InvalidProcessStateError

from ccai.timetravelwebsite.restapis.versions.v1.apiutils import (
    REQUIRE_AUTHENTICATED, isoformat, path_uuid, query_int
)
from ccai.timetravelwebsite.services import get_site_services


LIFECYCLE_STATES = ("registered", "active", "stale", "unreachable", "disconnected")
SORT_FIELDS = ("registered_at", "last_heartbeat_at", "application_name", "host", "lifecycle_state")


class ProcessAPI(RestBlueprint):
    base_path = "/api/v1/processes"
    tags = ["Process Management v1"]
    version = "1.0"
    access_policy = REQUIRE_AUTHENTICATED


def process_summary(process: RegisteredProcess) -> Dict[str, Any]:
    """
        The JSON form of a registered process.  The control credential is never included.
    """
    rtnval = {
        "id": str(process.id),
        "host": process.host,
        "pid": process.pid,
        "application_name": process.application_name,
        "pod_version": process.pod_version,
        "remote_control_address": process.remote_control_address,
        "lifecycle_state": process.lifecycle_state,
        "registered_at": isoformat(process.registered_at),
        "last_heartbeat_at": isoformat(process.last_heartbeat_at),
        "disconnected_at": isoformat(process.disconnected_at),
    }
    return rtnval


@ProcessAPI.read(leaf=None)
def list_processes(request: Request) -> Dict[str, Any]:
    """
        List processes.  Query: ``state``, ``search`` (application name or host), ``sort_by``,
        ``offset``, ``limit`` (1-500, default 50).
    """
    state = request.query_params.get("state") or None
    if state is not None and state not in LIFECYCLE_STATES:
        raise BadRequest(f"Query parameter 'state' must be one of: {', '.join(LIFECYCLE_STATES)}.")

    sort_by = request.query_params.get("sort_by") or "registered_at"
    if sort_by not in SORT_FIELDS:
        raise BadRequest(f"Query parameter 'sort_by' must be one of: {', '.join(SORT_FIELDS)}.")

    search = request.query_params.get("search") or None
    offset = query_int(request, "offset", default=0, minimum=0, maximum=2**31)
    limit = query_int(request, "limit", default=50, minimum=1, maximum=500)

    processes, total = get_site_services().process_registry().list_processes(
        state=state, search=search, sort_by=sort_by, offset=offset, limit=limit
    )

    rtnval = {
        "total": total,
        "offset": offset,
        "limit": limit,
        "processes": [process_summary(p) for p in processes],
    }
    return rtnval


@ProcessAPI.read(leaf="{id}")
def get_process(request: Request) -> Dict[str, Any]:
    """
        Process detail.
    """
    process_id = path_uuid(request, "id", what="Process")
    process = get_site_services().process_registry().get_process(process_id)
    if process is None:
        raise NotFound("Process not found")
    rtnval = process_summary(process)
    return rtnval


@ProcessAPI.delete(leaf="{id}")
def delete_process(request: Request) -> Dict[str, Any]:
    """
        Delete a disconnected process and its records (409 for a process that is not disconnected).
    """
    process_id = path_uuid(request, "id", what="Process")
    registry = get_site_services().process_registry()
    if registry.get_process(process_id) is None:
        raise NotFound("Process not found")
    try:
        registry.delete_process(process_id)
    except InvalidProcessStateError as xcpt:
        raise HTTPException(409, str(xcpt)) from xcpt
    rtnval = {"id": str(process_id), "deleted": True}
    return rtnval


@ProcessAPI.create(leaf="{id}/refresh")
def refresh_process(request: Request) -> Dict[str, Any]:
    """
        Refresh a process's portals and trace configuration from its pod.
    """
    process_id = path_uuid(request, "id", what="Process")
    result = get_site_services().metadata_refresh().refresh(process_id)
    if not result.success:
        if result.error_message == "Process not found":
            raise NotFound("Process not found")
        if result.error_message is not None and result.error_message.startswith("Cannot refresh"):
            raise HTTPException(409, result.error_message)
        raise HTTPException(502, f"The process could not be refreshed: {result.error_message}")
    rtnval = {"id": str(process_id), "refreshed": True, "metadata": result.updated_data}
    return rtnval


@ProcessAPI.create(leaf="{id}/disconnect")
def disconnect_process(request: Request) -> Dict[str, Any]:
    """
        Force a process into the ``disconnected`` state.
    """
    process_id = path_uuid(request, "id", what="Process")
    process = get_site_services().process_registry().mark_disconnected(process_id)
    if process is None:
        raise NotFound("Process not found")
    rtnval = process_summary(process)
    return rtnval
