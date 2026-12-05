"""
    .. module:: ccai.timetravelwebsite.services
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The server services the site's endpoint handlers use, configured once by the
               service entry point (``timetravel_service_main``).
"""

import threading
import time

from typing import Callable, Optional

from sqlalchemy.orm import Session

from ccai.errors.exceptions import SemanticError

from ccai.timetravelserver.debugcontrol.command_dispatcher import CommandDispatcher
from ccai.timetravelserver.debugcontrol.portal_control import PortalControlService
from ccai.timetravelserver.debugcontrol.portal_discovery import PortalDiscoveryService
from ccai.timetravelserver.debugcontrol.session_manager import DebugSessionManager
from ccai.timetravelserver.debugcontrol.trace_config import TraceConfigService
from ccai.timetravelserver.persistence.trace_storage import TraceStorageBackend
from ccai.timetravelserver.registration.metadata_refresh import MetadataRefreshService
from ccai.timetravelserver.registration.process_registry import ProcessRegistry


class SiteServices:
    """
        The services behind the REST endpoints.

        Every service that touches the database is created per call from ``session_factory``,
        so each request works on sessions of its own.
    """

    def __init__(self, *, session_factory: Callable[[], Session],
                 command_dispatcher: Optional[CommandDispatcher] = None,
                 trace_storage: Optional[TraceStorageBackend] = None):
        """
            :param session_factory: Creates a new database session.
            :param command_dispatcher: Sends remote control commands to pods; by default a
                                       :class:`CommandDispatcher` without a fallback token, so
                                       each pod is sent its own control credential.
            :param trace_storage: Where trace data is stored; the trace data endpoints answer
                                  503 without one.
        """
        if command_dispatcher is None:
            command_dispatcher = CommandDispatcher()

        self._session_factory = session_factory
        self._command_dispatcher = command_dispatcher
        self._trace_storage = trace_storage
        self._started_at = time.monotonic()
        return

    @property
    def session_factory(self) -> Callable[[], Session]:
        return self._session_factory

    @property
    def command_dispatcher(self) -> CommandDispatcher:
        return self._command_dispatcher

    @property
    def trace_storage(self) -> Optional[TraceStorageBackend]:
        return self._trace_storage

    @property
    def uptime_seconds(self) -> float:
        rtnval = time.monotonic() - self._started_at
        return rtnval

    def process_registry(self) -> ProcessRegistry:
        rtnval = ProcessRegistry(self._session_factory)
        return rtnval

    def session_manager(self) -> DebugSessionManager:
        rtnval = DebugSessionManager(self._session_factory, self.process_registry())
        return rtnval

    def portal_control(self) -> PortalControlService:
        rtnval = PortalControlService(self._session_factory, self._command_dispatcher, self.process_registry())
        return rtnval

    def portal_discovery(self) -> PortalDiscoveryService:
        rtnval = PortalDiscoveryService(self._session_factory, self._command_dispatcher, self.process_registry())
        return rtnval

    def trace_config(self) -> TraceConfigService:
        rtnval = TraceConfigService(self._session_factory, self._command_dispatcher, self.process_registry())
        return rtnval

    def metadata_refresh(self) -> MetadataRefreshService:
        rtnval = MetadataRefreshService(self._session_factory, self._command_dispatcher)
        return rtnval


_services_lock = threading.Lock()
_site_services: Optional[SiteServices] = None


def configure_site_services(*, session_factory: Callable[[], Session],
                            command_dispatcher: Optional[CommandDispatcher] = None,
                            trace_storage: Optional[TraceStorageBackend] = None) -> SiteServices:
    """
        Configure the services the endpoint handlers use.

        :param session_factory: Creates a new database session; each request uses its own.
        :param command_dispatcher: Sends remote control commands to pods.
        :param trace_storage: Where trace data is stored.

        :returns: The configured services.
    """
    global _site_services
    services = SiteServices(session_factory=session_factory, command_dispatcher=command_dispatcher,
                            trace_storage=trace_storage)
    with _services_lock:
        _site_services = services
    return services


def reset_site_services() -> None:
    """
        Forget the configured services (tests).
    """
    global _site_services
    with _services_lock:
        _site_services = None
    return


def get_site_services() -> SiteServices:
    """
        The configured services.

        :raises SemanticError: When the site services were not configured before serving.
    """
    with _services_lock:
        rtnval = _site_services
    if rtnval is None:
        raise SemanticError("The time travel site services are not configured; call configure_site_services() first.")
    return rtnval


def get_session_factory() -> Callable[[], Session]:
    """
        The configured database session factory.

        :raises SemanticError: When the site services were not configured before serving.
    """
    rtnval = get_site_services().session_factory
    return rtnval
