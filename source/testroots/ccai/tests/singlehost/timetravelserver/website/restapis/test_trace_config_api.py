"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_trace_config_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The trace configuration API (server spec S5.3) through webworks requests, backed
               by TraceConfigService talking to a 127.0.0.1 pod stand-in (pod F5.1 fields,
               decision D18/D28).
"""

import uuid

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.podstandin import POD_TOKEN, PodProtocolStandIn
from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site


USER = ("viewer",)


@testbase.attach.parameter(create_service_site, identifier='site')
def test_unauthenticated_request_returns_401(site: ServiceSite):
    process_id = site.add_process()
    assert site.request("GET", "/api/v1/processes/{}/trace-config".format(process_id)).status == 401


@testbase.attach.parameter(create_service_site, identifier='site')
def test_get_returns_the_pods_configuration(site: ServiceSite):
    standin = PodProtocolStandIn()
    try:
        process_id = site.add_process(lifecycle_state="active", remote_control_address=standin.address,
                                      control_credential=POD_TOKEN)

        response = site.request("GET", "/api/v1/processes/{}/trace-config".format(process_id), roles=USER)

        assert response.status == 200
        assert response.content["configuration"] == standin.configuration
    finally:
        standin.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_get_for_unknown_process_is_404(site: ServiceSite):
    assert site.request("GET", "/api/v1/processes/{}/trace-config".format(uuid.uuid4()), roles=USER).status == 404


@testbase.attach.parameter(create_service_site, identifier='site')
def test_put_updates_configuration(site: ServiceSite):
    standin = PodProtocolStandIn()
    try:
        process_id = site.add_process(lifecycle_state="active", remote_control_address=standin.address,
                                      control_credential=POD_TOKEN)

        response = site.request("PUT", "/api/v1/processes/{}/trace-config".format(process_id),
                                body={"trace_lines": True}, roles=USER)

        assert response.status == 200
        assert response.content["configuration"]["trace_lines"] is True
        assert standin.configuration["trace_lines"] is True
        assert standin.requests[-1]["params"] == {"trace_lines": True}
    finally:
        standin.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_invalid_configuration_values_return_400(site: ServiceSite):
    process_id = site.add_process(lifecycle_state="active")
    path = "/api/v1/processes/{}/trace-config".format(process_id)

    assert site.request("PUT", path, body={"granularity": "line"}, roles=USER).status == 400
    assert site.request("PUT", path, body={"trace_lines": "yes"}, roles=USER).status == 400
    assert site.request("PUT", path, body={}, roles=USER).status == 400


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
