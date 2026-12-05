"""
    .. module:: ccai.tests.singlehost.timetravelserver.registration.test_heartbeat
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Tests for the HeartbeatService and HealthChecker.
"""

import datetime
import uuid

import ccai.testbase as testbase

from ccai.testshared.assertions import assert_raises
from ccai.testshared.factories.timetravelserver.memorydatabase import MemoryDatabase, create_memory_database

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import RegisteredProcess
from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore
from ccai.timetravelserver.registration.service import UnauthorizedError, ProcessNotFoundError
from ccai.timetravelserver.registration.heartbeat import HeartbeatService, HealthChecker


def create_test_process(session, state="registered", registered_at=None, last_heartbeat_at=None):
    process = RegisteredProcess(
        host="localhost",
        pid=1234,
        application_name="test_app",
        pod_version="1.0.0",
        remote_control_address="localhost:8080",
        lifecycle_state=state
    )
    if registered_at:
        process.registered_at = registered_at
    if last_heartbeat_at:
        process.last_heartbeat_at = last_heartbeat_at
    session.add(process)
    session.commit()
    return process


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_heartbeat_updates_timestamp_and_state(db: MemoryDatabase):
    db_session = db.session
    credential_store = CredentialStore(db_session)
    heartbeat_service = HeartbeatService(db_session, credential_store)

    _, token = credential_store.create("test_cred")
    process = create_test_process(db_session)

    assert process.last_heartbeat_at is None
    assert process.lifecycle_state == "registered"

    heartbeat_service.receive(credential_token=token, process_id=str(process.id))

    db_session.refresh(process)
    assert process.last_heartbeat_at is not None
    assert process.lifecycle_state == "active"


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_heartbeat_invalid_credentials(db: MemoryDatabase):
    credential_store = CredentialStore(db.session)
    heartbeat_service = HeartbeatService(db.session, credential_store)

    with assert_raises(UnauthorizedError):
        heartbeat_service.receive(credential_token="invalid", process_id=str(uuid.uuid4()))


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_heartbeat_unknown_process_id(db: MemoryDatabase):
    credential_store = CredentialStore(db.session)
    heartbeat_service = HeartbeatService(db.session, credential_store)

    _, token = credential_store.create("test_cred")
    with assert_raises(ProcessNotFoundError):
        heartbeat_service.receive(credential_token=token, process_id=str(uuid.uuid4()))


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_health_checker_transitions_active_to_stale(db: MemoryDatabase):
    db_session = db.session
    config_store = ServerConfigStore(db_session)
    checker = HealthChecker(db.session_factory, config_store)

    now = datetime.datetime.utcnow()
    timeout = config_store.get("heartbeat_timeout_seconds")
    last_hb = now - datetime.timedelta(seconds=timeout + 5)

    process = create_test_process(db_session, state="active", last_heartbeat_at=last_hb)

    checker.check_all()

    db_session.refresh(process)
    assert process.lifecycle_state == "stale"


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_health_checker_transitions_stale_to_unreachable(db: MemoryDatabase):
    db_session = db.session
    config_store = ServerConfigStore(db_session)
    checker = HealthChecker(db.session_factory, config_store)

    now = datetime.datetime.utcnow()
    timeout = config_store.get("heartbeat_timeout_seconds")
    last_hb = now - datetime.timedelta(seconds=(2 * timeout) + 5)

    process = create_test_process(db_session, state="stale", last_heartbeat_at=last_hb)

    checker.check_all()

    db_session.refresh(process)
    assert process.lifecycle_state == "unreachable"


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_health_checker_does_not_affect_recent_heartbeats(db: MemoryDatabase):
    db_session = db.session
    config_store = ServerConfigStore(db_session)
    checker = HealthChecker(db.session_factory, config_store)

    now = datetime.datetime.utcnow()
    timeout = config_store.get("heartbeat_timeout_seconds")
    last_hb = now - datetime.timedelta(seconds=timeout - 5)

    process = create_test_process(db_session, state="active", last_heartbeat_at=last_hb)

    checker.check_all()

    db_session.refresh(process)
    assert process.lifecycle_state == "active"

class _FixedConfig:
    def __init__(self, timeout):
        self.timeout = timeout

    def get(self, key):
        return self.timeout


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_health_checker_does_not_reschedule_after_stop(db: MemoryDatabase):
    # MYT-881: stop() during a running check must end the schedule.
    import threading
    import time

    checker = HealthChecker(db.session_factory, _FixedConfig(2))  # interval 1 s
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def blocking_check_all():
        calls.append(time.monotonic())
        entered.set()
        release.wait(5.0)

    checker.check_all = blocking_check_all
    checker.start()
    try:
        assert entered.wait(3.0), "first health check never ran"
        checker.stop()
        release.set()
        time.sleep(2.5)
        assert len(calls) == 1, "health checks kept running after stop(): {} calls".format(len(calls))
    finally:
        release.set()
        checker.stop()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_health_checker_keeps_running_after_a_failed_check(db: MemoryDatabase):
    # MYT-881: an exception in one check is logged and the schedule continues.
    import threading

    checker = HealthChecker(db.session_factory, _FixedConfig(2))  # interval 1 s
    second = threading.Event()
    calls = []

    def failing_check_all():
        calls.append(1)
        if len(calls) >= 2:
            second.set()
        raise RuntimeError("database unavailable")

    checker.check_all = failing_check_all
    checker.start()
    try:
        assert second.wait(4.0), "the schedule ended after a failed check"
    finally:
        checker.stop()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_health_checker_reads_its_timeout_through_sessions_of_its_own(db: MemoryDatabase):
    # MYT-881: without a config store the timeout is read through a fresh session from the
    # factory (never a Session shared with another thread), and a stored value is honoured.
    import datetime
    from ccai.timetravelserver.persistence.models import RegisteredProcess

    setup = db.session_factory()
    ServerConfigStore(setup).set("heartbeat_timeout_seconds", 600)
    old = datetime.datetime.utcnow() - datetime.timedelta(seconds=120)
    setup.add(RegisteredProcess(host="h", pid=1, application_name="a", pod_version="1",
                                lifecycle_state="active", last_heartbeat_at=old, registered_at=old))
    setup.commit()
    setup.close()

    created = []

    def recording_factory():
        session = db.session_factory()
        created.append(session)
        return session

    checker = HealthChecker(recording_factory)
    checker.check_all()
    assert checker._read_timeout() == 600

    verify = db.session_factory()
    try:
        # 120 s without a heartbeat is within the stored 600 s timeout (the default is 30 s).
        assert verify.query(RegisteredProcess).filter_by(host="h").one().lifecycle_state == "active"
    finally:
        verify.close()
    assert len(created) == 2
    assert db.session not in created

if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
