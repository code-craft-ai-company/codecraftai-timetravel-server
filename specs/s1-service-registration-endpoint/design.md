# S1.1 — Service Registration Endpoint: Design

## Overview
An HTTP endpoint that receives pod registration, validates credentials, and creates or updates process records.

## Technical Architecture

### Endpoint
- **Method**: `POST`
- **Path**: `/api/v1/processes/register`
- **Content-Type**: `application/json`

### Request Body
```json
{
    "credential_token": "string",
    "host": "string",
    "pid": 12345,
    "application_name": "string",
    "pod_version": "string",
    "remote_control_address": "host:port",
    "instance_credential": "string"
}
```

### Response (201 Created)
```json
{
    "process_id": "uuid",
    "status": "registered"
}
```

### Processing Flow
1. Parse and validate request body.
2. Call `CredentialStore.validate(credential_token)`.
3. If invalid → return 401.
4. Check `remote_control_address` against the connection's peer address
   (`check_remote_control_address`, REQ-S1.1-008): a loopback peer may register a loopback address,
   otherwise the host must be the peer's IP literal (names are not resolved).  Mismatch → 403,
   unless `allow_remote_control_address_mismatch` is set.
5. Query `RegisteredProcess` by (host, pid).
6. If exists → `claim_or_refuse_process`: owned by another credential → 403; no owner (pre-1.5.0
   row) → claimed by this credential.  Then update fields, set state to `registered`.
7. If not exists → create new `RegisteredProcess` with `owner_credential_id` = the credential's id.
8. Store `instance_credential` (optional for older pods) as the process's control credential,
   encrypted at rest (`RegisteredProcess.control_credential` encrypts on write and decrypts on
   read; the column holds `enc:v1:<fernet token>`); every remote control command to the process
   presents the decrypted credential as `token` (decision D18/D28/D78, MYT-288).
9. On re-registration reset `registered_at` and clear `last_heartbeat_at` / `disconnected_at`.
10. Return process_id and status.

### Errors
| Condition | Service exception | HTTP |
|---|---|---|
| invalid / revoked / expired credential | `UnauthorizedError` | 401 |
| `remote_control_address` host is not the peer address | `RemoteControlAddressRefusedError` | 403 |
| host+pid (or process id) owned by another credential | `ProcessOwnershipError` | 403 |

### Control credential encryption (`persistence/control_credential_protection.py`)
- Server secret `TIMETRAVEL_CONTROL_CREDENTIAL_KEY`: Fernet key(s), comma separated, first one
  encrypts.  Read from the environment (or `create_service_app(control_credential_key=...)`), never
  stored in the database.
- Opt-out `allow_plaintext_control_credentials` (server setting; environment
  `TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS` overrides it).
- `establish_control_credential_protection()` runs in `create_service_app` before anything is
  served: no key and no opt-out → `ConfigurationError`; with a key every stored credential must
  decrypt (else `ConfigurationError`), plaintext rows are encrypted and, during a rotation, all rows
  are re-encrypted with the first key; with the opt-out a database holding encrypted credentials is
  refused.
- Migration `8f2b6c1d4e57` adds `owner_credential_id` and widens `control_credential` to 1024
  characters; it needs no key.

### Module Layout
```
source/packages/ccai/timetravelserver/
    registration/
        __init__.py
        service.py     # RegistrationService, claim_or_refuse_process, check_remote_control_address
```

### Dependencies
- S0.1 (RegisteredProcess model)
- S0.2 (CredentialStore)
- S5.1 (REST endpoint wiring — implemented later, service logic is standalone)
