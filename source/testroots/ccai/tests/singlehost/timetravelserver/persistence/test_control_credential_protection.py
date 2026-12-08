"""
    .. module:: ccai.tests.singlehost.timetravelserver.persistence.test_control_credential_protection
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The per-process control credentials are encrypted at rest (MYT-288, decision
               D78): the startup check, the encryption of plaintext rows written by earlier
               releases, key rotation, and the decrypted credential presented to the pod.
"""

import os
import subprocess
import sys
import tempfile
import shutil

from cryptography.fernet import Fernet
from sqlalchemy import text

import ccai.testbase as testbase

from ccai.errors.exceptions import ConfigurationError

from ccai.testshared.assertions import assert_raises
from ccai.testshared.factories.timetravelserver.memorydatabase import MemoryDatabase, create_memory_database
from ccai.testshared.timetravelserver.processes import add_sample_process
from ccai.testshared.timetravelserver.podstandin import POD_TOKEN, PodProtocolStandIn

from ccai.timetravelserver.debugcontrol.command_dispatcher import CommandDispatcher
from ccai.timetravelserver.debugcontrol.portal_discovery import PortalDiscoveryService
from ccai.timetravelserver.persistence.control_credential_protection import ControlCredentialCipher
from ccai.timetravelserver.persistence.control_credential_protection import configure_control_credential_cipher
from ccai.timetravelserver.persistence.control_credential_protection import establish_control_credential_protection
from ccai.timetravelserver.persistence.models import RegisteredProcess
from ccai.timetravelserver.registration.process_registry import ProcessRegistry


def _stored(db: MemoryDatabase, process_id) -> str:
    """
        The raw value of the control_credential column.
    """
    session = db.session_factory()
    try:
        rtnval = session.execute(text("SELECT control_credential FROM registered_processes WHERE id = :id"),
                                 {"id": process_id.hex}).scalar_one()
    finally:
        session.close()
    return rtnval


def _credential(db: MemoryDatabase, process_id) -> str:
    session = db.session_factory()
    try:
        rtnval = session.query(RegisteredProcess).filter_by(id=process_id).one().control_credential
    finally:
        session.close()
    return rtnval


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_startup_without_key_or_opt_out_is_a_configuration_error(db: MemoryDatabase):
    with assert_raises(ConfigurationError) as capture:
        establish_control_credential_protection(db.session_factory, key=None, allow_plaintext=False)
    message = str(capture.exception)
    assert "TIMETRAVEL_CONTROL_CREDENTIAL_KEY" in message
    assert "allow_plaintext_control_credentials" in message


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_credentials_are_stored_encrypted_and_read_decrypted(db: MemoryDatabase):
    try:
        establish_control_credential_protection(db.session_factory, key=Fernet.generate_key().decode(),
                                                allow_plaintext=False)
        process_id = add_sample_process(db.session_factory, control_credential="pod-a-secret")

        stored = _stored(db, process_id)
        assert stored.startswith("enc:v1:")
        assert "pod-a-secret" not in stored
        assert _credential(db, process_id) == "pod-a-secret"
    finally:
        configure_control_credential_cipher(None)


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_startup_encrypts_plaintext_rows_of_earlier_releases(db: MemoryDatabase):
    try:
        legacy_id = add_sample_process(db.session_factory, control_credential="legacy-secret")
        assert _stored(db, legacy_id) == "legacy-secret"

        establish_control_credential_protection(db.session_factory, key=Fernet.generate_key().decode(),
                                                allow_plaintext=False)

        assert _stored(db, legacy_id).startswith("enc:v1:")
        assert _credential(db, legacy_id) == "legacy-secret"
    finally:
        configure_control_credential_cipher(None)


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_key_rotation_reencrypts_with_the_new_key(db: MemoryDatabase):
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    try:
        establish_control_credential_protection(db.session_factory, key=old_key, allow_plaintext=False)
        process_id = add_sample_process(db.session_factory, control_credential="pod-secret")

        establish_control_credential_protection(db.session_factory, key=new_key + "," + old_key, allow_plaintext=False)

        assert ControlCredentialCipher.from_setting(new_key).decrypt(_stored(db, process_id)) == "pod-secret"
        establish_control_credential_protection(db.session_factory, key=new_key, allow_plaintext=False)
        assert _credential(db, process_id) == "pod-secret"
    finally:
        configure_control_credential_cipher(None)


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_wrong_or_missing_key_for_encrypted_rows_is_a_configuration_error(db: MemoryDatabase):
    try:
        establish_control_credential_protection(db.session_factory, key=Fernet.generate_key().decode(),
                                                allow_plaintext=False)
        add_sample_process(db.session_factory, control_credential="pod-secret")
        configure_control_credential_cipher(None)

        with assert_raises(ConfigurationError, match="TIMETRAVEL_CONTROL_CREDENTIAL_KEY") as capture:
            establish_control_credential_protection(db.session_factory, key=Fernet.generate_key().decode(),
                                                    allow_plaintext=False)
        assert "pod-secret" not in str(capture.exception)

        with assert_raises(ConfigurationError, match="TIMETRAVEL_CONTROL_CREDENTIAL_KEY"):
            establish_control_credential_protection(db.session_factory, key=None, allow_plaintext=True)
    finally:
        configure_control_credential_cipher(None)


