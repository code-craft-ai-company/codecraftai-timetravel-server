"""
    .. module:: ccai.tests.singlehost.timetravelserver.streamreceiver.test_deserializer
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Tests for the HybridFormatDeserializer reading the pod's F1.3 records
               (decision D18/D28: JSON payloads, never pickle).
"""

import io
import pickle
import tempfile

from ccai.testshared.timetravelserver.podformat import (
    POD_CALL,
    POD_EXCEPTION,
    POD_LINE,
    POD_PORTAL_ENTER,
    POD_PORTAL_EXIT,
    POD_RETURN,
    POD_VARIABLE_SNAPSHOT,
    encode_pod_record,
    encode_raw_record,
)

from ccai.timetravelserver.streamreceiver.deserializer import HybridFormatDeserializer
from ccai.timetravelserver.tracedata.events import (
    EventType, CallEvent, ReturnEvent, LineEvent, VariableSnapshotEvent, ExceptionEvent, PortalEnterEvent
)


class _PickleGadget:
    """
        A pickle payload that, under a stock ``pickle.loads``, would resolve and
        call ``eval`` -- i.e. a real remote-code-execution gadget.  Used to prove
        the deserializer never unpickles a payload.
    """

    def __reduce__(self):
        rtnval = (eval, ("__import__('builtins').setattr(__import__('builtins'), 'MYTHOS_GADGET_RAN', True)",))
        return rtnval


def _read(data: bytes, portal_name: str = "port1"):
    deserializer = HybridFormatDeserializer()
    rtnval = list(deserializer.deserialize_stream(io.BytesIO(data), "proc1", "sess1", portal_name))
    return rtnval


def test_deserializer_call_event():
    data = encode_pod_record(POD_CALL, filename="/app/module.py", lineno=42, timestamp_ns=1_000_500_000_000,
                             payload={"function_name": "handler", "args": [1, "a"], "kwargs": {"k": 2}})

    events = _read(data)

    assert len(events) == 1
    event = events[0]
    assert isinstance(event, CallEvent)
    assert event.event_type == EventType.CALL
    assert event.timestamp == 1000.5
    assert event.process_id == "proc1"
    assert event.session_id == "sess1"
    assert event.portal_name == "port1"
    assert event.function_name == "handler"
    assert event.file_name == "/app/module.py"
    assert event.line_number == 42
    assert event.arguments == {"args": [1, "a"], "kwargs": {"k": 2}}

def test_deserializer_return_event():
    data = encode_pod_record(POD_RETURN, filename="test_file.py", lineno=15, timestamp_ns=1_001_000_000_000,
                             payload={"function_name": "test_func", "return_value": 42})

    events = _read(data)

    assert len(events) == 1
    event = events[0]
    assert isinstance(event, ReturnEvent)
    assert event.event_type == EventType.RETURN
    assert event.timestamp == 1001.0
    assert event.function_name == "test_func"
    assert event.return_value == 42

def test_deserializer_line_event_has_no_payload():
    data = encode_pod_record(POD_LINE, filename="test.py", lineno=20, timestamp_ns=1_003_000_000_000)

    events = _read(data)

    assert len(events) == 1
    event = events[0]
    assert isinstance(event, LineEvent)
    assert event.event_type == EventType.LINE
    assert event.timestamp == 1003.0
    assert event.file_name == "test.py"
    assert event.line_number == 20

def test_deserializer_variable_snapshot_yields_one_event_per_variable():
    payload = {"local_variables": {"count": 5, "name": "x", "conn": {"$type": "socket.socket", "$repr": "<socket>"}}}
    data = encode_pod_record(POD_VARIABLE_SNAPSHOT, filename="f.py", lineno=7, payload=payload)

    events = _read(data)

    assert all(isinstance(event, VariableSnapshotEvent) for event in events)
    by_name = {event.variable_name: (event.value_repr, event.value_type) for event in events}
    assert by_name == {"count": ("5", "int"), "name": ("'x'", "str"), "conn": ("<socket>", "socket.socket")}

