"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_portal_control_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The portal control API (server spec S5.2) through webworks requests, backed by
               PortalDiscoveryService/PortalControlService talking to a 127.0.0.1 pod stand-in.
"""

import uuid

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.podstandin import POD_TOKEN, PodProtocolStandIn
from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site


USER = ("viewer",)


def _pod_process(site: ServiceSite, standin: PodProtocolStandIn) -> uuid.UUID:
    rtnval = site.add_process(lifecycle_state="active", remote_control_address=standin.address,
                              control_credential=POD_TOKEN)
    return rtnval


@testbase.attach.parameter(create_service_site, identifier='site')
def test_unauthenticated_request_returns_401(site: ServiceSite):
    process_id = site.add_process()
    assert site.request("GET", "/api/v1/processes/{}/portals".format(process_id)).status == 401
    assert site.request("POST", "/api/v1/processes/{}/portals/p/activate".format(process_id)).status == 401


@testbase.attach.parameter(create_service_site, identifier='site')
def test_list_portals_returns_the_pods_portals(site: ServiceSite):
    standin = PodProtocolStandIn()
    try:
        standin.portals = {"core.user_login": True, "billing.process_payment": False}
        process_id = _pod_process(site, standin)

        response = site.request("GET", "/api/v1/processes/{}/portals".format(process_id), roles=USER)

        assert response.status == 200
        assert response.content["total"] == 2
        assert {p["name"]: p["active"] for p in response.content["portals"]} == standin.portals
        assert standin.requests[0]["token"] == POD_TOKEN
    finally:
        standin.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_activate_portal_success(site: ServiceSite):
    standin = PodProtocolStandIn()
    try:
        process_id = _pod_process(site, standin)

        response = site.request("POST", "/api/v1/processes/{}/portals/core.user_login/activate".format(process_id),
                                body={"once": True, "capture_id": "cap-1"}, roles=USER)

        assert response.status == 200, response
        assert response.content["active"] is True
        assert standin.portals["core.user_login"] is True
        assert standin.requests[-1]["params"] == {"name": "core.user_login", "once": True, "capture_id": "cap-1"}
    finally:
        standin.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_deactivate_portal_success(site: ServiceSite):
    standin = PodProtocolStandIn()
    try:
        standin.portals = {"core.user_login": True}
        process_id = _pod_process(site, standin)

        response = site.request("POST", "/api/v1/processes/{}/portals/core.user_login/deactivate".format(process_id),
                                roles=USER)

        assert response.status == 200
        assert standin.portals["core.user_login"] is False
    finally:
        standin.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_bulk_activate_deactivate(site: ServiceSite):
    standin = PodProtocolStandIn()
    try:
        process_id = _pod_process(site, standin)
        path = "/api/v1/processes/{}/portals/".format(process_id)

        activated = site.request("POST", path + "activate", body={"portal_names": ["a", "b"]}, roles=USER)
        assert activated.status == 200
        assert activated.content["results"] == {"a": True, "b": True}

        deactivated = site.request("POST", path + "deactivate", body={"portal_names": ["a"]}, roles=USER)
        assert deactivated.content["results"] == {"a": True}
        assert standin.portals["a"] is False and standin.portals["b"] is True

        assert site.request("POST", path + "activate", body={"portal_names": []}, roles=USER).status == 400
    finally:
        standin.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_pod_refusal_and_unreachable_pod_are_gateway_errors(site: ServiceSite):
    standin = PodProtocolStandIn(token="another-credential")
    try:
        refused = _pod_process(site, standin)
        response = site.request("POST", "/api/v1/processes/{}/portals/p/activate".format(refused), roles=USER)
        assert response.status == 502
    finally:
        standin.close()

    unreachable = site.add_process(pid=99, lifecycle_state="active", remote_control_address=standin.address)
    assert site.request("GET", "/api/v1/processes/{}/portals".format(unreachable), roles=USER).status == 502
    assert site.request("GET", "/api/v1/processes/{}/portals".format(uuid.uuid4()), roles=USER).status == 404
    no_address = site.add_process(pid=100, remote_control_address=None)
    assert site.request("GET", "/api/v1/processes/{}/portals".format(no_address), roles=USER).status == 409


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
