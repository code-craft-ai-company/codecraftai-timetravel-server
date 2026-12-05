import threading
import logging
from typing import Dict, Any, Optional

from ccai.timetravelserver.persistence.trace_storage.stream_writer import TraceStreamWriter

logger = logging.getLogger(__name__)

class StreamRouter:
    def __init__(self, storage_backend_factory: Any, session_updater: Any = None):
        """
        :param storage_backend_factory: A callable that returns the TraceStorageBackend a session's stream is
                                        written to.  Signature: (process_id: str, session_id: str) -> TraceStorageBackend
        :param session_updater: An object/callable to update the database session record when finalized.
        """
        self._storage_factory = storage_backend_factory
        self._session_updater = session_updater

        # Maps (process_id, session_id) -> TraceStreamWriter
        self._routing_table: Dict[tuple[str, str], TraceStreamWriter] = {}
        self._lock = threading.Lock()

    def route_stream(self, process_id: str, session_id: str) -> TraceStreamWriter:
        """
        Creates the writer for a new stream and registers it in the routing table.  The writer stores
        the stream under ``session_id`` in the backend returned by the storage factory.
        """
        key = (process_id, session_id)
        with self._lock:
            if key in self._routing_table:
                return self._routing_table[key]

            storage_backend = self._storage_factory(process_id, session_id)
            writer = TraceStreamWriter(storage_backend, session_id)
            self._routing_table[key] = writer
            return writer

    def get_data_reference(self, process_id: str, session_id: str) -> Optional[TraceStreamWriter]:
        """
        Looks up the writer of a routed stream.
        """
        key = (process_id, session_id)
        with self._lock:
            return self._routing_table.get(key)

    def finalize_route(self, process_id: str, session_id: str, data_reference_uri: Optional[str] = None) -> Optional[str]:
        """
        Finalizes the stored stream and updates the session in the database.

        :param data_reference_uri: The reference recorded for the session; defaults to the final storage
                                   reference returned by the backend.

        :returns: The reference recorded for the session, or None when there is nothing to record.
        """
        key = (process_id, session_id)
        with self._lock:
            writer = self._routing_table.pop(key, None)

        final_reference = None
        if writer is not None:
            try:
                final_reference = writer.close()
            except Exception as e:
                logger.error(f"Failed to finalize storage during finalize: {e}")

        if data_reference_uri is None:
            data_reference_uri = final_reference

        if self._session_updater and data_reference_uri is not None:
            try:
                self._session_updater.update_data_reference(session_id, data_reference_uri)
            except Exception as e:
                logger.error(f"Failed to update session with data reference: {e}")

        return data_reference_uri
