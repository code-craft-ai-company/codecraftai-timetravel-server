# S7.5 — TLS / Transport Security: Design

## Module: `streamreceiver/tcp_receiver.py`

### TLS Context Factory and Listen Policy
```python
def create_server_ssl_context(cert_path: str, key_path: str) -> ssl.SSLContext:
    """Create the server SSL context; ConfigurationError when the files can not be loaded."""

def check_listen_policy(host: str, *, tls_enabled: bool, allow_insecure_remote: bool,
                        purpose: str = "trace streams") -> None:
    """ConfigurationError for a non-loopback bind without TLS unless explicitly opted out."""
```

### Integration (decision D2: secure default with an explicit opt-out)
- `listen_address` defaults to `127.0.0.1`.
- HTTP API: `timetravel_service_main.serve_service` checks the policy before anything is bound
  and serves through the webworks production server with `ssl_certfile`/`ssl_keyfile` when
  `tls_enabled`.
- TCP stream receiver: the same policy; TLS wraps accepted connections server-side.
- Remote control commands to pods stay plaintext until the pod's RemoteControlServer offers TLS
  (upstream request to codecraftai-timetravel-pod).

### Dependencies
- S0.3 (tls_enabled, tls_cert_path, tls_key_path configuration)
- Python `ssl` (stdlib)
