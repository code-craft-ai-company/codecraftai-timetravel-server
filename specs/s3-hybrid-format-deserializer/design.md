# S3.3 — Hybrid Format Deserializer: Design

## Technical Architecture

### Module Layout
```
source/packages/ccai/timetravelserver/
    streamreceiver/
        deserializer.py   # HybridFormatDeserializer
```

### Record Format (pod F1.3, decision D18/D28)
```
Format string: "!BQQIII"
B  - event_type      (uint8,  1 byte)   pod EventType: 1 CALL, 2 RETURN, 3 LINE,
                                        4 VARIABLE_SNAPSHOT, 5 PORTAL_ENTER, 6 PORTAL_EXIT,
                                        7 GATEWAY_START, 8 GATEWAY_STOP, 9 EXCEPTION
Q  - timestamp_ns    (uint64, 8 bytes)  nanoseconds since the pod gateway started
Q  - thread_id       (uint64, 8 bytes)
I  - filename_length (uint32, 4 bytes)
I  - lineno          (uint32, 4 bytes)
I  - payload_length  (uint32, 4 bytes)
Total envelope: 29 bytes, followed by the UTF-8 filename and the payload.
```

The payload is one UTF-8 JSON object (never pickle).  Captured values are pod trace values:
JSON data, or `{"$type", "$repr"}` records for values JSON can not hold.

| Pod event          | Payload                                                        | Server event(s) |
|--------------------|----------------------------------------------------------------|-----------------|
| CALL               | `function_name`, `args` (list), `kwargs` (object or null)       | `CallEvent`, `arguments = {"args": [...], "kwargs": {...}}` |
| RETURN             | `function_name`, `return_value`                                 | `ReturnEvent` |
| LINE               | none                                                            | `LineEvent` (`function_name` empty) |
| VARIABLE_SNAPSHOT  | `local_variables` (object)                                      | one `VariableSnapshotEvent` per variable; `value_repr`/`value_type` from the repr record or the JSON value |
| EXCEPTION          | `function_name`, `exception_type`, `exception_value`, `traceback_str` | `ExceptionEvent` |
| PORTAL_ENTER/EXIT  | `portal_name`                                                   | `PortalEnterEvent`/`PortalExitEvent` named by the payload |
| GATEWAY_START/STOP | `wall_clock_time`                                               | `GatewayStartEvent`/`GatewayStopEvent` |

Server `timestamp` = `timestamp_ns / 1e9` (seconds, float).

### Class: HybridFormatDeserializer

```python
class HybridFormatDeserializer:
    def deserialize_stream(self, stream: IO[bytes], process_id: str, session_id: str,
                           portal_name: str) -> Iterator[TraceEvent]:
        """Yield TraceEvent objects from a binary stream."""
```

### Error handling
- A payload that is not a JSON object, an unknown event type, or a payload that does not match
  its event type: the record is logged and skipped; the envelope lengths locate the next record.
- A truncated record or a length above the bounds (filename 64 KiB, payload 64 MiB) ends the stream.

### Dependencies
- S0.5 (TraceEvent subclasses)
- Python `struct`, `json` (stdlib)
