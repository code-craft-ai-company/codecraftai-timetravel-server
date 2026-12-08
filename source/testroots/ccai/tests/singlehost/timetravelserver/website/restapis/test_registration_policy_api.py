"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_registration_policy_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The pod endpoints refuse (403) a credential acting on a process another credential
               registered, and a remote_control_address that is not the connection's peer address
               (MYT-288, decision D78).
"""

import ccai.testbase as testbase

from ccai.testshared.timetravelserver.site import ServiceSite, create_service_site

from ccai.timetravelserver.persistence.models import RegisteredProcess
from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore


def _registration(token: str, *, address: str = "127.0.0.1:9876", host: str = "worker-1") -> dict:
    rtnval = {
        "credential_token": token,
        "host": host,
        "pid": 4242,
        "application_name": "app.py",
        "pod_version": "1.4.0",
        "remote_control_address": address,
        "instance_credential": "pod-instance-secret",
    }
    return rtnval


def _processes(site: ServiceSite):
    session = site.session_factory()
    try:
        rtnval = session.query(RegisteredProcess).all()
    finally:
        session.close()
    return rtnval


@testbase.attach.parameter(create_service_site, identifier='site')
def test_another_credential_is_forbidden_on_a_registered_process(site: ServiceSite):
    _, owner_token = site.add_pod_credential("pod-a")
    _, other_token = site.add_pod_credential("pod-b")
    response = site.request("POST", "/api/v1/processes/register", body=_registration(owner_token))
    assert response.status == 201
    process_id = response.content["process_id"]

    refused = [
        site.request("POST", "/api/v1/processes/register", body=_registration(other_token, address="127.0.0.1:1")),
        site.request("POST", "/api/v1/processes/heartbeat", body={"process_id": process_id, "credential_token": other_token}),
        site.request("POST", "/api/v1/processes/unregister", body={"process_id": process_id, "credential_token": other_token}),
    ]
    for response in refused:
        assert response.status == 403, response
        assert other_token not in str(response.content) and owner_token not in str(response.content)

    processes = _processes(site)
    assert len(processes) == 1
    assert processes[0].remote_control_address == "127.0.0.1:9876"
    assert processes[0].lifecycle_state == "registered"

    # The owning credential re-registers the same host and pid: the record is updated.
    response = site.request("POST", "/api/v1/processes/register", body=_registration(owner_token, address="127.0.0.1:9877"))
    assert (response.status, response.content["process_id"]) == (201, process_id)
    assert _processes(site)[0].remote_control_address == "127.0.0.1:9877"


@testbase.attach.parameter(create_service_site, identifier='site')
def test_remote_control_address_must_match_the_peer(site: ServiceSite):
    _, token = site.add_pod_credential()
    peer = ("192.0.2.10", 51515)

    response = site.request("POST", "/api/v1/processes/register", body=_registration(token, address="198.51.100.7:9876"),
                            client=peer)
    assert response.status == 403
    assert "allow_remote_control_address_mismatch" in str(response.content)
    assert token not in str(response.content) and "pod-instance-secret" not in str(response.content)

    response = site.request("POST", "/api/v1/processes/register", body=_registration(token, address="pod.example:9876"),
                            client=peer)
    assert response.status == 403
    assert _processes(site) == []

    response = site.request("POST", "/api/v1/processes/register", body=_registration(token, address="192.0.2.10:9876"),
                            client=peer)
    assert response.status == 201

    # A loopback peer keeps registering a loopback address.
    response = site.request("POST", "/api/v1/processes/register",
                            body=_registration(token, address="127.0.0.1:9876", host="worker-2"), client=("127.0.0.1", 40000))
    assert response.status == 201


@testbase.attach.parameter(create_service_site, identifier='site')
def test_remote_control_address_mismatch_opt_out(site: ServiceSite):
    _, token = site.add_pod_credential()
    session = site.session_factory()
    try:
        assert ServerConfigStore(session).get("allow_remote_control_address_mismatch") is False
        assert ServerConfigStore(session).set("allow_remote_control_address_mismatch", True)
    finally:
        session.close()

    response = site.request("POST", "/api/v1/processes/register", body=_registration(token, address="198.51.100.7:9876"),
                            client=("192.0.2.10", 51515))
    assert response.status == 201


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
