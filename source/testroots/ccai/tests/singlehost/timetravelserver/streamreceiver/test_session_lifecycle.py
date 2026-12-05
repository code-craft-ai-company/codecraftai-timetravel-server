"""
    .. module:: ccai.tests.singlehost.timetravelserver.streamreceiver.test_session_lifecycle
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Tests for the StreamSessionLifecycle.
"""

import os
import shutil
import socket
import tempfile
import threading
import time

from ccai.testshared.timetravelserver.podformat import POD_CALL, encode_pod_record

from ccai.timetravelserver.persistence.trace_storage import FilesystemTraceStorage
from ccai.timetravelserver.persistence.trace_storage.backend_abc import TraceStorageBackend
from ccai.timetravelserver.streamreceiver.base_receiver import StreamHandshake
from ccai.timetravelserver.streamreceiver.session_lifecycle import StreamSessionLifecycle

class MockStorageBackend(TraceStorageBackend):
    """
        An in-memory TraceStorageBackend (write / append / finalize) that records the calls.
    """

    def __init__(self):
        self.data = bytearray()
        self.session_ids = []
        self.finalized = []
        self.committed = False

    def write(self, data, session_id):
        self.session_ids.append(session_id)
        self.data.extend(data)
        return f"temp/{session_id}"

    def append(self, reference, data):
        self.data.extend(data)
        return True

    def finalize(self, reference):
        self.finalized.append(reference)
        self.committed = True
        return reference.replace("temp/", "final/")

    def read(self, reference):
        return bytes(self.data)

    def list_references(self):
        return []

    def delete(self, reference):
        return False

    def exists(self, reference):
        return False

    def list_expired(self, cutoff_time):
        return []

def test_session_full_lifecycle():
    server_sock, client_sock = socket.socketpair()
    storage = MockStorageBackend()

    session = StreamSessionLifecycle(server_sock, "token123", storage)

    # Run session in background
    session_thread = threading.Thread(target=session.run, daemon=True)
    session_thread.start()

    # Client sends data
    test_data = b"chunk1 chunk2"
    client_sock.sendall(test_data)

    time.sleep(0.1)

    # Client closes
    client_sock.close()

    # Session thread should exit
    session_thread.join(timeout=1.0)

    assert storage.data == test_data
    assert storage.committed == True

def test_session_never_writes_control_frames():
    # The stream carries no control frames (decision D18/D28, MYT-522): payload text such as
    # "FLUSH" is stored as received and nothing is sent back to the pod.
    server_sock, client_sock = socket.socketpair()
    storage = MockStorageBackend()

    session = StreamSessionLifecycle(server_sock, "token123", storage)

    session_thread = threading.Thread(target=session.run, daemon=True)
    session_thread.start()

    record = encode_pod_record(POD_CALL, filename="/app/cache.py", lineno=10,
                               payload={"function_name": "configure", "args": ["CACHE_FLUSH_INTERVAL"],
                                        "kwargs": None})
    client_sock.sendall(b"data FLUSH" + record)
    client_sock.shutdown(socket.SHUT_WR)

    session_thread.join(timeout=2.0)

    client_sock.settimeout(1.0)
    received = b""
    try:
        while True:
            chunk = client_sock.recv(4096)
            if not chunk:
                break
            received += chunk
    except (socket.timeout, OSError):
        # Nothing to read: the session sent no reply.
        pass
    client_sock.close()

    assert received == b""
    assert bytes(storage.data) == b"data FLUSH" + record
    assert storage.committed == True

def test_session_abrupt_disconnect():
    server_sock, client_sock = socket.socketpair()
    storage = MockStorageBackend()

    session = StreamSessionLifecycle(server_sock, "token123", storage)

    session_thread = threading.Thread(target=session.run, daemon=True)
    session_thread.start()

    client_sock.sendall(b"part1")
    time.sleep(0.1)

    # Simulate abrupt disconnect (RST)
    client_sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b'\x01\x00\x00\x00\x00\x00\x00\x00')
    client_sock.close()

    session_thread.join(timeout=1.0)

    assert storage.data == b"part1"
    assert storage.committed == True # Should commit whatever it had

def test_session_partial_write_retry_logic():
    # We'll simulate partial writes from the socket's perspective.
    server_sock, client_sock = socket.socketpair()
    storage = MockStorageBackend()

    session = StreamSessionLifecycle(server_sock, "token123", storage)

    session_thread = threading.Thread(target=session.run, daemon=True)
    session_thread.start()

    client_sock.sendall(b"partial")
    time.sleep(0.1)
    client_sock.sendall(b"_write")

    time.sleep(0.1)
    client_sock.close()

    session_thread.join(timeout=1.0)
    assert storage.data == b"partial_write"
    assert storage.committed == True

def test_session_finalize_commits_data_atomically():
    server_sock, client_sock = socket.socketpair()
    storage = MockStorageBackend()
    finalized = []

    session = StreamSessionLifecycle(server_sock, "token123", storage, on_finalized=finalized.append)

    session_thread = threading.Thread(target=session.run, daemon=True)
    session_thread.start()

    client_sock.sendall(b"data")
    time.sleep(0.1)

    assert storage.committed == False # Not committed yet

    client_sock.close()
    session_thread.join(timeout=1.0)

    assert storage.committed == True # Finalized and committed
    assert len(storage.finalized) == 1
    assert finalized == [session.final_reference]

def test_session_stores_under_handshake_session_id():
    server_sock, client_sock = socket.socketpair()
    storage = MockStorageBackend()
    handshake = StreamHandshake(token="token123", process_id="proc-1", session_id="capture_01")

    client_sock.sendall(b"data")
    client_sock.shutdown(socket.SHUT_WR)
    session = StreamSessionLifecycle(server_sock, handshake, storage)
    session.run()
    client_sock.close()

    assert storage.session_ids == ["capture_01"]
    assert session.final_reference == "final/capture_01"

def test_session_persists_stream_with_filesystem_storage():
    # MYT-138: the session drives the real TraceStorageBackend interface.
    base = tempfile.mkdtemp(prefix="ttserver_session_")
    try:
        storage = FilesystemTraceStorage(base)
        server_sock, client_sock = socket.socketpair()
        payload = b"trace-bytes-0123456789" * 500
        handshake = StreamHandshake(token="secret", process_id="proc-1", session_id="sess_1")

        session = StreamSessionLifecycle(server_sock, handshake, storage)
        session_thread = threading.Thread(target=session.run, daemon=True)
        session_thread.start()

        client_sock.sendall(payload)
        client_sock.shutdown(socket.SHUT_WR)
        session_thread.join(timeout=5.0)
        client_sock.close()

        assert session.final_reference is not None
        assert storage.read(session.final_reference) == payload
        assert os.path.dirname(session.final_reference) == str(storage.final_dir)
        assert os.listdir(storage.temp_dir) == []
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
