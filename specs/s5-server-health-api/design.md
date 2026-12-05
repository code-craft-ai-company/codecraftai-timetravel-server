# S5.8 — Server Health API: Design

## Endpoints

| Method | Path | Auth | Response |
|---|---|---|---|
| GET | `/api/v1/health` | None | Health status JSON |

### Response Format
```json
{
    "status": "healthy",
    "uptime_seconds": 86400.0,
    "registered_process_count": 12,
    "active_session_count": 3,
    "components": {
        "database": "ok",
        "storage_backend": "ok",
        "stream_receiver": "not_hosted"
    }
}
```
`status` is `degraded` when the database is not available or no trace storage is configured.
The stream receiver runs outside the HTTP service, so the API reports it as `not_hosted`;
connection counts and storage utilization are not reported.

### Module: `health.py` in REST API v1 feature directory.

### Dependencies
- S0.3 (ServerConfigStore), S1.4 (ProcessRegistry), S2.4 (DebugSessionManager)
