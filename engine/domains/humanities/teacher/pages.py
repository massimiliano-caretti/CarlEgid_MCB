"""
Self-contained HTML pages the learner opens in any browser, offline (no external script, font or CDN):

  flashcards_page   flip cards, grade them (again / hard / good / easy), keyboard shortcuts, the grades to paste back
  quiz_page         an interactive quiz scored in the page, explanations after each answer
  rsvp_page         speed-reading trainer: RSVP (one word / chunk at a time, fixation letter in colour) or a pacer
  focus_page        Pomodoro timer of a focus plan, with a sound and a recall prompt at every break
  course_page       a whole course: modules, lessons, materials and the calendar in one file

The quiz key is inside the page (it scores itself): it is a practice page, not an exam.
"""

from __future__ import annotations

import html
import json

LABELS = {
    "it": {"show": "Mostra risposta", "again": "Ancora", "hard": "Difficile", "good": "Bene", "easy": "Facile",
           "done": "Finito! Copia queste valutazioni nella chat:", "check": "Controlla", "score": "Punteggio",
           "start": "Avvia", "pause": "Pausa", "reset": "Ricomincia", "wpm": "parole/min", "chunk": "parole per volta",
           "focus": "Concentrazione", "break": "Pausa", "long_break": "Pausa lunga",
           "recall": "Scrivi in un minuto cosa ricordi del blocco appena finito.", "mode": "Modalità",
           "pacer": "Guida (pacer)", "rsvp": "RSVP", "lessons": "Lezioni", "materials": "Materiali",
           "calendar": "Calendario", "objectives": "Obiettivi", "card": "Carta", "of": "di", "next": "Avanti",
           "goal": "Obiettivo", "progress": "Avanzamento", "sessions": "incontri", "reviews": "Ripassi distanziati"},
    "en": {"show": "Show answer", "again": "Again", "hard": "Hard", "good": "Good", "easy": "Easy",
           "done": "Done! Paste these grades into the chat:", "check": "Check", "score": "Score",
           "start": "Start", "pause": "Pause", "reset": "Restart", "wpm": "words/min", "chunk": "words at a time",
           "focus": "Focus", "break": "Break", "long_break": "Long break",
           "recall": "Write in one minute what you remember of the block you just finished.", "mode": "Mode",
           "pacer": "Pacer", "rsvp": "RSVP", "lessons": "Lessons", "materials": "Materials",
           "calendar": "Calendar", "objectives": "Objectives", "card": "Card", "of": "of", "next": "Next",
           "goal": "Goal", "progress": "Progress", "sessions": "sessions", "reviews": "Spaced reviews"},
}

CSS = """
:root{--bg:#fbfaf7;--fg:#1d1d1f;--muted:#6b6b70;--card:#fff;--line:#e4e2dc;--accent:#2f6fde;--ok:#1f8a4c;--bad:#c2410c}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--fg:#ececee;--muted:#a0a0a8;--card:#1f1f23;--line:#33333a;
--accent:#7aa7ff;--ok:#4ade80;--bad:#fb923c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.55 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}main{max-width:760px;margin:0 auto;padding:24px 16px 64px}h1{font-size:1.5rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:22px;margin:14px 0}
button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:10px;
padding:9px 14px;margin:4px;cursor:pointer}button.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
.muted{color:var(--muted);font-size:.9rem}.ok{color:var(--ok)}.bad{color:var(--bad)}textarea{width:100%;min-height:120px;
font:inherit;background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:10px;padding:10px}
input[type=range]{width:100%}label{display:block;margin:6px 0}a{color:var(--accent)}
"""


def _data(value) -> str:
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")     # nothing can close the script block


def _page(title: str, body: str, script: str, data, language: str) -> str:
    return (f"<!doctype html><html lang=\"{html.escape(language)}\"><head><meta charset=\"utf-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>{html.escape(title)}"
            f"</title><style>{CSS}</style></head><body><main><h1>{html.escape(title)}</h1>{body}</main>"
            f"<script id=\"data\" type=\"application/json\">{_data(data)}</script>"
            f"<script>const DATA=JSON.parse(document.getElementById('data').textContent);"
            f"const L={_data(LABELS.get(language, LABELS['en']))};{script}</script></body></html>")


def _lang(language: str) -> str:
    return "it" if str(language or "").lower().startswith("it") else "en"


