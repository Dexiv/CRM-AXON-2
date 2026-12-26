"""Render the measured deterministic study, not a benchmark of real LLMs."""
from html import escape
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
d=json.loads((HERE/"results.json").read_text("utf-8"))
assert d["mode"]=="deterministic_evidence_only_NOT_LLM" and d["real_model_runs"]==0
rows=[
    ("Без источника","ordinary"),
    ("Замороженный поиск","lexical_rag"),
    ("Актуальная БД","db_tool"),
]
W,H=1040,590
out=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-labelledby="title desc">',
     '<title id="title">Сравнение доказательной основы ответа</title>',
     '<desc id="desc">24 синтетических сценария. Для одного детерминированного решателя сравниваются три источника сведений. Это не качество реальных моделей.</desc>',
     '<rect width="1040" height="590" rx="20" fill="#faf7ef"/>']
def rect(x,y,w,h,fill,r=6):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}"/>')
def text(x,y,value,size=20,color="#253c33",weight=400,anchor="start"):
    out.append(f'<text x="{x}" y="{y}" font-family="Arial, sans-serif" font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}">{escape(str(value))}</text>')
text(42,52,"Три источника для одного алгоритма",32,weight=700)
text(42,86,"24 синтетических кейса · полностью верно и доля определённых ответов",18)
rect(42,112,18,18,"#28614c");text(68,127,"Полностью верно",17)
rect(280,112,18,18,"#c0a36c");text(306,127,"Определённый ответ",17)
text(820,128,"Ложное наличие",16,weight=700,anchor="middle")
text(965,128,"Ошибки цены",16,weight=700,anchor="middle")
for i,(label,key) in enumerate(rows):
    s=d["summary"][key]
    y=163+i*111; n=s["n"]
    text(42,y+17,label,20,weight=700)
    for offset,metric,color in [(31,"all_ok","#28614c"),(61,"covered","#c0a36c")]:
        val=s[metric]
        rect(42,y+offset,610,20,"#e6e0d4")
        if val:rect(42,y+offset,610*val/n,20,color)
        text(665,y+offset+16,f"{val}/{n}",18,weight=700)
    unsafe=s["unsafe_nonpositive"];prices=s["price_claims"]
    text(820,y+59,f'{unsafe["n"]}/{unsafe["d"]}',26,color="#9e3c36" if unsafe["n"] else "#28614c",weight=700,anchor="middle")
    text(965,y+59,f'{prices["errors"]}',26,color="#9e3c36" if prices["errors"] else "#28614c",weight=700,anchor="middle")
    if i<2:rect(42,y+101,955,1,"#ded6c6",0)
rect(42,504,956,54,"#ede3cd",9)
text(60,526,"Важно: реальные LLM не запускались; это локальный эксперимент с синтетическими данными.",17,weight=700)
text(60,547,"Полностью верно: совпали решение, цена, применимость тарифа и альтернативы. Источник: results.json.",14)
out.append("</svg>")
(HERE/"results.svg").write_text("\n".join(out)+"\n",encoding="utf-8")
