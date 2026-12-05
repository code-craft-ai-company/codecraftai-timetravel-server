"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.server_config
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Server configuration API (server spec S5.7), backed by ServerConfigStore.  Admin
               role required.
"""

from typing import Any, Dict

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.exceptions import BadRequest, NotFound
from ccai.webworks.routing.request import Request

from ccai.timetravelserver.persistence.server_config_store import CONFIG_SCHEMA, ServerConfigStore

from ccai.timetravelwebsite.restapis.versions.v1.apiutils import REQUIRE_ADMIN, json_object, path_text
from ccai.timetravelwebsite.services import get_session_factory


class ServerConfigAPI(RestBlueprint):
    base_path = "/api/v1/config"
    tags = ["Server Configuration v1"]
    version = "1.0"
    access_policy = REQUIRE_ADMIN


def _entry(key: str, value: Any) -> Dict[str, Any]:
    rtnval = {
        "key": key,
        "value": value,
        "type": CONFIG_SCHEMA[key]["type"].__name__,
        "default": CONFIG_SCHEMA[key]["default"],
    }
    return rtnval


@ServerConfigAPI.read(leaf=None)
def get_all_server_configs(request: Request) -> Dict[str, Any]:
    """
        Every configuration key with its value, type and default.
    """
    session = get_session_factory()()
    try:
        values = ServerConfigStore(session).get_all()
    finally:
        session.close()
    rtnval = {"configuration": [_entry(key, values[key]) for key in CONFIG_SCHEMA]}
    return rtnval


@ServerConfigAPI.read(leaf="{key}")
def get_server_config(request: Request) -> Dict[str, Any]:
    """
        One configuration key.
    """
    key = path_text(request, "key")
    if key not in CONFIG_SCHEMA:
        raise NotFound("Configuration key not found")
    session = get_session_factory()()
    try:
        value = ServerConfigStore(session).get(key)
    finally:
        session.close()
    rtnval = _entry(key, value)
    return rtnval


@ServerConfigAPI.update(leaf="{key}")
def update_server_config(request: Request) -> Dict[str, Any]:
    """
        Set one configuration key.  Body ``{value}``; the value must have the key's type.
        Listener settings take effect when the server is next started.
    """
    key = path_text(request, "key")
    if key not in CONFIG_SCHEMA:
        raise NotFound("Configuration key not found")
    body = json_object(request)
    if "value" not in body:
        raise BadRequest("Missing field 'value'.")

    session = get_session_factory()()
    try:
        store = ServerConfigStore(session)
        if not store.set(key, body["value"]):
            raise BadRequest(f"Field 'value' must be of type {CONFIG_SCHEMA[key]['type'].__name__}.")
        value = store.get(key)
    finally:
        session.close()
    rtnval = _entry(key, value)
    return rtnval
