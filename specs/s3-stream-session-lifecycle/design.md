# S3.4 — Stream Session Lifecycle: Design

## Technical Architecture

### Module Layout
```
source/packages/ccai/timetravelserver/
    streamreceiver/
        session_lifecycle.py   # StreamSessionLifecycle
```

### Class: StreamSessionLifecycle

```python
class StreamSessionLifecycle:
    def __init__(self, storage_backend: TraceStorageBackend):
        ...

    def run(self, conn: socket.socket, process_id: UUID, session_id: UUID) -> None:
        """Manage the full lifecycle of a stream connection."""

    def _receive_loop(self, conn, data_ref: str) -> None:
        """Read data in chunks and append to storage."""

    def _finalize(self, data_ref: str) -> None:
        """Finalize stored data (atomic commit)."""
```

### Storage
Each session writes through a `TraceStreamWriter` over the `TraceStorageBackend` (S0.4): the first
chunk `write()`s the trace under the session id, later chunks `append()`, and close `finalize()`s it.
Each chunk is persisted before the next one is read, which is the session's back-pressure.

### No control frames (decision D18/D28)
The stream carries only F1.3 records from the pod. The server never writes to the stream after the
handshake reply; there is no flush/acknowledge or pause/resume signalling in band.

### State Machine
```
HANDSHAKE → ACTIVE → CLOSING → CLOSED
                  ↘ DISCONNECTED (abrupt)
```

### Dependencies
- S0.4 (TraceStorageBackend)
