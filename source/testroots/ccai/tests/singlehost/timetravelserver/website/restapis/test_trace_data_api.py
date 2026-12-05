"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_trace_data_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The trace data API (server spec S5.5) through webworks requests: a session's trace,
               stored in pod F1.3 format the way the stream receiver stores it, served through
               search, timeline, call graph and variable history.
"""

import uuid

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.podformat import (
    POD_CALL, POD_LINE, POD_RETURN, POD_VARIABLE_SNAPSHOT, encode_pod_record
)
from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site


USER = ("viewer",)


def _sample_trace() -> bytes:
    records = [
        encode_pod_record(POD_CALL, filename="app.py", lineno=10, timestamp_ns=1_000,
                          payload={"function_name": "main", "args": [], "kwargs": {}}),
        encode_pod_record(POD_CALL, filename="data.py", lineno=20, timestamp_ns=2_000,
                          payload={"function_name": "process_data", "args": [1], "kwargs": None}),
        encode_pod_record(POD_VARIABLE_SNAPSHOT, filename="data.py", lineno=21, timestamp_ns=3_000,
                          payload={"local_variables": {"user_count": 0}}),
        encode_pod_record(POD_LINE, filename="data.py", lineno=22, timestamp_ns=4_000),
        encode_pod_record(POD_VARIABLE_SNAPSHOT, filename="data.py", lineno=23, timestamp_ns=5_000,
                          payload={"local_variables": {"user_count": 5}}),
        encode_pod_record(POD_RETURN, filename="data.py", lineno=45, timestamp_ns=6_000,
                          payload={"function_name": "process_data", "return_value": 5}),
        encode_pod_record(POD_RETURN, filename="app.py", lineno=15, timestamp_ns=7_000,
                          payload={"function_name": "main", "return_value": None}),
    ]
    rtnval = b"".join(records)
    return rtnval


def _session(site: ServiceSite) -> uuid.UUID:
    rtnval = site.add_trace_session(site.add_process(), trace_data=_sample_trace())
    return rtnval


@testbase.attach.parameter(create_service_site, identifier='site')
def test_unauthenticated_request_returns_401(site: ServiceSite):
    session_id = _session(site)
    assert site.request("GET", "/api/v1/sessions/{}/events".format(session_id)).status == 401


@testbase.attach.parameter(create_service_site, identifier='site')
def test_event_query_with_various_filter_combinations(site: ServiceSite):
    path = "/api/v1/sessions/{}/events".format(_session(site))

    calls = site.request("GET", path, roles=USER, query={"event_type": "call"}).content
    assert [e["function_name"] for e in calls["events"]] == ["main", "process_data"]

    in_data = site.request("GET", path, roles=USER, query={"event_type": "call,return", "file_name": "data.py"}).content
    assert [e["event_type"] for e in in_data["events"]] == ["call", "return"]

    assert site.request("GET", path, roles=USER, query={"event_type": "bogus"}).status == 400
    assert site.request("GET", path, roles=USER, query={"order_by": "__class__"}).status == 400


@testbase.attach.parameter(create_service_site, identifier='site')
def test_pagination_on_event_queries(site: ServiceSite):
    path = "/api/v1/sessions/{}/events".format(_session(site))

    page = site.request("GET", path, roles=USER, query={"offset": 2, "limit": 2}).content

    assert page["total"] == 7
    assert len(page["events"]) == 2
    assert page["events"][0]["timestamp"] == 3e-06


@testbase.attach.parameter(create_service_site, identifier='site')
def test_timeline_view_returns_correct_structure(site: ServiceSite):
    timeline = site.request("GET", "/api/v1/sessions/{}/timeline".format(_session(site)), roles=USER).content

    assert timeline["total"] == 7
    assert timeline["event_counts"]["call"] == 2
    assert timeline["start_time"] == 1e-06 and timeline["end_time"] == 7e-06
    timestamps = [e["timestamp"] for e in timeline["events"]]
    assert timestamps == sorted(timestamps)


@testbase.attach.parameter(create_service_site, identifier='site')
def test_call_graph_view_returns_tree_structure(site: ServiceSite):
    graph = site.request("GET", "/api/v1/sessions/{}/call-graph".format(_session(site)), roles=USER).content

    assert [r["function_name"] for r in graph["roots"]] == ["main"]
    assert [c["function_name"] for c in graph["roots"][0]["children"]] == ["process_data"]
    assert graph["roots"][0]["duration"] is not None


@testbase.attach.parameter(create_service_site, identifier='site')
def test_variable_history_returns_chronological_snapshots(site: ServiceSite):
    session_id = _session(site)

    names = site.request("GET", "/api/v1/sessions/{}/variables".format(session_id), roles=USER).content
    assert names["variables"] == ["user_count"]

    history = site.request("GET", "/api/v1/sessions/{}/variables/user_count".format(session_id), roles=USER).content
    assert [c["new_value_repr"] for c in history["changes"]] == ["0", "5"]
    assert site.request("GET", "/api/v1/sessions/{}/variables/missing".format(session_id), roles=USER).status == 404


@testbase.attach.parameter(create_service_site, identifier='site')
def test_session_without_trace_data_is_404(site: ServiceSite):
    session_id = site.add_trace_session(site.add_process())
    assert site.request("GET", "/api/v1/sessions/{}/events".format(session_id), roles=USER).status == 404
    assert site.request("GET", "/api/v1/sessions/{}/events".format(uuid.uuid4()), roles=USER).status == 404


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
