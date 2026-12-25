import json
import os
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import BaseCommand, CommandError
from django.db import transaction

from axon.models import Organization, Membership
from axon.studio import change


class Command(BaseCommand):
    help = "Initialize an empty offline AXON lab. Never overwrite an existing account."

    def add_arguments(self, parser):
        parser.add_argument("--sales-employee", action="store_true", help="Unusable password, local test client only")
        parser.add_argument("--studio", action="store_true", help="Include interactive intake examples")

    @transaction.atomic
    def handle(self, **options):
        password = os.getenv("AXON_DEMO_PASSWORD", "")
        if not settings.AXON_FIXTURES or len(password) < 12:
            raise CommandError("Local fixtures only. Set AXON_DEMO_PASSWORD (12+ characters).")
        users = get_user_model().objects
        if users.exists() or Organization.objects.exists():
            raise CommandError("Requires empty user and organization registries")
        tenant = Organization.objects.create(name="Nomad Lab", slug="nomad-lab")
        admin = Membership.objects.create(tenant=tenant, role="admin",
                                           user=users.create_user(username="demo", password=password))
        if options["sales_employee"]:
            Membership.objects.create(tenant=tenant, role="employee",
                                      user=users.create_user(username="lab-sales", password=None))
        for code in ("general", "hotel", "sport"):
            change(tenant, admin, code, {"action": "create", "template": code, "revision": 0})
            change(tenant, admin, code, {"action": "publish", "revision": 1})
        if options["studio"]:
            examples = Path(__file__).resolve().parents[2] / "examples"
            for path in sorted(examples.glob("*.demo.json")):
                config = json.loads(path.read_text(encoding="utf-8"))
                code = config["profile"]["id"]
                change(tenant, admin, code, {"action": "create", "template": "general", "revision": 0})
                change(tenant, admin, code, {"action": "save", "config": config, "revision": 1})
                change(tenant, admin, code, {"action": "publish", "revision": 2})
        self.stdout.write("Offline profiles ready: nomad-lab")