def flashcards_page(title: str, cards: list[dict], language: str = "it") -> str:
    language = _lang(language)
    data = [{"id": c["id"], "front": c["front"], "back": c["back"]} for c in cards]
    body = ("<div class=card><div id=pos class=muted></div><div id=front style='font-size:1.3rem'></div>"
            "<hr><div id=back style='display:none'></div></div><div id=buttons></div><div id=out></div>"
            "<p class=muted>Space = flip · 1-4 = grade</p>")
    script = """
let i=0,shown=false;const grades=[];const $=id=>document.getElementById(id);
function render(){if(i>=DATA.length){$('buttons').innerHTML='';$('front').textContent='';$('back').style.display='none';
$('pos').textContent='';$('out').innerHTML='<div class=card><p>'+L.done+'</p><textarea readonly>'+
grades.map(g=>g.id+'='+g.grade).join('\\n')+'</textarea></div>';return}
const c=DATA[i];$('pos').textContent=L.card+' '+(i+1)+' '+L.of+' '+DATA.length;$('front').textContent=c.front;
$('back').textContent=c.back;$('back').style.display=shown?'block':'none';
$('buttons').innerHTML=shown?['again','hard','good','easy'].map((g,n)=>'<button onclick="grade(\\''+g+'\\')">'+(n+1)+
' '+L[g]+'</button>').join(''):'<button class=primary onclick="flip()">'+L.show+'</button>'}
function flip(){shown=true;render()}function grade(g){grades.push({id:DATA[i].id,grade:g});i++;shown=false;render()}
document.addEventListener('keydown',e=>{if(e.key===' '){e.preventDefault();if(!shown)flip()}
else if(shown&&'1234'.includes(e.key))grade(['again','hard','good','easy'][+e.key-1])});render();
"""
    return _page(title, body, script, data, language)


def quiz_page(title: str, questions: list[dict], language: str = "it") -> str:
    """Interactive quiz (mcq, multi, truefalse, short, numeric); other kinds are shown with their answer."""
    language = _lang(language)
    data = []
    for q in questions:
        item = {"id": q["id"], "kind": q["kind"], "question": q["question"], "explanation": q.get("explanation", "")}
        if q["kind"] in ("mcq", "multi"):
            item.update(options=q["options"], answer=q["answer"])
        elif q["kind"] == "truefalse":
            item.update(options=["true", "false"] if language == "en" else ["vero", "falso"],
                        answer=[0 if q["answer"] else 1])
            item["kind"] = "mcq"
        elif q["kind"] == "short":
            item["answer"] = q["answer"]
        elif q["kind"] == "numeric":
            item.update(answer=q["answer"], tolerance=q.get("tolerance", 0))
        else:
            item.update(kind="reveal", answer=str(q["answer"]))
        data.append(item)
    body = "<div id=quiz></div><div class=card><b id=score></b></div>"
    script = """
const norm=s=>String(s||'').normalize('NFKD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase().replace(/[^\\w]+/g,' ').trim();
let got=0,done=0;const root=document.getElementById('quiz');
DATA.forEach((q,n)=>{const d=document.createElement('div');d.className='card';
let h='<p><b>'+(n+1)+'.</b> '+q.question.replace(/[<>&]/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;'}[c]))+'</p>';
const t=q.kind==='multi'?'checkbox':'radio';
if(q.options)q.options.forEach((o,i)=>{h+='<label><input type='+t+' name=q'+n+' value='+i+'> '+
String.fromCharCode(65+i)+') '+o.replace(/[<>&]/g,'')+'</label>'});
else if(q.kind!=='reveal')h+='<input id=a'+n+' style="font:inherit;padding:8px;width:100%">';
h+='<button class=primary>'+L.check+'</button><div class=fb></div>';d.innerHTML=h;
d.querySelector('button').onclick=()=>{if(d.dataset.done)return;d.dataset.done=1;done++;let ok=false;
if(q.options){const pick=[...d.querySelectorAll('input:checked')].map(x=>+x.value).sort((a,b)=>a-b).join(',');ok=pick===[...q.answer].sort((a,b)=>a-b).join(',')}
else if(q.kind==='short')ok=q.answer.map(norm).includes(norm(d.querySelector('input').value));
else if(q.kind==='numeric')ok=Math.abs(parseFloat(d.querySelector('input').value.replace(',','.'))-q.answer)<=(q.tolerance||1e-9);
if(ok)got++;const right=q.options?q.answer.map(i=>String.fromCharCode(65+i)+') '+q.options[i]).join(', '):String(q.answer);
d.querySelector('.fb').innerHTML='<p class='+(q.kind==='reveal'?'muted':ok?'ok':'bad')+'>'+(q.kind==='reveal'?'':ok?'✓ ':'✗ ')+
right.replace(/[<>&]/g,'')+'</p>'+(q.explanation?'<p class=muted>'+q.explanation.replace(/[<>&]/g,'')+'</p>':'');
document.getElementById('score').textContent=L.score+': '+got+' / '+done};root.appendChild(d)});
"""
    return _page(title, body, script, data, language)


