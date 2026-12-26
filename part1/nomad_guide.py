"""Public property facts for the local Nomad Camp case study, not hotel inventory.

Each topic has a source, display copy and a shorter answer accepted by AXON's
reviewed knowledge mechanism. The latter deliberately cannot quote numbers,
contact details or commercial terms. Booking, payment and availability never
come from this module. Nothing here is fetched from the internet at runtime.
"""
from dataclasses import dataclass
import os


REVIEWED = "2026-12-26"
FAQ_REVIEW_BY = "2027-03-26"
PROPERTY_ID = "nomad-camp"
SITE = "https://nomadcamp.kg"
ADDRESS = "Кажы-Сай, ул. Керимкул Ата, 347"
PHONE = "+996 553 773 333"
EMAIL = "info@nomadcamp.kg"


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    body: str
    path: str
    questions: tuple[str, ...]
    answer: str

    @property
    def source(self):
        return SITE + self.path

    def card(self):
        return {"id": self.id, "title": self.title, "body": self.body, "source": self.source}

    def entry(self):
        return {
            "key": "nomad_" + self.id, "questions": list(self.questions), "answer": self.answer,
            "source": self.source, "valid_from": REVIEWED, "valid_until": FAQ_REVIEW_BY,
        }


TOPICS = (
    Topic("stay", "Проживание", "На сайте отеля представлены Standard Twin, Standard Double, Comfort и Family. "
          "Заезд с 16:00, выезд до 12:00; завтрак, Wi-Fi и парковка включены. Доступность на нужные "
          "даты проверяйте у отеля, а не по учебному расчёту в чате.", "/rooms",
          ("Когда заезд?", "Когда выезд?", "Во сколько начинается заезд?",
           "Во сколько нужно выехать?"),
          "Заехать можно с 16:00. Время выезда — до 12:00."),
    Topic("sport", "Спорт", "В комплексе крытый 25-метровый бассейн на шесть дорожек, зал "
          "и татами. На территории также играют в падел и футбол.", "/sport",
          ("Какие виды спорта предлагает комплекс?", "Какие спортивные площадки в отеле?"),
          "Для тренировок предусмотрены крытый бассейн, зал и татами, а также площадки "
          "для падела и футбола."),
    Topic("dining", "Nomad Cafe", "В кафе при отеле подают завтраки, обеды и ужины. "
          "Меню и варианты питания для групп публикуются в разделе о кафе.", "/dining",
          ("Где поесть?", "Где пообедать?", "Где находится кафе?", "Как организовано питание?"),
          "В отеле работает Nomad Cafe: там подают завтраки, обеды и ужины."),
    Topic("arrival", "Адрес и связь", "Отель находится на южном берегу Иссык-Куля. "
          "Адрес: " + ADDRESS + ". Телефон для связи с отелем: " + PHONE + ".", "/contacts",
          ("Где находится отель?", "Где расположен отель?", "Как найти отель?"),
          "Отель расположен в селе Кажы-Сай на южном берегу Иссык-Куля."),
    Topic("transfer", "Дорога и трансфер", "Маршрут к отелю проходит по южному берегу Иссык-Куля. "
          "Трансфер организуют по заявке: детали поездки согласуйте с отелем.", "/transfer",
          ("Как организовать трансфер?", "Как заказать трансфер?"),
          "Трансфер организуют по заявке. Уточните детали поездки у отеля."),
)


