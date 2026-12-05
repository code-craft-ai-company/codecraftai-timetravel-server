"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_processes_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The process management API (server spec S5.1) through webworks requests, backed
               by ProcessRegistry and MetadataRefreshService.
"""

import uuid

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.podstandin import POD_TOKEN, PodProtocolStandIn
from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site

from ccai.timetravelserver.persistence.models import PortalSnapshot


USER = ("viewer",)


@testbase.attach.parameter(create_service_site, identifier='site')
def test_unauthenticated_request_returns_401(site: ServiceSite):
    process_id = site.add_process()
    assert site.request("GET", "/api/v1/processes").status == 401
    assert site.request("GET", "/api/v1/processes/{}".format(process_id)).status == 401
    assert site.request("DELETE", "/api/v1/processes/{}".format(process_id)).status == 401


@testbase.attach.parameter(create_service_site, identifier='site')
def test_list_endpoint_with_pagination(site: ServiceSite):
    for i in range(15):
        site.add_process(application_name="service-{}".format(i), pid=1000 + i, lifecycle_state="active")

    response = site.request("GET", "/api/v1/processes", roles=USER, query={"offset": 5, "limit": 5})

    assert response.status == 200
    assert response.content["total"] == 15
    assert len(response.content["processes"]) == 5
    assert "control_credential" not in response.content["processes"][0]


@testbase.attach.parameter(create_service_site, identifier='site')
def test_list_endpoint_with_state_filtering(site: ServiceSite):
    site.add_process(pid=1, lifecycle_state="active")
    disconnected = site.add_process(pid=2, lifecycle_state="disconnected")
    site.add_process(pid=3, lifecycle_state="active")

    response = site.request("GET", "/api/v1/processes", roles=USER, query={"state": "disconnected"})

    assert response.status == 200
    assert response.content["total"] == 1
    assert [p["id"] for p in response.content["processes"]] == [str(disconnected)]
    assert site.request("GET", "/api/v1/processes", roles=USER, query={"state": "bogus"}).status == 400
    assert site.request("GET", "/api/v1/processes", roles=USER, query={"limit": 0}).status == 400


@testbase.attach.parameter(create_service_site, identifier='site')
def test_get_detail_returns_complete_process_info(site: ServiceSite):
    process_id = site.add_process(application_name="svc", host="worker-1", pid=42, lifecycle_state="active",
                                  control_credential="secret")

    response = site.request("GET", "/api/v1/processes/{}".format(process_id), roles=USER)

    assert response.status == 200
    detail = response.content
    assert (detail["id"], detail["application_name"], detail["host"], detail["pid"]) == (str(process_id), "svc", "worker-1", 42)
    assert detail["lifecycle_state"] == "active"
    assert "secret" not in repr(detail)
    assert site.request("GET", "/api/v1/processes/{}".format(uuid.uuid4()), roles=USER).status == 404
    assert site.request("GET", "/api/v1/processes/not-a-uuid", roles=USER).status == 404


@testbase.attach.parameter(create_service_site, identifier='site')
def test_refresh_triggers_metadata_refresh(site: ServiceSite):
    standin = PodProtocolStandIn()
    try:
        standin.portals = {"core.user_login": True}
        process_id = site.add_process(lifecycle_state="active", remote_control_address=standin.address,
                                      control_credential=POD_TOKEN)

        response = site.request("POST", "/api/v1/processes/{}/refresh".format(process_id), roles=USER)

        assert response.status == 200, response
        assert [r["command"] for r in standin.requests] == ["list_portals", "get_configuration"]
        session = site.session_factory()
        try:
            snapshots = session.query(PortalSnapshot).filter_by(process_id=process_id).all()
            assert [(s.portal_name, s.is_active) for s in snapshots] == [("core.user_login", True)]
        finally:
            session.close()
    finally:
        standin.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_refresh_of_disconnected_process_is_409(site: ServiceSite):
    process_id = site.add_process(lifecycle_state="disconnected")
    assert site.request("POST", "/api/v1/processes/{}/refresh".format(process_id), roles=USER).status == 409


@testbase.attach.parameter(create_service_site, identifier='site')
def test_disconnect_changes_state(site: ServiceSite):
    process_id = site.add_process(lifecycle_state="active")

    response = site.request("POST", "/api/v1/processes/{}/disconnect".format(process_id), roles=USER)

    assert response.status == 200
    assert response.content["lifecycle_state"] == "disconnected"
    assert response.content["disconnected_at"] is not None
    detail = site.request("GET", "/api/v1/processes/{}".format(process_id), roles=USER).content
    assert detail["lifecycle_state"] == "disconnected"


@testbase.attach.parameter(create_service_site, identifier='site')
def test_delete_removes_disconnected_process(site: ServiceSite):
    connected = site.add_process(pid=1, lifecycle_state="active")
    disconnected = site.add_process(pid=2, lifecycle_state="disconnected")

    assert site.request("DELETE", "/api/v1/processes/{}".format(connected), roles=USER).status == 409

    assert site.request("DELETE", "/api/v1/processes/{}".format(disconnected), roles=USER).status == 200
    assert site.request("GET", "/api/v1/processes/{}".format(disconnected), roles=USER).status == 404
    assert site.request("DELETE", "/api/v1/processes/{}".format(disconnected), roles=USER).status == 404


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
