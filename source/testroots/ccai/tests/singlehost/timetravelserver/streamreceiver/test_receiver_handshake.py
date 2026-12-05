"""
    .. module:: ccai.tests.singlehost.timetravelserver.streamreceiver.test_receiver_handshake
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The stream handshake (server spec S3.1, pod F2.2, decision D18/D28), the
               handshake timeout and pending-connection cap (MYT-290), and the listener's
               secure default with TLS (MYT-255, decision D2).  Listeners bind 127.0.0.1 only.
"""

import datetime
import os
import shutil
import socket
import ssl
import tempfile
import threading
import time

from ccai.errors.exceptions import ConfigurationError, SkipError
from ccai.testshared.assertions import assert_raises
from ccai.testshared.timetravelserver.podformat import POD_CALL, encode_handshake, encode_pod_record, read_reply_line

from ccai.timetravelserver.persistence.server_config_store import CONFIG_SCHEMA
from ccai.timetravelserver.persistence.trace_storage import FilesystemTraceStorage
from ccai.timetravelserver.streamreceiver.base_receiver import StreamHandshake
from ccai.timetravelserver.streamreceiver.session_lifecycle import StreamSessionLifecycle
from ccai.timetravelserver.streamreceiver.tcp_receiver import TcpStreamReceiver, create_tcp_stream_receiver


class RecordingSession:
    """
        Records the handshake it was created with and reads the stream to its end.
    """

    created = []

    def __init__(self, sock, handshake):
        self.sock = sock
        self.handshake = handshake
        self.data = b""
        self.done = threading.Event()
        RecordingSession.created.append(self)

    def run(self):
        try:
            while True:
                chunk = self.sock.recv(4096)
                if not chunk:
                    break
                self.data += chunk
        except OSError:
            # The test closed the connection; the session simply ends.
            pass
        finally:
            self.done.set()


def _default_config(**overrides):
    config = {key: schema["default"] for key, schema in CONFIG_SCHEMA.items()}
    config.update(overrides)
    return config


def test_receiver_accepts_s31_json_line_handshake():
    RecordingSession.created = []
    tokens = []

    def auth(token):
        tokens.append(token)
        return token == "secret"

    receiver = TcpStreamReceiver("127.0.0.1", 0, 4, auth, RecordingSession)
    receiver.start()
    try:
        client = socket.create_connection(("127.0.0.1", receiver.port), timeout=3.0)
        record = encode_pod_record(POD_CALL, filename="/app/m.py", lineno=3,
                                   payload={"function_name": "f", "args": [], "kwargs": None})
        # The pod sends its handshake and waits for the reply before streaming; the records that
        # follow must reach the session intact (none consumed by the handshake reader).
        client.sendall(encode_handshake("secret", "proc-1", "capture_01"))
        assert read_reply_line(client) == {"status": "ok"}
        client.sendall(record)
        client.shutdown(socket.SHUT_WR)

        for _ in range(50):
            if RecordingSession.created and RecordingSession.created[0].done.is_set():
                break
            time.sleep(0.05)
        client.close()

        assert tokens == ["secret"]
        assert len(RecordingSession.created) == 1
        session = RecordingSession.created[0]
        assert session.handshake == StreamHandshake(token="secret", process_id="proc-1", session_id="capture_01")
        assert session.data == record
    finally:
        receiver.stop()


def test_receiver_rejects_malformed_handshake_with_error_line():
    RecordingSession.created = []
    receiver = TcpStreamReceiver("127.0.0.1", 0, 4, lambda token: True, RecordingSession)
    receiver.start()
    try:
        client = socket.create_connection(("127.0.0.1", receiver.port), timeout=3.0)
        client.sendall(encode_handshake("secret", "proc-1", "../../etc/passwd"))
        reply = read_reply_line(client)
        client.close()

        assert reply["status"] == "error"
        assert RecordingSession.created == []
    finally:
        receiver.stop()


def test_idle_unauthenticated_connection_is_closed():
    # MYT-290: a connection that never sends its handshake is closed after the handshake timeout.
    receiver = TcpStreamReceiver("127.0.0.1", 0, 4, lambda token: True, RecordingSession,
                                 handshake_timeout=0.5)
    receiver.start()
    try:
        client = socket.create_connection(("127.0.0.1", receiver.port), timeout=2.0)
        client.settimeout(5.0)
        closed = False
        try:
            closed = client.recv(1) == b""
        except socket.timeout:
            closed = False
        except ConnectionResetError:
            closed = True
        client.close()
        assert closed, "the receiver kept an idle pre-handshake connection open"
    finally:
        receiver.stop()


