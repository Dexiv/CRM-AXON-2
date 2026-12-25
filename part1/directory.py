"""E04: customer directory and editor with the contact restrictions of the core on read and write.

Who sees what follows axon.customers (the same rules as the customer card and the queue search):
- the list shows an administrator every customer of the organization, an employee only customers of
  cases that are accessible to them (axon.views.accessible);
- the shared contact is shown by axon.customers.visible_contacts: to an administrator, or to an
  employee to whom every case of that customer is assigned;
- writing follows reading: an employee may edit a customer only when that contact is visible to them.
An edit names the version it was made on (a digest of name and contact); a stale version is refused.
The accepted request of a case keeps its own contact (case.fields), so an edit never rewrites it.
The audit record names the changed fields only, never their values.
"""
from architecture.profiles.validator import keys, require

NAME_LIMIT = 200
CONTACT_LIMIT = 100
PAGE = 50
SEARCH_LIMIT = 100
TOPIC = "part1.customer_edit"


def _line(value: object, limit: int, path: str) -> str:
    require(type(value) is str, path)
    text = value.strip()
    require(0 < len(text) <= limit and all(ch.isprintable() for ch in text), path)
    return text


def clean_name(value: object) -> str:
    return _line(value, NAME_LIMIT, "name")


def clean_contact(value: object) -> str | None:
    """None removes the shared contact."""
    return None if value is None else _line(value, CONTACT_LIMIT, "contact")


def version_of(name: str, contacts: dict) -> str:
    from axon.core.common import digest
    return digest(["customer", name, contacts])[:16]


def parse_edit(data: dict) -> tuple[str, str | None, str]:
    keys(data, {"name", "contact", "expected"}, "customer")
    require(type(data["expected"]) is str and 0 < len(data["expected"]) <= 64, "expected")
    return clean_name(data["name"]), clean_contact(data["contact"]), data["expected"]


def public_version(name: str, contacts: dict, *, editable: bool) -> str | None:
    """The version of the record only for who may edit it: it is a digest of the contact too, and with the name
    shown next to it a hidden contact could be guessed offline."""
    return version_of(name, contacts) if editable else None


def visible_customers(tenant, actor):
    from django.db.models import Exists, OuterRef
    from axon import views
    from axon.models import Customer
    rows = Customer.objects.filter(tenant=tenant)
    if actor.role != "admin":
        cases = views.accessible(tenant, actor).filter(conversation__customer_id=OuterRef("pk"))
        rows = rows.filter(Exists(cases))
    return rows


def writable(tenant, actor, ids) -> set:
    """The core's condition for the shared contact without its type check: an administrator, or an employee
    to whom every case of the customer is assigned (axon.customers.contact_customers)."""
    from django.db.models import Exists, OuterRef
    from axon.models import Case, Customer
    rows = Customer.objects.filter(tenant=tenant, pk__in=ids)
    if actor.role != "admin":
        cases = Case.objects.filter(tenant=tenant, conversation__customer_id=OuterRef("pk"))
        rows = rows.filter(Exists(cases.filter(assignee=actor)), ~Exists(cases.exclude(assignee=actor)))
    return set(rows.values_list("pk", flat=True))


def _counts(tenant, actor, ids) -> dict:
    from django.db.models import Count
    from axon import views
    rows = (views.accessible(tenant, actor).filter(conversation__customer_id__in=ids)
            .values("conversation__customer_id").annotate(total=Count("pk")))
    return {r["conversation__customer_id"]: r["total"] for r in rows}


def _entries(tenant, actor, customers):
    ids = [c.pk for c in customers]
    shown, counts, editable = _shown(tenant, actor, ids), _counts(tenant, actor, ids), writable(tenant, actor, ids)
    return [{"id": c.pk, "name": c.name, "contact": shown.get(c.pk), "contact_visible": c.pk in shown,
             "cases": counts.get(c.pk, 0), "editable": c.pk in editable,
             "version": public_version(c.name, c.contacts, editable=c.pk in editable)}
            for c in customers]


def _shown(tenant, actor, ids):
    from axon.customers import contact_customers
    return dict(contact_customers(tenant, actor).filter(pk__in=ids).values_list("pk", "contacts__contact"))


def parse_cursor(after: str):
    from uuid import UUID
    name, _, last = after.rpartition("|")
    require(len(after) <= NAME_LIMIT + 50 and "\x00" not in after, "after")
    try:
        return name, UUID(last)
    except ValueError:
        raise ValueError("after") from None


def directory(request, tenant, actor):
    """GET ?q=&after=: customers ordered by name and id, 50 a page. q searches the name and visible contacts."""
    from django.db.models import Q
    from axon.customers import contact_customers
    require(set(request.GET) <= {"q", "after"}, "query")
    rows = visible_customers(tenant, actor)
    if search := request.GET.get("q", "").strip():
        require(len(search) <= SEARCH_LIMIT and "\x00" not in search, "q")
        contacts = contact_customers(tenant, actor).filter(contacts__contact__icontains=search)
        rows = rows.filter(Q(name__icontains=search) | Q(pk__in=contacts.values("pk")))
    if after := request.GET.get("after"):
        name, last = parse_cursor(after)
        rows = rows.filter(Q(name__gt=name) | Q(name=name, pk__gt=last))
    page = list(rows.order_by("name", "pk")[:PAGE + 1])
    tail = page[PAGE - 1] if len(page) > PAGE else None
    return {"customers": _entries(tenant, actor, page[:PAGE]), "next": f"{tail.name}|{tail.pk}" if tail else None}


def one(tenant, actor, customer_id, *, lock=False):
    rows = visible_customers(tenant, actor)
    return rows.select_for_update(of=("self",)).get(pk=customer_id) if lock else rows.get(pk=customer_id)


def edit(tenant, actor, customer_id, data):
    from axon.core.common import Conflict
    from axon.models import Audit
    name, contact, expected = parse_edit(data)
    customer = one(tenant, actor, customer_id, lock=True)
    if customer.pk not in writable(tenant, actor, [customer.pk]):
        raise Conflict("contact_restricted")
    before = version_of(customer.name, customer.contacts)
    if expected != before:
        raise Conflict("stale_customer")
    contacts = {**{k: v for k, v in customer.contacts.items() if k != "contact"}, **({"contact": contact} if contact else {})}
    changed = [k for k, same in (("name", name == customer.name), ("contact", contacts == customer.contacts)) if not same]
    if not changed:
        raise Conflict("customer_unchanged")
    customer.name, customer.contacts = name, contacts
    customer.save(update_fields=["name", "contacts"])
    Audit.objects.create(tenant=tenant, actor=actor, topic=TOPIC, payload={
        "customer": str(customer.pk), "changed": changed, "version_before": before,
        "version_after": version_of(name, contacts)})
    return _entries(tenant, actor, [customer])[0]


def customer_view(request, data, tenant, customer_id):
    from django.core.exceptions import PermissionDenied
    from axon import views
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    if request.method == "GET":
        return _entries(tenant, actor, [one(tenant, actor, customer_id)])[0]
    return edit(tenant, actor, customer_id, data)
