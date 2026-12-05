import json
import struct
import logging
from typing import Any, BinaryIO, Dict, Iterator, List, Optional

from ccai.timetravelserver.tracedata.events import (
    TraceEvent,
    EventType,
    CallEvent,
    ReturnEvent,
    LineEvent,
    VariableSnapshotEvent,
    ExceptionEvent,
    PortalEnterEvent,
    PortalExitEvent,
    GatewayStartEvent,
    GatewayStopEvent,
)

logger = logging.getLogger(__name__)


# The pod's F1.3 envelope (codecraftai-timetravel-pod traceserializer.ENVELOPE_FORMAT):
#   B  event_type       (1 byte)
#   Q  timestamp_ns     (8 bytes, nanoseconds since the gateway started)
#   Q  thread_id        (8 bytes)
#   I  filename_length  (4 bytes)
#   I  lineno           (4 bytes)
#   I  payload_length   (4 bytes)
# followed by the UTF-8 filename and the payload: one UTF-8 JSON object (decision D18/D28:
# data only, no pickle).  Captured values in the payload are trace values: JSON data, or
# ``{"$type", "$repr"}`` records for values JSON can not hold.
ENVELOPE_FORMAT = "!BQQIII"
ENVELOPE_SIZE = struct.calcsize(ENVELOPE_FORMAT)  # 29 bytes

PAYLOAD_ENCODING = "utf-8"

# Bounds on the variable parts of one record; a longer length means the stream is corrupt.
MAX_FILENAME_LENGTH = 64 * 1024
MAX_PAYLOAD_LENGTH = 64 * 1024 * 1024

# The pod's integer event type tags (pod traceevents.EventType).
POD_EVENT_TYPES = {
    1: EventType.CALL,
    2: EventType.RETURN,
    3: EventType.LINE,
    4: EventType.VARIABLE_SNAPSHOT,
    5: EventType.PORTAL_ENTER,
    6: EventType.PORTAL_EXIT,
    7: EventType.GATEWAY_START,
    8: EventType.GATEWAY_STOP,
    9: EventType.EXCEPTION,
}

TRACE_VALUE_TYPE_KEY = "$type"
TRACE_VALUE_REPR_KEY = "$repr"


def trace_value_repr(value: Any) -> str:
    """
        The display text of a pod trace value: the ``$repr`` of a repr record, else the Python
        repr of the JSON value.
    """
    if isinstance(value, dict) and set(value.keys()) == {TRACE_VALUE_TYPE_KEY, TRACE_VALUE_REPR_KEY}:
        rtnval = str(value[TRACE_VALUE_REPR_KEY])
    else:
        rtnval = repr(value)
    return rtnval


def trace_value_type(value: Any) -> str:
    """
        The type name of a pod trace value: the ``$type`` of a repr record, else the JSON value's
        Python type name.
    """
    if isinstance(value, dict) and set(value.keys()) == {TRACE_VALUE_TYPE_KEY, TRACE_VALUE_REPR_KEY}:
        rtnval = str(value[TRACE_VALUE_TYPE_KEY])
    else:
        rtnval = type(value).__name__
    return rtnval


