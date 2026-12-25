"""Unseeded intake + synthetic, explicit controls + follow-up. No customer data."""
from questions41 import ask


def intake(text, facts, missing, *items, delay=0):
    changes = [dict(field=key, value=str(facts[key]), evidence=quote) for key, quote in items]
    return dict(text=text, facts=facts, missing=missing, delay=delay,
                script=dict(intent="update", ask="", changes=changes))


def scenarios():
    room = dict(category="Twin", rooms=1, adults=2, children_ages="none")
    trip = dict(room, check_in="2027-03-05", check_out="2027-03-07")
    adults = [("category","Twin"),("rooms","один номер"),("adults","двух взрослых")]
    dates = [("check_in","05.03.2027"),("check_out","07.03.2027")]
    first = intake("Добрый! Хотим один номер Twin на двух взрослых, без детей.",room,
                   ["check_in","check_out"], *adults, ("children_ages","без детей"))
    second = intake("Нашла билеты! Заезд 05.03.2027, выезд 07.03.2027. Сколько с нас?",
                    trip, [], *dates, delay=420)
    full = intake("Один Twin на двоих взрослых, без детей, с 05.03.2027 по 07.03.2027. Какая цена?",
                  trip, [], ("rooms","Один"),("category","Twin"),("adults","двоих взрослых"),
                  ("children_ages","без детей"),*dates)
    yoga = dict(service="yoga", participants=2)
    single = dict(yoga, kind="class", session_id="slot-1")
    sport = intake("Мы с сестрой хотим на йогу, нас двое.", yoga, ["kind"],
                   ("service","йогу"),("participants","нас двое"))
    code = intake("Только один раз. Код занятия slot-1. Сколько за обеих?", single, [],
                  ("kind","один раз"),("session_id","slot-1"), delay=900)
    club = dict(yoga,kind="membership",participants=6)
    team = intake("Нужны абонементы на йогу на шестерых, во сколько обойдутся?",club,[],
                  ("kind","абонементы"),("service","йогу"),("participants","на шестерых"))
    earlier = dict(trip, check_out="2027-03-08")
    fix1 = intake("Нужен один номер Twin на двух взрослых с 05.03.2027 по 08.03.2027.",
                  {k:v for k,v in earlier.items() if k!="children_ages"},["children_ages"],
                  *adults,dates[0],("check_out","08.03.2027"))
    fix2 = intake("Без детей. Ой, выезд всё-таки 07.03.2027, посчитайте так.",trip,[],
                  ("children_ages","Без детей"), dates[1])
    def case(key, profile, turns, rate, unit, quantity, new, patch, question, edit):
        return dict(id=profile+"_44_"+key,profile=profile,turns=turns,rate=rate,unit=unit,
                    recover=None if new else read("Ой, чат перепутал. А сколько в моей заявке?"),
                    quantity=quantity,new=new,patch=patch,question=question,edit=edit)
    def read(text):
        return ask(text,"consult","total:1","ru")
    def change(text,key,value):
        return ask(text,"change","1","ru",edit=(key,value))
    def estimate(text,key,value):
        return ask(text,"estimate","1","ru",edit=(key,value))
    return [
        case("return","hotel",[first,second],"rate-a",5000,2,3,{"check_out":"2027-03-08"},
             estimate("Если задержимся ещё на ночь, сколько доплатим? Я пока прикидываю.","check_out","+1D"),
             change("Билеты поменяли. Продлите на одну ночь, пожалуйста.","check_out","+1D")),
        case("class","sport",[sport,code],"yoga-class",500,2,4,{"participants":4},
             read("Напомните, сколько там за нас двоих вышло?"),
             change("С нами ещё две подруги, измените на четверых. Занятие то же.","participants","4")),
        case("correction","hotel",[fix1,fix2],"rate-a",5000,2,3,{"check_in":"2027-03-04"},
             read("Сколько в итоге в заявке? Просто проверяю."),
             change("Давайте заедем на день раньше, а выезд оставим.","check_in","-1D")),
        case("budget","sport",[team],"yoga-membership",3000,6,4,{"participants":4},
             estimate("Дороговато. А сколько выйдет, если нас будет четверо? Пока не меняйте.","participants","4"),
             change("Двое передумали, оставьте четверых, пожалуйста.","participants","4")),
        case("number","hotel",[full],"rate-a",5000,2,0,{},None,
             ask("Продлите заявку №987 на ночь.","clarify","","ru")),
        case("number","sport",[team],"yoga-membership",3000,6,0,{},None,
             ask("Отмените, пожалуйста, заявку #987.","clarify","","ru")),
    ]
