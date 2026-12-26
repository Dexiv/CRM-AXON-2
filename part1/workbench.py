"""Read-only operator routing. Existing mutations, cited evidence and role checks stay authoritative.

The batch queue can see routing states, not re-play consent or authorize an action.
Each result leads to an existing screen/section, never invokes a mutation.
"""

# Codes are UI localization keys, not deal stages or commands.
ROUTES = {
    "takeover": ("Взять диалог", "dialogue"),
    "sales": ("Взять заявку", "claim"),
    "sales_admin": ("Заявка ждёт сотрудника", "dialogue"),
    "recovery": ("Восстановить ответственного", "owner"),
    "resolve_booking": ("Сверить резерв", "booking"),
    "wait_booking": ("Дождаться результата резерва", "booking"),
    "admin_booking": ("Ждёт сверки администратора", "booking"),
    "resolve_operation": ("Сверить незавершённую подачу", "history"),
    "review_change": ("Проверить запрос гостя", "aftercare"),
    "admin_change": ("Ждёт решения администратора", "aftercare"),
    "draft_change": ("Ждёт подтверждения изменения гостем", "aftercare"),
    "blocked_change": ("Проверить ограничения запроса", "aftercare"),
    "replacement": ("Перейти к исходной заявке", "aftercare"),
    "cancelled": ("Проверить закрытие после отмены", "transitions"),
    "replaced": ("Перейти к новой заявке", "aftercare"),
    "retired": ("Изменение больше не действует", "aftercare"),
    "review_loss": ("Пересмотреть подачу после отказа", "transitions"),
    "completed": ("Сделка завершена", None),
    "lost": ("Сделка в отказе", None),
    "closed": ("Переписка закрыта", None),
    "pending": ("Дождаться обработки сообщения", "dialogue"),
    "review_request": ("Проверить подачу и бронь", "booking"),
    "failed_booking": ("Проверить неудачный резерв", "booking"),
    "booked": ("Проверить выполнение и этап", "transitions"),
    "assistant": ("Ассистент ведёт диалог", "dialogue"),
    "collect": ("Уточнить данные в диалоге", "dialogue"),
    "other_owner": ("Ответственный — другой сотрудник", "dialogue"),
    "review_stage": ("Проверить доступные переходы", "transitions"),
    "restricted": ("Обращение пока недоступно", None),
}


def routing(*, visible, mode, owner, me, role, closed, sale, kind, review,
            lifecycle, latest_change=None, previous_change=None, owner_unavailable=False,
            pending=False, booking=None, operation_open=False, submitted=False, priced=False):
    """Prioritize actual unresolved obligations before terminal display states.

    Private facts are ignored entirely for a queue-only row. Action targets are links,
    not promises: each section's authenticated revision/ownership check remains final.
    """
    def route(code):
        label, target = ROUTES[code]
        return {"code": code, "label": label, "target": target}

    if not visible:
        return route("takeover" if not closed and mode == "waiting" and owner is None
                     else "sales" if not closed and sale and owner is None else "restricted")

    # A supplier reconciliation is explicitly independent of closed dialogue/deal.
    if booking in ("review", "waiting"):
        return route("admin_booking" if role != "admin" else
                     "resolve_booking" if booking == "review" else "wait_booking")
    if operation_open:
        return route("resolve_operation")
    # A pending interpretation is a guard for the decision APIs, unless a closed
    # or retired status already gives the operator a concrete reason to stop.
    if latest_change == "pending":
        return route("blocked_change" if closed or kind != "open" or pending or booking == "confirmed"
                     else "review_change" if role == "admin" else "admin_change")
    if previous_change in ("draft", "pending"):
        return route("replacement")
    if latest_change == "draft":
        return route("blocked_change" if closed or kind != "open" else "draft_change")
    if review:
        return route("review_loss")
    if kind == "completed":
        return route("completed")
    if kind == "lost":
        return route("lost")
    if lifecycle == "cancelled":
        return route("cancelled")
    if lifecycle == "replaced":
        return route("replaced")
    if lifecycle in ("rejected", "withdrawn"):
        return route("retired")
    if closed:
        return route("closed")
    if owner_unavailable and mode == "human" and role == "admin":
        return route("recovery")
    if pending:
        return route("pending")
    if mode == "waiting" and owner is None:
        return route("takeover")
    if sale and owner is None:
        return route("sales_admin" if role=="admin" else "sales")
    if booking == "failed":
        return route("failed_booking")
    if booking == "confirmed":
        return route("booked")
    if submitted:
        # Case.stage/receipt alone is not replayed submission proof.
        return route("review_request" if priced else "review_stage")
    if mode == "auto":
        return route("assistant")
    if owner == me:
        return route("collect")
    return route("other_owner")


def operation_routes(tenant, case_ids, now):
    """One bounded group query for visible case IDs; no receipt or guest text."""
    from django.db.models import Count, Q
    from axon.confirmations import STALL
    from axon.models import Operation
    if not case_ids:
        return {}
    booking = Q(kind__in=("reserve", "manual_confirm"))
    open_state = Q(state__in=("pending", "unknown"))
    due = Q(state="unknown") | Q(state="pending", created_at__lte=now-STALL)
    rows = Operation.objects.filter(tenant=tenant, case_id__in=case_ids).order_by().values("case_id").annotate(
        review=Count("id", filter=booking & due),
        waiting=Count("id", filter=booking & open_state),
        booked=Count("id", filter=booking & Q(state="succeeded")),
        failed=Count("id", filter=booking & Q(state="failed")),
        request_pending=Count("id", filter=Q(kind="request") & open_state),
    )
    return {r["case_id"]: {
        "booking": "review" if r["review"] else "waiting" if r["waiting"] else
            "confirmed" if r["booked"] else "failed" if r["failed"] else None,
        "operation_open": bool(r["request_pending"]),
    } for r in rows}
