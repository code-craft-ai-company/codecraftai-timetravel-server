"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_debug_sessions_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The debug session API (server spec S5.4) through webworks requests, backed by
               DebugSessionManager.
"""

import uuid

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site


USER = ("viewer",)


@testbase.attach.parameter(create_service_site, identifier='site')
def test_unauthenticated_request_returns_401(site: ServiceSite):
    assert site.request("GET", "/api/v1/sessions").status == 401
    assert site.request("POST", "/api/v1/sessions", body={"process_id": str(uuid.uuid4())}).status == 401


@testbase.attach.parameter(create_service_site, identifier='site')
def test_session_create_returns_session_id(site: ServiceSite):
    process_id = site.add_process(lifecycle_state="active")

    response = site.request("POST", "/api/v1/sessions", body={"process_id": str(process_id)}, roles=USER)

    assert response.status == 200
    uuid.UUID(response.content["id"])
    assert response.content["process_id"] == str(process_id)
    assert response.content["status"] == "active"
    assert site.request("POST", "/api/v1/sessions", body={"process_id": str(uuid.uuid4())}, roles=USER).status == 404
    assert site.request("POST", "/api/v1/sessions", body={"process_id": "x"}, roles=USER).status == 400


@testbase.attach.parameter(create_service_site, identifier='site')
def test_list_sessions_with_filtering(site: ServiceSite):
    p1 = site.add_process(pid=1)
    p2 = site.add_process(pid=2)
    site.add_trace_session(p1, status="active")
    site.add_trace_session(p1, status="completed")
    site.add_trace_session(p2, status="active")

    by_process = site.request("GET", "/api/v1/sessions", roles=USER, query={"process_id": str(p1)}).content
    assert by_process["total"] == 2

    active = site.request("GET", "/api/v1/sessions", roles=USER, query={"process_id": str(p1), "status": "active"}).content
    assert active["total"] == 1 and active["sessions"][0]["status"] == "active"

    assert site.request("GET", "/api/v1/sessions", roles=USER, query={"status": "bogus"}).status == 400


@testbase.attach.parameter(create_service_site, identifier='site')
def test_get_session_detail(site: ServiceSite):
    process_id = site.add_process()
    session_id = site.add_trace_session(process_id)

    response = site.request("GET", "/api/v1/sessions/{}".format(session_id), roles=USER)

    assert response.status == 200
    assert response.content["id"] == str(session_id)
    assert response.content["process_id"] == str(process_id)
    assert response.content["has_trace_data"] is False
    assert site.request("GET", "/api/v1/sessions/{}".format(uuid.uuid4()), roles=USER).status == 404


@testbase.attach.parameter(create_service_site, identifier='site')
def test_close_session(site: ServiceSite):
    session_id = site.add_trace_session(site.add_process())

    response = site.request("POST", "/api/v1/sessions/{}/close".format(session_id), roles=USER)

    assert response.status == 200
    assert response.content["status"] == "completed"
    assert response.content["stopped_at"] is not None
    again = site.request("POST", "/api/v1/sessions/{}/close".format(session_id), roles=USER)
    assert again.status == 200 and again.content["stopped_at"] == response.content["stopped_at"]


@testbase.attach.parameter(create_service_site, identifier='site')
def test_create_after_close_does_not_overwrite_existing_session(site: ServiceSite):
    # MYT-257: ids are never re-used while a record holds them.
    process_id = site.add_process()
    first = site.request("POST", "/api/v1/sessions", body={"process_id": str(process_id)}, roles=USER).content["id"]
    site.request("POST", "/api/v1/sessions/{}/close".format(first), roles=USER)

    second = site.request("POST", "/api/v1/sessions", body={"process_id": str(process_id)}, roles=USER).content["id"]

    assert second != first
    assert site.request("GET", "/api/v1/sessions/{}".format(first), roles=USER).content["status"] == "completed"


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
