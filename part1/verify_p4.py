"""Browser checks for the part 1 work on top of AXON 0.77: the core's new CRM endpoints reachable through the
part 1 routes and closed by role (package 2 of the 0.77 plan). Later packages add their checks here.

Called from verify.verify after verify_p3.run_p3 with the same page and helpers (and alone with
PART1_VERIFY_ONLY=p4 while debugging).
"""
from uuid import uuid4

from verify_flows import relogin

ADMIN_ONLY = ("confirmations", "aftercare")


def status(s, path, **headers):
    return s.page.request.get(s.api_url + path, headers=headers).status


def a_case(s):
    """A fresh web guest case: works in the full run and alone on an empty stand."""
    return s.post("chats", {"profile": "hotel"}).json()["case_id"]


def check_core_routes(s):
    """The administrator reaches the new queues and the per-case views of AXON 0.77 through part 1."""
    case = a_case(s)
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation", f"cases/{case}/aftercare"):
        assert status(s, path) == 200, (path, status(s, path))
    return case


def check_core_routes_closed(s, case):
    guest = s.post("chats", {"profile": "hotel"}).json()
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation", f"cases/{case}/aftercare"):
        assert status(s, path, **{"X-Chat-Token": guest["token"]}) == 403, ("guest", path)
    relogin(s, "employee_b")
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation", f"cases/{case}/aftercare"):
        assert status(s, path) == 403, ("employee_b", path, status(s, path))
    relogin(s, "admin2")
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation"):
        assert status(s, path) == 403, ("admin2", path, status(s, path))
    relogin(s, "demo")


def check_session_route(s):
    """The guest's session end of 0.77 is routed: the old token is refused afterwards."""
    key = uuid4().hex * 2
    chat = s.post("chats", {"profile": "hotel", "opening_key": key}).json()
    csrf = next(c["value"] for c in s.page.context.cookies() if c["name"] == "axon_part1_csrf")
    end = s.page.request.post(s.api_url + f"chats/{chat['id']}/draft-access", data={"action": "end_session", "opening_key": key},
                              headers={"X-CSRFToken": csrf, "X-Chat-Token": chat["token"]})
    assert end.status == 200 and end.json().get("new_chat_required") is True, (end.status, end.text())
    assert status(s, f"chats/{chat['id']}?case_id={chat['case_id']}", **{"X-Chat-Token": chat["token"]}) == 403


def run_p4(s):
    relogin(s, "demo")
    case = check_core_routes(s)
    check_core_routes_closed(s, case)
    check_session_route(s)
    print("PASS: AXON 0.77 routes in part 1: confirmations and aftercare queues and case views for the administrator, "
          "refused to the guest token, an employee and the other tenant; the guest session end refuses the old token",
          flush=True)
