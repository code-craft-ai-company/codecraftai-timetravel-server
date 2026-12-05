from types import ModuleType
from typing import List


def served_feature_modules() -> List[ModuleType]:
    """
        The v1 feature modules whose endpoints the service serves.

        An import failure propagates: a broken feature module must stop the service at startup,
        not be skipped.

        :returns: The feature modules.
    """
    from ccai.timetravelwebsite.restapis.versions.v1.feature import credentials
    from ccai.timetravelwebsite.restapis.versions.v1.feature import debug_sessions
    from ccai.timetravelwebsite.restapis.versions.v1.feature import health
    from ccai.timetravelwebsite.restapis.versions.v1.feature import portal_control
    from ccai.timetravelwebsite.restapis.versions.v1.feature import processes
    from ccai.timetravelwebsite.restapis.versions.v1.feature import registration
    from ccai.timetravelwebsite.restapis.versions.v1.feature import server_config
    from ccai.timetravelwebsite.restapis.versions.v1.feature import trace_config
    from ccai.timetravelwebsite.restapis.versions.v1.feature import trace_data

    rtnval = [
        registration, processes, portal_control, trace_config, debug_sessions, trace_data,
        credentials, server_config, health,
    ]
    return rtnval


def apply_namespaces(bp=None) -> List[ModuleType]:
    """
        Deprecated name of :func:`served_feature_modules`; ``bp`` is ignored.
    """
    rtnval = served_feature_modules()
    return rtnval
