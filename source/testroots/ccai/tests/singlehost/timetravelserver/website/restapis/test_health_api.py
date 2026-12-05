"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_health_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The server health API (server spec S5.8) through webworks requests.
"""

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site


@testbase.attach.parameter(create_service_site, identifier='site')
def test_health_endpoint_returns_correct_structure(site: ServiceSite):
    data = site.request("GET", "/api/v1/health").content

    for key in ("status", "uptime_seconds", "registered_process_count", "active_session_count", "components"):
        assert key in data
    assert set(data["components"]) == {"database", "storage_backend", "stream_receiver"}


@testbase.attach.parameter(create_service_site, identifier='site')
def test_healthy_status_reports_counts(site: ServiceSite):
    process_id = site.add_process(pid=1, lifecycle_state="active")
    site.add_process(pid=2, lifecycle_state="disconnected")
    site.add_trace_session(process_id, status="active")

    data = site.request("GET", "/api/v1/health").content

    assert data["status"] == "healthy"
    assert data["components"]["database"] == "ok"
    assert data["registered_process_count"] == 1
    assert data["active_session_count"] == 1


def test_degraded_status_when_a_component_is_missing():
    from ccai.testshared.timetravelserver.site import ServiceSite as Site

    site = Site(with_trace_storage=False)
    try:
        data = site.request("GET", "/api/v1/health").content
        assert data["status"] == "degraded"
        assert data["components"]["storage_backend"] == "not_configured"
    finally:
        site.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_no_authentication_is_required(site: ServiceSite):
    assert site.request("GET", "/api/v1/health").status == 200


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
