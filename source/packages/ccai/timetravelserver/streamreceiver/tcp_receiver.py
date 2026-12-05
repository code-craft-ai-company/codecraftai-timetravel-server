import ipaddress
import os
import socket
import ssl
from typing import Callable, Any, Dict, Optional

from ccai.errors.exceptions import ConfigurationError

from .base_receiver import BaseStreamReceiver, StreamHandshake


def is_loopback_host(host: str) -> bool:
    """
        Whether a bind host is a loopback address (or 'localhost').

        :param host: The host to bind to.

        :returns: True for loopback hosts; False for every other address, wildcards and names.
    """
    rtnval = False
    if host == "localhost":
        rtnval = True
    else:
        try:
            rtnval = ipaddress.ip_address(host).is_loopback
        except ValueError:
            rtnval = False
    return rtnval


def check_listen_policy(host: str, *, tls_enabled: bool, allow_insecure_remote: bool,
                        purpose: str = "trace streams") -> None:
    """
        Refuse a non-loopback listener without TLS unless explicitly allowed (decision D2).

        :param host: The bind address.
        :param tls_enabled: Whether the listener serves TLS.
        :param allow_insecure_remote: The explicit opt-out (``allow_insecure_remote_listen``).
        :param purpose: What the listener accepts, for the error message.

        :raises ConfigurationError: When the bind would accept plaintext connections from other hosts.
    """
    if not is_loopback_host(host) and not tls_enabled and not allow_insecure_remote:
        err_msg_lines = [
            "Refusing to accept {} on a non-loopback address without TLS.".format(purpose),
            "HOST: {}".format(host),
            "Enable TLS (tls_enabled with tls_cert_path/tls_key_path) or opt out explicitly "
            "(allow_insecure_remote_listen / allow_insecure_remote=True).",
        ]
        raise ConfigurationError("\n".join(err_msg_lines))
    return


def create_server_ssl_context(cert_path: str, key_path: str) -> ssl.SSLContext:
    """
        Build the server-side TLS context from the configured certificate and key.

        :param cert_path: The PEM certificate (chain) file.
        :param key_path: The PEM private key file.

        :returns: The SSLContext.

        :raises ConfigurationError: When a path is missing or the files can not be loaded.
    """
    if not cert_path or not key_path:
        raise ConfigurationError("tls_enabled requires both tls_cert_path and tls_key_path.")

    for name, path in (("tls_cert_path", cert_path), ("tls_key_path", key_path)):
        if not os.path.isfile(path):
            raise ConfigurationError("{} does not name a file: {}".format(name, path))

    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    try:
        context.load_cert_chain(certfile=cert_path, keyfile=key_path)
    except (OSError, ssl.SSLError) as xcpt:
        err_msg_lines = [
            "The TLS certificate or key could not be loaded.",
            "TLS_CERT_PATH: {}".format(cert_path),
            "TLS_KEY_PATH: {}".format(key_path),
            "ERROR: {}".format(xcpt),
        ]
        raise ConfigurationError("\n".join(err_msg_lines)) from xcpt

    return context


def create_tcp_stream_receiver(config: Dict[str, Any], *, auth_callback: Callable[[str], bool],
                               session_factory: Callable[[socket.socket, StreamHandshake], Any],
                               **kwargs) -> "TcpStreamReceiver":
    """
        Create the TCP stream receiver from the server configuration (``ServerConfigStore.get_all()``):
        ``listen_address``, ``stream_receiver_port``, ``max_concurrent_connections``,
        ``tls_enabled``, ``tls_cert_path``, ``tls_key_path`` and ``allow_insecure_remote_listen``.

        :raises ConfigurationError: For a non-loopback address without TLS or opt-out, or TLS
                                    without a loadable certificate and key.
    """
    host = config["listen_address"]
    tls_enabled = bool(config["tls_enabled"])
    allow_insecure_remote = bool(config["allow_insecure_remote_listen"])

    check_listen_policy(host, tls_enabled=tls_enabled, allow_insecure_remote=allow_insecure_remote)

    ssl_context = None
    if tls_enabled:
        ssl_context = create_server_ssl_context(config["tls_cert_path"], config["tls_key_path"])

    rtnval = TcpStreamReceiver(
        host, config["stream_receiver_port"], config["max_concurrent_connections"],
        auth_callback, session_factory,
        ssl_context=ssl_context, allow_insecure_remote=allow_insecure_remote, **kwargs
    )
    return rtnval


class TcpStreamReceiver(BaseStreamReceiver):
    """
        Accepts pod stream connections over TCP.

        Secure by default (decision D2): binding a non-loopback address requires TLS
        (``ssl_context``) unless ``allow_insecure_remote=True`` is passed explicitly.

        :param ssl_context: A server-side SSLContext; accepted connections are wrapped in TLS
                            before the handshake.
        :param allow_insecure_remote: Opt-out that allows a non-loopback bind without TLS.
    """

    def __init__(self, host: str, port: int, max_connections: int, auth_callback: Callable[[str], bool],
                 session_factory: Callable[[socket.socket, StreamHandshake], Any], *,
                 ssl_context: Optional[ssl.SSLContext] = None, allow_insecure_remote: bool = False,
                 **kwargs):
        super().__init__(max_connections, auth_callback, session_factory, **kwargs)
        self.host = host
        self.port = port
        self.ssl_context = ssl_context
        self.allow_insecure_remote = allow_insecure_remote

    def _create_and_bind_socket(self) -> socket.socket:
        """
            Creates the listening socket and binds it to the configured host and port.  When the port is 0 the
            operating system picks a free port, and 'port' is updated to the one that was assigned.

            :returns: The bound socket.

            :raises ConfigurationError: When a non-loopback bind has neither TLS nor the explicit opt-out.
        """
        check_listen_policy(self.host, tls_enabled=self.ssl_context is not None,
                            allow_insecure_remote=self.allow_insecure_remote)

        family = socket.AF_INET
        try:
            if ipaddress.ip_address(self.host).version == 6:
                family = socket.AF_INET6
        except ValueError:
            # A host name; resolved by bind() as IPv4.
            pass

        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        if self.port == 0:
            self.port = sock.getsockname()[1]
        return sock

    def _prepare_connection(self, client_sock: socket.socket) -> socket.socket:
        """
            Wrap an accepted connection in TLS when the receiver has an SSLContext.  Runs under
            the handshake timeout, so a peer that never completes the TLS handshake is closed.
        """
        rtnval = client_sock
        if self.ssl_context is not None:
            rtnval = self.ssl_context.wrap_socket(client_sock, server_side=True)
        return rtnval
