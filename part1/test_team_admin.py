import unittest

import stand  # noqa: F401  puts the CRM core on the path
from axon.core.common import Conflict
from team_admin import active_admins, clean_username, plan

ADMIN = {"id": "a", "role": "admin", "enabled": True, "active": True}
SECOND = {"id": "b", "role": "admin", "enabled": True, "active": True}
STAFF = {"id": "c", "role": "employee", "enabled": True, "active": True}


class Rule(unittest.TestCase):
    def test_only_enabled_admins_of_active_users_count(self):
        self.assertEqual(active_admins([ADMIN, {**SECOND, "enabled": False}, {**STAFF, "role": "admin", "active": False}]), 1)

    def test_last_admin_cannot_be_disabled_or_demoted(self):
        for action, role in (("disable", None), ("role", "employee")):
            with self.subTest(action=action), self.assertRaises(Conflict) as caught:
                plan([ADMIN, STAFF], "a", action, role)
            self.assertEqual(str(caught.exception), "last_admin")

    def test_one_of_two_admins_may_leave(self):
        self.assertEqual(plan([ADMIN, SECOND, STAFF], "a", "disable"), {**ADMIN, "enabled": False})
        self.assertEqual(plan([ADMIN, STAFF], "c", "role", "admin"), {**STAFF, "role": "admin"})

    def test_refuses_a_change_that_changes_nothing(self):
        with self.assertRaises(Conflict) as caught:
            plan([ADMIN, STAFF], "c", "enable")
        self.assertEqual(str(caught.exception), "member_unchanged")

    def test_refuses_unknown_members_actions_and_roles(self):
        for args in (("x", "disable", None), ("c", "delete", None), ("c", "role", "owner"), ("c", "disable", "admin")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                plan([ADMIN, STAFF], *args)

    def test_login_names(self):
        self.assertEqual(clean_username("employee_b"), "employee_b")
        for bad in ("", "a b", "логин", "x" * 151, None, "a;rm"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_username(bad)


if __name__ == "__main__":
    unittest.main()
