"""
    The time travel server's service entry point, built on codecraftai-webworks.

    Importing this module has no side effects.  :func:`create_service_app` establishes the web
    application persona, brings the database schema up to date, configures the services the
    endpoint handlers use, collects the v1 endpoints, puts webworks authentication in front of
    them and returns the ASGI application; an ASGI server can call it as an application
    factory.  :func:`serve_service` (and running the module) serves it with the webworks
    production server.

    Access: the pod endpoints (``/api/v1/processes/register|unregister|heartbeat``) authenticate
    the pod's credential in the request body and ``/api/v1/health`` is public; every other
    endpoint needs an authenticated subject (credentials and server configuration need the
    ``admin`` role), so the authenticators of the deployment are passed to
    :func:`create_service_app`.  Without one those endpoints answer 401.

    Listener (decision D2): the API binds the configured ``listen_address``/``listen_port``
    (default 127.0.0.1:8080).  A non-loopback bind needs TLS (``tls_enabled`` with
    ``tls_cert_path``/``tls_key_path``) or the explicit opt-out ``allow_insecure_remote_listen``;
    otherwise :func:`serve_service` raises ConfigurationError before anything is bound.

    Control credentials (MYT-288, decisions D78/D2): the per-process remote control credentials
    are stored encrypted with the server secret ``TIMETRAVEL_CONTROL_CREDENTIAL_KEY``.  Without it
    :func:`create_service_app` raises ConfigurationError at startup, unless plaintext storage is
    allowed explicitly (server setting ``allow_plaintext_control_credentials`` or
    ``TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS=true``).  At startup the plaintext
    credentials stored by earlier releases are encrypted.

    Environment:

    * ``TIMETRAVEL_PRESENCE_DIR`` -- the service's presence directory (default ``~/timetravelserver``).
    * ``TIMETRAVEL_DATABASE_URL`` -- the SQLAlchemy URL of the server database (default: SQLite
      ``time_travel_server.db`` in the presence directory).
    * ``TIMETRAVEL_TRACE_DIR`` -- where trace data is stored (default: ``traces`` in the presence
      directory).
    * ``TIMETRAVEL_CONTROL_CREDENTIAL_KEY`` -- the Fernet key(s), comma separated with the
      encrypting key first, that encrypt the stored control credentials (required unless the
      plaintext opt-out is set).
    * ``TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS`` -- ``true`` to store control credentials
      in plaintext without a key (overrides the server setting ``allow_plaintext_control_credentials``).
"""

import os

from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence, Tuple

APPLICATION_NAME = "timetravelserver"

PRESENCE_DIR_VARIABLE = "TIMETRAVEL_PRESENCE_DIR"
DATABASE_URL_VARIABLE = "TIMETRAVEL_DATABASE_URL"
TRACE_DIR_VARIABLE = "TIMETRAVEL_TRACE_DIR"

# The pod endpoints and the health probe carry no webworks access policy; every other endpoint
# does, and the dispatcher enforces it.  Authentication is therefore optional at the
# middleware and the endpoint policies decide.
AUTHENTICATION_OPTIONAL_PATTERNS = ["/**"]


def get_presence_dir() -> str:
    """
        The service's presence directory.
    """
    rtnval = os.environ.get(PRESENCE_DIR_VARIABLE) or os.path.join(os.path.expanduser("~"), APPLICATION_NAME)
    return rtnval


def get_database_url(presence_dir: str) -> str:
    """
        The SQLAlchemy URL of the server database.

        :param presence_dir: The service's presence directory.
    """
    rtnval = os.environ.get(DATABASE_URL_VARIABLE)
    if not rtnval:
        rtnval = "sqlite:///" + os.path.join(presence_dir, "time_travel_server.db")
    return rtnval


def get_trace_dir(presence_dir: str) -> str:
    """
        The directory trace data is stored in.

        :param presence_dir: The service's presence directory.
    """
    rtnval = os.environ.get(TRACE_DIR_VARIABLE) or os.path.join(presence_dir, "traces")
    return rtnval


@dataclass(frozen=True)
class ListenSettings:
    """
        Where and how the HTTP API listens.
    """
    host: str
    port: int
    tls_enabled: bool
    tls_cert_path: str
    tls_key_path: str
    allow_insecure_remote: bool


