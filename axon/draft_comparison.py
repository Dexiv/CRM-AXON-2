"""Read a replacement under the web conversation lock, without issuing a quote."""
from django.core.exceptions import ObjectDoesNotExist
from django.utils import timezone

from . import aftercare_state
from .confirmations import LockedCase
from .core.common import Conflict
from .extensions.sales_flow import current_offer, load
from .models import Offer


def pair(chat, case):
    """Return the current draft and its verified Offer for a submitted case."""
    if (chat.mode != "auto" or chat.pending_input or case.stage != "requested"
            or case.tenant_id != chat.tenant_id or case.conversation_id != chat.pk):
        return None
    link = aftercare_state.last(case)
    if not link or link.state != "draft" or not link.replacement_id:
        return None
    try:
        # Historical consent must match the original offer even after it expires.
        parent = LockedCase(chat.tenant, case.pk)
        if (parent.chat.pk != chat.pk or parent.case.revision != case.revision
                or parent.proof != link.evidence):
            return None
        parent.accepted(str(link.offer_id))
        child = chat.cases.select_for_update().get(
            tenant_id=chat.tenant_id, pk=link.replacement_id, stage="offered", assignee_id=chat.owner_id)
        if aftercare_state.origin(child) != link or child.focus.get("recheck"):
            return None

        # Replay picks the exact quote. Reuse the reconnect check for the live
        # catalogue, pricing inputs and entitlements, including revoked grants.
        state = load(parent.chat, child)
        if (state.consented or child.focus.get("unread_offer") == str(state.offer_id)
                or not current_offer(parent.chat, child, state)):
            return None
        offer = Offer.objects.get(tenant_id=chat.tenant_id, case=child, pk=state.offer_id)
        if (not offer.evidence.get("source") or not offer.created_at <= timezone.now() < offer.expires_at
                or int(offer.expires_at.timestamp()) != state.expires_at):
            return None
        return child, offer
    except (Conflict, ObjectDoesNotExist, KeyError, ValueError):
        return None
