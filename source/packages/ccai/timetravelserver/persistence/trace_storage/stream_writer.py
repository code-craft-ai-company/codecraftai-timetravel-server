import threading
from typing import Optional

from .backend_abc import TraceStorageBackend


class TraceStreamWriter:
    """
        Writes one trace stream into a :class:`TraceStorageBackend`.

        The first chunk creates the stored trace (``write``), later chunks are appended to it
        (``append``), and ``close`` finalizes it and returns the final reference.  A stream that
        delivered no bytes stores nothing.
    """

    def __init__(self, storage_backend: TraceStorageBackend, session_id: str):
        """
            :param storage_backend: The storage the trace is written to.
            :param session_id: The id the trace is stored under.
        """
        self._storage_backend = storage_backend
        self._session_id = session_id
        self._reference: Optional[str] = None
        self._final_reference: Optional[str] = None
        self._closed = False
        self._lock = threading.Lock()
        return

    @property
    def storage_backend(self) -> TraceStorageBackend:
        """
            The storage the trace is written to.
        """
        return self._storage_backend

    @property
    def session_id(self) -> str:
        """
            The id the trace is stored under.
        """
        return self._session_id

    @property
    def reference(self) -> Optional[str]:
        """
            The reference of the trace being written, or None before the first chunk.
        """
        return self._reference

    @property
    def final_reference(self) -> Optional[str]:
        """
            The reference of the finalized trace, or None before close() (or for an empty stream).
        """
        return self._final_reference

    def append(self, data: bytes) -> None:
        """
            Store the next chunk of the stream.

            :param data: The bytes received.

            :raises IOError: When the storage refuses the chunk.
        """
        if not data:
            return

        with self._lock:
            if self._closed:
                raise ValueError(f"The trace stream of session {self._session_id} is already closed.")

            if self._reference is None:
                self._reference = self._storage_backend.write(data, self._session_id)
            elif not self._storage_backend.append(self._reference, data):
                raise IOError(f"The storage refused to append to trace {self._reference}.")
        return

    def close(self) -> Optional[str]:
        """
            Finalize the stored trace.  Calling it again returns the same reference.

            :returns: The final reference, or None when the stream delivered no bytes.
        """
        with self._lock:
            if not self._closed:
                self._closed = True
                if self._reference is not None:
                    self._final_reference = self._storage_backend.finalize(self._reference)
            rtnval = self._final_reference
        return rtnval
