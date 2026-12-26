"""Tiny browser verification in disposable stand: fake by default, explicitly authorized Gemini only.

Never reads the credential file itself. The normal web-only startup helper loads the configured
provider inside the already-started browser process's parent. No Telegram, PMS, real clients,
bookings, traces, or provider response bodies are collected. A second independent HTTP guard
bounds actual POST attempts and refuses additional providers, redirects, and forbidden status codes.
"""
from contextlib import contextmanager
import argparse
from datetime import datetime, timezone, timedelta
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import secrets
import threading
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit
from unittest.mock import patch

import stand
from tools import local

HOST="generativelanguage.googleapis.com"
TARGET=re.compile(r"/v1beta/models/(gemini-[a-z0-9.-]{1,60}):generateContent\Z")
STOP={400,401,403,404,429,402}
PROMPTS=[
    ("ru","Здравствуйте, хочу номер на двоих"),
    ("en","Hello, I would like a room for two adults."),
    ("ky","Саламатсызбы, эки чоң кишиге бөлмө керек."),
]
# Above are the only model prompts this harness can send; no arbitrary file or terminal input.

class WireBoundary:
    """Counts actual outbound request attempts, not application-level turns.
    No secrets, body, headers, URL queries, or exception text retained."""
    def __init__(self,cap):
        if type(cap) is not int or not 0<=cap<=7:raise ValueError("cap")
        self.cap=cap;self.records=[];self.stop=None;self.denied=0;self._lock=threading.Lock()
        self._active={}
    @property
    def remaining(self):
        return max(0,self.cap-len(self.records)) if not self.stop else 0
    def begin(self,conn,method,path):
        target=TARGET.fullmatch(path) if type(path) is str else None
        with self._lock:
            if self.stop or len(self.records)>=self.cap or conn.host!=HOST or getattr(conn,"port",443)!=443 or method!="POST" or not target:
                self.denied+=1
                raise RuntimeError("wire_boundary_denied")
            record={"attempt":len(self.records)+1,"model":target.group(1),"status":"request_attempt","seconds":None}
            self.records.append(record);self._active[id(conn)]=(record,monotonic())
    def end(self,conn,status):
        with self._lock:
            item=self._active.pop(id(conn),None)
            if item:
                row,started=item; row["seconds"]=round(monotonic()-started,3)
                row["status"]=status
                if status in STOP or type(status) is int and 300<=status<400:
                    self.stop=status
    @contextmanager
    def guard(self):
        original_request=HTTPSConnection.request; original_response=HTTPSConnection.getresponse
        boundary=self
        def req(conn,method,path,*args,**kwargs):
            boundary.begin(conn,method,path)
            try:return original_request(conn,method,path,*args,**kwargs)
            except Exception:
                boundary.end(conn,"transport_error"); raise
        def response(conn,*args,**kw):
            try:
                r=original_response(conn,*args,**kw)
                boundary.end(conn,r.status)
                return r
            except Exception:
                boundary.end(conn,"response_error"); raise
        with patch.object(HTTPSConnection,"request",req), patch.object(HTTPSConnection,"getresponse",response):
            yield self


def executable():
    base=Path(os.environ["LOCALAPPDATA"])/"ms-playwright"
    exe=next(base.glob("chromium_headless_shell-*/*/chrome-headless-shell.exe"),None)
    if exe is None:raise RuntimeError("existing_chromium_not_found")
    return str(exe)

def visitor(browser,base,lang):
    ctx=browser.new_context(viewport={"width":1280,"height":850},locale={"ru":"ru-RU","en":"en-US","ky":"ky-KG"}[lang])
    # Never visit public links or make browser-initiated external calls. Only the server's
    # explicit authenticated provider adapter can contact its approved endpoint.
    ctx.route("**/*",lambda route:route.continue_() if route.request.url.startswith(base+"/") else route.abort())
    p=ctx.new_page()
    p.set_default_timeout(10000)
    p.goto(base+"/part1/chat.html?org=nomad-lab&profile=hotel")
    p.locator("#wc-text").wait_for(state="visible",timeout=20000)
    # Locale selection will be exercised only via the actual control if present. Browser locale
    # is always set; model turns also use visibly distinct language text.
    return ctx,p

def message(p,text):
    inp=p.locator("#wc-text")
    inp.fill(text)
    def is_send(resp):
        if resp.request.method!="POST" or not re.search(r"/api/nomad-lab/chats/[^/?]+$",resp.url):return False
        try:return resp.request.post_data_json.get("action")=="message"
        except Exception:return False
    begin=monotonic()
    with p.expect_response(is_send,timeout=90000) as result:
        p.locator("#wc-send").click()
    resp=result.value
    if resp.status!=200:return {"web_status":resp.status,"seconds":round(monotonic()-begin,3)}
    actual=resp.json()
    inp.wait_for(state="visible")
    # Do not copy API chat IDs, provider diagnostics, token or raw response. This is
    # the rendered application's synthetic reply, at most 450 characters.
    reply=actual.get("reply","")
    # Suppress suspicious credential-shaped content before any report.
    if type(reply) is not str or re.search(r"(?i)(AIza[\w-]{20,}|sk-[\w-]{16,}|api.?key|authorization|bearer\s)",reply):
        reply="[suppressed]"
    return {"web_status":200,"seconds":round(monotonic()-begin,3),"mode":actual.get("mode"),
           "reply":reply[:450],"availability":(actual.get("availability") or {}).get("decision")}

