"""
    .. module:: ccai.testshared.timetravelserver.podformat
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Builds byte streams in the wire format the time travel pod sends (pod F1.3 records
               and the F2.2 stream handshake), for the stream receiver and trace reader tests.
"""

import json
import struct

from typing import Optional


# codecraftai-timetravel-pod traceserializer.ENVELOPE_FORMAT
POD_ENVELOPE_FORMAT = "!BQQIII"

# codecraftai-timetravel-pod traceevents.EventType
POD_CALL = 1
POD_RETURN = 2
POD_LINE = 3
POD_VARIABLE_SNAPSHOT = 4
POD_PORTAL_ENTER = 5
POD_PORTAL_EXIT = 6
POD_GATEWAY_START = 7
POD_GATEWAY_STOP = 8
POD_EXCEPTION = 9


def encode_pod_record(event_type: int, *, filename: str = "", lineno: int = 0, payload: Optional[dict] = None,
                      timestamp_ns: int = 1_000_000_000, thread_id: int = 7) -> bytes:
    """
        Encode one F1.3 record the way the pod's TraceSerializer does: the envelope, the UTF-8
        filename and a compact JSON payload.

        :param event_type: The pod's integer event type.
        :param filename: The source file name.
        :param lineno: The line number.
        :param payload: The payload object, or None for a record without payload.
        :param timestamp_ns: The record's timestamp in nanoseconds.
        :param thread_id: The record's thread id.

        :returns: The encoded record.
    """
    if payload is not None:
        payload_bytes = json.dumps(payload, ensure_ascii=True, allow_nan=False,
                                   separators=(",", ":")).encode("utf-8")
    else:
        payload_bytes = b""
    filename_bytes = filename.encode("utf-8")
    envelope = struct.pack(POD_ENVELOPE_FORMAT, event_type, timestamp_ns, thread_id,
                           len(filename_bytes), lineno, len(payload_bytes))
    rtnval = envelope + filename_bytes + payload_bytes
    return rtnval


def encode_raw_record(event_type: int, payload_bytes: bytes, *, filename: str = "", lineno: int = 0,
                      timestamp_ns: int = 1_000_000_000, thread_id: int = 7) -> bytes:
    """
        Encode an F1.3 record around arbitrary payload bytes (for corrupt-payload tests).
    """
    filename_bytes = filename.encode("utf-8")
    envelope = struct.pack(POD_ENVELOPE_FORMAT, event_type, timestamp_ns, thread_id,
                           len(filename_bytes), lineno, len(payload_bytes))
    rtnval = envelope + filename_bytes + payload_bytes
    return rtnval


def encode_handshake(token: str, process_id: str, session_id: Optional[str]) -> bytes:
    """
        Encode the pod's stream handshake line (pod backends/handshake.py).
    """
    message = {"token": token, "process_id": process_id, "session_id": session_id}
    rtnval = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
    return rtnval


def read_reply_line(sock) -> dict:
    """
        Read the receiver's one-line JSON handshake reply.
    """
    data = b""
    while b"\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    rtnval = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
    return rtnval