def test_pending_handshakes_do_not_use_session_slots():
    # MYT-290: idle pre-handshake connections are capped separately and can not take the
    # slots of established sessions.
    RecordingSession.created = []
    receiver = TcpStreamReceiver("127.0.0.1", 0, 1, lambda token: True, RecordingSession,
                                 max_pending_handshakes=2, handshake_timeout=5.0)
    receiver.start()
    idle = []
    try:
        idle.append(socket.create_connection(("127.0.0.1", receiver.port), timeout=3.0))
        time.sleep(0.1)

        client = socket.create_connection(("127.0.0.1", receiver.port), timeout=3.0)
        client.sendall(encode_handshake("secret", "proc-1", None))
        assert read_reply_line(client) == {"status": "ok"}
        client.close()
    finally:
        for sock in idle:
            sock.close()
        receiver.stop()


def test_non_loopback_bind_requires_tls_or_explicit_opt_out():
    # MYT-255 / D2: refused before any socket is bound.
    receiver = TcpStreamReceiver("0.0.0.0", 0, 4, lambda token: True, RecordingSession)
    with assert_raises(ConfigurationError, match="non-loopback"):
        receiver.start()

    with assert_raises(ConfigurationError, match="non-loopback"):
        create_tcp_stream_receiver(_default_config(listen_address="0.0.0.0"),
                                   auth_callback=lambda token: True, session_factory=RecordingSession)


def test_default_configuration_binds_loopback():
    receiver = create_tcp_stream_receiver(_default_config(stream_receiver_port=0),
                                          auth_callback=lambda token: True, session_factory=RecordingSession)
    assert receiver.host == "127.0.0.1"
    assert receiver.ssl_context is None


def test_tls_enabled_without_certificate_fails_startup():
    with assert_raises(ConfigurationError, match="tls_cert_path"):
        create_tcp_stream_receiver(_default_config(tls_enabled=True),
                                   auth_callback=lambda token: True, session_factory=RecordingSession)

    with assert_raises(ConfigurationError, match="does not name a file"):
        create_tcp_stream_receiver(_default_config(tls_enabled=True, tls_cert_path="/no/such/cert.pem",
                                                   tls_key_path="/no/such/key.pem"),
                                   auth_callback=lambda token: True, session_factory=RecordingSession)


def _write_self_signed_certificate(directory: str):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    import ipaddress

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = os.path.join(directory, "cert.pem")
    key_path = os.path.join(directory, "key.pem")
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    return cert_path, key_path


def test_tls_receiver_persists_a_stream():
    try:
        import cryptography  # noqa: F401
    except ImportError:
        raise SkipError(reason="the 'cryptography' package is needed to create a test certificate")

    base = tempfile.mkdtemp(prefix="ttserver_tls_")
    try:
        cert_path, key_path = _write_self_signed_certificate(base)
        storage = FilesystemTraceStorage(os.path.join(base, "store"))
        finished = []

        def session_factory(sock, handshake):
            rtnval = StreamSessionLifecycle(sock, handshake, storage, on_finalized=finished.append)
            return rtnval

        config = _default_config(stream_receiver_port=0, tls_enabled=True, tls_cert_path=cert_path,
                                 tls_key_path=key_path)
        receiver = create_tcp_stream_receiver(config, auth_callback=lambda token: token == "secret",
                                              session_factory=session_factory)
        receiver.start()
        try:
            client_context = ssl.create_default_context(cafile=cert_path)
            raw = socket.create_connection(("127.0.0.1", receiver.port), timeout=3.0)
            client = client_context.wrap_socket(raw, server_hostname="127.0.0.1")
            record = encode_pod_record(POD_CALL, filename="/app/m.py", lineno=3,
                                       payload={"function_name": "f", "args": [], "kwargs": None})
            client.sendall(encode_handshake("secret", "proc-1", "tls_capture"))
            assert read_reply_line(client) == {"status": "ok"}
            client.sendall(record)
            client.close()

            for _ in range(60):
                if finished:
                    break
                time.sleep(0.05)
        finally:
            receiver.stop()

        assert len(finished) == 1
        assert storage.read(finished[0]) == record
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