def start_web_only(port,cap):
    # Playwright sync has an event loop on its thread. Django ORM bootstrap runs
    # on a fresh synchronous thread, preserving the browser-before-secret boundary.
    from django.db import connections
    import stand_channels
    result={}
    def setup():
        try:
            result["stop"]=stand_channels.start_manual(stand.HERE/".env.stand",port,
                                       web_only=True,max_model_requests=cap)
        except Exception:
            result["failed"]=True
        finally:
            connections.close_all()
    worker=threading.Thread(target=setup,name="web-only-start")
    worker.start();worker.join()
    if "stop" not in result:raise RuntimeError("web_only_startup_failed")
    return result["stop"]

def run(live,cap,langs):
    from django.db import connections
    from playwright.sync_api import sync_playwright
    from verify_p6 import ModelOnly
    import stand_channels
    # The local fixture creator strips inherited AXON_* secrets; no settings file is
    # loaded in this function outside explicit live branch below.
    boundary=WireBoundary(cap if live else 0)
    cases=[];interrupted=None
    if live:os.environ["LAB_WEB_ONLY"]="1"
    with local.cluster(local.WIN_BIN) as owner:
        app=stand.initialize(owner,secrets.token_hex(12))
        from axon.models import Organization
        main=Organization.objects.get(slug="nomad-lab")
        with stand.browser_server(app) as http:
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            base=f"http://127.0.0.1:{http.server_port}"
            try:
                # Launch Chromium BEFORE loading provider credentials into the host process.
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=executable(),headless=True)
                    try:
                        with boundary.guard():
                            if live:
                                stop=start_web_only(http.server_port,cap)
                                if stand_channels.TRACE.get("on") or stand_channels.MODEL_RUNTIME.get("provider")!="gemini":
                                    stop()
                                    raise RuntimeError("web_only_gemini_configuration_required")
                            else:
                                fake=ModelOnly(main.pk);fake.__enter__();stop=lambda:fake.__exit__(None,None,None)
                            try:
                                for lang,text in PROMPTS:
                                    if lang not in langs:continue
                                    if live and boundary.remaining<=0:break
                                    ctx=None;before=len(boundary.records)
                                    try:
                                        ctx,p=visitor(browser,base,lang)
                                        result=message(p,text)
                                        result.update(locale=lang,case="opening",outbound_attempts=len(boundary.records)-before)
                                        cases.append(result)
                                    except Exception as exc:
                                        interrupted=type(exc).__name__
                                        cases.append({"locale":lang,"case":"opening","web_status":None,
                                                      "error_type":interrupted,"outbound_attempts":len(boundary.records)-before})
                                        break
                                    finally:
                                        if ctx:ctx.close()
                            finally:stop()
                    finally:browser.close()
            finally:
                http.shutdown();thread.join(timeout=10);connections.close_all()
    return {"schema":1,"mode":"authorized_live_gemini_only" if live else "mock_no_api","checked_at":datetime.now(timezone.utc).isoformat(),
            "attempt_cap":cap if live else 0,"attempt_count":len(boundary.records),"wire":boundary.records,
            "stop_status":boundary.stop,"blocked_attempts":boundary.denied,"cases":cases,"interrupted":interrupted,
            "note":"No estimated cost, no raw provider response, no real guest records or booking."}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true")
    p.add_argument("--confirm-authorized",action="store_true",help="Explicit user authorization and allocated request budget")
    p.add_argument("--max-attempts",type=int,default=0,choices=range(0,8))
    p.add_argument("--languages",nargs="+",choices=("ru","en","ky"),default=["ru","en","ky"])
    p.add_argument("--output",type=Path)
    opts=p.parse_args()
    if opts.live and (not opts.confirm_authorized or opts.max_attempts<=0):p.error("Live run needs explicit authorization and finite cap")
    if not opts.live and opts.max_attempts:p.error("Mock run must use cap zero")
    if opts.output and opts.output.exists():p.error("Use a new report path")
    try:
        report=run(opts.live,opts.max_attempts,set(opts.languages))
    except Exception as exc:
        print("Smoke interrupted:",type(exc).__name__) # no tracebacks with provider data
        raise SystemExit(1) from None
    if opts.output:opts.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n","utf-8")
    print(json.dumps(report,ensure_ascii=False))
    ok=bool(report["cases"]) and all(c["web_status"]==200 for c in report["cases"])
    if opts.live:ok=ok and report["attempt_count"]>0 and not report["stop_status"]
    else:ok=ok and report["attempt_count"]==0
    return 0 if ok else 1
if __name__=="__main__":raise SystemExit(main())
