"""Scope-bound opaque CAS tokens for admin configuration (not authentication)."""
import json
import re
from hmac import compare_digest

from django.utils.crypto import salted_hmac
from architecture.profiles.validator import require
from ..core.common import Conflict


def token(channel, actor, domain, evidence):
    """Only a verified member can see a token; bind exact tenant/profile/channel/member/role."""
    value = json.dumps([str(channel.tenant_id), str(channel.profile_id), str(channel.pk),
                        str(actor.pk), actor.role, evidence], separators=(",", ":"), ensure_ascii=False)
    return salted_hmac("axon.channel.cas." + domain, value, algorithm="sha256").hexdigest()


def expected(data, actual, stale_code):
    # Legacy payloads without a revision retain existing last-write-wins behavior.
    if "expected_revision" not in data:
        return
    supplied = data["expected_revision"]
    require(type(supplied) is str and re.fullmatch(r"[0-9a-f]{64}", supplied) is not None, "expected_revision")
    if not compare_digest(supplied, actual):
        raise Conflict(stale_code)


def settings_token(channel, actor):
    return token(channel, actor, "settings", channel.config_revision)
