import datetime
import logging
import uuid
import threading
from typing import Callable, Optional
from sqlalchemy.orm import Session
from sqlalchemy.exc import NoResultFound

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import RegisteredProcess
from ccai.timetravelserver.persistence.server_config_store import CONFIG_SCHEMA, ServerConfigStore
from ccai.timetravelserver.registration.service import UnauthorizedError, ProcessNotFoundError
from ccai.timetravelserver.registration.service import claim_or_refuse_process

logger = logging.getLogger(__name__)

class HeartbeatService:
    def __init__(self, session: Session, credential_store: CredentialStore):
        self._session = session
        self._credential_store = credential_store

    def receive(self, credential_token: str, process_id: str) -> None:
        """
        Receives a heartbeat, validates credentials, and updates the process state and timestamp.

        Only the credential that registered the process may send its heartbeats; a process
        written before 1.5.0 is claimed by the first credential that does (MYT-288, decision D78).

        :raises UnauthorizedError: For an invalid, revoked or expired credential.
        :raises ProcessNotFoundError: For an unknown process id.
        :raises ProcessOwnershipError: When another credential registered the process.
        """
        cred = self._credential_store.validate(credential_token)
        if cred is None:
            raise UnauthorizedError("Invalid or revoked credential token")

        try:
            process_uuid = uuid.UUID(process_id)
            process = self._session.query(RegisteredProcess).filter_by(id=process_uuid).one()
        except (ValueError, NoResultFound):
            raise ProcessNotFoundError("Process not found")

        claim_or_refuse_process(process, cred)

        process.last_heartbeat_at = datetime.datetime.utcnow()
        process.lifecycle_state = "active"

        self._session.commit()

class HealthChecker:
    """
        Moves processes whose heartbeats stopped to ``stale`` and then ``unreachable``.

        The checks run on a timer thread.  Without a ``config_store`` every read of
        ``heartbeat_timeout_seconds`` goes through a session of its own from ``session_factory``,
        so the timer thread never shares a Session with the caller (SQLAlchemy sessions are not
        thread-safe).  A ``config_store`` that is passed is used as is and must be safe to call
        from the timer thread.
    """

    def __init__(self, session_factory: Callable[[], Session], config_store: Optional[ServerConfigStore] = None):
        """
            :param session_factory: Creates a new database session.
            :param config_store: Optional source of ``heartbeat_timeout_seconds``; by default the
                                 timeout is read from the database with a session of its own.
        """
        self._session_factory = session_factory
        self._config_store = config_store
        self._timer = None
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._interval = None

    def start(self) -> None:
        """Starts the background health check scheduling."""
        with self._lock:
            self._stopped.clear()
            self._schedule_next_locked()

    def stop(self) -> None:
        """
            Stops the background health check scheduling.

            A check that is already running finishes, but no further check is scheduled.
        """
        with self._lock:
            self._stopped.set()
            if self._timer:
                self._timer.cancel()
                self._timer = None

    def _schedule_next(self) -> None:
        with self._lock:
            self._schedule_next_locked()

    def _schedule_next_locked(self) -> None:
        if self._stopped.is_set():
            return

        try:
            timeout = self._read_timeout()
            # Run check every half-timeout
            self._interval = max(1, timeout / 2)
        except Exception as xcpt:
            # Keep the timer chain alive with the last known interval; a transient configuration
            # read failure must not silently end health checking for the life of the server.
            logger.error("Failed to read the heartbeat timeout, keeping the last interval: %s", xcpt)
            if self._interval is None:
                self._interval = max(1, CONFIG_SCHEMA["heartbeat_timeout_seconds"]["default"] / 2)

        self._timer = threading.Timer(self._interval, self._run_and_reschedule)
        self._timer.daemon = True
        self._timer.start()

    def _read_timeout(self, session: Optional[Session] = None) -> int:
        """
            The heartbeat timeout in seconds.

            :param session: A session owned by the calling thread to read through; without one
                            (and without a config store) a session of its own is opened.
        """
        if self._config_store is not None:
            rtnval = self._config_store.get("heartbeat_timeout_seconds")
        elif session is not None:
            rtnval = ServerConfigStore(session).get("heartbeat_timeout_seconds")
        else:
            own_session = self._session_factory()
            try:
                rtnval = ServerConfigStore(own_session).get("heartbeat_timeout_seconds")
            finally:
                own_session.close()
        return rtnval

    def _run_and_reschedule(self) -> None:
        if self._stopped.is_set():
            return
        try:
            self.check_all()
        except Exception as xcpt:
            logger.error("Health check failed: %s", xcpt, exc_info=True)
        finally:
            self._schedule_next()

    def check_all(self) -> None:
        """Scan all active/stale processes and apply state transitions based on last_heartbeat_at."""
        session = self._session_factory()
        try:
            timeout_seconds = self._read_timeout(session)
            now = datetime.datetime.utcnow()

            stale_threshold = now - datetime.timedelta(seconds=timeout_seconds)
            unreachable_threshold = now - datetime.timedelta(seconds=2 * timeout_seconds)

            # Active -> Stale
            active_processes = session.query(RegisteredProcess).filter_by(lifecycle_state="active").all()
            for process in active_processes:
                if process.last_heartbeat_at and process.last_heartbeat_at < stale_threshold:
                    process.lifecycle_state = "stale"

            # Stale -> Unreachable
            stale_processes = session.query(RegisteredProcess).filter_by(lifecycle_state="stale").all()
            for process in stale_processes:
                if process.last_heartbeat_at and process.last_heartbeat_at < unreachable_threshold:
                    process.lifecycle_state = "unreachable"
                # Some processes might not have last_heartbeat_at if they were manually set to stale, or were just registered and never heartbeated but state somehow was stale
                elif not process.last_heartbeat_at and process.registered_at < unreachable_threshold:
                    process.lifecycle_state = "unreachable"

            # Registered -> Stale -> Unreachable (Handling edge cases where heartbeat never arrived)
            registered_processes = session.query(RegisteredProcess).filter_by(lifecycle_state="registered").all()
            for process in registered_processes:
                if process.registered_at < unreachable_threshold:
                    process.lifecycle_state = "unreachable"
                elif process.registered_at < stale_threshold:
                    process.lifecycle_state = "stale"

            session.commit()
        finally:
            session.close()
