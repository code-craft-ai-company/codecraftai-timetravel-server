"""
    .. module:: ccai.tests.singlehost.timetravelserver.registration.test_process_ownership
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: A registered process belongs to the pod credential that registered it (MYT-288,
               decision D78): heartbeats from another credential are refused, a record written
               before 1.5.0 is claimed by the first credential that touches it, and a credential
               rotation hands the processes to the replacement credential.
"""

import uuid

import ccai.testbase as testbase

from ccai.testshared.assertions import assert_raises
from ccai.testshared.factories.timetravelserver.memorydatabase import MemoryDatabase, create_memory_database

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import RegisteredProcess
from ccai.timetravelserver.registration.heartbeat import HeartbeatService
from ccai.timetravelserver.registration.service import ProcessOwnershipError, RegistrationService


def _register(db: MemoryDatabase, token: str, host: str = "h1", pid: int = 100) -> str:
    service = RegistrationService(db.session, CredentialStore(db.session))
    process_id, _ = service.register(token, host, pid, "app", "1.5.0", "127.0.0.1:9876")
    return process_id


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_heartbeat_from_another_credential_is_refused(db: MemoryDatabase):
    credential_store = CredentialStore(db.session)
    _, owner_token = credential_store.create("pod-a")
    _, other_token = credential_store.create("pod-b")
    process_id = _register(db, owner_token)
    heartbeat = HeartbeatService(db.session, credential_store)

    with assert_raises(ProcessOwnershipError, match="another credential") as capture:
        heartbeat.receive(other_token, process_id)
    assert other_token not in str(capture.exception)

    db.session.expire_all()
    process = db.session.query(RegisteredProcess).filter_by(id=uuid.UUID(process_id)).one()
    assert process.lifecycle_state == "registered"
    assert process.last_heartbeat_at is None

    heartbeat.receive(owner_token, process_id)
    db.session.expire_all()
    assert db.session.query(RegisteredProcess).filter_by(id=uuid.UUID(process_id)).one().lifecycle_state == "active"


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_heartbeat_claims_a_record_written_before_owners_existed(db: MemoryDatabase):
    credential_store = CredentialStore(db.session)
    first, first_token = credential_store.create("pod-a")
    _, other_token = credential_store.create("pod-b")
    process = RegisteredProcess(host="h1", pid=100, remote_control_address="127.0.0.1:9876", lifecycle_state="active")
    db.session.add(process)
    db.session.commit()
    process_id = str(process.id)
    heartbeat = HeartbeatService(db.session, credential_store)

    heartbeat.receive(first_token, process_id)

    db.session.expire_all()
    assert db.session.query(RegisteredProcess).filter_by(id=uuid.UUID(process_id)).one().owner_credential_id == first.id
    with assert_raises(ProcessOwnershipError):
        heartbeat.receive(other_token, process_id)


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_rotated_credential_keeps_its_processes(db: MemoryDatabase):
    credential_store = CredentialStore(db.session)
    old, old_token = credential_store.create("pod-a")
    process_id = _register(db, old_token)

    new, new_token = credential_store.rotate(str(old.id))

    db.session.expire_all()
    process = db.session.query(RegisteredProcess).filter_by(id=uuid.UUID(process_id)).one()
    assert process.owner_credential_id == new.id
    HeartbeatService(db.session, credential_store).receive(new_token, process_id)
    assert _register(db, new_token) == process_id


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
