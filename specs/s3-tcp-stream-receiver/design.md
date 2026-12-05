# S3.1 — TCP Stream Receiver: Design

## Technical Architecture

### Module Layout
```
source/packages/ccai/timetravelserver/
    streamreceiver/
        __init__.py
        tcp_receiver.py   # TcpStreamReceiver
```

### Class: TcpStreamReceiver

```python
class TcpStreamReceiver:
    def __init__(self, config_store, credential_store, storage_backend,
                 stream_router, max_connections: int = 100):
        ...

    def start(self) -> None:
        """Start listening on configured port in a background thread."""

    def stop(self) -> None:
        """Stop listener and close all active connections."""

    def _handle_connection(self, conn: socket.socket, addr: tuple) -> None:
        """Handle a single inbound connection."""
```

### Connection Handling Flow (pod F2.2, decision D18/D28)
1. Accept connection (pending handshakes are capped separately from `max_connections`).
2. With TLS enabled, complete the TLS handshake.
3. Read one handshake line within the handshake timeout (5 s, at most 4096 bytes):
   `{"token": "...", "process_id": "...", "session_id": "<capture id or null>"}`.
4. Validate token via `CredentialStore`.
5. Reply with one JSON line: `{"status": "ok"}`, or `{"status": "error", "message": "..."}` and close.
6. Delegate to `StreamSessionLifecycle` (S3.4) with the handshake; from here the connection carries
   only F1.3 records from the pod and the server never writes to it (no control frames).
7. Route via `StreamRouter` (S3.6).

### Bind policy (S7.5, decision D2)
- `listen_address` defaults to `127.0.0.1`.
- A non-loopback bind requires `tls_enabled` (with `tls_cert_path`/`tls_key_path`) or the explicit
  opt-out `allow_insecure_remote_listen`; otherwise startup fails with `ConfigurationError`.

### Threading
- Main listener thread using `socketserver.ThreadingTCPServer` or `asyncio`.
- Each connection handled in its own thread (or coroutine).

### Dependencies
- S0.2 (CredentialStore)
- S0.3 (stream_receiver_port, max_concurrent_connections)
- S0.4 (TraceStorageBackend)
- S3.4 (StreamSessionLifecycle)
- S3.6 (StreamRouter)