def test_malformed_key_is_a_configuration_error_that_does_not_echo_it():
    with assert_raises(ConfigurationError, match="not a Fernet key") as capture:
        ControlCredentialCipher.from_setting("not-a-key-but-a-secret-value")
    assert "not-a-key-but-a-secret-value" not in str(capture.exception)


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_plaintext_opt_out_stores_plaintext(db: MemoryDatabase):
    cipher = establish_control_credential_protection(db.session_factory, key=None, allow_plaintext=True)

    assert cipher is None
    process_id = add_sample_process(db.session_factory, control_credential="pod-secret")
    assert _stored(db, process_id) == "pod-secret"


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_dispatcher_presents_the_decrypted_credential(db: MemoryDatabase):
    standin = PodProtocolStandIn()
    try:
        establish_control_credential_protection(db.session_factory, key=Fernet.generate_key().decode(),
                                                allow_plaintext=False)
        process_id = add_sample_process(db.session_factory, lifecycle_state="active",
                                        remote_control_address=standin.address, control_credential=POD_TOKEN)
        assert _stored(db, process_id) != POD_TOKEN

        PortalDiscoveryService(db.session_factory, CommandDispatcher(timeout_seconds=3.0),
                               ProcessRegistry(db.session_factory)).discover(process_id)

        assert standin.requests[0]["token"] == POD_TOKEN
    finally:
        configure_control_credential_cipher(None)
        standin.close()


def test_service_refuses_to_start_without_a_key_and_starts_with_one():
    # The web application persona is process-global, so the application is built in child
    # processes with their own presence directory and database.  No listener is opened.
    presence_dir = tempfile.mkdtemp(prefix="ttserver_presence_")
    try:
        script = (
            "import timetravel_service_main as m\n"
            "m.create_service_app(presence_dir={!r}, start_health_checker=False)\n"
            "print('started')\n"
        ).format(presence_dir)
        env = {k: v for k, v in os.environ.items()
               if k not in ("TIMETRAVEL_CONTROL_CREDENTIAL_KEY", "TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS")}

        result = subprocess.run([sys.executable, "-B", "-c", script], cwd=presence_dir, env=env,
                                capture_output=True, text=True, timeout=120)
        assert result.returncode != 0
        assert "ConfigurationError" in result.stderr
        assert "TIMETRAVEL_CONTROL_CREDENTIAL_KEY" in result.stderr
        assert "allow_plaintext_control_credentials" in result.stderr

        env["TIMETRAVEL_CONTROL_CREDENTIAL_KEY"] = Fernet.generate_key().decode()
        result = subprocess.run([sys.executable, "-B", "-c", script], cwd=presence_dir, env=env,
                                capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stderr[-4000:]
        assert result.stdout.strip().splitlines()[-1] == "started"
    finally:
        shutil.rmtree(presence_dir, ignore_errors=True)


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
