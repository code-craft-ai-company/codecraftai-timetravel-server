"""
    .. module:: ccai.timetravelwebsite.restapis.versions.v1.feature.health
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Server health API (server spec S5.8).  No authentication: load balancers and
               monitors probe it.  It reports counts and component states, never record data.
"""

import logging

from typing import Any, Dict

from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError

from ccai.webworks.endpoints.restblueprint import RestBlueprint
from ccai.webworks.routing.request import Request

from ccai.timetravelserver.persistence.models import RegisteredProcess, TraceSession

from ccai.timetravelwebsite.services import get_site_services


logger = logging.getLogger(__name__)


class ServerHealthAPI(RestBlueprint):
    base_path = "/api/v1/health"
    tags = ["Server Health v1"]
    version = "1.0"


@ServerHealthAPI.read(leaf=None)
def get_health(request: Request) -> Dict[str, Any]:
    """
        Overall status (``healthy`` or ``degraded``), uptime, process and session counts and the
        state of each component.
    """
    services = get_site_services()

    registered_process_count = None
    active_session_count = None
    session = services.session_factory()
    try:
        session.execute(text("SELECT 1"))
        registered_process_count = session.query(func.count(RegisteredProcess.id)).filter(
            RegisteredProcess.lifecycle_state != "disconnected"
        ).scalar()
        active_session_count = session.query(func.count(TraceSession.id)).filter(
            TraceSession.status == "active"
        ).scalar()
        database = "ok"
    except SQLAlchemyError as xcpt:
        # The application's own health probe: a database failure is the answer, not an error.
        logger.error("Health check: the database is not available: %s", xcpt)
        database = "error"
    finally:
        session.close()

    storage_backend = "ok" if services.trace_storage is not None else "not_configured"

    components = {
        "database": database,
        "storage_backend": storage_backend,
        # The stream receiver runs in its own process; this service does not host it.
        "stream_receiver": "not_hosted",
    }

    rtnval = {
        "status": "healthy" if database == "ok" and storage_backend == "ok" else "degraded",
        "uptime_seconds": round(services.uptime_seconds, 3),
        "registered_process_count": registered_process_count,
        "active_session_count": active_session_count,
        "components": components,
    }
    return rtnval
