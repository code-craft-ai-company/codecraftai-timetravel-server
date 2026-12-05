"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_credential_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The credential management API (server spec S5.6) through webworks requests,
               backed by CredentialStore (decision D33: MYT-256, MYT-257).
"""

from types import SimpleNamespace

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import Credential

from ccai.timetravelwebsite.restapis.versions.v1.feature.credentials import CredentialAPI


ADMIN = ("admin",)
VIEWER = ("viewer",)


def _create(site: ServiceSite, label: str) -> dict:
    response = site.request("POST", "/api/v1/credentials", body={"label": label}, roles=ADMIN)
    assert response.status == 200, response
    return response.content


def test_blueprint_policy_denies_authenticated_non_admin():
    # MYT-256: webworks enforces AccessPolicy.check(subject); the blueprint must require 'admin'.
    viewer = SimpleNamespace(is_authenticated=True, roles={"viewer"}, scopes=set())
    admin = SimpleNamespace(is_authenticated=True, roles={"admin"}, scopes=set())

    assert CredentialAPI.access_policy.check(viewer) is False
    assert CredentialAPI.access_policy.check(admin) is True
    assert CredentialAPI.access_policy.check(None) is False


@testbase.attach.parameter(create_service_site, identifier='site')
def test_unauthenticated_request_is_401(site: ServiceSite):
    assert site.request("GET", "/api/v1/credentials").status == 401
    assert site.request("POST", "/api/v1/credentials", body={"label": "x"}).status == 401


@testbase.attach.parameter(create_service_site, identifier='site')
def test_non_admin_receives_403(site: ServiceSite):
    assert site.request("GET", "/api/v1/credentials", roles=VIEWER).status == 403
    assert site.request("POST", "/api/v1/credentials", body={"label": "x"}, roles=VIEWER).status == 403


@testbase.attach.parameter(create_service_site, identifier='site')
def test_list_does_not_expose_tokens(site: ServiceSite):
    _create(site, "ci-server")

    response = site.request("GET", "/api/v1/credentials", roles=ADMIN)

    assert response.status == 200
    assert response.content["total"] == 1
    item = response.content["credentials"][0]
    assert item["label"] == "ci-server" and item["status"] == "active"
    assert "token" not in item and "token_hash" not in item


@testbase.attach.parameter(create_service_site, identifier='site')
def test_create_returns_random_token_once_and_stores_only_its_hash(site: ServiceSite):
    first = _create(site, "a")
    second = _create(site, "b")

    # MYT-257: random, not derived from the public id, and different for every credential.
    for issued in (first, second):
        assert len(issued["token"]) >= 32
        assert issued["id"] not in issued["token"]
    assert first["token"] != second["token"]

    session = site.session_factory()
    try:
        stored = {str(c.id): c.token_hash for c in session.query(Credential).all()}
        assert first["token"] not in stored.values()
        assert CredentialStore(session).validate(first["token"]).label == "a"
    finally:
        session.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_created_token_is_not_derived_from_id(site: ServiceSite):
    # The verifier's MYT-257 repro, on the CredentialStore-backed API.
    first = _create(site, "a")
    token = first["token"]
    assert first["id"] not in token and len(token) >= 32, "token {!r} is derived from id {!r}".format(token, first["id"])


@testbase.attach.parameter(create_service_site, identifier='site')
def test_rotate_issues_a_new_working_token_and_revokes_the_old(site: ServiceSite):
    issued = _create(site, "pod")

    response = site.request("POST", "/api/v1/credentials/{}/rotate".format(issued["id"]), roles=ADMIN)

    assert response.status == 200
    rotated = response.content
    assert rotated["replaces"] == issued["id"] and rotated["id"] != issued["id"]
    assert rotated["token"] != issued["token"] and rotated["label"] == "pod"

    session = site.session_factory()
    try:
        store = CredentialStore(session)
        assert store.validate(issued["token"]) is None
        assert store.validate(rotated["token"]) is not None
    finally:
        session.close()


@testbase.attach.parameter(create_service_site, identifier='site')
def test_rotate_of_revoked_credential_is_409(site: ServiceSite):
    issued = _create(site, "pod")
    site.request("POST", "/api/v1/credentials/{}/revoke".format(issued["id"]), roles=ADMIN)

    response = site.request("POST", "/api/v1/credentials/{}/rotate".format(issued["id"]), roles=ADMIN)

    assert response.status == 409
    assert "token" not in (response.content or {})


@testbase.attach.parameter(create_service_site, identifier='site')
def test_revoke_marks_credential_as_revoked(site: ServiceSite):
    issued = _create(site, "pod")

    response = site.request("POST", "/api/v1/credentials/{}/revoke".format(issued["id"]), roles=ADMIN)

    assert response.status == 200
    assert response.content["status"] == "revoked"
    assert site.request("POST", "/api/v1/credentials/{}/revoke".format(issued["id"]), roles=ADMIN).status == 409


@testbase.attach.parameter(create_service_site, identifier='site')
def test_delete_revoked_credential(site: ServiceSite):
    issued = _create(site, "pod")
    path = "/api/v1/credentials/{}".format(issued["id"])

    assert site.request("DELETE", path, roles=ADMIN).status == 409

    site.request("POST", path + "/revoke", roles=ADMIN)
    assert site.request("DELETE", path, roles=ADMIN).status == 200
    assert site.request("GET", "/api/v1/credentials", roles=ADMIN).content["total"] == 0
    assert site.request("DELETE", path, roles=ADMIN).status == 404


@testbase.attach.parameter(create_service_site, identifier='site')
def test_create_after_delete_does_not_overwrite_existing_credential(site: ServiceSite):
    # MYT-257: ids are never re-used while a record holds them.
    ids = [_create(site, label)["id"] for label in ("one", "two", "three")]
    site.request("POST", "/api/v1/credentials/{}/revoke".format(ids[1]), roles=ADMIN)
    site.request("DELETE", "/api/v1/credentials/{}".format(ids[1]), roles=ADMIN)

    new_id = _create(site, "four")["id"]

    labels = {c["id"]: c["label"] for c in site.request("GET", "/api/v1/credentials", roles=ADMIN).content["credentials"]}
    assert new_id not in ids
    assert labels == {ids[0]: "one", ids[2]: "three", new_id: "four"}


@testbase.attach.parameter(create_service_site, identifier='site')
def test_create_rejects_a_malformed_body(site: ServiceSite):
    assert site.request("POST", "/api/v1/credentials", body={}, roles=ADMIN).status == 400
    assert site.request("POST", "/api/v1/credentials", body={"label": "x", "expires_in_days": 0}, roles=ADMIN).status == 400
    assert site.request("POST", "/api/v1/credentials/not-a-uuid/rotate", roles=ADMIN).status == 404


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
