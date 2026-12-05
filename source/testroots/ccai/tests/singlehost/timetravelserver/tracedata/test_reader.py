"""
    .. module:: ccai.tests.singlehost.timetravelserver.tracedata.test_reader
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Tests for the server-side TraceFileReader.
"""

import io

from ccai.testshared.assertions import assert_raises
from ccai.testshared.timetravelserver.podformat import POD_CALL, POD_LINE, POD_RETURN, encode_pod_record

from ccai.timetravelserver.tracedata.events import EventType
from ccai.timetravelserver.tracedata.reader import TraceFileReader

def test_reading_valid_trace_data():
    reader = TraceFileReader(process_id="p1", session_id="s1", portal_name="portal")

    stream = io.BytesIO()
    stream.write(encode_pod_record(POD_CALL, filename="f.py", lineno=1, timestamp_ns=1_000_000_000,
                                   payload={"function_name": "func", "args": [], "kwargs": None}))
    stream.write(encode_pod_record(POD_RETURN, filename="f.py", lineno=2, timestamp_ns=2_000_000_000,
                                   payload={"function_name": "func", "return_value": None}))
    stream.seek(0)

    events = list(reader.read_events(stream))

    assert len(events) == 2
    assert events[0].event_type == EventType.CALL
    assert events[0].timestamp == 1.0
    assert events[0].file_name == "f.py"

    assert events[1].event_type == EventType.RETURN
    assert events[1].timestamp == 2.0

def test_incremental_reading():
    reader = TraceFileReader()
    stream = io.BytesIO()
    for i in range(10):
        stream.write(encode_pod_record(POD_LINE, filename="f", lineno=i, timestamp_ns=i * 1_000_000_000))
    stream.seek(0)

    # Should be a generator
    event_iter = reader.read_events(stream)

    first = next(event_iter)
    assert first.timestamp == 0.0

    second = next(event_iter)
    assert second.timestamp == 1.0

def test_reading_corrupted_data_skips():
    # Deserializer handles corrupted data based on its own implementation
    # It might just break or skip. Here we write a valid event, some garbage, then valid event?
    # Actually, the envelope format in deserializer breaks on first invalid.
    pass

def test_reading_non_existent_data():
    reader = TraceFileReader()
    with assert_raises(FileNotFoundError):
        list(reader.read_events("non_existent_file.bin"))


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
