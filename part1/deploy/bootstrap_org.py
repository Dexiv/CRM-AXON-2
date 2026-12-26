"""Create the first organization, its administrator and published profiles, as part1/stand.py does.

Run once by the table owner (the "bootstrap" command of entrypoint.sh). Profiles are created from the
AXON templates and then receive the stand's workflow (part1/pipeline.json), published as version 2.
"""
import json
import os
import re
import sys
from pathlib import Path

import django

MIN_PASSWORD = 12
PIPELINE = Path(__file__).resolve().parents[1] / "pipeline.json"


def main() -> None:
    django.setup()
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from axon import studio
    from axon.models import Membership, Organization, Profile

    slug, name = os.environ["BOOTSTRAP_ORG_SLUG"], os.environ["BOOTSTRAP_ORG_NAME"]
    username, password = os.environ["BOOTSTRAP_ADMIN"], os.environ["BOOTSTRAP_ADMIN_PASSWORD"]
    codes = [c.strip() for c in os.getenv("BOOTSTRAP_PROFILES", "hotel").split(",") if c.strip()]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", slug):
        sys.exit("BOOTSTRAP_ORG_SLUG: a valid slug up to 100 characters")
    if not name.strip() or len(name) > 200:
        sys.exit("BOOTSTRAP_ORG_NAME: nonempty name up to 200 characters")
    if not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,150}", username):
        sys.exit("BOOTSTRAP_ADMIN: valid operator-manageable login")
    if len(password) < MIN_PASSWORD:
        sys.exit(f"BOOTSTRAP_ADMIN_PASSWORD: at least {MIN_PASSWORD} characters")
    if not codes or len(codes) != len(set(codes)) or not set(codes) <= {"hotel", "sport"}:
        sys.exit("BOOTSTRAP_PROFILES: hotel and/or sport (the profiles part 1 edits)")
    graph = json.loads(PIPELINE.read_text(encoding="utf-8-sig"))
    with transaction.atomic():
        if Organization.objects.filter(slug=slug).exists():
            sys.exit(f"Organization {slug} already exists")
        tenant = Organization.objects.create(name=name, slug=slug)
        user = get_user_model().objects.create_user(username=username, password=password)
        admin = Membership.objects.create(tenant=tenant, user=user, role="admin")
        for code in codes:
            studio.change(tenant, admin, code, {"action": "create", "template": code, "revision": 0})
            studio.change(tenant, admin, code, {"action": "publish", "revision": 1})
            profile = Profile.objects.get(tenant=tenant, code=code)
            saved = studio.change(tenant, admin, code, {"action": "save", "revision": profile.draft_revision,
                                                        "config": {**profile.draft, "pipeline": graph}})
            studio.change(tenant, admin, code, {"action": "publish", "revision": saved.draft_revision})
    print(f"Organization {slug} with administrator {username} and profiles {', '.join(codes)}", flush=True)


if __name__ == "__main__":
    main()
