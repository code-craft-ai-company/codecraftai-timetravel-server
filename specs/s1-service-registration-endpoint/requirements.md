# S1.1 — Service Registration Endpoint: Requirements

## Overview
Receives registration requests from pod remote-control instances (pod F5.3). Validates the instance credential, records process metadata, and assigns a server-side process identifier.

## User Stories

### US-1: Pod Registration
As a pod remote-control instance, I want to register with the server so that operators can see and control my process.

### US-2: Credential Validation on Registration
As a server operator, I want registration requests validated against stored credentials so that only authorized processes can register.

### US-3: Process Ownership and Remote Control Safety (MYT-288, decision D78)
As a server operator, I want each registered process bound to the credential that registered it, its remote control address tied to where it connected from, and its control credential encrypted at rest, so that one pod credential (or a copy of the database) can not take over or drive other pods.

## Requirements (EARS Notation)

### REQ-S1.1-001: Registration Endpoint
The system shall expose an HTTP POST endpoint that accepts registration requests containing: `credential_token`, `host`, `pid`, `application_name`, `pod_version`, and `remote_control_address`.

### REQ-S1.1-002: Credential Validation
WHEN a registration request is received, THE system SHALL validate the `credential_token` against the credential store (S0.2) before processing the registration.

### REQ-S1.1-003: Invalid Credential Rejection
IF the credential token is invalid, revoked, or expired, THEN THE system SHALL reject the registration with HTTP 401 Unauthorized.

### REQ-S1.1-004: Process Record Creation
WHEN credentials are valid, THE system SHALL create a `RegisteredProcess` record with lifecycle state `registered` and return the assigned process `id`.

### REQ-S1.1-005: Duplicate Registration Handling
WHEN a registration request matches an existing process with the same `host` and `pid` AND the request's credential is the credential that registered that process, THE system SHALL update the existing record rather than creating a duplicate.
IF the existing process was registered by a different credential, THEN THE system SHALL refuse the registration with HTTP 403 Forbidden and leave the record unchanged.
(Changed in 1.5.0 by decision D78 / MYT-288; before 1.5.0 any valid credential updated the record.)

### REQ-S1.1-006: Response Format
The system shall return a JSON response with `process_id` (UUID) and `status` ("registered") on success.

### REQ-S1.1-007: Process Ownership
WHEN a process is registered, THE system SHALL record the id of the authenticated credential as the process's owner (`owner_credential_id`). Only the owner credential SHALL re-register the same `host`/`pid`, heartbeat (S1.3) or unregister (S1.2) the process; any other valid credential SHALL be refused with HTTP 403 Forbidden (an authenticated caller that is not authorized for that process; 409 stays reserved for resource-state conflicts).
- Records written before 1.5.0 have no owner. The first valid credential that re-registers, heartbeats or unregisters such a record claims it (trust on first use: a running pod claims its own record with its next heartbeat after the upgrade).
- WHEN a credential is rotated (S0.2), THE system SHALL transfer the processes it owns to the replacement credential.

### REQ-S1.1-008: Remote Control Address Must Match the Peer
WHEN a registration is received, THE system SHALL refuse it with HTTP 403 Forbidden IF the host of `remote_control_address` is not the registering connection's peer (client) IP address — UNLESS the server setting `allow_remote_control_address_mismatch` (S0.3, default `false`) is set, for pods behind NAT or a proxy.
- A loopback peer may register any loopback address (`127.0.0.0/8`, `::1`, `localhost`).
- Otherwise the host must be an IP literal equal to the peer address; host names are not resolved (the server resolves no names) and the error says so.
- The peer is the transport peer (the ASGI `client` / WSGI `REMOTE_ADDR`), never a forwarded header. A request without a peer address (a Unix socket or an in-process call) is treated as loopback.
- Error messages name the refused host and the peer address, never a credential.

### REQ-S1.1-009: Control Credential Encrypted at Rest
THE system SHALL store `instance_credential` (the process's control credential) encrypted with an authenticated cipher (Fernet: AES-CBC + HMAC-SHA256) under the server secret `TIMETRAVEL_CONTROL_CREDENTIAL_KEY` (one or more Fernet keys separated by commas, the first encrypting).
- IF neither the key nor the explicit opt-out `allow_plaintext_control_credentials` (S0.3, default `false`; environment `TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS`) is configured, THEN THE server SHALL fail at startup with `ConfigurationError` naming both.
- Plaintext credentials stored before 1.5.0 SHALL be encrypted at the next server startup with the key (not in the schema migration, so `alembic upgrade` needs no key); during a key rotation every credential is re-encrypted with the first key.
- The credential SHALL be decrypted only when it is presented to the pod (S2.5) and SHALL never be logged or returned by any API.

## Acceptance Criteria
- A pod with valid credentials can register and receive a process ID.
- A pod with invalid credentials receives 401.
- Duplicate host+pid registration with the same credential updates the existing record; with another credential it is refused with 403.
- Heartbeat and unregistration of a process by another credential are refused with 403.
- A `remote_control_address` that does not match the peer address is refused with 403 unless `allow_remote_control_address_mismatch` is set; loopback-to-loopback registrations work.
- The stored control credential is encrypted; the server does not start without `TIMETRAVEL_CONTROL_CREDENTIAL_KEY` or `allow_plaintext_control_credentials`.
- The registered process appears in the process registry (S1.4).
