"""HTTP boundary defenses: no user strings or credentials in quota keys/log output.

The local cache is deliberately bounded and process-local. In production nginx's
shared per-IP ingress limits remain primary; an externally shared atomic cache
is needed for distributed application throttling.
"""
import ipaddress
import logging
import re
import unicodedata
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import caches
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import JsonResponse
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache

WINDOW=60
LIMITS={
    "login_peer":120, "login_account":12,
    "guest_open":120, "guest_write_peer":240, "guest_write_chat":60,
    "guest_preview":60,
}


class Throttled(Exception):
    pass


class GuardUnavailable(Exception):
    pass


def staff_principal(request):
    # Presence, not truthiness: an empty or malformed guest header must not
    # silently fall back to ambient staff authentication.
    if "X-Chat-Token" in request.headers or not request.user.is_authenticated:
        raise PermissionDenied


def canonical_ip(value):
    if type(value) is not str or not 0 < len(value) <= 64 or "%" in value:
        return None
    try:
        addr=ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(addr,ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr=addr.ipv4_mapped
    # IPv6 privacy addresses may rotate within one local network.
    if isinstance(addr,ipaddress.IPv6Address):
        return str(ipaddress.ip_network((addr,64),strict=False))
    return str(addr)


def peer(request):
    if getattr(settings,"AXON_TRUST_PROXY_CLIENT_IP",False):
        # Only in the private app service behind the reviewed nginx, which
        # overwrites this header with its own connection's remote address.
        trusted=canonical_ip(request.META.get("HTTP_X_REAL_IP"))
        if trusted is not None:
            return trusted
    return canonical_ip(request.META.get("REMOTE_ADDR")) or "unknown"


def _account(username):
    # Django can distinguish case; quota groups variants conservatively.
    return unicodedata.normalize("NFKC",username).casefold()[:512]


def _key(kind, values):
    return "axon.http.v1:"+kind+":"+salted_hmac("axon.http.guard",repr(tuple(values)),algorithm="sha256").hexdigest()


def charge(request,kind,*values):
    """One charge per HTTP request and bucket, not per internal resolve phase."""
    if not getattr(settings,"AXON_HTTP_GUARDS",False):
        return None
    limit=getattr(settings,"AXON_HTTP_GUARD_LIMITS",{}).get(kind,LIMITS[kind])
    # Runtime policy is server-only. A malformed setting must not disable a guard.
    if type(limit) is not int or not 1 <= limit <= 10000:
        raise GuardUnavailable
    key=_key(kind,values)
    seen=getattr(request,"_axon_http_charges",None)
    if seen is None:
        seen=request._axon_http_charges=set()
    if key in seen:
        return key
    try:
        cache=caches["http_guard"]
        # add and incr are atomic operations with LocMemCache. If eviction or
        # expiry races between them, fail closed for this short window.
        if cache.add(key,1,timeout=WINDOW):
            count=1
        else:
            try:
                count=cache.incr(key)
            except ValueError:
                raise Throttled from None
    except Throttled:
        raise
    except Exception:
        raise GuardUnavailable from None
    if count>limit:
        raise Throttled
    seen.add(key)
    return key


def login_peer(request):
    return charge(request,"login_peer",peer(request))


def login_account(request,username):
    return charge(request,"login_account",peer(request),_account(username))


def login_success(key):
    if key is None:
        return
    try:
        # Only a successful authenticator clears that peer/account bucket;
        # peer-wide attempts continue to count, including password spraying.
        caches["http_guard"].delete(key)
    except Exception:
        raise GuardUnavailable from None


def guest_open(request):
    return charge(request,"guest_open",peer(request))


def guest_write(request,chat_id=None):
    charge(request,"guest_write_peer",peer(request))
    if chat_id is not None:
        charge(request,"guest_write_chat",str(chat_id))


def guest_preview(request,tenant):
    return charge(request,"guest_preview",peer(request),str(tenant.pk))


@never_cache
def csrf_failure(request,reason=""):
    # Do not disclose token, request origin, referrer, or Django rejection detail.
    return JsonResponse({"error":"csrf_failed"},status=403)


class SafeHTTPLog(logging.Filter):
    """Prevent framework warning/error records from printing request paths,
    Referer/Origin, credentials, DB detail or stack exceptions. Audit data is
    recorded separately by the app; this is intentionally categorical only.
    """
    def filter(self,record):
        status=getattr(record,"status_code",None)
        label=record.name if record.name in {
            "django.request","django.server","django.security.csrf",
            "django.security.DisallowedHost","django.security.RequestDataTooBig",
            "django.security.SuspiciousOperation",
        } else "django.security"
        record.msg=label+(" HTTP "+str(status) if type(status) is int and 100<=status<=599 else " event")
        record.args=()
        record.exc_info=None
        record.exc_text=None
        record.stack_info=None
        record.request=None
        return True


def _host(value):
    if type(value) is not str or not value or not value.isascii() or len(value)>253:
        return None
    # Django ALLOWED_HOSTS lists bare host names or bracketed IPv6 literals.
    if value.startswith("[") and value.endswith("]"):
        try:
            return "["+str(ipaddress.IPv6Address(value[1:-1]))+"]"
        except ValueError:
            return None
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError:
        pass
    labels=value.lower().split(".")
    if all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",part) for part in labels):
        return value.lower()
    return None


def production_http(hosts,origins):
    """Reject wildcard, URL/port in ALLOWED_HOSTS, non-HTTPS and unlisted
    cross-origin trust. Return canonical exact hosts. No input echoes."""
    normalized=[_host(h) for h in hosts]
    if not normalized or any(h is None for h in normalized):
        raise ImproperlyConfigured("AXON_HOSTS must contain exact host names or IP addresses")
    for value in origins:
        try:
            url=urlsplit(value)
            port=url.port
            host=url.hostname
            if host and ":" in host:
                host="["+host+"]"
            canonical=_host(host)
            netloc=canonical+(f":{port}" if port is not None else "") if canonical else None
            valid=(value.isascii() and url.scheme=="https" and bool(url.netloc) and
                   not (url.path or url.query or url.fragment) and url.username is None and url.password is None and
                   (port is None or 1<=port<=65535) and canonical in normalized and
                   url.netloc.lower()==netloc and value==("https://"+str(url.netloc)))
        except (ValueError,AttributeError):
            valid=False
        if not valid:
            raise ImproperlyConfigured("AXON_CSRF_ORIGINS must be exact HTTPS origins for allowed hosts")
    return list(dict.fromkeys(normalized))
