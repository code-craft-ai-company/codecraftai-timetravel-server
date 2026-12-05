"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_server_config_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The server configuration API (server spec S5.7) through webworks requests,
               backed by ServerConfigStore.
"""

from types import SimpleNamespace

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site

from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore

from ccai.timetravelwebsite.restapis.versions.v1.feature.server_config import ServerConfigAPI


ADMIN = ("admin",)


def test_blueprint_policy_denies_authenticated_non_admin():
    # MYT-256: webworks enforces AccessPolicy.check(subject); the blueprint must require 'admin'.
    viewer = SimpleNamespace(is_authenticated=True, roles={"viewer"}, scopes=set())
    admin = SimpleNamespace(is_authenticated=True, roles={"admin"}, scopes=set())

    assert ServerConfigAPI.access_policy.check(viewer) is False
    assert ServerConfigAPI.access_policy.check(admin) is True


@testbase.attach.parameter(create_service_site, identifier='site')
def test_unauthenticated_and_non_admin_requests_are_refused(site: ServiceSite):
    assert site.request("GET", "/api/v1/config").status == 401
    assert site.request("GET", "/api/v1/config", roles=("viewer",)).status == 403
    assert site.request("PUT", "/api/v1/config/data_retention_days", body={"value": 7}, roles=("viewer",)).status == 403


@testbase.attach.parameter(create_service_site, identifier='site')
def test_get_all_configs_lists_every_key_with_defaults(site: ServiceSite):
    response = site.request("GET", "/api/v1/config", roles=ADMIN)

    assert response.status == 200
    entries = {e["key"]: e for e in response.content["configuration"]}
    assert entries["listen_address"]["value"] == "127.0.0.1"
    assert entries["data_retention_days"] == {"key": "data_retention_days", "value": 30, "type": "int", "default": 30}


@testbase.attach.parameter(create_service_site, identifier='site')
def test_get_specific_config(site: ServiceSite):
    response = site.request("GET", "/api/v1/config/heartbeat_timeout_seconds", roles=ADMIN)
    assert response.status == 200
    assert response.content["value"] == 30

    assert site.request("GET", "/api/v1/config/missing_key", roles=ADMIN).status == 404


@testbase.attach.parameter(create_service_site, identifier='site')
def test_update_config_is_stored(site: ServiceSite):
    response = site.request("PUT", "/api/v1/config/data_retention_days", body={"value": 7}, roles=ADMIN)

    assert response.status == 200
    assert response.content["value"] == 7
    session = site.session_factory()
    try:
        assert ServerConfigStore(session).get("data_retention_days") == 7
    finally:
        session.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_update_config_type_validation(site: ServiceSite):
    assert site.request("PUT", "/api/v1/config/data_retention_days", body={"value": "7"}, roles=ADMIN).status == 400
    assert site.request("PUT", "/api/v1/config/data_retention_days", body={"value": True}, roles=ADMIN).status == 400
    assert site.request("PUT", "/api/v1/config/tls_enabled", body={"value": 1}, roles=ADMIN).status == 400
    assert site.request("PUT", "/api/v1/config/tls_enabled", body={}, roles=ADMIN).status == 400
    assert site.request("PUT", "/api/v1/config/missing_key", body={"value": 1}, roles=ADMIN).status == 404


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
