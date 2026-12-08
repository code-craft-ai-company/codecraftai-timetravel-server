from typing import Optional, List
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, Integer, DateTime, Index
from .base import Base, BaseMixin
from ccai.timetravelserver.persistence.control_credential_protection import protect_control_credential
from ccai.timetravelserver.persistence.control_credential_protection import reveal_control_credential
import datetime
import uuid

class RegisteredProcess(BaseMixin, Base):
    __tablename__ = 'registered_processes'

    host: Mapped[str] = mapped_column(String(256), nullable=False)
    pid: Mapped[int] = mapped_column(Integer, nullable=False)
    application_name: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    pod_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    remote_control_address: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # The stored form of the credential the server presents to this process's remote control
    # server (the pod's generated ``instance_credential``, sent at registration): encrypted at
    # rest (``enc:v1:...``, see ``persistence.control_credential_protection``), or plaintext for a
    # value written before 1.5.0 or under the ``allow_plaintext_control_credentials`` opt-out.
    # Use ``control_credential`` to read and write the credential itself.
    stored_control_credential: Mapped[Optional[str]] = mapped_column("control_credential", String(1024), nullable=True)
    # The pod credential (``credentials.id``) that registered the process.  Only that credential
    # may re-register, heartbeat or unregister the process (MYT-288, decision D78).  ``None`` for
    # a row written before 1.5.0: the first credential that touches it claims it.
    owner_credential_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True, index=True)
    lifecycle_state: Mapped[str] = mapped_column(String(32), default="registered", nullable=False, index=True)
    registered_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow, nullable=False)
    last_heartbeat_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    disconnected_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        Index('ix_registered_processes_host_pid', 'host', 'pid'),
    )

    portal_snapshots: Mapped[List["PortalSnapshot"]] = relationship("PortalSnapshot", back_populates="process", cascade="all, delete-orphan")
    trace_sessions: Mapped[List["TraceSession"]] = relationship("TraceSession", back_populates="process", cascade="all, delete-orphan")

    @property
    def control_credential(self) -> Optional[str]:
        """
            The credential the server presents to this process's remote control server (each
            process has its own, so one pod's credential does not open every other pod), decrypted.

            :raises ConfigurationError: When the stored credential is encrypted and the configured
                                        key can not decrypt it.
        """
        rtnval = reveal_control_credential(self.stored_control_credential)
        return rtnval

    @control_credential.setter
    def control_credential(self, value: Optional[str]) -> None:
        self.stored_control_credential = protect_control_credential(value)
        return
