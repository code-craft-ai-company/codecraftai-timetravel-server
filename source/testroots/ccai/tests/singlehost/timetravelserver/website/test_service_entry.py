"""
    .. module:: ccai.tests.singlehost.timetravelserver.website.test_service_entry
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The service entry point (MYT-139): it imports without Flask/aqueue/akit, builds the
               webworks application with every v1 endpoint served, and refuses a non-loopback
               HTTP API listener without TLS unless explicitly opted out (MYT-255, decision D2).
               No listener is opened: serving is checked with a stand-in server.
"""

import importlib
import os
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from ccai.errors.exceptions import ConfigurationError
from ccai.webworks.endpoints.registry import EndpointRegistry

from ccai.testshared.assertions import assert_raises

from cryptography.fernet import Fernet

from ccai.timetravelserver.persistence.engine import create_db_engine, create_session_factory, upgrade_database
from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore

from ccai.timetravelwebsite.restapis import register_rest_blueprints


EXPECTED_ENDPOINT_COUNT = 33


class _StandInServer:
    """
        Records what the service would serve instead of binding anything.
    """
    created = []

    def __init__(self, *, app_factory, config):
        self.app_factory = app_factory
        self.config = config
        _StandInServer.created.append(self)
        return

    def serve(self) -> int:
        return 0


def _configured_presence(**settings) -> str:
    presence_dir = tempfile.mkdtemp(prefix="ttserver_presence_")
    database_url = "sqlite:///" + os.path.join(presence_dir, "time_travel_server.db")
    upgrade_database(database_url)
    engine = create_db_engine(database_url)
    session = create_session_factory(engine)()
    try:
        store = ServerConfigStore(session)
        for key, value in settings.items():
            assert store.set(key, value), key
    finally:
        session.close()
        engine.dispose()
    return presence_dir


def test_service_entry_point_imports():
    module = importlib.import_module("timetravel_service_main")
    assert callable(module.create_service_app)
    assert callable(module.serve_service)


def test_register_rest_blueprints_collects_every_v1_endpoint():
    registry = EndpointRegistry()

    count = register_rest_blueprints(SimpleNamespace(registry=registry))

    assert count == EXPECTED_ENDPOINT_COUNT
    paths = {descriptor.path for descriptor in registry.collect()}
    for path in ("/api/v1/processes/register", "/api/v1/processes", "/api/v1/credentials", "/api/v1/config",
                 "/api/v1/sessions/{id}/events", "/api/v1/processes/{id}/portals", "/api/v1/health"):
        assert path in paths, path
    assert not any("//" in path for path in paths)


def test_create_service_app_builds_the_webworks_application():
    # The web application persona is process-global, so the application is built in a child
    # process with its own presence directory and database.  No listener is opened.
    presence_dir = tempfile.mkdtemp(prefix="ttserver_presence_")
    try:
        script = (
            "import timetravel_service_main as m\n"
            "from ccai.webworks.wellknown import ThisWebApplicationSingleton\n"
            "app = m.create_service_app(presence_dir={!r}, start_health_checker=False)\n"
            "paths = sorted(d.path for d in ThisWebApplicationSingleton().registry.collect())\n"
            "print(type(app).__name__, len(paths))\n"
        ).format(presence_dir)

        # MYT-288 (D78): the server needs a control credential key (or the explicit opt-out) to start.
        child_env = dict(os.environ)
        child_env["TIMETRAVEL_CONTROL_CREDENTIAL_KEY"] = Fernet.generate_key().decode("ascii")
        result = subprocess.run([sys.executable, "-B", "-c", script], cwd=presence_dir, env=child_env,
                                capture_output=True, text=True, timeout=120)

        assert result.returncode == 0, result.stderr[-4000:]
        name, count = result.stdout.strip().splitlines()[-1].split()
        # The authentication middleware is in front of the application.
        assert name != "ASGIApplication", name
        assert int(count) == EXPECTED_ENDPOINT_COUNT
        assert os.path.isfile(os.path.join(presence_dir, "time_travel_server.db"))
        assert os.path.isdir(os.path.join(presence_dir, "traces"))
    finally:
        shutil.rmtree(presence_dir, ignore_errors=True)


def test_serve_defaults_to_loopback_without_tls():
    from timetravel_service_main import serve_service

    presence_dir = _configured_presence()
    try:
        _StandInServer.created.clear()
        assert serve_service(presence_dir=presence_dir, server_factory=_StandInServer) == 0
        server = _StandInServer.created[-1]
        assert (server.config.host, server.config.port) == ("127.0.0.1", 8080)
        assert server.config.ssl_certfile is None
    finally:
        shutil.rmtree(presence_dir, ignore_errors=True)


def test_serve_refuses_non_loopback_api_bind_without_tls():
    # MYT-255 / D2: the HTTP API follows the stream receiver's listen policy.
    from timetravel_service_main import serve_service

    presence_dir = _configured_presence(listen_address="0.0.0.0")
    default_dir = _configured_presence()
    try:
        _StandInServer.created.clear()
        with assert_raises(ConfigurationError, match="HTTP API"):
            serve_service(presence_dir=presence_dir, server_factory=_StandInServer)
        assert _StandInServer.created == []

        with assert_raises(ConfigurationError, match="HTTP API"):
            serve_service(presence_dir=default_dir, host="192.0.2.10", server_factory=_StandInServer)
        assert _StandInServer.created == []
    finally:
        shutil.rmtree(presence_dir, ignore_errors=True)
        shutil.rmtree(default_dir, ignore_errors=True)


def test_serve_allows_non_loopback_api_bind_with_explicit_opt_out():
    from timetravel_service_main import serve_service

    presence_dir = _configured_presence(listen_address="0.0.0.0", allow_insecure_remote_listen=True)
    try:
        _StandInServer.created.clear()
        serve_service(presence_dir=presence_dir, server_factory=_StandInServer)
        assert _StandInServer.created[-1].config.host == "0.0.0.0"
    finally:
        shutil.rmtree(presence_dir, ignore_errors=True)


def test_serve_with_tls_requires_a_loadable_certificate():
    from timetravel_service_main import serve_service

    presence_dir = _configured_presence(listen_address="0.0.0.0", tls_enabled=True,
                                        tls_cert_path="/nonexistent/cert.pem", tls_key_path="/nonexistent/key.pem")
    try:
        _StandInServer.created.clear()
        with assert_raises(ConfigurationError):
            serve_service(presence_dir=presence_dir, server_factory=_StandInServer)
        assert _StandInServer.created == []
    finally:
        shutil.rmtree(presence_dir, ignore_errors=True)


if __name__ == "__main__":
    from ccai.testbase.entrypoints import generic_test_entrypoint
    generic_test_entrypoint()
