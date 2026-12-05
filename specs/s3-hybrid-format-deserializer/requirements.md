# S3.3 — Hybrid Format Deserializer: Requirements

## Overview
Parses the hybrid serialization format (pod F1.3) from incoming streams — reading `struct` envelopes and JSON payloads — and materializes them into server-side trace event data model (S0.5).

## User Stories

### US-1: Stream Deserialization
As the server, I need to parse binary trace data from pods into structured events so that trace data can be stored, queried, and displayed.

## Requirements (EARS Notation)

### REQ-S3.3-001: Envelope Parsing
The system shall read the pod's fixed-size `struct` envelopes (`!BQQIII`, 29 bytes) containing: event type (uint8), timestamp in nanoseconds (uint64), thread ID (uint64), filename length (uint32), line number (uint32), and payload length (uint32), followed by the UTF-8 filename.

### REQ-S3.3-002: Payload Deserialization
WHEN an envelope is parsed, THE system SHALL read `payload_length` bytes and parse them as one UTF-8 JSON object (decision D18/D28).

### REQ-S3.3-003: Event Materialization
WHEN envelope and payload are parsed, THE system SHALL construct the appropriate `TraceEvent` subclass (S0.5) with all fields populated.

### REQ-S3.3-004: Stream Processing
The system shall process a continuous byte stream, yielding events incrementally as they become available.

### REQ-S3.3-005: Corruption Handling
IF the byte stream contains corrupted data (a payload that is not JSON, an unknown event type), THEN THE system SHALL log the error, skip the record using the envelope lengths, and resume parsing.

### REQ-S3.3-006: Security
The system shall never unpickle a payload; payloads are data only (JSON), so reading a trace can not execute code.

## Acceptance Criteria
- Valid binary streams are deserialized into correct event objects.
- The deserializer yields events incrementally.
- Corrupted data is handled without crashing the receiver.
