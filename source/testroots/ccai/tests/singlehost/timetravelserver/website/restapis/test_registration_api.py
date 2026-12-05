"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.restapis.test_registration_api
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The pod registration, unregistration and heartbeat endpoints (server specs
               S1.1-S1.3, the contract codecraftai-timetravel-pod 1.4.0 speaks, decision
               D18/D28), dispatched through a webworks Router and Dispatcher.
"""

import json
import uuid

from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import ccai.testbase as testbase

from ccai.webworks.routing.dispatcher import Dispatcher
from ccai.webworks.routing.request import Request
from ccai.webworks.routing.router import Router

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import Base, RegisteredProcess

from ccai.timetravelwebsite.restapis.versions.v1.feature.registration import ProcessRegistrationAPI
from ccai.timetravelwebsite.services import configure_site_services, reset_site_services


class RegistrationSite:
    """
        A dispatcher serving the registration blueprint over an in-memory database.
    """

    def __init__(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)

        session = self.session_factory()
        _, self.token = CredentialStore(session).create("pod")
        session.close()

        configure_site_services(session_factory=self.session_factory)

        router = Router()
        ProcessRegistrationAPI.register(router)
        self.dispatcher = Dispatcher(router)
        return

    def post(self, leaf: str, body) -> tuple:
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        request = Request("POST", "/api/v1/processes/" + leaf, body=body,
                          headers={"content-type": "application/json", "host": "localhost"})
        response = self.dispatcher.dispatch(request)
        content = json.loads(response.body) if response.body else None
        rtnval = (response.status_code, content)
        return rtnval

    def processes(self):
        session = self.session_factory()
        try:
            rtnval = session.query(RegisteredProcess).all()
        finally:
            session.close()
        return rtnval

    def close(self):
        reset_site_services()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        return


@testbase.register.resource_factory()
def create_registration_site() -> Generator[RegistrationSite, None, None]:
    site = RegistrationSite()
    yield site
    site.close()


def _pod_registration(token: str) -> dict:
    # The body codecraftai-timetravel-pod 1.4.0 sends (remote/registration.py build_register_payload).
    rtnval = {
        "credential_token": token,
        "host": "worker-1",
        "pid": 4242,
        "application_name": "app.py",
        "pod_version": "1.4.0",
        "remote_control_address": "127.0.0.1:9876",
        "instance_credential": "pod-instance-secret",
    }
    return rtnval


@testbase.attach.parameter(create_registration_site, identifier='site')
def test_pod_registration_is_accepted_and_stored(site: RegistrationSite):
    status, content = site.post("register", _pod_registration(site.token))

    assert status == 201
    assert content["status"] == "registered"
    uuid.UUID(content["process_id"])

    processes = site.processes()
    assert len(processes) == 1
    assert str(processes[0].id) == content["process_id"]
    assert processes[0].remote_control_address == "127.0.0.1:9876"
    assert processes[0].control_credential == "pod-instance-secret"


@testbase.attach.parameter(create_registration_site, identifier='site')
def test_registration_with_invalid_credential_is_401(site: RegistrationSite):
    status, _ = site.post("register", _pod_registration("not-a-credential"))

    assert status == 401
    assert site.processes() == []


@testbase.attach.parameter(create_registration_site, identifier='site')
def test_registration_with_malformed_body_is_400(site: RegistrationSite):
    body = _pod_registration(site.token)
    body["pid"] = "4242"
    status, _ = site.post("register", body)
    assert status == 400

    body = _pod_registration(site.token)
    body["remote_control_address"] = "no-port"
    status, _ = site.post("register", body)
    assert status == 400

    status, _ = site.post("register", b"not json")
    assert status == 400

    assert site.processes() == []


@testbase.attach.parameter(create_registration_site, identifier='site')
def test_heartbeat_and_unregister_use_the_assigned_process_id(site: RegistrationSite):
    _, content = site.post("register", _pod_registration(site.token))
    process_id = content["process_id"]

    status, content = site.post("heartbeat", {"process_id": process_id, "credential_token": site.token})
    assert (status, content) == (200, {"status": "ok"})
    assert site.processes()[0].lifecycle_state == "active"

    status, content = site.post("unregister", {"process_id": process_id, "credential_token": site.token})
    assert (status, content) == (200, {"process_id": process_id, "status": "disconnected"})
    assert site.processes()[0].lifecycle_state == "disconnected"


@testbase.attach.parameter(create_registration_site, identifier='site')
def test_heartbeat_for_unknown_process_is_404(site: RegistrationSite):
    status, _ = site.post("heartbeat", {"process_id": str(uuid.uuid4()), "credential_token": site.token})
    assert status == 404

    status, _ = site.post("heartbeat", {"process_id": str(uuid.uuid4()), "credential_token": "bad"})
    assert status == 401


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
