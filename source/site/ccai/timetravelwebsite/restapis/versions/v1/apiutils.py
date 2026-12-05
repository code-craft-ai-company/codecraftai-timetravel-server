"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.apiutils
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Access policies and request helpers shared by the v1 REST endpoints.

    Access is decided by webworks: the dispatcher calls ``AccessPolicy.check(subject)`` with the
    request's authentication context.  The management endpoints need an authenticated subject;
    credential and server configuration management need the ``admin`` role (server spec S7.3).
"""

import datetime
import urllib.parse
import uuid

from typing import Any, Dict, Optional

from ccai.webworks.routing.exceptions import BadRequest, HTTPException, NotFound
from ccai.webworks.routing.request import Request
from ccai.webworks.security.accesspolicy import AccessPolicy

from ccai.timetravelserver.debugcontrol.command_dispatcher import CommandError, CommandTimeoutError


REQUIRE_AUTHENTICATED = AccessPolicy(require_auth=True)
REQUIRE_ADMIN = AccessPolicy(roles=("admin",), require_auth=True)


def path_text(request: Request, name: str) -> str:
    """
        A path parameter, percent-decoded.
    """
    rtnval = urllib.parse.unquote(request.path_params[name])
    return rtnval


def path_uuid(request: Request, name: str, *, what: str) -> uuid.UUID:
    """
        A path parameter that names a record by its UUID.

        :raises NotFound: When the parameter is not a UUID (no record can have that id).
    """
    try:
        rtnval = uuid.UUID(path_text(request, name))
    except ValueError as xcpt:
        raise NotFound(f"{what} not found") from xcpt
    return rtnval


def query_uuid(request: Request, name: str) -> Optional[uuid.UUID]:
    """
        An optional UUID query parameter.

        :raises BadRequest: When the parameter is present but not a UUID.
    """
    value = request.query_params.get(name)
    rtnval = None
    if value:
        try:
            rtnval = uuid.UUID(value)
        except ValueError as xcpt:
            raise BadRequest(f"Query parameter '{name}' must be a UUID.") from xcpt
    return rtnval


def query_int(request: Request, name: str, *, default: int, minimum: int, maximum: int) -> int:
    """
        A bounded integer query parameter.

        :raises BadRequest: When the parameter is not an integer within the bounds.
    """
    value = request.query_params.get(name)
    rtnval = default
    if value is not None and value != "":
        try:
            rtnval = int(value)
        except ValueError as xcpt:
            raise BadRequest(f"Query parameter '{name}' must be an integer.") from xcpt
        if rtnval < minimum or rtnval > maximum:
            raise BadRequest(f"Query parameter '{name}' must be between {minimum} and {maximum}.")
    return rtnval


def query_bool(request: Request, name: str, *, default: bool) -> bool:
    """
        A boolean query parameter (``true``/``false``).

        :raises BadRequest: When the parameter is not a boolean.
    """
    value = request.query_params.get(name)
    rtnval = default
    if value is not None and value != "":
        lowered = value.lower()
        if lowered in ("true", "1", "yes"):
            rtnval = True
        elif lowered in ("false", "0", "no"):
            rtnval = False
        else:
            raise BadRequest(f"Query parameter '{name}' must be true or false.")
    return rtnval


def json_object(request: Request, *, allow_empty: bool = False) -> Dict[str, Any]:
    """
        The request's JSON object body.

        :param allow_empty: Accept an empty body as ``{}``.

        :raises BadRequest: When the body is not a JSON object.
    """
    if allow_empty and len(request.body.strip()) == 0:
        rtnval: Dict[str, Any] = {}
    else:
        rtnval = request.json()
        if not isinstance(rtnval, dict):
            raise BadRequest("The request body must be a JSON object.")
    return rtnval


def isoformat(value: Optional[datetime.datetime]) -> Optional[str]:
    """
        A database timestamp (naive UTC) as ISO 8601 with an explicit UTC offset.
    """
    rtnval = None
    if value is not None:
        if value.tzinfo is None:
            value = value.replace(tzinfo=datetime.timezone.utc)
        rtnval = value.isoformat()
    return rtnval


def remote_control_failure(xcpt: Exception) -> HTTPException:
    """
        The HTTP error for a remote control command that did not succeed: 504 for a timeout,
        502 for a pod that refused the command, could not be reached or answered garbage.
    """
    if isinstance(xcpt, CommandTimeoutError):
        rtnval = HTTPException(504, f"The process did not answer in time: {xcpt}")
    elif isinstance(xcpt, CommandError):
        rtnval = HTTPException(502, f"The process refused the command: {xcpt}")
    else:
        rtnval = HTTPException(502, f"The process could not be reached: {xcpt}")
    return rtnval


REMOTE_CONTROL_ERRORS = (CommandError, CommandTimeoutError, ConnectionError, OSError)
