"""E04: the team of an organization and the rule «организация не может остаться без активного администратора».

The web application runs as the database role axon_runtime, which may only read axon_membership and
auth_user (tools/local.py: PERMISSIONS; tools/local.check_isolation even asserts that the runtime role
cannot modify the access registry). The team page therefore lists members and checks a change against
the rule, but cannot write. A change is applied by the operator with this module as a command, under the
table owner's credentials, the same way part1/deploy/bootstrap_org.py creates the first administrator:

    python team_admin.py --org nomad-lab disable employee_b
    python team_admin.py --org nomad-lab enable employee_b
    python team_admin.py --org nomad-lab role employee_b admin
    TEAM_PASSWORD=... python team_admin.py --org nomad-lab invite new_login employee

The command locks the organization's memberships, applies `plan` (the same rule the page shows) and
writes a `part1.team` audit record without the password.
"""
import re
import sys

from architecture.profiles.validator import require

ACTIONS = ("enable", "disable", "role")
ROLES = ("admin", "employee")
TOPIC = "part1.team"
LOGIN = re.compile(r"[A-Za-z0-9_.@+-]{1,150}")
MIN_PASSWORD = 12


def _conflict(code):
    from axon.core.common import Conflict
    return Conflict(code)


def active_admins(members) -> int:
    """Administrators who can sign in now: an enabled membership of an active user."""
    return sum(1 for m in members if m["role"] == "admin" and m["enabled"] and m["active"])


def clean_username(value: object) -> str:
    require(type(value) is str and LOGIN.fullmatch(value) is not None, "username")
    return value


def plan(members, target, action, role=None) -> dict:
    """The changed membership as a new record. Refuses a change that leaves no active administrator."""
    require(action in ACTIONS, "action")
    require((role in ROLES) if action == "role" else role is None, "role")
    current = next((m for m in members if m["id"] == target), None)
    require(current is not None, "member")
    if action == "role":
        changed = {**current, "role": role}
    else:
        changed = {**current, "enabled": action == "enable"}
    if changed == current:
        raise _conflict("member_unchanged")
    after = [changed if m["id"] == target else m for m in members]
    if active_admins(after) == 0 and active_admins(members) > 0:
        raise _conflict("last_admin")
    return changed


def listing(tenant, me):
    """Members of the organization with the login, role and state only: no contacts, no password data."""
    from axon.models import Membership
    rows = Membership.objects.filter(tenant=tenant).select_related("user").order_by("user__username")
    members = [{"id": m.pk, "name": m.user.username, "role": m.role, "enabled": m.enabled,
                "active": m.user.is_active, "me": m.pk == me.pk} for m in rows]
    return {"members": members, "active_admins": active_admins(members), "writable": False}


def check(tenant, data):
    """The page's dry run of a change: the same plan as the command, nothing is written."""
    from architecture.profiles.validator import keys
    from axon.models import Membership
    keys(data, {"member", "action"} | ({"role"} & data.keys()), "team")
    require(type(data["member"]) is str, "member")
    rows = Membership.objects.filter(tenant=tenant).select_related("user")
    members = [{"id": str(m.pk), "role": m.role, "enabled": m.enabled, "active": m.user.is_active} for m in rows]
    names = {str(m.pk): m.user.username for m in rows}
    if data["member"] not in names:
        from django.core.exceptions import ObjectDoesNotExist
        raise ObjectDoesNotExist
    changed = plan(members, data["member"], data["action"], data.get("role"))
    words = [data["action"], names[data["member"]]] + ([data["role"]] if data["action"] == "role" else [])
    return {"allowed": True, "applied": False, "change": changed,
            "command": f"python team_admin.py --org {tenant.slug} " + " ".join(words)}


# The operator command. It runs with the table owner's connection, never inside the web application.

MEMBERS = """SELECT m.id::text, m.role, m.enabled, u.is_active, u.username FROM axon_membership m
JOIN auth_user u ON u.id = m.user_id WHERE m.tenant_id = %s ORDER BY m.id FOR UPDATE OF m"""


def _audit(db, tenant, payload):
    import json
    db.execute("INSERT INTO axon_audit (id, tenant_id, actor_id, topic, payload, created_at) "
               "VALUES (gen_random_uuid(), %s, NULL, %s, %s::jsonb, now())",
               (tenant, TOPIC, json.dumps(payload, ensure_ascii=False)))


