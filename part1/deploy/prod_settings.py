"""Production settings: AXON settings plus the part 1 routes, the proxy header and a startup check.

Every value still comes from the environment, as in axon/settings.py. Nothing secret is stored here.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from axon.settings import *  # noqa: F401,F403  (the AXON settings are the base)
from axon.settings import SECRET_KEY

MIN_SECRET_KEY = 50


def _require_production_environment() -> None:
    """Refuse to start with a missing secret or with any local/test switch turned on."""
    problems = []
    if not os.getenv("AXON_SECRET_KEY") or len(SECRET_KEY) < MIN_SECRET_KEY or len(set(SECRET_KEY))<5 or SECRET_KEY.startswith("django-insecure-"):
        problems.append(f"AXON_SECRET_KEY must have at least {MIN_SECRET_KEY} characters and sufficient variety")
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
# Recognized availability questions fail closed without a verified inventory source.
# This does not import demo rooms, enable a model provider or create reservations.
AXON_GUEST_AVAILABILITY = True
AXON_INVENTORY_SNAPSHOT_DIR = os.getenv("AXON_INVENTORY_SNAPSHOT_DIR", "")
if AXON_INVENTORY_SNAPSHOT_DIR and (
    not Path(AXON_INVENTORY_SNAPSHOT_DIR).is_absolute() or
    AXON_INVENTORY_SNAPSHOT_DIR.startswith(("//", chr(92) * 2))
):
    raise ImproperlyConfigured("AXON_INVENTORY_SNAPSHOT_DIR must be an absolute local directory")
# nginx terminates TLS and always sets this header itself (it never forwards the client's value).
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.getenv("AXON_CSRF_ORIGINS", "").split(",") if o.strip()]
from axon.http_security import production_http
ALLOWED_HOSTS = production_http(ALLOWED_HOSTS,CSRF_TRUSTED_ORIGINS)
# The private Compose web service is not published. nginx overwrites
# X-Real-IP and X-Forwarded-Proto; never enable this trust for a public app port.
AXON_TRUST_PROXY_CLIENT_IP = True
AXON_REQUIRE_BROWSER_BOUND_GUEST = True
SESSION_COOKIE_AGE = 12 * 60 * 60  # bounded shift, not two-week Django default
SESSION_SAVE_EVERY_REQUEST = False
SESSION_COOKIE_NAME = "axon_part1_session"
CSRF_COOKIE_NAME = "axon_part1_csrf"
