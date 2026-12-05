"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.debug_sessions
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Debug session API (server spec S5.4), backed by DebugSessionManager.
"""

import uuid

from typing import Any, Dict, List

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.exceptions import BadRequest, NotFound
from ccai.webworks.routing.request import Request

from ccai.timetravelserver.persistence.models import TraceSession

from ccai.timetravelwebsite.restapis.versions.v1.apiutils import (
    REQUIRE_AUTHENTICATED, isoformat, json_object, path_uuid, query_uuid
)
from ccai.timetravelwebsite.services import get_site_services


SESSION_STATUSES = ("active", "completed")


class DebugSessionAPI(RestBlueprint):
    base_path = "/api/v1/sessions"
    tags = ["Debug Sessions v1"]
    version = "1.0"
    access_policy = REQUIRE_AUTHENTICATED


def session_summary(trace_session: TraceSession) -> Dict[str, Any]:
    """
        The JSON form of a debug session.
    """
    rtnval = {
        "id": str(trace_session.id),
        "process_id": str(trace_session.process_id),
        "status": trace_session.status,
        "started_at": isoformat(trace_session.started_at),
        "stopped_at": isoformat(trace_session.stopped_at),
        "has_trace_data": trace_session.data_reference is not None,
    }
    return rtnval


@DebugSessionAPI.read(leaf=None)
def list_sessions(request: Request) -> Dict[str, Any]:
    """
        List debug sessions.  Query: ``process_id``, ``status``.
    """
    process_id = query_uuid(request, "process_id")
    status = request.query_params.get("status") or None
    if status is not None and status not in SESSION_STATUSES:
        raise BadRequest(f"Query parameter 'status' must be one of: {', '.join(SESSION_STATUSES)}.")

    sessions = get_site_services().session_manager().list_sessions(process_id=process_id, status=status)
    rtnval = {"total": len(sessions), "sessions": [session_summary(s) for s in sessions]}
    return rtnval


@DebugSessionAPI.create(leaf=None)
def create_session(request: Request) -> Dict[str, Any]:
    """
        Start a debug session for a process.  Body ``{process_id, portal_names?}``.
    """
    body = json_object(request)
    try:
        process_id = uuid.UUID(str(body.get("process_id")))
    except ValueError as xcpt:
        raise BadRequest("Field 'process_id' must be a process id.") from xcpt

    portal_names: List[str] = body.get("portal_names") or []
    if not isinstance(portal_names, list) or not all(isinstance(n, str) for n in portal_names):
        raise BadRequest("Field 'portal_names' must be a list of strings.")

    services = get_site_services()
    if services.process_registry().get_process(process_id) is None:
        raise NotFound("Process not found")
    trace_session = services.session_manager().create_session(process_id, portal_names)
    rtnval = session_summary(trace_session)
    return rtnval


@DebugSessionAPI.read(leaf="{id}")
def get_session(request: Request) -> Dict[str, Any]:
    """
        Debug session detail.
    """
    session_id = path_uuid(request, "id", what="Session")
    trace_session = get_site_services().session_manager().get_session(session_id)
    if trace_session is None:
        raise NotFound("Session not found")
    rtnval = session_summary(trace_session)
    return rtnval


@DebugSessionAPI.create(leaf="{id}/close")
def close_session(request: Request) -> Dict[str, Any]:
    """
        Close a debug session.  Closing a closed session answers its current state.
    """
    session_id = path_uuid(request, "id", what="Session")
    manager = get_site_services().session_manager()
    trace_session = manager.get_session(session_id)
    if trace_session is None:
        raise NotFound("Session not found")
    if trace_session.status != "completed":
        trace_session = manager.close_session(session_id)
    rtnval = session_summary(trace_session)
    return rtnval