def test_deserializer_keeps_pod_exception_events():
    data = encode_pod_record(POD_EXCEPTION, filename="/app/module.py", lineno=43,
                             payload={"function_name": "handler", "exception_type": "ValueError",
                                      "exception_value": "bad", "traceback_str": "tb"})
    data += encode_pod_record(POD_CALL, filename="/app/module.py", lineno=44,
                              payload={"function_name": "next_call", "args": [], "kwargs": None})

    events = _read(data)

    assert len(events) == 2
    assert isinstance(events[0], ExceptionEvent)
    assert events[0].event_type == EventType.EXCEPTION
    assert events[0].exception_type == "ValueError"
    assert isinstance(events[1], CallEvent)
    assert events[1].arguments == {"args": [], "kwargs": {}}

def test_deserializer_portal_markers_carry_their_portal_name():
    data = encode_pod_record(POD_PORTAL_ENTER, payload={"portal_name": "core.login"})
    data += encode_pod_record(POD_PORTAL_EXIT, payload={"portal_name": "core.login"})

    events = _read(data, portal_name="outer")

    assert [e.event_type for e in events] == [EventType.PORTAL_ENTER, EventType.PORTAL_EXIT]
    assert isinstance(events[0], PortalEnterEvent)
    assert [e.portal_name for e in events] == ["core.login", "core.login"]

def test_deserializer_incremental_stream():
    data = encode_pod_record(POD_CALL, filename="f.py", lineno=1, payload={"function_name": "f1", "args": [], "kwargs": None})
    data += encode_pod_record(POD_RETURN, filename="f.py", lineno=2, payload={"function_name": "f1", "return_value": 1})

    events = _read(data)

    assert len(events) == 2
    assert isinstance(events[0], CallEvent)
    assert isinstance(events[1], ReturnEvent)

def test_deserializer_corrupted_payload_skipped():
    data = encode_pod_record(POD_CALL, filename="f.py", lineno=1, payload={"function_name": "f1", "args": [], "kwargs": None})
    data += encode_raw_record(POD_RETURN, b"corrupted json data", filename="f.py", lineno=2)
    data += encode_pod_record(POD_CALL, filename="f.py", lineno=1, payload={"function_name": "f2", "args": [], "kwargs": None})

    events = _read(data)

    # Should get events 1 and 3, skip 2
    assert len(events) == 2
    assert events[0].function_name == "f1"
    assert events[1].function_name == "f2"

def test_deserializer_unknown_event_type_skipped():
    data = encode_pod_record(200, filename="f.py", lineno=1, payload={"anything": 1})
    data += encode_pod_record(POD_CALL, filename="f.py", lineno=1, payload={"function_name": "f2", "args": [], "kwargs": None})

    events = _read(data)

    assert [e.function_name for e in events] == ["f2"]

def test_deserializer_truncated_record_ends_stream():
    data = encode_pod_record(POD_CALL, filename="f.py", lineno=1, payload={"function_name": "f1", "args": [], "kwargs": None})
    data += encode_pod_record(POD_CALL, filename="f.py", lineno=1, payload={"function_name": "f2", "args": [], "kwargs": None})[:-5]

    events = _read(data)

    assert [e.function_name for e in events] == ["f1"]

def test_deserializer_never_unpickles_a_payload():
    # A payload in the old pickle format -- here an RCE gadget -- is skipped, never executed,
    # and the deserializer continues with the next record.
    import builtins

    gadget_bytes = pickle.dumps(_PickleGadget())
    data = encode_raw_record(POD_CALL, gadget_bytes, filename="f.py", lineno=1)
    data += encode_pod_record(POD_CALL, filename="f.py", lineno=1, payload={"function_name": "safe_func", "args": [], "kwargs": None})

    events = _read(data)

    assert len(events) == 1
    assert events[0].function_name == "safe_func"
    assert not getattr(builtins, "MYTHOS_GADGET_RAN", False)

def test_deserializer_round_trip():
    deserializer = HybridFormatDeserializer()

    with tempfile.TemporaryFile() as f:
        f.write(encode_pod_record(POD_CALL, filename="f.py", lineno=1, timestamp_ns=1_000_000_000,
                                  payload={"function_name": "f", "args": [], "kwargs": None}))
        f.write(encode_pod_record(POD_RETURN, filename="f.py", lineno=2, timestamp_ns=2_000_000_000,
                                  payload={"function_name": "f", "return_value": 42}))
        f.seek(0)

        events = list(deserializer.deserialize_stream(f, "p1", "s1", "port1"))

        assert len(events) == 2
        assert isinstance(events[0], CallEvent)
        assert isinstance(events[1], ReturnEvent)
        assert events[0].function_name == "f"
        assert events[1].return_value == 42


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
