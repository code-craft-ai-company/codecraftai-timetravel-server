"""
    .. module:: ccai.tests.singlehost.timetravelserver.streamreceiver.test_stream_router
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Tests for the StreamRouter.
"""

import threading
from ccai.timetravelserver.streamreceiver.stream_router import StreamRouter

class MockStorageBackend:
    """
        Stand-in for a TraceStorageBackend (write / append / finalize).
    """

    def __init__(self, process_id, session_id):
        self.process_id = process_id
        self.session_id = session_id
        self.data = bytearray()
        self.committed = False

    def write(self, data, session_id):
        self.data.extend(data)
        return f"temp/{session_id}"

    def append(self, reference, data):
        self.data.extend(data)
        return True

    def finalize(self, reference):
        self.committed = True
        return reference.replace("temp/", "final/")

class MockSessionUpdater:
    def __init__(self):
        self.updates = {}

    def update_data_reference(self, session_id, uri):
        self.updates[session_id] = uri

def test_routing_creates_separate_storage_for_different_processes():
    def storage_factory(p_id, s_id):
        return MockStorageBackend(p_id, s_id)

    router = StreamRouter(storage_backend_factory=storage_factory)

    writer1 = router.route_stream("proc1", "sess1")
    writer2 = router.route_stream("proc2", "sess1")

    assert writer1.storage_backend.process_id == "proc1"
    assert writer2.storage_backend.process_id == "proc2"
    assert writer1 is not writer2

    assert router.get_data_reference("proc1", "sess1") is writer1
    assert router.get_data_reference("proc2", "sess1") is writer2

def test_routing_creates_separate_storage_for_different_sessions():
    def storage_factory(p_id, s_id):
        return MockStorageBackend(p_id, s_id)

    router = StreamRouter(storage_backend_factory=storage_factory)

    writer1 = router.route_stream("proc1", "sess1")
    writer2 = router.route_stream("proc1", "sess2")

    assert writer1.storage_backend.session_id == "sess1"
    assert writer2.storage_backend.session_id == "sess2"
    assert writer1 is not writer2

def test_concurrent_routing_operations_are_thread_safe():
    def storage_factory(p_id, s_id):
        import time
        time.sleep(0.01) # Simulate some work
        return MockStorageBackend(p_id, s_id)

    router = StreamRouter(storage_backend_factory=storage_factory)

    storages = []

    def worker(p_id, s_id):
        st = router.route_stream(p_id, s_id)
        storages.append(st)

    threads = []
    for i in range(10):
        t = threading.Thread(target=worker, args=(f"proc{i}", f"sess{i}"))
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    assert len(storages) == 10
    assert len(router._routing_table) == 10

    # Check concurrent get
    assert router.get_data_reference("proc5", "sess5") is not None

def test_finalize_route_updates_session_data_reference():
    def storage_factory(p_id, s_id):
        return MockStorageBackend(p_id, s_id)

    updater = MockSessionUpdater()
    router = StreamRouter(storage_backend_factory=storage_factory, session_updater=updater)

    writer = router.route_stream("proc1", "sess1")
    writer.append(b"trace")

    assert router.get_data_reference("proc1", "sess1") is writer

    router.finalize_route("proc1", "sess1", "file:///path/to/data")

    assert writer.storage_backend.committed == True
    assert updater.updates["sess1"] == "file:///path/to/data"
    assert router.get_data_reference("proc1", "sess1") is None # Removed from routing table

def test_finalize_route_records_the_final_storage_reference():
    # MYT-138: finalizing a route finalizes the stored trace and records the backend's final reference.
    def storage_factory(p_id, s_id):
        return MockStorageBackend(p_id, s_id)

    updater = MockSessionUpdater()
    router = StreamRouter(storage_backend_factory=storage_factory, session_updater=updater)

    writer = router.route_stream("proc1", "sess1")
    writer.append(b"part1")
    writer.append(b"part2")

    reference = router.finalize_route("proc1", "sess1")

    assert reference == "final/sess1"
    assert updater.updates["sess1"] == "final/sess1"
    assert bytes(writer.storage_backend.data) == b"part1part2"


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