def _scope(db, slug):
    row = db.execute("SELECT id::text FROM axon_organization WHERE slug = %s", (slug,)).fetchone()
    require(row is not None, "org")
    db.execute("SELECT set_config('axon.tenant_id', %s, true)", (row[0],))
    return row[0]


def apply_change(db, slug, username, action, role=None) -> dict:
    """One change of one membership in one transaction, under a lock on all memberships of the organization."""
    with db.transaction():
        tenant = _scope(db, slug)
        rows = db.execute(MEMBERS, (tenant,)).fetchall()
        members = [{"id": r[0], "role": r[1], "enabled": r[2], "active": r[3]} for r in rows]
        target = next((r[0] for r in rows if r[4] == clean_username(username)), None)
        require(target is not None, "member")
        changed = plan(members, target, action, role)
        db.execute("UPDATE axon_membership SET role = %s, enabled = %s WHERE id = %s",
                   (changed["role"], changed["enabled"], target))
        _audit(db, tenant, {"member": target, "username": username, "action": action, "role": changed["role"],
                            "enabled": changed["enabled"], "by": "operator"})
    return changed


def invite(db, slug, username, role, password) -> tuple[str, bool]:
    """A login becomes a member. A new login needs a password (hashed by Django, never logged); an existing login
    keeps its own password, and the result says so. Returns the membership id and whether the login was created."""
    from django.contrib.auth.hashers import make_password
    require(role in ROLES, "role")
    username = clean_username(username)
    with db.transaction():
        tenant = _scope(db, slug)
        db.execute(MEMBERS, (tenant,)).fetchall()
        user = db.execute("SELECT id FROM auth_user WHERE username = %s", (username,)).fetchone()
        created = user is None
        if created:
            require(type(password) is str and len(password) >= MIN_PASSWORD, "password")
            user = db.execute(
                "INSERT INTO auth_user (password, is_superuser, username, first_name, last_name, email, is_staff, "
                "is_active, date_joined) VALUES (%s, false, %s, '', '', '', false, true, now()) RETURNING id",
                (make_password(password), username)).fetchone()
        if db.execute("SELECT 1 FROM axon_membership WHERE tenant_id = %s AND user_id = %s", (tenant, user[0])).fetchone():
            raise _conflict("already_member")
        member = db.execute("INSERT INTO axon_membership (id, tenant_id, user_id, role, enabled) "
                            "VALUES (gen_random_uuid(), %s, %s, %s, true) RETURNING id::text",
                            (tenant, user[0], role)).fetchone()[0]
        _audit(db, tenant, {"member": member, "username": username, "action": "invite", "role": role,
                            "enabled": True, "new_login": created, "by": "operator"})
    return member, created


def main(argv) -> None:
    import os
    import django
    from tools import local
    from axon.core.common import Conflict
    if len(argv) < 4 or argv[0] != "--org":
        sys.exit(__doc__)
    slug, action, username, rest = argv[1], argv[2], argv[3], argv[4:]
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "axon.settings")
    django.setup()
    owner = {"AXON_HOST": os.environ["AXON_HOST"], "AXON_PORT": os.environ.get("AXON_PORT", "5432"),
             "AXON_DB": os.environ["AXON_DB"], "AXON_USER": os.environ["AXON_OWNER_USER"],
             "AXON_PASSWORD": os.environ["AXON_OWNER_PASSWORD"]}
    try:
        with local.connect(owner) as db:
            if action == "invite":
                member, created = invite(db, slug, username, rest[0] if rest else "employee", os.environ.get("TEAM_PASSWORD"))
                print("Участник добавлен:", member, "" if created else
                      "(учётная запись уже была: её пароль не изменён, TEAM_PASSWORD не использован)")
            else:
                print(apply_change(db, slug, username, action, rest[0] if rest else None))
    except ValueError as error:
        sys.exit(f"Отклонено: неверные данные ({error}).")
    except Conflict as error:
        from detail import MESSAGES
        sys.exit(f"Отклонено: {MESSAGES.get(str(error), str(error))}")



if __name__ == "__main__":
    try:
        import axon  # noqa: F401  the production image has the core on PYTHONPATH
    except ImportError:
        import stand  # noqa: F401  the local stand puts the CRM core on the path
    main(sys.argv[1:])
