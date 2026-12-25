"""Synthetic requests with independent literal checks. No customer records."""
from return39 import items as detours
from voice40 import FEE, OWN


def ask(text, intent, ref, voice, *must, edit=None, expected=None, previous=None, target=1, limit=360):
    changes = []
    if edit:
        key,value = edit
        changes = [dict(field=key,value=value,evidence=previous if previous and value.startswith("+") else text)]
    return dict(text=text, script=dict(intent=intent, ask=ref, changes=changes, voice=voice),
                must=must, previous=previous, target=target, patch=expected, limit=limit)


def scenarios():
    cases=[]
    def add(name,profile,*turns,**options):
        cases.append(dict(id=name,profile=profile,turns=list(turns),**options))

    original=detours()[2]
    for name,reply,change,value in (
            ("sport_39_transfer",original["return"],"+1N",3),
            ("sport_41_correct","К разовому, но в итоге нас будет четверо.","4",4),
            ("sport_41_stop","Знаете, оставим как было. Передумал.",None,None)):
        pending=original["pending"]
        end = (ask(reply,"change","1","ru",f"участников — {value}","Пересчитать",edit=("participants",change),
                   expected={"participants":value},previous=pending) if change else
               ask(reply,"keep","","ru","Хорошо",previous=pending))
        add(name,"sport",
            ask(pending,"clarify","","en","Which request"),
            ask(original["text"],"aside","terms:2","ru","8 занятий","№2",target=2,previous=pending),
            end,two=True)
    p="Добавьте ещё 2 участников в одну из заявок на йогу."
    add("sport_41_ky_return","sport",
        ask(p,"clarify","","ru","какой заявке"),
        ask("Секундочку, а сколько занятий в абонементе?","aside","terms:2","ru","8 занятий","№2",target=2,previous=p),
        ask("Бир жолку сабакка.","change","1","ky","Катышуучулардын саны — 4","эсептейинби",
            edit=("participants","+2N"),expected={"participants":4},previous=p),two=True)
    p="По одной из поездок прошу продлить проживание на одну ночь."
    add("hotel_41_return","hotel",
        ask(p,"clarify","","ru","какой заявке"),
        ask("Минутку, какая сумма была по заявке №2?","aside","total:2","ru","15 000 KGS","№2",target=2,previous=p),
        ask("The stay ending March 7.","change","1","en","Check-out — 2027-03-08","recalculate",
            edit=("check_out","+1D"),expected={"check_out":"2027-03-08"},previous=p),two=True)
    add("hotel_41_switch","hotel",
        ask("Запуталась, на сколько подорожало по сравнению с исходной заявкой?","consult","compare:1","ru",
            "На 5 000 KGS дороже","10 000","15 000","черновике"),
        ask("And what was the original total?","consult","total:1","en","10,000 KGS","request"),
        ask("А только новый расчёт?","consult","draft:1","ru:brief","№2","15 000 KGS",limit=45),
        draft={"check_out":"2027-03-08"})
    add("hotel_41_difference","hotel",
        ask("Just tell me the difference after shortening my stay, please.","consult","compare:1","en:brief",
            "5,000 KGS less","10,000","5,000",limit=82),draft={"check_out":"2027-03-06"})
    add("sport_41_quote","sport",
        ask("А если ещё двое с нами, сколько тогда за всех? Только посчитать, плиз.","estimate","1","ru",
            "Предварительно","15 000 KGS","6 000 KGS","участников — 5",edit=("participants","+2N")),
        ask("Спасибо!","keep","","ru:thanks","Пожалуйста",limit=18))
    add("sport_41_estimate_en","sport",
        ask("If another friend joined us, what would we pay in total? This is just a what-if.","estimate","1","en",
            "estimated total","12,000 KGS","3,000 KGS more","Participants — 4",edit=("participants","+1N")),
        ask("Just the original total please.","consult","total:1","en:brief","9,000 KGS","Request #1",limit=40))
    add("sport_41_prices_ky","sport",
        ask("Баштапкы өтүнмөдө канча сом болчу?","consult","total:1","ky","өтүнмө","9 000 KGS"),
        ask("Жаңы эсеп боюнча канчага арзандады?","consult","compare:1","ky","3 000 KGS арзан","6 000 KGS"),
        draft={"participants":2})
    add("hotel_41_more","hotel",
        ask("Если остаться ещё на две ночи, сколько выйдет? Пока просто прикидываю.","estimate","1","ru",
            "Предварительно","20 000 KGS","10 000 KGS","Выезд — 2027-03-09",edit=("check_out","+2D")),
        ask("А за сколько дней можно отменить без штрафа? Пока ничего не отменяйте.","consult","cancel_terms:ru","ru",FEE))
    add("sport_41_own","sport",
        ask("Кстати, у вас в раздевалке фен дают или свой брать?","consult","missing:ru:own","ru",OWN))
    add("hotel_41_manner","hotel",
        ask("А парковка крытая? Очень коротко, пожалуйста.","consult","missing:ru:brief","ru:brief","Точно не знаю",limit=22),
        ask("I'm worried about the noise. Is there building work next door?","consult","missing:en:concern","en",
            "I understand","I’m not sure"),
        ask("А тиш пастасын өзүбүз ала келелиби?","consult","missing:ky:own","ky","айта албайм","тактап"))
    add("sport_41_permission","sport",
        ask("Разрешено ли приносить свой фен?","consult","missing:ru","ru","Точно не подскажу"))
    add("hotel_41_unavailable","hotel",
        ask("Can you price one extra night? Don't make changes.","estimate","1","en","can’t confirm a price",
            edit=("check_out","+1D")),initial=dict(category="Twin",rooms=1,adults=2,children_ages="none",
                                                  check_in="2027-03-14", check_out="2027-03-15"))
    return cases

