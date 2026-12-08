# S8.6 — Configuration File and Environment Variable Support: Requirements

## Overview
Server configuration loadable from configuration files and/or environment variables, with sensible defaults and validation at startup.

## Requirements (EARS Notation)

### REQ-S8.6-001: Configuration File
The system shall load configuration from a YAML or TOML file at a path specified via `--config` CLI argument or `TIMETRAVEL_CONFIG` environment variable.

### REQ-S8.6-002: Environment Variables
The system shall support overriding configuration keys via environment variables with prefix `TIMETRAVEL_` (e.g., `TIMETRAVEL_LISTEN_PORT=9000`).

### REQ-S8.6-003: Precedence
Configuration precedence shall be: environment variables > configuration file > server defaults.

### REQ-S8.6-004: Startup Validation
WHEN the server starts, THE system SHALL validate all configuration values and exit with a descriptive error if any value is invalid.

### REQ-S8.6-005: Server Secrets
Server secrets are read from the environment only, never from the configuration database. `TIMETRAVEL_CONTROL_CREDENTIAL_KEY` holds the Fernet key(s) that encrypt the stored control credentials (S1.1 REQ-009); WHEN it is not set and plaintext storage is not allowed explicitly (`allow_plaintext_control_credentials` / `TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS=true`), THE server SHALL fail at startup with `ConfigurationError` naming both.

## Acceptance Criteria
- Configuration loads from file, environment, and defaults with correct precedence. Invalid configuration produces a clear error at startup.
