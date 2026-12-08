"""
    .. module:: ccai.testshared.timetravelserver.site
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The served v1 REST endpoints over an in-memory database, dispatched through a
               webworks Router and Dispatcher, for the website API tests.

    Requests can carry an authenticated subject with given roles (the AuthenticationContext the
    webworks authentication middleware puts on the scope), so the endpoints' access policies
    are enforced exactly as when served.  No listener is opened.
"""

import json
import shutil
import tempfile
import urllib.parse
import uuid

from typing import Any, Dict, Generator, Iterable, Optional, Tuple

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import ccai.testbase as testbase

from ccai.webworks.authentication.core import AuthenticationContext, Principal
from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.dispatcher import Dispatcher
from ccai.webworks.routing.request import Request
from ccai.webworks.routing.router import Router

from ccai.timetravelserver.debugcontrol.command_dispatcher import CommandDispatcher
from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import Base, TraceSession
from ccai.timetravelserver.persistence.trace_storage import FilesystemTraceStorage, TraceStreamWriter

from ccai.timetravelwebsite.restapis.versions.v1 import served_feature_modules
from ccai.timetravelwebsite.services import configure_site_services, reset_site_services

from ccai.testshared.timetravelserver.processes import add_sample_process


class SiteResponse:
    """
        The status and decoded JSON body of a response.
    """

    def __init__(self, status: int, content: Any):
        self.status = status
        self.content = content
        return

    def __repr__(self) -> str:
        return "SiteResponse({}, {!r})".format(self.status, self.content)


class ServiceSite:
    """
        Every served v1 endpoint over an in-memory database and a temporary trace store.
    """

    def __init__(self, *, with_trace_storage: bool = True):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)

        self.trace_dir = tempfile.mkdtemp(prefix="ttserver_site_traces_")
        self.trace_storage = FilesystemTraceStorage(self.trace_dir) if with_trace_storage else None

        self.services = configure_site_services(
            session_factory=self.session_factory,
            command_dispatcher=CommandDispatcher(timeout_seconds=3.0),
            trace_storage=self.trace_storage,
        )

        router = Router()
        for module in served_feature_modules():
            for value in vars(module).values():
                if isinstance(value, type) and issubclass(value, RestBlueprint) and value is not RestBlueprint \
                        and value.__module__ == module.__name__:
                    value.register(router)
        self.dispatcher = Dispatcher(router)
        return

    def request(self, method: str, path: str, *, body: Any = None, roles: Optional[Iterable[str]] = None,
                query: Optional[Dict[str, Any]] = None, client: Optional[Tuple[str, int]] = None) -> SiteResponse:
        """
            Dispatch a request.

            :param method: The HTTP method.
            :param path: The path.
            :param body: A JSON-able body, or raw bytes.
            :param roles: The roles of the authenticated subject; None for an anonymous request.
            :param query: Query parameters.
            :param client: The transport peer ``(address, port)`` the server reports (the ASGI
                           ``client`` entry); None for a request without one.
        """
        if body is None:
            raw = b""
        elif isinstance(body, bytes):
            raw = body
        else:
            raw = json.dumps(body).encode("utf-8")

        scope: Dict[str, Any] = {}
        if client is not None:
            scope["client"] = [client[0], client[1]]
        if roles is not None:
            principal = Principal(identifier="user-1", roles=set(roles))
            scope["auth"] = AuthenticationContext(principal=principal, scheme="Bearer")

        query_string = urllib.parse.urlencode(query or {}).encode("ascii")
        request = Request(method, path, query_string=query_string, body=raw, scope=scope,
                          headers={"content-type": "application/json", "host": "localhost"})
        response = self.dispatcher.dispatch(request)
        content = json.loads(response.body) if response.body else None
        rtnval = SiteResponse(response.status_code, content)
        return rtnval

    def add_process(self, **kwargs) -> uuid.UUID:
        rtnval = add_sample_process(self.session_factory, **kwargs)
        return rtnval

    def add_pod_credential(self, label: str = "pod") -> Tuple[str, str]:
        """
            :returns: ``(credential_id, plain_token)``.
        """
        session = self.session_factory()
        try:
            credential, token = CredentialStore(session).create(label)
            rtnval = (str(credential.id), token)
        finally:
            session.close()
        return rtnval

    def add_trace_session(self, process_id: uuid.UUID, *, trace_data: Optional[bytes] = None,
                          status: str = "active") -> uuid.UUID:
        """
            A trace session, with its trace data stored the way the stream receiver stores it.
        """
        session = self.session_factory()
        try:
            trace_session = TraceSession(process_id=process_id, status=status)
            session.add(trace_session)
            session.commit()
            if trace_data is not None:
                writer = TraceStreamWriter(self.trace_storage, trace_session.id.hex)
                writer.append(trace_data)
                trace_session.data_reference = writer.close()
                session.commit()
            rtnval = trace_session.id
        finally:
            session.close()
        return rtnval

    def close(self) -> None:
        reset_site_services()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        shutil.rmtree(self.trace_dir, ignore_errors=True)
        return


@testbase.register.resource_factory()
def create_service_site() -> Generator[ServiceSite, None, None]:
    """
        A :class:`ServiceSite`, closed when the test completes.
    """
    site = ServiceSite()
    yield site
    site.close()
    return
