import socket
import logging
import uuid
from typing import Any, Callable, Optional, Union

from ccai.timetravelserver.persistence.trace_storage.stream_writer import TraceStreamWriter
from ccai.timetravelserver.streamreceiver.base_receiver import StreamHandshake

logger = logging.getLogger(__name__)

class StreamSessionLifecycle:
    """
        Receives one pod trace stream after the handshake and persists it.

        Every received chunk is written to the trace storage before the next one is read, so a
        slow store applies back-pressure through the socket (the pod's sends block once the TCP
        window fills).  The session never writes to the socket: the stream carries no control
        frames (decision D18/D28), so payload bytes are stored exactly as received.

        :param sock: The connected socket, after the handshake.
        :param token: The handshake (a :class:`StreamHandshake`) or, for older callers, the token.
        :param storage_backend: A :class:`TraceStorageBackend`, or a :class:`TraceStreamWriter`
                                (as returned by ``StreamRouter.route_stream``).
        :param flow_controller: Optional FlowController told how many received bytes are
                                waiting to be persisted.
        :param session_id: The id the trace is stored under; defaults to the handshake's session
                           id, or a new random id.
        :param on_finalized: Called with the final storage reference (None when the stream was
                             empty) once the trace is finalized.
    """

    def __init__(self, sock: socket.socket, token: Union[StreamHandshake, str], storage_backend: Any,
                 flow_controller: Any = None, *, session_id: Optional[str] = None,
                 on_finalized: Optional[Callable[[Optional[str]], None]] = None):
        self.sock = sock
        self.handshake = token if isinstance(token, StreamHandshake) else None
        self.token = token.token if isinstance(token, StreamHandshake) else token
        self.flow_controller = flow_controller
        self.on_finalized = on_finalized
        self._running = False
        self._connection_id = str(id(sock))

        if session_id is None and self.handshake is not None:
            session_id = self.handshake.session_id
        if session_id is None:
            session_id = uuid.uuid4().hex

        if isinstance(storage_backend, TraceStreamWriter):
            self.writer = storage_backend
        else:
            self.writer = TraceStreamWriter(storage_backend, session_id)
        self.storage_backend = self.writer.storage_backend
        self.session_id = self.writer.session_id
        self.final_reference: Optional[str] = None

        # We can assume handshake is already done and token validated
        # by the receiver before this session is instantiated and run.

    def run(self):
        """Manages the full lifecycle of the session."""
        self._running = True

        if self.flow_controller:
            self.flow_controller.register_connection(self._connection_id)

        try:
            self._receive_loop()
        except (socket.error, ConnectionResetError) as e:
            logger.info(f"Abrupt disconnect from client: {e}")
        except Exception as e:
            logger.error(f"Error during stream session: {e}", exc_info=True)
        finally:
            self._finalize()
            self._cleanup()

    def _receive_loop(self):
        """Reads chunks of data and appends them to storage."""
        while self._running:
            try:
                # Set a small timeout to allow graceful shutdown checks
                self.sock.settimeout(1.0)
                chunk = self.sock.recv(4096)
                if not chunk:
                    break # Connection closed gracefully

                if self.flow_controller:
                    self.flow_controller.update_buffer_size(self._connection_id, len(chunk))

                self.writer.append(chunk)

                if self.flow_controller:
                    # Persisted: nothing of this connection is buffered any more.
                    self.flow_controller.update_buffer_size(self._connection_id, 0)

            except socket.timeout:
                continue

    def _finalize(self):
        """Finalizes the stored trace and reports its reference."""
        try:
            self.final_reference = self.writer.close()
        except Exception as e:
            logger.error(f"Failed to finalize the trace of session {self.session_id}: {e}")
            return

        if self.on_finalized is not None:
            try:
                self.on_finalized(self.final_reference)
            except Exception as e:
                logger.error(f"Failed to report the trace reference of session {self.session_id}: {e}")

    def _cleanup(self):
        """Cleans up resources."""
        self._running = False

        if self.flow_controller:
            self.flow_controller.unregister_connection(self._connection_id)

        try:
            self.sock.close()
        except Exception:
            # Best-effort close during session cleanup; the peer may already have closed the socket.
            pass
