"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.registration
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Pod registration, unregistration and heartbeat (server specs S1.1-S1.3), the
               contract codecraftai-timetravel-pod 1.4.0 speaks (decision D18/D28).

    The pod authenticates with its service credential in the request body
    (``credential_token``), not an Authorization header, so these routes carry no webworks
    access policy; every handler validates the credential through the CredentialStore.

    MYT-288 / decision D78: a process belongs to the credential that registered it; another
    valid credential that re-registers its host and pid, or heartbeats or unregisters its
    process id, is answered 403 Forbidden (authenticated, not authorized for that process: the
    status the webworks access policies give an authenticated subject they refuse; 409 is kept
    for resource-state conflicts).  A ``remote_control_address`` whose host is not the
    connection's peer address is answered 403 as well, unless the server setting
    ``allow_remote_control_address_mismatch`` is set (pods behind NAT or a proxy).
"""

from typing import Any, Dict, Optional

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.authentication.errors import get_client_key
from ccai.webworks.routing.exceptions import BadRequest, Forbidden, NotFound, Unauthorized
from ccai.webworks.routing.request import Request
from ccai.webworks.routing.response import JSONResponse

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.registration.heartbeat import HeartbeatService
from ccai.timetravelserver.registration.service import ProcessNotFoundError, ProcessOwnershipError
from ccai.timetravelserver.registration.service import RegistrationService, RemoteControlAddressRefusedError
from ccai.timetravelserver.registration.service import UnauthorizedError

from ccai.timetravelwebsite.services import get_session_factory


MAX_FIELD_LENGTH = 512


class ProcessRegistrationAPI(RestBlueprint):
    base_path = "/api/v1/processes"
    tags = ["Process Registration v1"]
    version = "1.0"


def _read_body(request: Request) -> Dict[str, Any]:
    """
        The request's JSON object body.

        :raises BadRequest: When the body is not a JSON object.
    """
    body = request.json()
    if not isinstance(body, dict):
        raise BadRequest("The request body must be a JSON object.")
    return body


def _text_field(body: Dict[str, Any], name: str, *, required: bool = True) -> Optional[str]:
    """
        A string field of the body.

        :raises BadRequest: When a required field is missing or a field is not a bounded string.
    """
    value = body.get(name)
    if value is None:
        if required:
            raise BadRequest(f"Missing required field '{name}'.")
        return None
    if not isinstance(value, str) or len(value) == 0 or len(value) > MAX_FIELD_LENGTH:
        raise BadRequest(f"Field '{name}' must be a non-empty string of at most {MAX_FIELD_LENGTH} characters.")
    return value


def _remote_control_address(body: Dict[str, Any]) -> str:
    """
        The ``remote_control_address`` field, ``host:port``.

        :raises BadRequest: When the field is missing or not ``host:port``.
    """
    address = _text_field(body, "remote_control_address")
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit() or not (0 < int(port) < 65536):
        raise BadRequest("Field 'remote_control_address' must be 'host:port'.")
    return address


@ProcessRegistrationAPI.create(leaf="register")
def register_process(request: Request) -> JSONResponse:
    """
        Register a pod process (server spec S1.1).

        Body: ``{credential_token, host, pid, application_name, pod_version,
        remote_control_address, instance_credential}``; ``instance_credential`` (sent by pod
        1.4.0 and later) is the credential the server presents to the pod's remote control
        server.  Answers ``201 {"process_id", "status": "registered"}``; 403 when another
        credential registered the host and pid, or when the ``remote_control_address`` host is not
        the connection's peer address (an IP literal; host names are not resolved).
    """
    body = _read_body(request)

    pid = body.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid < 0:
        raise BadRequest("Field 'pid' must be a non-negative integer.")

    credential_token = _text_field(body, "credential_token")
    host = _text_field(body, "host")
    application_name = _text_field(body, "application_name")
    pod_version = _text_field(body, "pod_version")
    remote_control_address = _remote_control_address(body)
    instance_credential = _text_field(body, "instance_credential", required=False)

    session = get_session_factory()()
    try:
        service = RegistrationService(session, CredentialStore(session))
        try:
            process_id, status = service.register(
                credential_token, host, pid, application_name, pod_version, remote_control_address,
                instance_credential=instance_credential,
                # The transport peer, never a forwarded header (the client controls those).
                peer_address=get_client_key(request)
            )
        except UnauthorizedError as xcpt:
            raise Unauthorized(str(xcpt)) from xcpt
        except (ProcessOwnershipError, RemoteControlAddressRefusedError) as xcpt:
            raise Forbidden(str(xcpt)) from xcpt
    finally:
        session.close()

    rtnval = JSONResponse(content={"process_id": process_id, "status": status}, status_code=201)
    return rtnval


@ProcessRegistrationAPI.create(leaf="unregister")
def unregister_process(request: Request) -> JSONResponse:
    """
        Unregister a pod process (server spec S1.2).  Body ``{process_id, credential_token}``;
        answers ``200 {"process_id", "status": "disconnected"}``; 403 when another credential
        registered the process.
    """
    body = _read_body(request)
    process_id = _text_field(body, "process_id")
    credential_token = _text_field(body, "credential_token")

    session = get_session_factory()()
    try:
        service = RegistrationService(session, CredentialStore(session))
        try:
            process_id, status = service.unregister(credential_token, process_id)
        except UnauthorizedError as xcpt:
            raise Unauthorized(str(xcpt)) from xcpt
        except ProcessNotFoundError as xcpt:
            raise NotFound(str(xcpt)) from xcpt
        except ProcessOwnershipError as xcpt:
            raise Forbidden(str(xcpt)) from xcpt
    finally:
        session.close()

    rtnval = JSONResponse(content={"process_id": process_id, "status": status}, status_code=200)
    return rtnval


@ProcessRegistrationAPI.create(leaf="heartbeat")
def heartbeat_process(request: Request) -> JSONResponse:
    """
        Receive a pod heartbeat (server spec S1.3).  Body ``{process_id, credential_token}``;
        answers ``200 {"status": "ok"}``; 403 when another credential registered the process.
    """
    body = _read_body(request)
    process_id = _text_field(body, "process_id")
    credential_token = _text_field(body, "credential_token")

    session = get_session_factory()()
    try:
        service = HeartbeatService(session, CredentialStore(session))
        try:
            service.receive(credential_token, process_id)
        except UnauthorizedError as xcpt:
            raise Unauthorized(str(xcpt)) from xcpt
        except ProcessNotFoundError as xcpt:
            raise NotFound(str(xcpt)) from xcpt
        except ProcessOwnershipError as xcpt:
            raise Forbidden(str(xcpt)) from xcpt
    finally:
        session.close()

    rtnval = JSONResponse(content={"status": "ok"}, status_code=200)
    return rtnval
