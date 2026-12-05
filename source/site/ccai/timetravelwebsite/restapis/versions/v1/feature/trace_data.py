"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.trace_data
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Trace data API (server spec S5.5): the recorded trace of a debug session, read
               from trace storage and served through TraceSearchEngine, TimelineBuilder,
               CallGraphBuilder and VariableTracker.
"""

import io

from typing import Any, Dict, List, Optional, Tuple

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.exceptions import BadRequest, HTTPException, NotFound
from ccai.webworks.routing.request import Request

from ccai.timetravelserver.tracedata.call_graph import CallGraphBuilder, CallGraphNode
from ccai.timetravelserver.tracedata.events import EventType, TraceEvent
from ccai.timetravelserver.tracedata.reader import TraceFileReader
from ccai.timetravelserver.tracedata.search import ORDER_BY_FIELDS, SearchQuery, TraceSearchEngine
from ccai.timetravelserver.tracedata.timeline import TimelineBuilder
from ccai.timetravelserver.tracedata.variable_tracker import VariableTracker

from ccai.timetravelwebsite.restapis.versions.v1.apiutils import (
    REQUIRE_AUTHENTICATED, path_text, path_uuid, query_bool, query_int
)
from ccai.timetravelwebsite.services import get_site_services


MAX_PAGE = 1000


class TraceDataAPI(RestBlueprint):
    base_path = "/api/v1/sessions"
    tags = ["Trace Data v1"]
    version = "1.0"
    access_policy = REQUIRE_AUTHENTICATED


def event_json(event: TraceEvent) -> Dict[str, Any]:
    """
        The JSON form of a trace event.
    """
    rtnval = event.to_dict()
    rtnval["event_type"] = event.event_type.value
    return rtnval


def _load_session_events(request: Request) -> Tuple[str, List[TraceEvent]]:
    """
        The events recorded for the session named by the ``id`` path parameter.

        :raises NotFound: When there is no such session.
        :raises HTTPException: 503 when no trace storage is configured, 404 when the session has
                               no (or no longer has) trace data.
    """
    session_id = path_uuid(request, "id", what="Session")
    services = get_site_services()

    trace_session = services.session_manager().get_session(session_id)
    if trace_session is None:
        raise NotFound("Session not found")
    if services.trace_storage is None:
        raise HTTPException(503, "No trace storage is configured.")
    if trace_session.data_reference is None:
        raise NotFound("The session has no trace data yet.")

    try:
        data = services.trace_storage.read(trace_session.data_reference)
    except FileNotFoundError as xcpt:
        raise NotFound("The session's trace data is no longer stored.") from xcpt

    reader = TraceFileReader(process_id=str(trace_session.process_id), session_id=str(session_id), portal_name="")
    events = list(reader.read_events(io.BytesIO(data)))
    rtnval = (str(session_id), events)
    return rtnval


def _event_types(request: Request) -> Optional[set]:
    value = request.query_params.get("event_type")
    rtnval = None
    if value:
        try:
            rtnval = {EventType(v.strip()) for v in value.split(",") if v.strip()}
        except ValueError as xcpt:
            allowed = ", ".join(e.value for e in EventType)
            raise BadRequest(f"Query parameter 'event_type' must be a list of: {allowed}.") from xcpt
    return rtnval


@TraceDataAPI.read(leaf="{id}/events")
def list_trace_events(request: Request) -> Dict[str, Any]:
    """
        Search the session's events.  Query: ``event_type`` (comma list), ``file_name``,
        ``function_name``, ``line_number``, ``text``, ``portal``, ``order_by``, ``ascending``,
        ``offset``, ``limit`` (1-1000, default 100).
    """
    order_by = request.query_params.get("order_by") or "timestamp"
    if order_by not in ORDER_BY_FIELDS:
        raise BadRequest(f"Query parameter 'order_by' must be one of: {', '.join(ORDER_BY_FIELDS)}.")

    line_number = request.query_params.get("line_number")
    query = SearchQuery(
        portals={request.query_params.get("portal")} if request.query_params.get("portal") else None,
        event_types=_event_types(request),
        file_name=request.query_params.get("file_name") or None,
        function_name=request.query_params.get("function_name") or None,
        line_number=query_int(request, "line_number", default=0, minimum=0, maximum=2**31) if line_number else None,
        text_search=request.query_params.get("text") or None,
        offset=query_int(request, "offset", default=0, minimum=0, maximum=2**31),
        limit=query_int(request, "limit", default=100, minimum=1, maximum=MAX_PAGE),
        order_by=order_by,
        ascending=query_bool(request, "ascending", default=True),
    )

    session_id, events = _load_session_events(request)
    result = TraceSearchEngine(events).search(query)
    rtnval = {
        "session_id": session_id,
        "total": result.total_count,
        "offset": result.offset,
        "limit": result.limit,
        "events": [event_json(e) for e in result.events],
    }
    return rtnval


@TraceDataAPI.read(leaf="{id}/timeline")
def get_trace_timeline(request: Request) -> Dict[str, Any]:
    """
        The session's events in time order.  Query: ``offset``, ``limit`` (1-1000, default 100).
    """
    offset = query_int(request, "offset", default=0, minimum=0, maximum=2**31)
    limit = query_int(request, "limit", default=100, minimum=1, maximum=MAX_PAGE)

    session_id, events = _load_session_events(request)
    builder = TimelineBuilder()
    builder.add_events(events)
    timeline = builder.build()

    rtnval = {
        "session_id": session_id,
        "start_time": timeline.start_time,
        "end_time": timeline.end_time,
        "duration": timeline.duration,
        "event_counts": timeline.event_counts,
        "total": len(timeline.events),
        "offset": offset,
        "limit": limit,
        "events": [event_json(e) for e in timeline.events[offset:offset + limit]],
    }
    return rtnval


def _call_graph_json(roots: List[CallGraphNode]) -> List[Dict[str, Any]]:
    """
        The JSON form of call graph roots (built without recursion; call stacks can be deep).
    """
    def node_json(node: CallGraphNode) -> Dict[str, Any]:
        return {
            "function_name": node.call_event.function_name,
            "file_name": node.call_event.file_name,
            "line_number": node.call_event.line_number,
            "start_time": node.call_event.timestamp,
            "duration": node.duration,
            "children": [],
        }

    rtnval = []
    pending = []
    for root in roots:
        root_json = node_json(root)
        rtnval.append(root_json)
        pending.append((root, root_json))
    while pending:
        node, node_dict = pending.pop()
        for child in node.children:
            child_json = node_json(child)
            node_dict["children"].append(child_json)
            pending.append((child, child_json))
    return rtnval


@TraceDataAPI.read(leaf="{id}/call-graph")
def get_trace_call_graph(request: Request) -> Dict[str, Any]:
    """
        The session's call graph.
    """
    session_id, events = _load_session_events(request)
    builder = CallGraphBuilder()
    builder.add_events(events)
    roots = []
    for key_roots in builder.roots.values():
        roots.extend(key_roots)
    rtnval = {"session_id": session_id, "roots": _call_graph_json(roots)}
    return rtnval


@TraceDataAPI.read(leaf="{id}/variables")
def list_trace_variables(request: Request) -> Dict[str, Any]:
    """
        The names of the variables the session captured.
    """
    session_id, events = _load_session_events(request)
    tracker = VariableTracker()
    tracker.build_histories(events)
    rtnval = {"session_id": session_id, "variables": sorted(tracker.list_variables())}
    return rtnval


@TraceDataAPI.read(leaf="{id}/variables/{name}")
def get_trace_variable_history(request: Request) -> Dict[str, Any]:
    """
        The value changes of one captured variable.
    """
    name = path_text(request, "name")
    session_id, events = _load_session_events(request)
    tracker = VariableTracker()
    tracker.build_histories(events)
    if name not in tracker.list_variables():
        raise NotFound("Variable not found")
    changes = [
        {"timestamp": c.timestamp, "old_value_repr": c.old_value_repr, "new_value_repr": c.new_value_repr}
        for c in tracker.find_changes(name)
    ]
    rtnval = {"session_id": session_id, "name": name, "changes": changes}
    return rtnval
