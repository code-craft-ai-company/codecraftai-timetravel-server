"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.credentials
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Credential management API (server spec S5.6), backed by CredentialStore.

    Tokens are random (``secrets.token_urlsafe``), stored only as a hash, and returned in plain
    text exactly once: in the answer to the create or rotate request.  Admin role required.
"""

import uuid

from typing import Any, Dict, Optional

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.exceptions import BadRequest, HTTPException, NotFound
from ccai.webworks.routing.request import Request

from ccai.timetravelserver.persistence.credential_store import CredentialStore
from ccai.timetravelserver.persistence.models import Credential

from ccai.timetravelwebsite.restapis.versions.v1.apiutils import REQUIRE_ADMIN, isoformat, json_object, path_uuid
from ccai.timetravelwebsite.services import get_session_factory


MAX_LABEL_LENGTH = 256
MAX_EXPIRES_IN_DAYS = 3650


class CredentialAPI(RestBlueprint):
    base_path = "/api/v1/credentials"
    tags = ["Credential Management v1"]
    version = "1.0"
    access_policy = REQUIRE_ADMIN


def credential_summary(credential: Credential) -> Dict[str, Any]:
    """
        The JSON form of a credential: metadata only, never the token or its hash.
    """
    rtnval = {
        "id": str(credential.id),
        "label": credential.label,
        "status": "revoked" if credential.revoked_at is not None else "active",
        "created_at": isoformat(credential.created_at),
        "last_used_at": isoformat(credential.last_used_at),
        "revoked_at": isoformat(credential.revoked_at),
        "expires_at": isoformat(credential.expires_at),
    }
    return rtnval


def _expires_in_days(body: Dict[str, Any]) -> Optional[int]:
    value = body.get("expires_in_days")
    if value is not None:
        if not isinstance(value, int) or isinstance(value, bool) or not (1 <= value <= MAX_EXPIRES_IN_DAYS):
            raise BadRequest(f"Field 'expires_in_days' must be an integer from 1 to {MAX_EXPIRES_IN_DAYS}.")
    return value


def _issued(credential: Credential, token: str) -> Dict[str, Any]:
    rtnval = credential_summary(credential)
    # The plain text token is shown here, once; only its hash is stored.
    rtnval["token"] = token
    return rtnval


@CredentialAPI.read(leaf=None)
def list_credentials(request: Request) -> Dict[str, Any]:
    """
        List credentials (metadata only).
    """
    session = get_session_factory()()
    try:
        credentials = session.query(Credential).order_by(Credential.created_at).all()
        items = [credential_summary(c) for c in credentials]
    finally:
        session.close()
    rtnval = {"total": len(items), "credentials": items}
    return rtnval


@CredentialAPI.create(leaf=None)
def create_credential(request: Request) -> Dict[str, Any]:
    """
        Create a credential.  Body ``{label, expires_in_days?}``.  The answer carries the
        plain text token; it can not be retrieved again.
    """
    body = json_object(request)
    label = body.get("label")
    if not isinstance(label, str) or not label.strip() or len(label) > MAX_LABEL_LENGTH:
        raise BadRequest(f"Field 'label' must be a non-empty string of at most {MAX_LABEL_LENGTH} characters.")
    expires_in_days = _expires_in_days(body)

    session = get_session_factory()()
    try:
        credential, token = CredentialStore(session).create(label, expires_in_days)
        rtnval = _issued(credential, token)
    finally:
        session.close()
    return rtnval


@CredentialAPI.create(leaf="{id}/rotate")
def rotate_credential(request: Request) -> Dict[str, Any]:
    """
        Rotate a live credential: it is revoked and a new one with the same label is issued.
        Body ``{expires_in_days?}`` (optional).  409 for a revoked or expired credential.
    """
    credential_id = path_uuid(request, "id", what="Credential")
    body = json_object(request, allow_empty=True)
    expires_in_days = _expires_in_days(body)

    session = get_session_factory()()
    try:
        store = CredentialStore(session)
        if store.get(str(credential_id)) is None:
            raise NotFound("Credential not found")
        rotated = store.rotate(str(credential_id), expires_in_days)
        if rotated is None:
            raise HTTPException(409, "Only an active, unexpired credential can be rotated.")
        credential, token = rotated
        rtnval = _issued(credential, token)
        rtnval["replaces"] = str(credential_id)
    finally:
        session.close()
    return rtnval


@CredentialAPI.create(leaf="{id}/revoke")
def revoke_credential(request: Request) -> Dict[str, Any]:
    """
        Revoke a credential (409 when it is already revoked).
    """
    credential_id = path_uuid(request, "id", what="Credential")

    session = get_session_factory()()
    try:
        store = CredentialStore(session)
        if store.get(str(credential_id)) is None:
            raise NotFound("Credential not found")
        if not store.revoke(str(credential_id)):
            raise HTTPException(409, "The credential is already revoked.")
        rtnval = credential_summary(store.get(str(credential_id)))
    finally:
        session.close()
    return rtnval


@CredentialAPI.delete(leaf="{id}")
def delete_credential(request: Request) -> Dict[str, Any]:
    """
        Delete a revoked credential (409 for an active one: revoke it first).
    """
    credential_id: uuid.UUID = path_uuid(request, "id", what="Credential")

    session = get_session_factory()()
    try:
        store = CredentialStore(session)
        credential = store.get(str(credential_id))
        if credential is None:
            raise NotFound("Credential not found")
        if credential.revoked_at is None:
            raise HTTPException(409, "Only a revoked credential can be deleted.")
        store.delete(str(credential_id))
    finally:
        session.close()
    rtnval = {"id": str(credential_id), "deleted": True}
    return rtnval
