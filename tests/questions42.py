"""Scenarios use fabricated profile facts. Checks are independent of the renderer."""
from copy import deepcopy

from questions41 import ask, scenarios as prior


def info(text,ref,voice,*phrases,help=False,**kwargs):
    return dict(ask(text,"consult",ref,voice,*phrases,**kwargs),offer=help)


def answer(text,intent,voice,*phrases,**kwargs):
    return dict(ask(text,intent,"",voice,*phrases,**kwargs),after_offer=True)


def scenarios():
    old={s["id"]:s for s in prior()}
    result=[old[name] for name in ("sport_39_transfer","sport_41_correct",
                                    "sport_41_ky_return","hotel_41_return","sport_41_stop")]
    interrupted=old["sport_39_transfer"]["turns"][:2]
    pending=interrupted[0]["text"]
    for name,question,n,condition in (
        ("sport_41_no_edit","К разовому. Пока ничего менять не надо, я просто хотел узнать условия.",1,"Одно занятие"),
        ("sport_42_switch","Передумала добавлять. А что там было включено по абонементу?",2,"8 занятий")):
        turns=deepcopy(interrupted)+[
            info(question,"terms:"+str(n),"ru",condition,"№"+str(n),previous=pending,target=n),
            info("А по заявке №1 какая сумма?","total:1","ru","1 000 KGS","№1")]
        result.append(dict(id=name,profile="sport",two=True,turns=turns))
    hotel=old["hotel_41_return"]["turns"]
    result.append(dict(id="hotel_42_no_edit",profile="hotel",two=True,turns=deepcopy(hotel[:2])+[
        info("По той, где выезд 7 марта. Не продлевайте, мне только условия тарифа.",
             "terms:1","ru","За номер за ночь","№1",previous=hotel[0]["text"]),
        info("Actually just the total for #2, please.","total:2","en:brief","15,000 KGS","#2",target=2,limit=48)]))

    def add(name,profile,*turns):
        result.append(dict(id=name,profile=profile,turns=list(turns)))

    own=info("Кстати, у вас в раздевалке фен дают или свой брать?","missing:ru:own","ru",
             "выдают ли","могу подключить коллегу",help=True)
    add("sport_42_yes","sport",own,answer("Да, пожалуйста.","accept_help","ru","очереди"))
    add("sport_42_decline","sport",own,
        answer("Спасибо, не стоит.","keep","ru"),
        info("А сколько у меня занятий?","terms:1","ru","8 занятий"))
    add("hotel_42_fee","hotel",
        info("Can I cancel without a fee? Please don’t cancel anything.","cancel_terms:en","en",
             "can't verify","colleague",help=True),
        answer("No thanks, just leave it.","keep","en","Okay"))
    add("hotel_42_yes","hotel",
        info("I’m worried there might be construction noise next door. Is there?",
             "missing:en:concern","en","I understand","colleague",help=True),
        answer("Yes please, that would help.","accept_help","en","queue"))
    add("sport_42_permission","sport",
        info("Разрешено ли приносить свой фен?","missing:ru:permission","ru","разрешено ли","коллегу",help=True),
        dict(info("Нет, лучше напомните сумму заявки.","total:1","ru","9 000 KGS"),after_offer=True))
    add("hotel_42_ky","hotel",
        info("Бөлмөдө үтүк барбы же өзүм алып келейинби?","missing:ky:own","ky",
             "так айта албайм","кесиптешимди",help=True),
        answer("Жок, рахмат.","keep","ky"))
    add("hotel_42_brief","hotel",
        info("Парковка крытая? Очень коротко.","missing:ru:brief","ru:brief","Точно не знаю",limit=22),
        ask("Спасибо!","keep","","ru:thanks","Пожалуйста"))
    add("hotel_42_explicit","hotel",ask("Подключите меня, пожалуйста, к сотруднику.","staff","","ru","очереди"))
    price=deepcopy(old["hotel_41_difference"])
    price["turns"][0].update(must=["5,000 KGS less."],limit=28)
    result.extend([price,old["sport_41_estimate_en"]])
    return result