def rsvp_page(title: str, text: str, wpm: int = 250, chunk: int = 1, language: str = "it") -> str:
    language = _lang(language)
    data = {"text": text, "wpm": max(60, min(1000, int(wpm))), "chunk": max(1, min(4, int(chunk)))}
    body = ("<div class=card style='text-align:center'><div id=word style='font:600 2.2rem ui-monospace,monospace;"
            "min-height:3.2rem'></div><div id=pacer style='display:none;text-align:left;font-size:1.15rem'></div>"
            "<div id=prog class=muted></div></div><div class=card><label><span id=wl></span><input id=wpm type=range "
            "min=60 max=1000 step=10></label><label><span id=cl></span><input id=chunk type=range min=1 max=4>"
            "</label><label>" "<span id=ml></span> <select id=mode><option value=rsvp></option><option value=pacer>"
            "</option></select></label><button class=primary id=go></button><button id=reset></button></div>"
            "<p class=muted>RSVP trains attention and pacing; comprehension drops beyond ~400-500 wpm "
            "(Rayner et al. 2016): stop and answer the questions.</p>")
    script = """
const $=id=>document.getElementById(id);const words=DATA.text.split(/\\s+/).filter(Boolean);
let pos=0,timer=null,start=0;$('wpm').value=DATA.wpm;$('chunk').value=DATA.chunk;
$('go').textContent=L.start;$('reset').textContent=L.reset;$('ml').textContent=L.mode;
$('mode').options[0].textContent=L.rsvp;$('mode').options[1].textContent=L.pacer;
const lab=()=>{$('wl').textContent=$('wpm').value+' '+L.wpm;$('cl').textContent=$('chunk').value+' '+L.chunk};lab();
$('wpm').oninput=lab;$('chunk').oninput=lab;
const orp=w=>{const n=w.length;return n<=1?0:n<=5?1:n<=9?2:n<=13?3:4};
const esc=s=>s.replace(/[<>&]/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;'}[c]));
function show(){const c=+$('chunk').value;const part=words.slice(pos,pos+c);
if($('mode').value==='rsvp'){const w=part[0]||'';const k=orp(w);
$('word').innerHTML=esc(w.slice(0,k))+'<span style="color:var(--bad)">'+esc(w.slice(k,k+1))+'</span>'+esc(w.slice(k+1))+
(part.length>1?' '+esc(part.slice(1).join(' ')):'');$('word').style.display='block';$('pacer').style.display='none'}
else{$('word').style.display='none';$('pacer').style.display='block';
$('pacer').innerHTML=words.map((w,i)=>i>=pos&&i<pos+c?'<mark>'+esc(w)+'</mark>':esc(w)).join(' ')}
$('prog').textContent=Math.min(pos+c,words.length)+' / '+words.length}
function tick(){const c=+$('chunk').value;if(pos>=words.length){stop();const s=(Date.now()-start)/1000;
$('prog').textContent=words.length+' / '+words.length+' · '+Math.round(words.length/(s/60))+' '+L.wpm;return}
show();const last=words[Math.min(words.length-1,pos+c-1)]||'';
const pause=/[.!?;:]$/.test(last)?2:/,$/.test(last)?1.4:1;pos+=c;
timer=setTimeout(tick,60000/+$('wpm').value*c*pause)}
function stop(){clearTimeout(timer);timer=null;$('go').textContent=L.start}
$('go').onclick=()=>{if(timer){stop();return}if(pos===0)start=Date.now();$('go').textContent=L.pause;tick()};
$('reset').onclick=()=>{stop();pos=0;show()};show();
"""
    return _page(title, body, script, data, language)


