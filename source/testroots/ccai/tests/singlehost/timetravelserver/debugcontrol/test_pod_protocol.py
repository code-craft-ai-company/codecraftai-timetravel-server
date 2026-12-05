"""
    .. module:: ccai.tests.singlehost.timetravelserver.debugcontrol.test_pod_protocol
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The debug control services against a 127.0.0.1 stand-in that answers exactly
               like the pod's RemoteControlServer (pod spec F5.1, decision D18/D28).

    The stand-in mirrors codecraftai-timetravel-pod 1.4.0 ``remote/server.py``: requests are
    ``{command, params, token}``, the portal parameter is ``name``, replies are
    ``{"status": "ok", "data": {...}}`` or ``{"status": "error", "message": ...}``,
    ``list_portals`` items carry ``active`` and the trace configuration commands are
    ``get_configuration`` / ``update_configuration`` with the pod's boolean fields.
"""

import ccai.testbase as testbase

from ccai.testshared.assertions import assert_raises
from ccai.testshared.factories.timetravelserver.memorydatabase import MemoryDatabase, create_memory_database
from ccai.testshared.timetravelserver.processes import add_sample_process
from ccai.testshared.timetravelserver.podstandin import GLOBAL_TOKEN, POD_TOKEN, PodProtocolStandIn

from ccai.timetravelserver.persistence.models import PortalSnapshot
from ccai.timetravelserver.registration.process_registry import ProcessRegistry
from ccai.timetravelserver.debugcontrol.command_dispatcher import CommandDispatcher, CommandError
from ccai.timetravelserver.debugcontrol.portal_control import PortalControlService
from ccai.timetravelserver.debugcontrol.portal_discovery import PortalDiscoveryService
from ccai.timetravelserver.debugcontrol.trace_config import TraceConfigService


def _services(db: MemoryDatabase, standin: PodProtocolStandIn):
    process_id = add_sample_process(db.session_factory, lifecycle_state="active",
                                    remote_control_address=standin.address,
                                    control_credential=POD_TOKEN)
    registry = ProcessRegistry(db.session_factory)
    dispatcher = CommandDispatcher(GLOBAL_TOKEN, timeout_seconds=3.0)
    return registry, dispatcher, process_id


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_activate_portal_speaks_pod_protocol_and_updates_snapshot(db: MemoryDatabase):
    standin = PodProtocolStandIn()
    try:
        registry, dispatcher, process_id = _services(db, standin)
        service = PortalControlService(db.session_factory, dispatcher, registry)

        result = service.activate_portal(process_id, "core.user_login")

        assert result is True
        assert standin.portals["core.user_login"] is True
        assert standin.requests[0]["params"] == {"name": "core.user_login"}

        session = db.session_factory()
        snapshot = session.query(PortalSnapshot).filter_by(process_id=process_id,
                                                          portal_name="core.user_login").one_or_none()
        session.close()
        assert snapshot is not None and snapshot.is_active is True
    finally:
        standin.close()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_activate_portal_sends_optional_activation_parameters(db: MemoryDatabase):
    standin = PodProtocolStandIn()
    try:
        registry, dispatcher, process_id = _services(db, standin)
        service = PortalControlService(db.session_factory, dispatcher, registry)

        service.activate_portal(process_id, "core.user_login", expression="user == 'x'", once=True,
                                capture_id="capture_01")

        assert standin.requests[0]["params"] == {"name": "core.user_login", "expression": "user == 'x'",
                                                 "once": True, "capture_id": "capture_01"}
    finally:
        standin.close()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_bulk_activate_reports_success_for_pod_ok_reply(db: MemoryDatabase):
    standin = PodProtocolStandIn()
    try:
        registry, dispatcher, process_id = _services(db, standin)
        service = PortalControlService(db.session_factory, dispatcher, registry)

        results = service.activate_portals(process_id, ["core.user_login"])

        assert results == {"core.user_login": True}
    finally:
        standin.close()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_discover_reads_pod_active_key(db: MemoryDatabase):
    standin = PodProtocolStandIn()
    standin.portals["core.user_login"] = True
    try:
        registry, dispatcher, process_id = _services(db, standin)
        service = PortalDiscoveryService(db.session_factory, dispatcher, registry)

        infos = service.discover(process_id)

        assert {info.name: info.is_active for info in infos} == {"core.user_login": True}
    finally:
        standin.close()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_trace_config_uses_pod_configuration_commands(db: MemoryDatabase):
    standin = PodProtocolStandIn()
    try:
        registry, dispatcher, process_id = _services(db, standin)
        service = TraceConfigService(db.session_factory, dispatcher, registry)

        config = service.get_config(process_id)
        assert config.trace_calls is True and config.trace_lines is False

        updated = service.update_config(process_id, trace_lines=True)
        assert updated.trace_lines is True

        assert [r["command"] for r in standin.requests] == ["get_configuration", "update_configuration"]
        assert standin.requests[1]["params"] == {"trace_lines": True}
    finally:
        standin.close()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_commands_present_the_process_control_credential(db: MemoryDatabase):
    # MYT-288: every pod is sent its own control credential (the instance_credential it
    # registered), never one server-wide token.
    standin = PodProtocolStandIn()
    try:
        registry, dispatcher, process_id = _services(db, standin)
        service = PortalDiscoveryService(db.session_factory, dispatcher, registry)

        service.discover(process_id)

        assert standin.requests[0]["token"] == POD_TOKEN
    finally:
        standin.close()


@testbase.attach.parameter(create_memory_database, identifier='db')
def test_pod_error_reply_raises_command_error(db: MemoryDatabase):
    standin = PodProtocolStandIn(token="another-pods-credential")
    try:
        registry, dispatcher, process_id = _services(db, standin)
        service = PortalControlService(db.session_factory, dispatcher, registry)

        with assert_raises(CommandError, match="Authentication failed"):
            service.activate_portal(process_id, "core.user_login")
    finally:
        standin.close()


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
