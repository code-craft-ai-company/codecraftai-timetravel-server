"""
    .. module:: ccai.tests.singlehost.timetravelserver.registration.test_remote_control_address
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: A registration's remote_control_address must name the address the registration
               came from (MYT-288, decision D78), unless the server setting
               allow_remote_control_address_mismatch opts out.
"""

import ccai.testbase as testbase

from ccai.testshared.assertions import assert_raises
from ccai.testshared.factories.timetravelserver.memorydatabase import MemoryDatabase, create_memory_database

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import RegisteredProcess
from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore
from ccai.timetravelserver.registration.service import RegistrationService, RemoteControlAddressRefusedError
from ccai.timetravelserver.registration.service import check_remote_control_address


def _accepted(address: str, peer) -> bool:
    try:
        check_remote_control_address(address, peer, allow_mismatch=False)
        rtnval = True
    except RemoteControlAddressRefusedError:
        rtnval = False
    return rtnval


def test_loopback_peers_may_register_loopback_addresses():
    for address in ("127.0.0.1:9876", "localhost:9876", "[::1]:9876", "127.0.0.2:9876"):
        for peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1", None):
            assert _accepted(address, peer), (address, peer)


def test_address_must_be_the_peer_ip():
    assert _accepted("192.0.2.10:9876", "192.0.2.10")
    assert _accepted("[2001:db8::5]:9876", "2001:db8::5")
    assert _accepted("192.0.2.10:9876", "::ffff:192.0.2.10")

    assert not _accepted("198.51.100.7:9876", "192.0.2.10")
    # A remote pod can not point the server at the server's own loopback services.
    assert not _accepted("127.0.0.1:9876", "192.0.2.10")
    # A local caller can not point the server at another host.
    assert not _accepted("198.51.100.7:9876", "127.0.0.1")
    assert not _accepted("198.51.100.7:9876", None)
    assert not _accepted("0.0.0.0:9876", "192.0.2.10")


def test_host_names_are_not_resolved():
    with assert_raises(RemoteControlAddressRefusedError, match="host names are not resolved") as capture:
        check_remote_control_address("pod-host.example:9876", "192.0.2.10", allow_mismatch=False)
    assert "allow_remote_control_address_mismatch" in str(capture.exception)


def test_opt_out_allows_any_address():
    check_remote_control_address("198.51.100.7:9876", "192.0.2.10", allow_mismatch=True)
    check_remote_control_address("pod-host.example:9876", "192.0.2.10", allow_mismatch=True)


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_registration_refuses_a_mismatched_address_unless_opted_out(db: MemoryDatabase):
    credential_store = CredentialStore(db.session)
    _, token = credential_store.create("pod")
    service = RegistrationService(db.session, credential_store)

    with assert_raises(RemoteControlAddressRefusedError) as capture:
        service.register(token, "worker-1", 4242, "app", "1.5.0", "198.51.100.7:9876",
                         instance_credential="pod-secret", peer_address="192.0.2.10")
    assert token not in str(capture.exception) and "pod-secret" not in str(capture.exception)
    assert db.session.query(RegisteredProcess).count() == 0

    service.register(token, "worker-1", 4242, "app", "1.5.0", "192.0.2.10:9876", peer_address="192.0.2.10")

    assert ServerConfigStore(db.session).set("allow_remote_control_address_mismatch", True)
    service.register(token, "worker-2", 4243, "app", "1.5.0", "198.51.100.7:9876", peer_address="192.0.2.10")
    assert db.session.query(RegisteredProcess).count() == 2


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
