"""An invitation to ask a colleague is valid for one adjacent, delivered turn."""
from ..models import Message


def pending(turn):
    item = turn.recent("draft_help")
    if (not item or turn.reply_event or turn.origin or turn.chat.mode != "auto"
            or turn.case.stage != "offered" or item["epoch"] != turn.chat.epoch
            or item["key"] != str(turn.state.offer_id) or not turn.question_delivered(item["event"])):
        return None
    # Both passes see this customer's message. Intervening messages from ANY
    # case invalidate the invitation, even if a different case was later closed.
    latest = list(Message.objects.filter(tenant=turn.tenant, conversation=turn.chat)
                  .order_by("-seq").values_list("case_number", "event_id")[:3])
    number, event = turn.case.number, item["event"]
    if latest == [(number, turn.event_id + "/client"), (number, event + "/assistant"),
                  (number, event + "/client")]:
        return event
    return None