def read_listen_settings(session_factory: Callable[[], Any], *, host: Optional[str] = None,
                         port: Optional[int] = None) -> ListenSettings:
    """
        The HTTP API listener settings from the server configuration (S0.3), with optional
        overrides of the address and port.

        :param session_factory: Creates a database session.
        :param host: Overrides ``listen_address``.
        :param port: Overrides ``listen_port``.
    """
    from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore

    session = session_factory()
    try:
        store = ServerConfigStore(session)
        rtnval = ListenSettings(
            host=host if host is not None else store.get("listen_address"),
            port=port if port is not None else store.get("listen_port"),
            tls_enabled=store.get("tls_enabled"),
            tls_cert_path=store.get("tls_cert_path"),
            tls_key_path=store.get("tls_key_path"),
            allow_insecure_remote=store.get("allow_insecure_remote_listen"),
        )
    finally:
        session.close()
    return rtnval


def check_api_listen_settings(settings: ListenSettings) -> None:
    """
        Refuse an HTTP API listener that would accept plaintext requests from other hosts
        (decision D2), and a TLS listener whose certificate or key can not be loaded.

        :raises ConfigurationError: When the settings are not allowed or not usable.
    """
    from ccai.timetravelserver.streamreceiver.tcp_receiver import check_listen_policy
    from ccai.timetravelserver.streamreceiver.tcp_receiver import create_server_ssl_context

    check_listen_policy(settings.host, tls_enabled=settings.tls_enabled,
                        allow_insecure_remote=settings.allow_insecure_remote, purpose="HTTP API requests")
    if settings.tls_enabled:
        create_server_ssl_context(settings.tls_cert_path, settings.tls_key_path)
    return


def read_control_credential_settings(session_factory: Callable[[], Any], *, key: Optional[str] = None,
                                     allow_plaintext: Optional[bool] = None) -> Tuple[Optional[str], bool]:
    """
        The control credential key and the plaintext opt-out: each from its argument, else from
        the environment (``TIMETRAVEL_CONTROL_CREDENTIAL_KEY``,
        ``TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS``), and the opt-out else from the server
        setting ``allow_plaintext_control_credentials``.

        :returns: ``(key, allow_plaintext)``; the key is ``None`` when it is not configured.

        :raises ConfigurationError: When the opt-out variable is not a boolean.
    """
    from ccai.timetravelserver.persistence.control_credential_protection import ALLOW_PLAINTEXT_SETTING
    from ccai.timetravelserver.persistence.control_credential_protection import ALLOW_PLAINTEXT_VARIABLE
    from ccai.timetravelserver.persistence.control_credential_protection import CONTROL_CREDENTIAL_KEY_VARIABLE
    from ccai.timetravelserver.persistence.control_credential_protection import parse_bool_setting
    from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore

    if key is None:
        key = os.environ.get(CONTROL_CREDENTIAL_KEY_VARIABLE) or None

    if allow_plaintext is None:
        allow_plaintext = parse_bool_setting(os.environ.get(ALLOW_PLAINTEXT_VARIABLE))
    if allow_plaintext is None:
        session = session_factory()
        try:
            allow_plaintext = ServerConfigStore(session).get(ALLOW_PLAINTEXT_SETTING)
        finally:
            session.close()

    rtnval = (key, allow_plaintext)
    return rtnval


def create_service_app(*, presence_dir: Optional[str] = None, database_url: Optional[str] = None,
                       authenticators: Sequence[Any] = (), start_health_checker: bool = True,
                       control_credential_key: Optional[str] = None,
                       allow_plaintext_control_credentials: Optional[bool] = None) -> Any:
    """
        Build the time travel service and return its ASGI application.

        :param presence_dir: The presence directory; defaults to :func:`get_presence_dir`.
        :param database_url: The database URL; defaults to :func:`get_database_url`.
        :param authenticators: webworks authenticators that identify API users; their
                               principals' roles are checked against the endpoint policies.
        :param start_health_checker: Start the background check that marks processes whose
                                     heartbeats stopped as stale/unreachable.
        :param control_credential_key: The key(s) that encrypt the stored control credentials;
                                       defaults to ``TIMETRAVEL_CONTROL_CREDENTIAL_KEY``.
        :param allow_plaintext_control_credentials: The explicit opt-out that stores control
                                                    credentials in plaintext without a key;
                                                    defaults to the environment, then the server
                                                    setting.

        :returns: The ASGI application.

        :raises ConfigurationError: When neither a control credential key nor the plaintext
                                    opt-out is configured, or the key can not read the stored
                                    credentials.
    """
    from ccai.webworks.webapplication import establish_webapp_persona

    from ccai.timetravelserver.debugcontrol.command_dispatcher import CommandDispatcher
    from ccai.timetravelserver.persistence.control_credential_protection import establish_control_credential_protection
    from ccai.timetravelserver.persistence.engine import create_db_engine
    from ccai.timetravelserver.persistence.engine import create_session_factory
    from ccai.timetravelserver.persistence.engine import upgrade_database
    from ccai.timetravelserver.persistence.trace_storage import FilesystemTraceStorage
    from ccai.timetravelserver.registration.heartbeat import HealthChecker

    from ccai.timetravelwebsite.restapis import register_rest_blueprints
    from ccai.timetravelwebsite.services import configure_site_services

    if presence_dir is None:
        presence_dir = get_presence_dir()
    os.makedirs(presence_dir, exist_ok=True)

    if database_url is None:
        database_url = get_database_url(presence_dir)

    upgrade_database(database_url)

    engine = create_db_engine(database_url)
    session_factory = create_session_factory(engine)

    # Before anything is served: no key and no explicit opt-out ends the startup here.
    key, allow_plaintext = read_control_credential_settings(
        session_factory, key=control_credential_key, allow_plaintext=allow_plaintext_control_credentials)
    establish_control_credential_protection(session_factory, key=key, allow_plaintext=allow_plaintext)

    webapp = establish_webapp_persona(
        name=APPLICATION_NAME,
        logger_name=APPLICATION_NAME,
        log_basename=APPLICATION_NAME,
        presence_dir=presence_dir,
    )

    configure_site_services(
        session_factory=session_factory,
        command_dispatcher=CommandDispatcher(),
        trace_storage=FilesystemTraceStorage(get_trace_dir(presence_dir)),
    )

    register_rest_blueprints(webapp)

    webapp.startup()

    for authenticator in authenticators:
        webapp.register_authenticator(authenticator)
    webapp.configure_auth_middleware(optional_patterns=AUTHENTICATION_OPTIONAL_PATTERNS)

    if start_health_checker:
        HealthChecker(session_factory).start()

    rtnval = webapp.asgi_app
    return rtnval


