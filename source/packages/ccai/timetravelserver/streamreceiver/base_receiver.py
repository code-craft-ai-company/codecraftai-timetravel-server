import json
import re
import socket
import threading
import logging
from dataclasses import dataclass
from typing import Callable, Dict, Any, Optional

logger = logging.getLogger(__name__)

# Seconds a new connection has to complete the handshake before it is closed.
HANDSHAKE_TIMEOUT_SECONDS = 5.0

# The longest handshake line accepted, in bytes (including the newline).
HANDSHAKE_MAX_LINE = 4096

# The most connections that may be waiting in the handshake at once.  They are counted apart
# from max_connections, so idle unauthenticated sockets can not use up the session slots.
DEFAULT_MAX_PENDING_HANDSHAKES = 16

HANDSHAKE_ENCODING = "utf-8"

# A session id names the stored trace (it is the pod's opaque capture id).
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

PROCESS_ID_MAX_LENGTH = 128


class StreamHandshakeError(Exception):
    """
        Raised when a connection's handshake is malformed.
    """


@dataclass(frozen=True)
class StreamHandshake:
    """
        The identity a pod presents at the start of a stream connection (server spec S3.1,
        pod F2.2): its service credential, the process id the server assigned at registration,
        and the session (capture) id, or None.
    """
    token: str
    process_id: str
    session_id: Optional[str]


def parse_handshake_line(line: bytes) -> StreamHandshake:
    """
        Parse a handshake line: one UTF-8 JSON object ``{"token", "process_id", "session_id"}``.

        :param line: The line without its trailing newline.

        :returns: The parsed handshake.

        :raises StreamHandshakeError: When the line is not a valid handshake.
    """
    try:
        message = json.loads(line.decode(HANDSHAKE_ENCODING))
    except ValueError as xcpt:
        raise StreamHandshakeError("The handshake is not a JSON line.") from xcpt

    if not isinstance(message, dict):
        raise StreamHandshakeError("The handshake is not a JSON object.")

    token = message.get("token")
    if not isinstance(token, str) or len(token) == 0:
        raise StreamHandshakeError("The handshake has no 'token'.")

    process_id = message.get("process_id")
    if not isinstance(process_id, str) or len(process_id) == 0 or len(process_id) > PROCESS_ID_MAX_LENGTH:
        raise StreamHandshakeError("The handshake has no valid 'process_id'.")

    session_id = message.get("session_id")
    if session_id is not None and (not isinstance(session_id, str) or SESSION_ID_PATTERN.match(session_id) is None):
        raise StreamHandshakeError("The handshake 'session_id' is not a valid session id.")

    rtnval = StreamHandshake(token=token, process_id=process_id, session_id=session_id)
    return rtnval


