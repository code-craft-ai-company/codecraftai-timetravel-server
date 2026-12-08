import logging

from typing import Any, Dict
from sqlalchemy.orm import Session
from sqlalchemy.exc import NoResultFound

from ccai.timetravelserver.persistence.models import ServerConfiguration

logger = logging.getLogger(__name__)

CONFIG_SCHEMA = {
    # Secure by default (decision D2): listeners bind loopback only.  Pods on other hosts need
    # either TLS (tls_enabled with tls_cert_path/tls_key_path) or the explicit opt-out
    # allow_insecure_remote_listen; the stream receiver refuses a non-loopback bind otherwise
    # (see ``streamreceiver.tcp_receiver``).
    "listen_address": {"type": str, "default": "127.0.0.1"},
    "listen_port": {"type": int, "default": 8080},
    "stream_receiver_port": {"type": int, "default": 9000},
    "tls_enabled": {"type": bool, "default": False},
    "tls_cert_path": {"type": str, "default": ""},
    "tls_key_path": {"type": str, "default": ""},
    "allow_insecure_remote_listen": {"type": bool, "default": False},
    # Secure by default (decision D2/D78): a pod's remote_control_address must name the address
    # its registration came from (``registration.service.check_remote_control_address``).
    # Servers that see pods through NAT or a proxy opt out explicitly.
    "allow_remote_control_address_mismatch": {"type": bool, "default": False},
    # Secure by default (decision D2/D78): stored control credentials are encrypted with the
    # server secret TIMETRAVEL_CONTROL_CREDENTIAL_KEY and the server does not start without it,
    # unless plaintext storage is allowed explicitly (read at startup; the environment variable
    # TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS overrides it).  See
    # ``persistence.control_credential_protection``.
    "allow_plaintext_control_credentials": {"type": bool, "default": False},
    "data_retention_days": {"type": int, "default": 30},
    "max_concurrent_connections": {"type": int, "default": 100},
    "default_trace_granularity": {"type": str, "default": "function"},
    "heartbeat_timeout_seconds": {"type": int, "default": 30},
}

class ServerConfigStore:
    def __init__(self, session: Session):
        self._session = session

    def _cast_value(self, key: str, value_str: str) -> Any:
        expected_type = CONFIG_SCHEMA[key]["type"]
        if expected_type == bool:
            return value_str.lower() in ("true", "1", "yes")
        elif expected_type == int:
            return int(value_str)
        return value_str

    def validate(self, key: str, value: Any) -> bool:
        """Validates if a key exists and the value matches the expected type."""
        if key not in CONFIG_SCHEMA:
            return False
        expected_type = CONFIG_SCHEMA[key]["type"]
        if not isinstance(value, expected_type):
            return False
        # bool is a subclass of int; True is not a valid port or day count.
        if isinstance(value, bool) and expected_type is not bool:
            return False
        return True

    def get(self, key: str) -> Any:
        """Gets a configuration value by key, returning default if not set."""
        if key not in CONFIG_SCHEMA:
            raise KeyError(f"Unknown configuration key: {key}")

        try:
            config = self._session.query(ServerConfiguration).filter_by(key=key).one()
            return self._cast_value(key, config.value)
        except NoResultFound:
            return CONFIG_SCHEMA[key]["default"]

    def set(self, key: str, value: Any) -> bool:
        """Sets a configuration value, validating key and type."""
        if not self.validate(key, value):
            return False

        value_str = str(value)

        try:
            config = self._session.query(ServerConfiguration).filter_by(key=key).one()
            config.value = value_str
        except NoResultFound:
            config = ServerConfiguration(key=key, value=value_str)
            self._session.add(config)

        self._session.commit()
        return True

    def get_all(self) -> Dict[str, Any]:
        """Gets all configuration values, merging DB overrides with defaults."""
        configs_db = {}
        for c in self._session.query(ServerConfiguration).all():
            if c.key not in CONFIG_SCHEMA:
                # A row left behind by a retired setting must not make the whole configuration unreadable.
                logger.warning("Ignoring stored server configuration key that is no longer known: %s", c.key)
                continue
            configs_db[c.key] = self._cast_value(c.key, c.value)

        result = {}
        for key, schema in CONFIG_SCHEMA.items():
            result[key] = configs_db.get(key, schema["default"])

        return result
