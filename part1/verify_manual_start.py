"""Verify that the actual Windows entry scripts start the right guest mode.

The browser starts before configuration. No message is sent and no real
provider/external channel is called. --synthetic uses both actual entry scripts in a secret-free copy with hard transport guard. --confirm-existing-key only permits
Start.cmd to load the existing server-side Gemini configuration. Generated
demo PINs stay in memory and are never printed or written to a report.
"""
import argparse
from pathlib import Path
import os
import queue
import re
import signal
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect
from release_gate import synthetic_environment, synthetic_path, candidate_paths

HERE=Path(__file__).resolve().parent
ENTRY={"demo":"Start-Demo.cmd","web":"Start.cmd"}
URL=re.compile(r"^Open (http://127\.0\.0\.1:\d+/part1/)$")
PIN=re.compile(r"^Demo password for this run: ([a-zA-Z0-9]+)$")


def child_env():
    return synthetic_environment(os.environ)


def synthetic_checkout(destination):
    """Same-device source/assets, no Git history, no .env, no data or trace files.

    The *copied* stand adapter installs a hard external-transport guard before
    Start.cmd loads its synthetic credential. Original checkout stays untouched.
    """
    repo = HERE.parent.resolve()
    _, names = candidate_paths(repo, child_env())
    destination = Path(destination).resolve()
    for name in sorted(set(names)):
        if not synthetic_path(name):
            continue
        source = repo / name
        if not source.is_file():
            continue  # a tracked path removed by the current working tree
        if source.is_symlink() or not source.resolve().is_relative_to(repo):
            raise RuntimeError("Refusing external symlink in synthetic entry copy")
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    part = destination / "part1"
    for required in ("dist/index.html", "Start.cmd", "Start-Demo.cmd", "stand_channels.py"):
        if not (part / required).is_file():
            raise RuntimeError("Missing source or built asset in synthetic entry copy")
    env = part / ".env.stand"
    if env.exists():
        raise RuntimeError("Entry copy unexpectedly contains credentials")
    env.write_text("GEMINI_API_KEY=synthetic-release-only\n", encoding="utf-8")
    marker = part / ".qa-external-attempt"
    guard = """
# Synthetic release check *only*: original adapter and real credential were not copied/changed.
_release_make_gemini_post = make_gemini_post
def _deny_release_transport(*args, **kwargs):
    (Path(__file__).resolve().parent / ".qa-external-attempt").write_text("blocked", encoding="ascii")
    raise AssertionError("External transport blocked by synthetic entry check")
def make_gemini_post(model, *, exchange=None, budget=None):
    return _release_make_gemini_post(model, exchange=_deny_release_transport, budget=budget)
def make_openrouter_post(*args, **kwargs):
    return _deny_release_transport
def start_telegram(*args, **kwargs):
    return _deny_release_transport(*args, **kwargs)
"""
    with (part / "stand_channels.py").open("a", encoding="utf-8") as handle:
        handle.write("\n" + guard + "\n")
    return part, marker


def check(browser, mode, here=HERE):
    if os.name!="nt":raise RuntimeError("This test uses the Windows command entry.")
    proc=subprocess.Popen(["cmd.exe","/d","/c",ENTRY[mode],"--no-browser"],cwd=here,
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding="utf-8",errors="replace",
        env=child_env(),creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    lines=queue.Queue()
    def read():
        for line in proc.stdout:lines.put(line.strip())
        lines.put(None)
    reader=threading.Thread(target=read,daemon=True);reader.start()
    pin=url=None
    ctx=browser.new_context(viewport={"width":1366,"height":850},locale="ru-RU")
    # Never allow the browser to follow external links or use a non-loopback host.
    ctx.route("**/*",lambda route:route.continue_() if urlsplit(route.request.url).hostname=="127.0.0.1" else route.abort())
    try:
        until=time.monotonic()+100
        while (url is None or pin is None) and time.monotonic()<until:
            try:line=lines.get(timeout=0.5)
            except queue.Empty:continue
            if line is None:break
            if m:=URL.fullmatch(line):url=m[1]
            if m:=PIN.fullmatch(line):pin=m[1]
        if not url or not pin:raise RuntimeError("Stand did not expose its local browser URL and temporary password.")
        # Actual staff navigation, not a direct synthetic guest route.
        page=ctx.new_page()
        page.goto(url)
        page.locator("input[name=username]").fill("demo");page.locator("input[type=password]").fill(pin)
        page.get_by_role("button",name="Войти",exact=True).click()
        page.get_by_role("button",name="Диалоги",exact=True).click()
        link=page.get_by_role("link",name="Открыть веб-чат сайта",exact=True)
        expect(link).to_be_visible()
        destination=link.get_attribute("href");assert destination and "chat.html" in destination
        with ctx.expect_page() as opened:link.click()
        guest=opened.value
        # The app's server returns only capability metadata, never any key.
        base=url.split("/part1/")[0]
        info=guest.request.get(base+"/api/nomad-lab/part1/web-chat?profile=hotel&include=property").json()
        provider=info.get("provider");chatmode=info.get("chatMode")
        if mode=="demo":
            assert (provider,chatmode)==("offline","guide-only")
            expect(guest.get_by_role("heading",name="Справочная для гостей")).to_be_visible()
            expect(guest.get_by_role("button",name="Отправить сообщение")).to_have_count(0)
        else:
            assert (provider,chatmode,info.get("providerName"))==("configured","normal","gemini")
            expect(guest.get_by_role("heading",name="Онлайн-чат гостиницы")).to_be_visible()
            expect(guest.get_by_role("textbox",name="Сообщение",exact=True)).to_be_visible()
            expect(guest.get_by_role("button",name="Отправить сообщение")).to_be_visible()
        print("PASS",ENTRY[mode],mode,provider,"actual staff-to-guest page; no model turn.",flush=True)
    finally:
        ctx.close()
        if proc.poll() is None:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
            try:proc.wait(timeout=40)
            except subprocess.TimeoutExpired:
                # Do not forcibly kill a running database or leave it orphaned.
                raise RuntimeError("Stand did not stop on Ctrl+Break; inspect local run.") from None
        reader.join(timeout=2)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--confirm-existing-key",action="store_true")
    mode.add_argument("--synthetic",action="store_true",
                      help="Both actual Windows entry scripts in a secret-free copy; no external transport")
    args=p.parse_args()
    exe=next((Path(os.environ["LOCALAPPDATA"])/"ms-playwright").glob("chromium_headless_shell-*/*/chrome-headless-shell.exe"))
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(exe),env=child_env())
        try:
            if args.synthetic:
                with TemporaryDirectory(prefix="axon-release-entry-") as temp:
                    part, marker = synthetic_checkout(Path(temp) / "CRM-AXON-2")
                    check(browser, "demo", part)
                    check(browser, "web", part)
                    assert not marker.exists(), "Unexpected external transport attempt intercepted"
                    print("PASS both actual Windows entry scripts in secret-free copy; zero transport attempts.", flush=True)
            else:
                check(browser,"demo")
                if args.confirm_existing_key:check(browser,"web")
        finally:browser.close()

if __name__=="__main__":main()