class HybridFormatDeserializer:
    """
        Reads the pod's F1.3 trace records (``!BQQIII`` envelope, filename, JSON payload) and
        yields server :class:`TraceEvent` objects.

        Payloads are parsed with ``json.loads`` only.  A record whose payload is not JSON (for
        example a pickle written by an older pod) or does not match its event type is logged and
        skipped; the envelope's lengths locate the next record.  A truncated record or an
        implausible length ends the stream.
    """

    def deserialize_stream(self, stream: BinaryIO, process_id: str, session_id: str, portal_name: str) -> Iterator[TraceEvent]:
        """
        Reads from a binary stream, parses envelopes, and yields TraceEvent objects.
        """
        while True:
            header = stream.read(ENVELOPE_SIZE)
            if len(header) < ENVELOPE_SIZE:
                if header:
                    logger.warning("Trailing partial envelope of %d bytes ignored.", len(header))
                break

            event_tag, timestamp_ns, _thread_id, filename_length, lineno, payload_length = struct.unpack(
                ENVELOPE_FORMAT, header
            )

            if filename_length > MAX_FILENAME_LENGTH or payload_length > MAX_PAYLOAD_LENGTH:
                logger.error(
                    "Implausible record lengths (filename %d, payload %d); the stream is corrupt.",
                    filename_length, payload_length
                )
                break

            filename_data = stream.read(filename_length)
            payload_data = stream.read(payload_length)
            if len(filename_data) < filename_length or len(payload_data) < payload_length:
                logger.warning("Incomplete record at the end of the stream; stream ended early.")
                break

            event_type = POD_EVENT_TYPES.get(event_tag)
            if event_type is None:
                logger.error(f"Invalid event type: {event_tag}. Skipping event.")
                continue

            filename = filename_data.decode("utf-8", errors="replace")

            payload: Dict[str, Any] = {}
            if payload_length > 0:
                try:
                    payload = json.loads(payload_data.decode(PAYLOAD_ENCODING))
                except ValueError as e:
                    logger.error(f"Failed to deserialize payload: {e}. Skipping event.")
                    continue
                if not isinstance(payload, dict):
                    logger.error("Payload is not a JSON object. Skipping event.")
                    continue

            timestamp = timestamp_ns / 1_000_000_000

            try:
                events = self._materialize_events(event_type, timestamp, filename, lineno, payload,
                                                  process_id, session_id, portal_name)
            except (KeyError, TypeError, ValueError) as e:
                logger.error(f"Failed to materialize event: {e}. Payload was: {payload}")
                continue

            for event in events:
                yield event

    def _materialize_events(self, event_type: EventType, timestamp: float, filename: str, lineno: int,
                            payload: Dict[str, Any], process_id: str, session_id: str,
                            portal_name: str) -> List[TraceEvent]:
        """
            Map one pod record to server events.  A pod VARIABLE_SNAPSHOT record (all locals of
            a line) becomes one server VariableSnapshotEvent per variable.
        """
        common = {
            "event_type": event_type,
            "timestamp": timestamp,
            "process_id": process_id,
            "session_id": session_id,
            "portal_name": portal_name,
        }

        rtnval: List[TraceEvent] = []

        if event_type == EventType.CALL:
            kwargs = payload.get("kwargs")
            rtnval.append(CallEvent(
                **common,
                file_name=filename,
                function_name=payload["function_name"],
                line_number=lineno,
                arguments={"args": list(payload.get("args") or []), "kwargs": dict(kwargs) if kwargs else {}}
            ))
        elif event_type == EventType.RETURN:
            rtnval.append(ReturnEvent(
                **common,
                file_name=filename,
                function_name=payload["function_name"],
                line_number=lineno,
                return_value=payload.get("return_value")
            ))
        elif event_type == EventType.LINE:
            rtnval.append(LineEvent(
                **common,
                file_name=filename,
                function_name=payload.get("function_name", ""),
                line_number=lineno
            ))
        elif event_type == EventType.VARIABLE_SNAPSHOT:
            local_variables = payload["local_variables"]
            if not isinstance(local_variables, dict):
                raise ValueError("'local_variables' is not an object")
            for name, value in local_variables.items():
                rtnval.append(VariableSnapshotEvent(
                    **common,
                    variable_name=name,
                    value_repr=trace_value_repr(value),
                    value_type=trace_value_type(value),
                    file_name=filename,
                    function_name=payload.get("function_name", ""),
                    line_number=lineno
                ))
        elif event_type == EventType.EXCEPTION:
            rtnval.append(ExceptionEvent(
                **common,
                file_name=filename,
                function_name=payload["function_name"],
                line_number=lineno,
                exception_type=payload["exception_type"],
                exception_value=payload["exception_value"],
                traceback_str=payload["traceback_str"]
            ))
        elif event_type in (EventType.PORTAL_ENTER, EventType.PORTAL_EXIT):
            # The portal marker names the portal it opens or closes.
            common["portal_name"] = payload.get("portal_name", portal_name)
            event_cls = PortalEnterEvent if event_type == EventType.PORTAL_ENTER else PortalExitEvent
            rtnval.append(event_cls(**common))
        elif event_type == EventType.GATEWAY_START:
            rtnval.append(GatewayStartEvent(**common))
        elif event_type == EventType.GATEWAY_STOP:
            rtnval.append(GatewayStopEvent(**common))

        return rtnval
