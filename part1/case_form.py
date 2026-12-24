"""Field titles and private keys of the version a conversation is pinned to (C03).

The case card needs them to label fields of any profile and to mark private ones. Only the
field definitions are returned, never values; access follows axon.views.accessible.
"""
# The sales adapter (schema v1) treats the contact and the administrator's own fields as private
# (axon/extensions/sales_flow.py, SalesTurn.context).
V1_PRIVATE = frozenset({"contact"})


def form_of(config):
    profile = config["profile"]
    fields = [{"id": f["id"], "title": f.get("title", f["id"]), "type": f["type"]} for f in profile["fields"]]
    if profile.get("schema_version") == 2:
        private = set(profile["private"])
    else:
        private = {f["id"] for f in fields if f["id"] in V1_PRIVATE or f["id"].startswith("custom_")}
    return {"schema": 2 if profile.get("schema_version") == 2 else 1, "fields": fields, "private": sorted(private)}


def case_form(request, tenant, chat_id):
    """A member sees the form of a conversation only when one of its cases is accessible to them, as for GET chats."""
    from django.core.exceptions import PermissionDenied
    from axon import views
    from axon.models import Conversation
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    chat = Conversation.objects.select_related("version").get(
        tenant=tenant, pk=chat_id, pk__in=views.accessible(tenant, actor).values("conversation_id"))
    return form_of(chat.version.config)
