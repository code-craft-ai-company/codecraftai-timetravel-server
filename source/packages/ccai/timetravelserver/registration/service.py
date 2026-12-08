import datetime
import ipaddress
import os
import uuid
from typing import Optional, Tuple, Union
from sqlalchemy.orm import Session
from sqlalchemy.exc import NoResultFound

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import Credential, RegisteredProcess, PortalSnapshot
from ccai.timetravelserver.persistence.server_config_store import ServerConfigStore
from ccai.timetravelserver.streamreceiver.tcp_receiver import is_loopback_host

class UnauthorizedError(Exception):
    pass

class ProcessNotFoundError(Exception):
    pass

class ProcessOwnershipError(Exception):
    """
        Raised when a valid pod credential acts on a process that another credential registered
        (MYT-288, decision D78).  The message names neither credential.
    """
    pass

class RemoteControlAddressRefusedError(Exception):
    """
        Raised when a registration's ``remote_control_address`` does not name the address the
        registration came from (MYT-288, decision D78).
    """
    pass


def claim_or_refuse_process(process: RegisteredProcess, credential: Credential) -> None:
    """
        Make sure ``credential`` may act on ``process``: the credential that registered it.

        A process written before 1.5.0 has no owner; the first valid credential that
        re-registers, heartbeats or unregisters it claims it (trust on first use: the pod that
        is running claims its own record with its next heartbeat after the upgrade).

        :raises ProcessOwnershipError: When another credential owns the process.
    """
    if process.owner_credential_id is None:
        process.owner_credential_id = credential.id
    elif process.owner_credential_id != credential.id:
        raise ProcessOwnershipError("The process is registered by another credential.")
    return


def _ip_literal(host: str) -> Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]]:
    """
        The address of an IP literal host (IPv4-mapped IPv6 addresses as IPv4), or ``None`` for a
        host name.
    """
    try:
        rtnval = ipaddress.ip_address(host)
    except ValueError:
        rtnval = None
    if isinstance(rtnval, ipaddress.IPv6Address) and rtnval.ipv4_mapped is not None:
        rtnval = rtnval.ipv4_mapped
    return rtnval


def _is_loopback(host: str) -> bool:
    """
        Whether a host is ``localhost`` or a loopback IP literal (IPv4-mapped included).
    """
    address = _ip_literal(host)
    rtnval = is_loopback_host(str(address) if address is not None else host)
    return rtnval


def check_remote_control_address(remote_control_address: str, peer_address: Optional[str], *,
                                 allow_mismatch: bool) -> None:
    """
        Refuse a ``remote_control_address`` whose host is not the address the registration came
        from, so that a pod credential can not point the server's remote control commands (and
        their credential) at another host.

        * A loopback peer may register any loopback address (``127.0.0.0/8``, ``::1``,
          ``localhost``).
        * Otherwise the host must be an IP literal equal to the peer address.  Host names are not
          resolved (the server resolves no names anywhere), so a pod on another host must
          register its IP address.
        * A registration without a known peer address (a Unix socket or an in-process call) is
          treated as coming from loopback.

        :param remote_control_address: ``host:port`` (``[v6]:port`` for IPv6).
        :param peer_address: The registering connection's peer (client) IP address, or ``None``.
        :param allow_mismatch: The explicit opt-out ``allow_remote_control_address_mismatch``
                               (pods behind NAT or a proxy).

        :raises RemoteControlAddressRefusedError: When the address is refused.
    """
    if allow_mismatch:
        return

    host = remote_control_address.rpartition(":")[0]
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]

    peer_is_loopback = peer_address is None or _is_loopback(peer_address)
    if peer_is_loopback and _is_loopback(host):
        return

    host_ip = _ip_literal(host)
    peer_ip = _ip_literal(peer_address) if peer_address is not None else None
    if host_ip is not None and peer_ip is not None and host_ip == peer_ip:
        return

    err_msg_lines = [
        "The remote_control_address host does not match the address this registration came from.",
        "HOST: {}".format(host),
        "FROM: {}".format(peer_address if peer_address is not None else "loopback (no peer address)"),
        "The host must be the IP address the pod connects from (an IP literal: host names are not resolved),",
        "or a loopback address for a pod on the server's host.  A server that sees its pods through NAT or",
        "a proxy can set allow_remote_control_address_mismatch.",
    ]
    err_msg = os.linesep.join(err_msg_lines)
    raise RemoteControlAddressRefusedError(err_msg)


class RegistrationService:
    def __init__(self, session: Session, credential_store: CredentialStore):
        self._session = session
        self._credential_store = credential_store

    def register(
        self,
        credential_token: str,
        host: str,
        pid: int,
        application_name: str,
        pod_version: str,
        remote_control_address: str,
        *,
        instance_credential: Optional[str] = None,
        peer_address: Optional[str] = None
    ) -> Tuple[str, str]:
        """
        Registers a new process or updates an existing one.
        Returns a tuple of (process_id, status).

        The process is bound to the credential that registers it: the same credential
        registering the same host and pid again updates the record, another credential is
        refused (MYT-288, decision D78).

        :param instance_credential: The credential the pod's remote control server expects
                                    (server spec S1.1 / pod registration).  It is stored
                                    (encrypted) as the process's control credential and sent on
                                    every remote control command to this process.
        :param peer_address: The registering connection's peer IP address; the
                             ``remote_control_address`` host must match it (see
                             :func:`check_remote_control_address`).  ``None`` (no known peer)
                             is treated as loopback.

        :raises UnauthorizedError: For an invalid, revoked or expired credential.
        :raises RemoteControlAddressRefusedError: When the remote control address does not match
                                                  the peer address.
        :raises ProcessOwnershipError: When another credential registered the host and pid.
        """
        cred = self._credential_store.validate(credential_token)
        if cred is None:
            raise UnauthorizedError("Invalid or revoked credential token")

        allow_mismatch = ServerConfigStore(self._session).get("allow_remote_control_address_mismatch")
        check_remote_control_address(remote_control_address, peer_address, allow_mismatch=allow_mismatch)

        try:
            process = self._session.query(RegisteredProcess).filter_by(host=host, pid=pid).one()
            claim_or_refuse_process(process, cred)
            process.application_name = application_name
            process.pod_version = pod_version
            process.remote_control_address = remote_control_address
            process.control_credential = instance_credential
            process.lifecycle_state = "registered"
            # A re-registration starts a new life of the process record: the health checker
            # measures from registered_at, so the old timestamps must not carry over.
            process.registered_at = datetime.datetime.utcnow()
            process.last_heartbeat_at = None
            process.disconnected_at = None
        except NoResultFound:
            process = RegisteredProcess(
                host=host,
                pid=pid,
                application_name=application_name,
                pod_version=pod_version,
                remote_control_address=remote_control_address,
                control_credential=instance_credential,
                owner_credential_id=cred.id,
                lifecycle_state="registered"
            )
            self._session.add(process)

        self._session.commit()
        return str(process.id), process.lifecycle_state

    def unregister(self, credential_token: str, process_id: str) -> Tuple[str, str]:
        """
        Unregisters an existing process.
        Returns a tuple of (process_id, status).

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

        # Create portal snapshot (we archive the state at unregistration)
        snapshot = PortalSnapshot(
            process_id=process.id,
            portal_name="unknown", # We don't have portal data in the request body for unregister according to specs
            is_active=False,
            snapshot_at=datetime.datetime.utcnow()
        )
        self._session.add(snapshot)

        process.lifecycle_state = "disconnected"
        process.disconnected_at = datetime.datetime.utcnow()

        self._session.commit()
        return str(process.id), process.lifecycle_state
