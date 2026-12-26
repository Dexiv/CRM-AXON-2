"""Minimal probe contract: no DB internals, no health claim for a bypass role."""
import json
import os
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

from django.db import OperationalError
from django.test import RequestFactory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "axon.settings")

import runtime_health as probes


class RuntimeHealthTests(unittest.TestCase):
    def setUp(self):
        self.requests=RequestFactory()
        self.expected=(("axon","one"),("axon","two"),("sessions","initial"))

    def check_reply(self,reply,code,status):
        self.assertEqual(reply.status_code,code)
        self.assertEqual(json.loads(reply.content),{"status":status})
        self.assertEqual(reply["Cache-Control"],"no-store")

    def test_liveness_never_inspects_db(self):
        with patch.object(probes,"connection") as db:
            self.check_reply(probes.live(self.requests.get("/_health/live")),200,"live")
            db.cursor.assert_not_called()

    def test_ready_checks_every_required_migration_and_rls(self):
        with patch.object(probes,"required_migrations",return_value=self.expected),patch.object(probes,"connection") as db,patch.object(probes.transaction,"atomic"):
            cur=db.cursor.return_value.__enter__.return_value
            cur.fetchone.side_effect=[(False,False,0),(len(self.expected),),(len(probes.SCOPED),)]
            self.check_reply(probes.ready(self.requests.get("/_health/ready")),200,"ready")
            params=[c.args[1] for c in cur.execute.call_args_list if len(c.args)>1]
            self.assertEqual(params[0],tuple(x for row in self.expected for x in row))
            self.assertEqual(len(params[1][0]),len(probes.SCOPED))

    def test_missing_even_nonleaf_migration_fails(self):
        with patch.object(probes,"required_migrations",return_value=self.expected),patch.object(probes,"connection") as db,patch.object(probes.transaction,"atomic"):
            cur=db.cursor.return_value.__enter__.return_value
            cur.fetchone.side_effect=[(False,False,0),(len(self.expected)-1,)]
            self.check_reply(probes.ready(self.requests.get("/_health/ready")),503,"not_ready")
            self.assertEqual(cur.fetchone.call_count,2)

    def test_bypass_or_assumable_owner_fails_before_schema(self):
        for unsafe in ((True,False,0),(False,True,0),(False,False,1)):
            with self.subTest(unsafe=unsafe),patch.object(probes,"required_migrations",return_value=self.expected),patch.object(probes,"connection") as db,patch.object(probes.transaction,"atomic"):
                cur=db.cursor.return_value.__enter__.return_value
                cur.fetchone.return_value=unsafe
                self.check_reply(probes.ready(self.requests.get("/_health/ready")),503,"not_ready")
                self.assertEqual(cur.fetchone.call_count,1)

    def test_missing_rls_or_select_fails(self):
        with patch.object(probes,"required_migrations",return_value=self.expected),patch.object(probes,"connection") as db,patch.object(probes.transaction,"atomic"):
            cur=db.cursor.return_value.__enter__.return_value
            cur.fetchone.side_effect=[(False,False,0),(len(self.expected),),(len(probes.SCOPED)-1,)]
            self.check_reply(probes.ready(self.requests.get("/_health/ready")),503,"not_ready")

    def test_outage_returns_small_response_without_internals(self):
        with patch.object(probes,"required_migrations",return_value=self.expected),patch.object(probes,"connection") as db,patch.object(probes.transaction,"atomic"):
            db.cursor.side_effect=OperationalError("sentinel-confidential-error")
            self.check_reply(probes.ready(self.requests.get("/_health/ready")),503,"not_ready")

    def test_missing_or_invalid_migration_sources_fail_closed(self):
        with patch.object(probes,"required_migrations",side_effect=RuntimeError("sensitive technical detail")):
            self.check_reply(probes.ready(self.requests.get("/_health/ready")),503,"not_ready")

    def test_write_method_refused(self):
        with patch.object(probes,"connection") as db:
            self.assertEqual(probes.ready(self.requests.post("/_health/ready")).status_code,405)
            db.cursor.assert_not_called()

if __name__=="__main__":
    unittest.main()
