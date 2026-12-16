"""One closed registry. No import paths, callables or permissions supplied by profile authors."""
from architecture.profiles.validator import require


def definition(schema):
    require(type(schema) is int and schema in (1, 2), "schema_version")
    if schema == 2:
        from .core import process
        from .intake import IntakeTurn
        return process, IntakeTurn
    from .extensions import sales
    from .extensions.sales_flow import SalesTurn
    return sales, SalesTurn


def service(config):
    require(type(config) is dict and type(config.get("profile")) is dict, "profile")
    return definition(config["profile"].get("schema_version"))[0]


def template(name, code):
    templates = {"general": 2, "hotel": 1, "sport": 1}
    require(type(name) is str and name in templates, "template")
    from django.conf import settings
    handler = definition(templates[name])[0]
    config = handler.template(name, code)
    if not settings.AXON_SIMULATOR and hasattr(handler, "starter_guidance"):
        config["assistant"] = handler.starter_guidance(name)
    return config


def turn_class(config):
    return definition(config["profile"]["schema_version"])[1]