def serve_service(*, presence_dir: Optional[str] = None, database_url: Optional[str] = None,
                  host: Optional[str] = None, port: Optional[int] = None,
                  authenticators: Sequence[Any] = (), server_factory: Optional[Callable[..., Any]] = None,
                  control_credential_key: Optional[str] = None,
                  allow_plaintext_control_credentials: Optional[bool] = None) -> int:
    """
        Serve the service with the webworks production server (one worker).

        The listener settings are checked before the application is built or anything is
        bound: a non-loopback address without TLS raises ConfigurationError unless
        ``allow_insecure_remote_listen`` is set.  The control credential key (or the plaintext
        opt-out) is checked when the application is built (:func:`create_service_app`); without
        either the application does not load and the server stops.

        :param presence_dir: The presence directory; defaults to :func:`get_presence_dir`.
        :param database_url: The database URL; defaults to :func:`get_database_url`.
        :param host: Overrides the configured ``listen_address``.
        :param port: Overrides the configured ``listen_port``.
        :param authenticators: webworks authenticators for API users.
        :param server_factory: Builds the server from ``app_factory`` and ``config``; defaults
                               to ``ProductionServer``.
        :param control_credential_key: Passed to :func:`create_service_app`.
        :param allow_plaintext_control_credentials: Passed to :func:`create_service_app`.

        :returns: The server's exit code.
    """
    from ccai.webworks.prodserver.productionserver import ProductionServer
    from ccai.webworks.prodserver.serverconfig import ServerConfig

    from ccai.timetravelserver.persistence.engine import create_db_engine
    from ccai.timetravelserver.persistence.engine import create_session_factory
    from ccai.timetravelserver.persistence.engine import upgrade_database

    if presence_dir is None:
        presence_dir = get_presence_dir()
    os.makedirs(presence_dir, exist_ok=True)
    if database_url is None:
        database_url = get_database_url(presence_dir)
    if server_factory is None:
        server_factory = ProductionServer

    upgrade_database(database_url)
    engine = create_db_engine(database_url)
    try:
        settings = read_listen_settings(create_session_factory(engine), host=host, port=port)
    finally:
        engine.dispose()

    check_api_listen_settings(settings)

    config = ServerConfig(
        host=settings.host,
        port=settings.port,
        workers=1,
        ssl_certfile=settings.tls_cert_path if settings.tls_enabled else None,
        ssl_keyfile=settings.tls_key_path if settings.tls_enabled else None,
    )

    def app_factory():
        rtnval = create_service_app(presence_dir=presence_dir, database_url=database_url,
                                    authenticators=authenticators, control_credential_key=control_credential_key,
                                    allow_plaintext_control_credentials=allow_plaintext_control_credentials)
        return rtnval

    server = server_factory(app_factory=app_factory, config=config)
    rtnval = server.serve()
    return rtnval


def main() -> int:
    """
        Serve the service with the configured listener settings.
    """
    rtnval = serve_service()
    return rtnval


if __name__ == "__main__":
    raise SystemExit(main())