def focus_page(title: str, plan: dict, task: str = "", language: str = "it") -> str:
    language = _lang(language)
    data = {"intervals": plan["intervals"], "task": task, "tips": plan.get("tips", [])}
    body = ("<div class=card style='text-align:center'><div id=kind class=muted></div><div id=clock "
            "style='font:600 4rem ui-monospace,monospace'></div><div id=task></div><div id=prompt class=muted></div>"
            "</div><button class=primary id=go></button><button id=reset></button><div class=card><ul id=tips>"
            "</ul></div>")
    script = """
const $=id=>document.getElementById(id);let n=0,left=DATA.intervals[0].minutes*60,timer=null;
$('task').textContent=DATA.task;$('go').textContent=L.start;$('reset').textContent=L.reset;
$('tips').innerHTML=DATA.tips.map(t=>'<li>'+t.replace(/[<>&]/g,'')+'</li>').join('');
function beep(){try{const a=new AudioContext(),o=a.createOscillator();o.connect(a.destination);o.frequency.value=660;
o.start();o.stop(a.currentTime+0.4)}catch(e){}}
function draw(){const k=DATA.intervals[n]?DATA.intervals[n].kind:'focus';$('kind').textContent=(L[k]||k)+
' · '+(n+1)+'/'+DATA.intervals.length;const m=Math.floor(left/60),s=left%60;
$('clock').textContent=String(m).padStart(2,'0')+':'+String(s).padStart(2,'0');$('prompt').textContent=k==='focus'?'':L.recall}
function tick(){left--;if(left<0){beep();n++;if(n>=DATA.intervals.length){clearInterval(timer);timer=null;
$('clock').textContent='✓';return}left=DATA.intervals[n].minutes*60}draw()}
$('go').onclick=()=>{if(timer){clearInterval(timer);timer=null;$('go').textContent=L.start}
else{timer=setInterval(tick,1000);$('go').textContent=L.pause}};
$('reset').onclick=()=>{clearInterval(timer);timer=null;n=0;left=DATA.intervals[0].minutes*60;$('go').textContent=L.start;draw()};draw();
"""
    return _page(title, body, script, data, language)


def course_page(course: dict, language: str = "it") -> str:
    language = _lang(language)
    lab = LABELS[language]
    items = [lesson for module in course.get("modules", []) for lesson in module["lessons"]]
    done = sum(1 for lesson in items if lesson.get("done"))
    percent = round(100 * done / len(items)) if items else 0
    hours = round(sum(lesson.get("minutes", 0) for lesson in items) / 60, 1)
    parts = [f"<div class=card><p><b>{lab['goal']}:</b> {html.escape(course.get('goal', ''))}</p>"
             f"<p class=muted>{html.escape(course.get('start', ''))} → {html.escape(course.get('end', ''))} · "
             f"{course.get('sessions', '')} {lab['sessions']} · {hours} h</p>"
             f"<p class=muted>{lab['progress']}: {done} / {len(items)} ({percent} %)</p>"
             f"<div style='height:8px;border-radius:4px;background:var(--line)'><div style='height:8px;"
             f"border-radius:4px;width:{percent}%;background:var(--ok)'></div></div></div>"]
    toc = []
    for module in course.get("modules", []):
        toc.append(f"<li><b>{html.escape(module['title'])}</b><ol>" + "".join(
            f"<li><a href='#l{html.escape(str(l['id']))}'>{html.escape(l['title'])}</a>"
            f"{' ✓' if l.get('done') else ''}</li>" for l in module["lessons"]) + "</ol></li>")
        for lesson in module["lessons"]:
            block = [f"<div class=card id='l{html.escape(str(lesson['id']))}'><h2>{html.escape(lesson['title'])}</h2>",
                     f"<p class=muted>{html.escape(module['title'])} · {lesson.get('minutes', '')} min"
                     f"{' · ' + html.escape(lesson['date']) if lesson.get('date') else ''}</p>"]
            if lesson.get("objectives"):
                block.append(f"<p><b>{lab['objectives']}</b></p><ul>" + "".join(
                    f"<li>{html.escape(o)}</li>" for o in lesson["objectives"]) + "</ul>")
            if lesson.get("notes"):
                block.append("<div>" + "".join(f"<p>{html.escape(p)}</p>" for p in str(lesson["notes"]).split("\n\n"))
                             + "</div>")
            if lesson.get("materials"):
                block.append(f"<p><b>{lab['materials']}</b></p><ul>" + "".join(
                    f"<li><a href='{html.escape(m.get('url', ''), quote=True)}'>{html.escape(m.get('title', ''))}</a>"
                    f" <span class=muted>{html.escape(m.get('source', ''))}"
                    f"{' · ' + html.escape(m['licence']) if m.get('licence') else ''}</span></li>"
                    for m in lesson["materials"] if str(m.get("url", "")).startswith(("http://", "https://", "file:")))
                    + "</ul>")
            block.append("</div>")
            parts.append("".join(block))
    reviews = "".join(f"<li>{html.escape(r['date'])} · {html.escape(r['module'])} ({r['minutes']} min)</li>"
                      for r in course.get("reviews", []))
    calendar = f"<div class=card><b>{lab['reviews']}</b><ul>{reviews}</ul></div>" if reviews else ""
    body = parts[0] + f"<div class=card><b>{lab['lessons']}</b><ol>{''.join(toc)}</ol></div>" + "".join(parts[1:]) \
        + calendar
    return _page(course.get("title", "Course"), body, "", {}, language)
