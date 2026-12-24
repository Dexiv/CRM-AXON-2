"""Production settings: AXON settings plus the part 1 routes, the proxy header and a startup check.

Every value still comes from the environment, as in axon/settings.py. Nothing secret is stored here.
"""
import os

from django.core.exceptions import ImproperlyConfigured

from axon.settings import *  # noqa: F401,F403  (the AXON settings are the base)
from axon.settings import SECRET_KEY

MIN_SECRET_KEY = 50


def _require_production_environment() -> None:
    """Refuse to start with a missing secret or with any local/test switch turned on."""
    problems = []
    if len(SECRET_KEY) < MIN_SECRET_KEY:
        problems.append(f"AXON_SECRET_KEY must have at least {MIN_SECRET_KEY} characters")
    for name in ("AXON_LOCAL", "AXON_FIXTURES", "AXON_SIMULATOR"):
        if os.getenv(name, "") not in ("", "0"):
            problems.append(f"{name} must not be set in production")
    if not os.getenv("AXON_HOSTS"):
        problems.append("AXON_HOSTS must list the public host name")
    if not os.getenv("AXON_PASSWORD"):
        problems.append("AXON_PASSWORD (database role password) is empty")
    if problems:
        raise ImproperlyConfigured("; ".join(problems))


_require_production_environment()

ROOT_URLCONF = "prod_urls"
# nginx terminates TLS and always sets this header itself (it never forwards the client's value).
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.getenv("AXON_CSRF_ORIGINS", "").split(",") if o.strip()]
SESSION_COOKIE_NAME = "axon_part1_session"
CSRF_COOKIE_NAME = "axon_part1_csrf"
