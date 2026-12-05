# S2.3 — Trace Configuration Query and Update: Design

## Technical Architecture

### Module Layout
```
source/packages/ccai/timetravelserver/
    debugcontrol/
        trace_config.py   # TraceConfigService
```

### Class: TraceConfigService

```python
class TraceConfigService:
    def __init__(self, session_factory, command_dispatcher: CommandDispatcher):
        ...

    def get_config(self, process_id: UUID) -> TraceConfigInfo:
        """Query pod for current trace configuration."""

    def update_config(self, process_id: UUID, *, trace_calls: Optional[bool] = None,
                      trace_lines: Optional[bool] = None, trace_variables: Optional[bool] = None,
                      record_inner_portals: Optional[bool] = None) -> TraceConfigInfo:
        """Update trace configuration on the pod (only the given fields are sent)."""
```

### Data Model
```python
@dataclass
class TraceConfigInfo:
    trace_calls: bool
    trace_lines: bool
    trace_variables: bool
    record_inner_portals: bool
```

### Pod commands (pod F5.1, decision D18/D28)
- `get_configuration` → `{"status": "ok", "data": {"configuration": {trace_calls, trace_lines, trace_variables, record_inner_portals}}}`
- `update_configuration` with any subset of those booleans → the new configuration in the same shape.

### Dependencies
- S1.4 (ProcessRegistry)
- S2.5 (CommandDispatcher)