# Exact single-topic questions, independently published as language-specific
# entries. Translations of public property information, not generated rates,
# availability or consent to an action. General FAQ syntax remains unchanged.
_LOCALIZED_FAQ = (
    ("stay_en", ("What time is check in?", "What time is check out?", "When can I check in?", "When is check out?"),
     "Check-in starts at 16:00. Check-out is by 12:00.", "/rooms"),
    ("stay_ky", ("Мейманканага качан кирсе болот?", "Бөлмөгө кирүү сааты канча?", "Бөлмөдөн чыгуу сааты канча?"),
     "Кирүү сааты — 16:00. Чыгуу сааты — 12:00.", "/rooms"),
    ("sport_en", ("What sports facilities can guests use?", "What sports facilities are there?"),
     "The complex has a swimming pool, a gym and training areas.", "https://hotel.nomadcamp.kg/"),
    ("sport_ky", ("Комплексте кандай спорт жайлары бар?", "Кандай спорттук жайлар бар?"),
     "Комплексте бассейн, машыгуу залы жана спорттук машыгуу аянтчалары бар.", "https://hotel.nomadcamp.kg/"),
    ("dining_en", ("Where can we eat?", "Where is the cafe?"),
     "Nomad Cafe is inside the hotel.", "/restaurants/"),
    ("dining_ky", ("Кайда тамактанса болот?", "Кафе кайда жайгашкан?"),
     "Мейманкананын ичинде Nomad Cafe иштейт.", "/restaurants/"),
    ("arrival_en", ("Where is the hotel?", "Where is the hotel located?"),
     "The hotel is in Kaji-Sai on the southern shore of Issyk-Kul.", "/contacts"),
    ("arrival_ky", ("Мейманкана кайда жайгашкан?", "Мейманкананы кантип тапса болот?"),
     "Мейманкана Ысык-Көлдүн түштүк жээгиндеги Кажы-Сай айылында жайгашкан.", "/contacts"),
    ("transfer_en", ("How do I arrange transport?", "How can I get to the hotel?"),
     "Ask the hotel for suitable transport and route recommendations.", "https://hotel.nomadcamp.kg/"),
    ("transfer_ky", ("Мейманканага кантип барса болот?", "Унааны кантип уюштурса болот?"),
     "Жол жана ылайыктуу унаа боюнча мейманканадан тактап алыңыз.", "https://hotel.nomadcamp.kg/"),
)


def reviewed_entries():
    """Same dated knowledge edition, same publication/tenant safeguards."""
    return [topic.entry() for topic in TOPICS] + [
        {"key": "nomad_" + key, "questions": [], "reviewed_questions": list(questions),
         "answer": answer, "source": path if path.startswith("https://") else SITE + path,
         "valid_from": REVIEWED, "valid_until": FAQ_REVIEW_BY}
        for key, questions, answer, path in _LOCALIZED_FAQ
    ]


def is_case_study(tenant_slug: str, profile: str, *, fixture: bool) -> bool:
    """A display name, hostname or user-supplied brand flag is not a tenant binding."""
    return fixture and tenant_slug == "nomad-lab" and profile == "hotel"


def public_guide(tenant_slug: str, profile: str, *, fixture: bool):
    if not is_case_study(tenant_slug, profile, fixture=fixture):
        return None
    guide = {
        "id": PROPERTY_ID, "name": "Nomad Camp", "scope": "demo", "source": SITE + "/hotel",
        "reviewed": REVIEWED, "contact": {"phone": PHONE, "email": EMAIL, "address": ADDRESS},
        "sections": [topic.card() for topic in TOPICS],
    }
    if os.getenv("LAB_NO_INTEGRATIONS") == "1":
        guide["chatMode"] = "guide-only"
    return guide


def fixture_enabled():
    """Never imply this public case study is a production tenant or part of the A/B task."""
    from django.conf import settings
    return bool(settings.LOCAL and settings.AXON_FIXTURES and not os.getenv("LAB_EXPERIMENT"))


def seed_local_knowledge(tenant, admin):
    """Record a first, dated FAQ edition only during setup of the disposable stand."""
    if not is_case_study(tenant.slug, "hotel", fixture=fixture_enabled()):
        return
    from django.db import transaction
    from axon.knowledge import edit
    from axon.models import KnowledgeEdition
    with transaction.atomic():
        if not KnowledgeEdition.objects.filter(tenant=tenant, profile__code="hotel").exists():
            edit(tenant, admin, "hotel", {
                "action": "publish", "revision": 0, "entries": reviewed_entries(),
            })


def lookup_demo(tenant, text):
    """Read a single exact answer from the published case-study edition.

    Like the guide, this route is local-only and cannot inherit another tenant's
    FAQ. No conversation, model call, booking or staff notification is created.
    """
    from types import SimpleNamespace
    from axon.knowledge import lookup
    from axon.models import Profile
    if not is_case_study(tenant.slug, "hotel", fixture=fixture_enabled()) or not tenant.enabled:
        return None
    profile = (Profile.objects.filter(tenant=tenant, code="hotel", active__isnull=False)
               .select_related("active").first())
    if profile is None:
        return None
    return lookup(SimpleNamespace(tenant_id=tenant.pk, version=profile.active), text)
