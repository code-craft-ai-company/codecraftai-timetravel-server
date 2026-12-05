from typing import Any


def register_rest_blueprints(webapp: Any) -> int:
    """
        Collect the served v1 REST endpoints into the web application's endpoint registry.

        :param webapp: The webworks WebApplication (``establish_webapp_persona``).

        :returns: The number of endpoints registered.
    """
    from ccai.timetravelwebsite.restapis.versions.v1 import served_feature_modules

    rtnval = webapp.registry.collect_from(*served_feature_modules())
    return rtnval