class BaseStreamReceiver:
    """
        Accepts pod stream connections.

        Each connection starts with the handshake of server spec S3.1 / pod F2.2: the pod sends
        one JSON line ``{"token", "process_id", "session_id"}`` and the receiver answers one
        JSON line, ``{"status": "ok"}`` or ``{"status": "error", "message": ...}`` (after which
        it closes the connection).  After ``ok`` the connection carries only F1.3 trace records
        from the pod; the receiver never writes to it again (no control frames).

        :param max_connections: The most established stream sessions served at once.
        :param auth_callback: Called with the handshake token; returns True to accept.
        :param session_factory: Called with ``(socket, StreamHandshake)`` after a successful
                                handshake; returns an object with a ``run()`` method.
        :param handshake_timeout: Seconds a connection has to complete the handshake.
        :param max_pending_handshakes: The most connections waiting in the handshake at once;
                                       defaults to ``min(16, max_connections)``.
    """

    def __init__(self, max_connections: int, auth_callback: Callable[[str], bool],
                 session_factory: Callable[[socket.socket, StreamHandshake], Any], *,
                 handshake_timeout: float = HANDSHAKE_TIMEOUT_SECONDS,
                 max_pending_handshakes: Optional[int] = None):
        self.max_connections = max_connections
        self.auth_callback = auth_callback
        self.session_factory = session_factory
        self.handshake_timeout = handshake_timeout
        if max_pending_handshakes is None:
            max_pending_handshakes = max(1, min(DEFAULT_MAX_PENDING_HANDSHAKES, max_connections))
        self.max_pending_handshakes = max_pending_handshakes

        self._server_socket: Optional[socket.socket] = None
        self._accept_thread: Optional[threading.Thread] = None
        self._running = False
        self._connections: Dict[socket.socket, threading.Thread] = {}
        self._pending: Dict[socket.socket, bool] = {}
        self._connections_lock = threading.Lock()

    def start(self):
        self._server_socket = self._create_and_bind_socket()
        self._server_socket.listen()

        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def stop(self):
        self._running = False
        if self._server_socket:
            try:
                self._server_socket.close()
            except Exception:
                # Best-effort close during shutdown; a failure to close the listening socket must not
                # prevent the socket file and client connections from being cleaned up.
                pass
            self._cleanup_socket()

        if self._accept_thread and self._accept_thread.is_alive():
            self._accept_thread.join(timeout=1.0)

        with self._connections_lock:
            for conn in list(self._connections.keys()):
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                    conn.close()
                except Exception:
                    # Best-effort shutdown; the peer may already have closed the connection, and one
                    # failing connection must not prevent the remaining connections from being closed.
                    pass
            self._connections.clear()
            self._pending.clear()

    def _create_and_bind_socket(self) -> socket.socket:
        raise NotImplementedError

    def _cleanup_socket(self):
        pass

    def _prepare_connection(self, client_sock: socket.socket) -> socket.socket:
        """
            Hook run on the connection's thread, under the handshake timeout, before the
            handshake is read (the TCP receiver wraps the socket in TLS here).

            :param client_sock: The accepted socket.

            :returns: The socket to use for the connection.
        """
        return client_sock

    def _accept_loop(self):
        while self._running:
            try:
                client_sock, addr = self._server_socket.accept()
            except Exception as e:
                if not self._running:
                    break
                logger.error(f"Error accepting connection: {e}")
                continue

            with self._connections_lock:
                established = len(self._connections) - len(self._pending)
                if len(self._pending) >= self.max_pending_handshakes or established >= self.max_connections:
                    logger.warning(f"Connection limit reached, rejecting {addr}")
                    try:
                        client_sock.close()
                    except Exception:
                        # Best-effort close of a rejected connection; a failure here must not stop the
                        # accept loop from serving further connections.
                        pass
                    continue

                client_thread = threading.Thread(
                    target=self._handle_connection_wrapper,
                    args=(client_sock, addr),
                    daemon=True
                )
                self._connections[client_sock] = client_thread
                self._pending[client_sock] = True
                client_thread.start()

    def _handle_connection_wrapper(self, client_sock: socket.socket, addr: tuple):
        conn = client_sock
        try:
            # The handshake (and a TLS handshake before it) must complete within
            # handshake_timeout; an idle or slow peer is closed.
            client_sock.settimeout(self.handshake_timeout)
            try:
                conn = self._prepare_connection(client_sock)
            except (socket.timeout, OSError) as e:
                logger.warning(f"Connection setup failed for {addr}: {e}")
                return

            if conn is not client_sock:
                with self._connections_lock:
                    thread = self._connections.pop(client_sock, None)
                    if thread is not None:
                        self._connections[conn] = thread
                    if self._pending.pop(client_sock, None) is not None:
                        self._pending[conn] = True

            self._handle_connection(conn, addr)
        except Exception as e:
            logger.error(f"Error handling connection from {addr}: {e}")
        finally:
            for sock in (conn, client_sock):
                try:
                    sock.close()
                except Exception:
                    # Best-effort close in cleanup; the connection may already be closed and a failure here
                    # must not prevent the connection from being removed from the registry.
                    pass

            with self._connections_lock:
                for sock in (conn, client_sock):
                    self._pending.pop(sock, None)
                    self._connections.pop(sock, None)

    def _read_handshake_line(self, sock: socket.socket) -> Optional[bytes]:
        """
            Read the handshake line one byte at a time, so no trace bytes that follow it are
            consumed here.

            :returns: The line without the newline, or None when the peer closed first.

            :raises StreamHandshakeError: When the line exceeds HANDSHAKE_MAX_LINE.
        """
        data = bytearray()
        while True:
            octet = sock.recv(1)
            if not octet:
                return None
            if octet == b"\n":
                break
            data.extend(octet)
            if len(data) >= HANDSHAKE_MAX_LINE:
                raise StreamHandshakeError(f"The handshake line exceeds {HANDSHAKE_MAX_LINE} bytes.")
        return bytes(data)

    def _send_reply(self, sock: socket.socket, reply: Dict[str, Any]) -> None:
        sock.sendall((json.dumps(reply, separators=(",", ":")) + "\n").encode(HANDSHAKE_ENCODING))

    def _handle_connection(self, conn: socket.socket, addr: tuple):
        # The handshake must complete within handshake_timeout; an idle or slow peer is closed.
        conn.settimeout(self.handshake_timeout)

        try:
            line = self._read_handshake_line(conn)
        except socket.timeout:
            logger.warning(f"Handshake timed out for {addr}")
            return
        except StreamHandshakeError as xcpt:
            logger.warning(f"Rejected handshake from {addr}: {xcpt}")
            return

        if line is None:
            return

        try:
            handshake = parse_handshake_line(line)
        except StreamHandshakeError as xcpt:
            logger.warning(f"Rejected handshake from {addr}: {xcpt}")
            self._send_reply(conn, {"status": "error", "message": str(xcpt)})
            return

        if not self.auth_callback(handshake.token):
            logger.warning(f"Authentication failed for {addr}")
            self._send_reply(conn, {"status": "error", "message": "Authentication failed"})
            return

        self._send_reply(conn, {"status": "ok"})

        # The connection is established: it now counts against max_connections, and the
        # session sets its own read timeouts.
        conn.settimeout(None)
        with self._connections_lock:
            self._pending.pop(conn, None)

        # Hand off to session
        session = self.session_factory(conn, handshake)
        session.run()
