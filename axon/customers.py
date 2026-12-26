"""Staff history by customer identity. One page contains cases and their chats."""
from django.core.exceptions import PermissionDenied
from django.db.models import CharField, Exists, F, Func, OuterRef, Q
from django.urls import reverse

from architecture.profiles.validator import require
from .models import Case, Customer, Operation
from .views import accessible, chat, endpoint, member


def contact_customers(tenant, actor):
    """Apply the same contact policy to reads and search, including unassigned cases."""
    customers = Customer.objects.filter(tenant=tenant)
    if actor.tenant_id != tenant.pk or not actor.enabled:
        return customers.none()
    if actor.role != "admin":
        # The shared contact has no source case. It could come from any chat.
        cases = Case.objects.filter(tenant=tenant, conversation__customer_id=OuterRef("pk"))
        customers = customers.filter(Exists(cases.filter(assignee=actor)),
                                     ~Exists(cases.exclude(assignee=actor)))
    # A nested JSON value must not be searchable as a contact.
    return customers.alias(contact_type=Func("contacts__contact", function="jsonb_typeof",
                                              output_field=CharField())).filter(contact_type="string")


def visible_contacts(tenant, actor, customer):
    contact = (contact_customers(tenant, actor).filter(pk=customer.pk)
               .values_list("contacts__contact", flat=True).first())
    return {"contact": contact} if contact else {}


def accepted_requests(tenant):
    return Operation.objects.filter(tenant=tenant, kind="request", state="succeeded")


def case_contacts(tenant, actor, customer, case):
    if accepted_requests(tenant).filter(case=case).exists():
        contact = case.fields.get("contact")
        return ({"contact": contact}, "case") if isinstance(contact, str) and contact else ({}, None)
    shared = visible_contacts(tenant, actor, customer)
    return shared, "customer" if shared else None


def search_cases(tenant, actor, rows, search):
    shared = contact_customers(tenant, actor).filter(contacts__contact__icontains=search)
    return rows.alias(has_receipt=Exists(accepted_requests(tenant).filter(case_id=OuterRef("pk")))).filter(
        Q(conversation__customer__name__icontains=search) |
        Q(has_receipt=True, fields__contact__icontains=search) |
        Q(has_receipt=False, conversation__customer__in=shared))


@endpoint("GET")
def detail(request, data, tenant, customer_id):
    from .deals import with_deal_stage
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = member(request, tenant)
    offset = int(request.GET.get("offset", 0))
    limit = int(request.GET.get("limit", 100))
    require(0 <= offset < 10**7 and 1 <= limit <= 100, "page")

    rows = accessible(tenant, actor).filter(conversation__customer_id=customer_id)
    customers = Customer.objects.filter(tenant=tenant)
    if actor.role != "admin":
        customers = customers.filter(Exists(rows))
    customer = customers.only("name").get(pk=customer_id)

    # Page the visible cases first. A conversation with many cases can span pages.
    page = list(with_deal_stage(rows).order_by("-updated_at", "id").values(
        "number", "stage", "deal_stage", "deal_review", "updated_at", "assignee_id", case_id=F("id"),
        chat_id=F("conversation_id"), mode=F("conversation__mode"),
        owner=F("conversation__owner_id"), created_at=F("conversation__created_at"),
        closed_at=F("conversation__channel_thread__closed_at"),
        profile=F("conversation__version__profile__code"), version=F("conversation__version__number"),
        pinned_pipeline=F("conversation__version__config__pipeline"),
    )[offset:offset + limit + 1])
    chats = {}
    cases = []
    for row in page[:limit]:
        chat_id = row["chat_id"]
        if chat_id not in chats:
            summary = {key: row[key] for key in ("chat_id", "mode", "profile", "version", "created_at", "closed_at")}
            if actor.role == "admin" or row["owner"] == actor.pk:
                summary["owner"] = row["owner"]
            chats[chat_id] = summary
        url = reverse(chat, kwargs={"slug": tenant.slug, "chat_id": chat_id})
        # Read the label from this conversation's immutable published version,
        # not the currently active profile. No profile config is returned to the client.
        graph = row.get("pinned_pipeline")
        stages = graph.get("stages", []) if isinstance(graph, dict) else []
        title = next((item.get("title") for item in stages if isinstance(item, dict)
                      and item.get("id") == row["deal_stage"]), None)
        cases.append({"case_id": row["case_id"], "case_number": row["number"], "stage": row["stage"],
                      "profile": row["profile"], "stage_title": title if isinstance(title, str) else None,
                      "deal_stage": row["deal_stage"], "deal_review": row["deal_review"],
                      "assignee": row["assignee_id"], "updated_at": row["updated_at"],
                      "chat_id": chat_id, "chat_url": f"{url}?case_id={row['case_id']}"})
    return {"id": customer.pk, "name": customer.name, "contacts": visible_contacts(tenant, actor, customer),
            "chats": list(chats.values()), "cases": cases,
            "next_offset": offset + limit if len(page) > limit else None}
