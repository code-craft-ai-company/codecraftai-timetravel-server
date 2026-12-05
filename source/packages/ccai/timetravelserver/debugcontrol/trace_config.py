import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from sqlalchemy.orm import Session

from ccai.timetravelserver.registration.process_registry import ProcessRegistry
from ccai.timetravelserver.debugcontrol.command_dispatcher import CommandDispatcher

# The pod's trace configuration fields (pod TraceConfiguration, commands get_configuration and
# update_configuration).  Each is a boolean.
TRACE_CONFIGURATION_FIELDS = ("trace_calls", "trace_lines", "trace_variables", "record_inner_portals")


@dataclass
class TraceConfigInfo:
    trace_calls: bool
    trace_lines: bool
    trace_variables: bool
    record_inner_portals: bool

    @classmethod
    def from_pod_data(cls, data: Dict[str, Any]) -> "TraceConfigInfo":
        """
            Build a TraceConfigInfo from the ``data`` of a pod get_configuration or
            update_configuration reply (``{"configuration": {...}}``).

            :param data: The reply data.

            :returns: The trace configuration.
        """
        configuration = data.get("configuration", data)
        if not isinstance(configuration, dict):
            raise ValueError(f"Unexpected trace configuration from the pod: {configuration!r}")

        missing = [name for name in TRACE_CONFIGURATION_FIELDS if name not in configuration]
        if missing:
            raise ValueError("The pod's trace configuration lacks: {}".format(", ".join(missing)))

        rtnval = cls(
            trace_calls=bool(configuration["trace_calls"]),
            trace_lines=bool(configuration["trace_lines"]),
            trace_variables=bool(configuration["trace_variables"]),
            record_inner_portals=bool(configuration["record_inner_portals"])
        )
        return rtnval


class TraceConfigService:
    def __init__(self, session_factory: Callable[[], Session], command_dispatcher: CommandDispatcher, process_registry: ProcessRegistry):
        self._session_factory = session_factory
        self._command_dispatcher = command_dispatcher
        self._process_registry = process_registry

    def get_config(self, process_id: uuid.UUID) -> TraceConfigInfo:
        """Query pod for current trace configuration (pod command ``get_configuration``)."""
        process = self._process_registry.get_process(process_id)
        if not process:
            raise ValueError(f"Process with ID {process_id} not found.")
        if not process.remote_control_address:
            raise ValueError(f"Process {process_id} has no remote control address.")

        response = self._command_dispatcher.dispatch(
            process.remote_control_address,
            "get_configuration",
            token=process.control_credential
        )

        rtnval = TraceConfigInfo.from_pod_data(response)
        return rtnval

    def update_config(self, process_id: uuid.UUID, *, trace_calls: Optional[bool] = None,
                      trace_lines: Optional[bool] = None, trace_variables: Optional[bool] = None,
                      record_inner_portals: Optional[bool] = None) -> TraceConfigInfo:
        """
            Update trace configuration on the pod (pod command ``update_configuration``).

            Only the fields that are given are sent; the pod keeps the others.

            :returns: The configuration the pod reports after the update.
        """
        process = self._process_registry.get_process(process_id)
        if not process:
            raise ValueError(f"Process with ID {process_id} not found.")
        if not process.remote_control_address:
            raise ValueError(f"Process {process_id} has no remote control address.")

        requested = {
            "trace_calls": trace_calls,
            "trace_lines": trace_lines,
            "trace_variables": trace_variables,
            "record_inner_portals": record_inner_portals,
        }

        params = {}
        for name, value in requested.items():
            if value is None:
                continue
            if not isinstance(value, bool):
                raise ValueError(f"Invalid value for {name}: {value!r} (expected a boolean)")
            params[name] = value

        response = self._command_dispatcher.dispatch(
            process.remote_control_address,
            "update_configuration",
            params,
            token=process.control_credential
        )

        rtnval = TraceConfigInfo.from_pod_data(response)
        return rtnval
