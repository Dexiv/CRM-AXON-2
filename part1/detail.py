"""Russian explanations of the refusals added by E01 and E04, sent by the server with the error code.

AXON's views.endpoint answers a Conflict with the bare code; `explained` adds `detail` to such a 409, so
the reason reaches any client in Russian, not only this page (api.ts shows the detail as the message).
"""
import json
from functools import wraps

from django.http import JsonResponse

MESSAGES = {
    "last_admin": "Нельзя: в организации не останется ни одного действующего администратора. "
                  "Сначала назначьте администратором другого участника.",
    "member_unchanged": "Участник уже в этом состоянии.",
    "already_member": "Эта учётная запись уже состоит в организации.",
    "open_case_exists": "У этого клиента уже есть открытая заявка по этому профилю. Проверьте очередь; "
                        "если это действительно новое обращение, подтвердите создание ещё одной заявки.",
    "stale_customer": "Данные клиента уже изменили в другой вкладке. Карточка обновлена — проверьте и повторите правку.",
    "contact_restricted": "Контакт этого клиента виден только администратору или сотруднику, которому назначены "
                          "все заявки клиента. Изменить запись вы не можете.",
    "customer_unchanged": "Изменений нет: имя и контакт совпадают с сохранёнными.",
    "stale_intake": "Данные обращения уже изменили в другой вкладке. Обновите карточку и повторите.",
    "intake_unchanged": "Изменений нет: данные и комментарий совпадают с текущей редакцией.",
    "intake_limit": "У обращения уже 200 редакций — больше исправлений принять нельзя. Обратитесь к администратору.",
    "not_staff_intake": "Эта заявка создана гостем: исправлять её данные от имени сотрудника нельзя.",
    "assistant_leads": "Диалог ведёт ассистент: сначала перехватите его или возьмите из очереди «Ждут сотрудника».",
    "not_channel_dialogue": "Оформить заявку из диалога можно только для диалога из мессенджера.",
    "already_staff_intake": "Заявка из этого диалога уже оформлена: исправляйте её данные в карточке заявки.",
    "greeting_unchanged": "Текст приветствия не изменился.",
    "greeting_limit": "У приветствия этого канала уже 200 редакций — больше изменений принять нельзя.",
}


def explained(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if response.status_code == 409:
            payload = json.loads(response.content)
            text = MESSAGES.get(payload.get("error"))
            if text and "detail" not in payload:
                return JsonResponse({**payload, "detail": text}, status=409, json_dumps_params={"ensure_ascii": False})
        return response
    return wrapped
