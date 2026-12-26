import os
import secrets
import sys

LOCAL = os.getenv("AXON_LOCAL") == "1"
OFFLINE = any(x in sys.argv for x in ("makemigrations", "check", "test"))
SECRET_KEY = os.getenv("AXON_SECRET_KEY") or (secrets.token_urlsafe(64) if OFFLINE else "")
DEBUG = False
ALLOWED_HOSTS = [x.strip() for x in os.getenv("AXON_HOSTS", "127.0.0.1,localhost").split(",")]
ROOT_URLCONF = "axon.urls"
WSGI_APPLICATION = "axon.wsgi.application"
INSTALLED_APPS = ["django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions", "axon"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
DATABASES = {"default": {
    "ENGINE":"django.db.backends.postgresql",
    "NAME":os.getenv("AXON_DB","axon"),
    "USER":os.getenv("AXON_USER","axon_runtime"),
    "PASSWORD":os.getenv("AXON_PASSWORD",""),
    "HOST":os.getenv("AXON_HOST","127.0.0.1"),
    "PORT":os.getenv("AXON_PORT","5432"),
    "OPTIONS":{"connect_timeout":4},
}}
USE_TZ = True
TIME_ZONE = "Asia/Bishkek"
LANGUAGE_CODE = "ru"
DATA_UPLOAD_MAX_MEMORY_SIZE = 300_000
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = not LOCAL
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True  # UI uses the masked /api/csrf token, not document.cookie.
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "axon.http_security.csrf_failure"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# Defense in depth, not a shared cross-process or distributed rate limiter.
AXON_HTTP_GUARDS = not OFFLINE
AXON_REQUIRE_BROWSER_BOUND_GUEST = False  # production Part 1 enables it explicitly
AXON_TRUST_PROXY_CLIENT_IP = False
CACHES = {
    "default": {"BACKEND":"django.core.cache.backends.locmem.LocMemCache","LOCATION":"axon-app"},
    "http_guard": {"BACKEND":"django.core.cache.backends.locmem.LocMemCache","LOCATION":"axon-http-guard",
                   "OPTIONS":{"MAX_ENTRIES":20000,"CULL_FREQUENCY":3}},
}
# Framework request/security logs are categorical. Django's ordinary security
# warnings can include attacker-controlled Origin/Host/Referer or DB details.
LOGGING = {
    "version":1,"disable_existing_loggers":False,
    "filters":{"safe_http":{"()":"axon.http_security.SafeHTTPLog"}},
    "handlers":{"safe_http_console":{"class":"logging.StreamHandler","filters":["safe_http"]}},
    "loggers":{name:{"handlers":["safe_http_console"],"level":"WARNING","propagate":False}
               for name in ("django.request","django.server","django.security")},
}
AXON_FIXTURES = LOCAL and os.getenv("AXON_FIXTURES") == "1"
AXON_SIMULATOR = LOCAL and os.getenv("AXON_SIMULATOR") == "1"
# Bound the number of event streams replayed during an atomic staff takeover.
AXON_CASES_PER_CHAT = int(os.getenv("AXON_CASES_PER_CHAT", "32"))

