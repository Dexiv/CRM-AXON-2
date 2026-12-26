"""One real loopback nginx -> production Django/PG smoke on Docker Desktop.

Requires the same already-cached official nginx image as verify_edge_local.py;
does not build/pull, expose a public bind, read a real env file, send a model
message, connect a real provider, or change any deployment. Windows Docker
Desktop must resolve host.docker.internal to the host's loopback services.
Run from part1 with its pinned Python dependencies (uv ... python -B deploy/verify_proxy_app.py).
"""
import contextlib
from datetime import date,timedelta
import http.cookies
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
from threading import Thread
import time
from urllib.parse import urlencode
from uuid import uuid4

HERE=Path(__file__).resolve().parent
PART1=HERE.parent
ROOT=PART1.parent
sys.path[:0]=[str(ROOT),str(PART1),str(HERE)]
from verify_edge_local import DOMAIN,IMAGE,DIGEST,BoundHTTPS,command,docker,mount,openssl_path,secured,port_of,request
from tools import local
from verify_snapshot_deployment import production

LABEL="org.axon.proxy-app-test"
A="/api/edge-smoke-a"
B="/api/edge-smoke-b"


class Session:
    def __init__(self,port,ctx):
        self.port=port;self.ctx=ctx;self.jar={};self.flags={};self.csrf=None
        self.origin=f"https://{DOMAIN}:{port}"
        status,h,data=self.call("/api/csrf")
        assert status==200 and "no-store" in h.get("cache-control","")
        self.csrf=data["csrf"]
        self.cookie_secure("axon_part1_csrf")
    def call(self,path,body=None,origin=None,csrf=True,headers=None):
        hs={"Host":DOMAIN,"Accept":"application/json",**(headers or {})}
        if self.jar:hs["Cookie"]="; ".join(f"{k}={v}" for k,v in self.jar.items())
        data=None
        if body is not None:
            hs.update({"Content-Type":"application/json","Origin":origin or self.origin})
            if csrf and self.csrf:hs["X-CSRFToken"]=self.csrf
            data=json.dumps(body).encode("utf-8")
        c=BoundHTTPS(DOMAIN,self.port,context=self.ctx,timeout=8)
        try:
            c.request("GET" if body is None else "POST",path,body=data,headers=hs)
            response=c.getresponse()
            for k,v in response.getheaders():
                if k.lower()=="set-cookie":
                    parsed=http.cookies.SimpleCookie();parsed.load(v)
                    for name,item in parsed.items():
                        if item["max-age"]=="0":self.jar.pop(name,None)
                        else:self.jar[name]=item.value;self.flags[name]=item
            raw=response.read()
            out={k.lower():v for k,v in response.getheaders()}
            secured(out)
            try:value=json.loads(raw)
            except (ValueError,UnicodeDecodeError):value=None
            return response.status,out,value
        finally:c.close()
    def cookie_secure(self,name):
        c=self.flags[name]
        assert c["secure"] and c["httponly"] and c["samesite"].lower()=="lax"
    def login(self,name,pin):
        status,h,body=self.call("/api/login",{"username":name,"password":pin})
        assert status==200 and body.get("csrf"),"synthetic login through TLS refused"
        assert "no-store" in h.get("cache-control","")
        self.csrf=body["csrf"]
        self.cookie_secure("axon_part1_session")
        self.cookie_secure("axon_part1_csrf")
        assert int(self.flags["axon_part1_session"]["max-age"])==43200


def check(port,ctx,pin,upstream_port):
    # Private readiness vs public refusal are tested against the actual application.
    assert request(upstream_port,"/_health/ready",plain=True,headers={"Host":DOMAIN,"X-Forwarded-Proto":"https"})[0]==200
    assert request(port,"/_health/ready",ctx=ctx)[0]==404
    admin=Session(port,ctx)
    # An incorrect origin or missing token cannot become a login. No real account here.
    assert admin.call("/api/login",{"username":"edge_admin","password":pin},origin="https://wrong-origin.invalid")[0]==403
    assert admin.call("/api/login",{"username":"edge_admin","password":pin},csrf=False)[0]==403
    admin.login("edge_admin",pin)
    assert admin.call(A+"/part1/me")[2]["role"]=="admin"
    assert admin.call(B+"/part1/me")[0]==403
    assert admin.call(A+"/part1/members")[0]==200
    a,b=[(date.today()+timedelta(days=n)).isoformat() for n in (2,4)]
    st,_,data=admin.call(A+"/part1/inventory?"+urlencode({"arrival":a,"departure":b,"guests":2}))
    assert st==200 and data["status"]=="unknown" and not data["can_manage"],"production source must remain unknown/unconfigured"
    staff=Session(port,ctx);staff.login("edge_staff",pin)
    assert staff.call(A+"/part1/me")[2]["role"]=="employee"
    assert staff.call(A+"/part1/members")[0]==403
    assert staff.call(A+"/part1/queue?profile=hotel&closed=all")[0]==200
    assert staff.call(B+"/part1/me")[0]==403
    guest=Session(port,ctx)
    assert guest.call(A+"/chats",{"profile":"hotel"})[0]==400
    status,_,opened=guest.call(A+"/chats",{"profile":"hotel","opening_key":secrets.token_hex(32)})
    assert status==200 and opened.get("token") and opened.get("case_id")
    path=A+"/chats/"+opened["id"]+"?case_id="+opened["case_id"]
    headers={"X-Chat-Token":opened["token"]}
    assert guest.call(path,headers=headers)[0]==200
    outsider=Session(port,ctx)
    assert outsider.call(path,headers=headers)[0]==403
    print("PASS: verified test certificate TLS to real production Django and PostgreSQL restricted runtime, internal readiness/public 404, exact Origin/CSRF, Secure HttpOnly Lax cookies / 12h staff, admin/employee/tenant barriers, unconfigured stock unknown, keyed guest opening and cross-browser token refusal. No guest/model message.")


def main():
    if os.name!="nt":raise SystemExit("This probe requires Windows Docker Desktop loopback forwarding.")
    if docker("image","inspect",IMAGE,"--format","{{.Id}}",check=False).stdout.strip()!=DIGEST:
        raise SystemExit("Cached exact nginx image unavailable; no pull attempted.")
    # Choose a free loopback-only high port; Docker bind refusal is harmless if a race occurs.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0));tls_port=sock.getsockname()[1]
    pin=secrets.token_hex(16)
    token=uuid4().hex
    cid=None
    with tempfile.TemporaryDirectory(prefix="axon-prod-proxy-") as tmp,local.cluster(local.WIN_BIN) as owner:
        root=Path(tmp);certs=root/"certs";certs.mkdir()
        cert=certs/"fullchain.pem";key=certs/"privkey.pem"
        command(openssl_path(),"req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj",f"/CN={DOMAIN}",
                "-addext",f"subjectAltName=DNS:{DOMAIN}","-keyout",str(key),"-out",str(cert))
        ctx=ssl.create_default_context(cafile=str(cert))
        # Use only synthetic configuration; no provider or .env files.
        def prod(env):
            d=production(env,root)
            d={k:v for k,v in d.items() if not k.startswith(("OPENROUTER_","TELEGRAM_","MODEL_TRACE"))}
            d.update(AXON_HOSTS=DOMAIN,AXON_CSRF_ORIGINS=f"https://{DOMAIN}:{tls_port}",AXON_INVENTORY_SNAPSHOT_DIR="")
            return d
        env=prod(owner)
        subprocess.run([sys.executable,"-B",str(ROOT/"manage.py"),"migrate","--noinput","--verbosity=0"],env=env,cwd=ROOT,check=True)
        for suffix,username,codes in (("a","edge_admin","hotel,sport"),("b","edge_other","hotel")):
            bootstrap=dict(env,BOOTSTRAP_ORG_SLUG="edge-smoke-"+suffix,BOOTSTRAP_ORG_NAME="Synthetic "+suffix,
                           BOOTSTRAP_ADMIN=username,BOOTSTRAP_ADMIN_PASSWORD=pin,BOOTSTRAP_PROFILES=codes)
            subprocess.run([sys.executable,"-B",str(HERE/"bootstrap_org.py")],env=bootstrap,cwd=ROOT,check=True)
        from provision_runtime import provision
        runtime_password=secrets.token_urlsafe(40);provision(owner,runtime_password)
        runtime=prod(dict(owner,AXON_USER="axon_runtime",AXON_PASSWORD=runtime_password))
        team=dict(runtime,AXON_OWNER_USER=owner["AXON_USER"],AXON_OWNER_PASSWORD=owner["AXON_PASSWORD"],TEAM_PASSWORD=pin)
        subprocess.run([sys.executable,"-B",str(PART1/"team_admin.py"),"--org","edge-smoke-a","invite","edge_staff","employee"],env=team,cwd=PART1,check=True)
        # Current process gets only the restricted production runtime and test environment.
        for k in tuple(os.environ):
            if k.startswith(("AXON_","DJANGO_","LAB_","OPENAI_","GOOGLE_","GEMINI_","TELEGRAM_","OPENROUTER_")):del os.environ[k]
        os.environ.update(runtime)
        import ops
        assert not ops.report(owner)["findings"];ops.check_runtime(runtime)
        from django.core.wsgi import get_wsgi_application
        from django.db import connections
        from stand import browser_server
        app=get_wsgi_application()
        try:
            with browser_server(app) as server:
                thread=Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    upstream=server.server_port
                    template=root/"axon.conf.template"
                    source=(HERE/"nginx/axon.conf.template").read_text(encoding="utf-8")
                    assert source.count("server app:8000;")==1
                    template.write_text(source.replace("server app:8000;",f"server host.docker.internal:{upstream};"),encoding="utf-8")
                    empty=root/"default.conf";empty.write_text("# No default welcome page.\n",encoding="utf-8")
                    common=["run","--rm","--pull=never","-d","--name","axon-prod-proxy-"+token[:12],
                            "--label",f"{LABEL}={token}","-p",f"127.0.0.1:{tls_port}:443",
                            "-e",f"AXON_DOMAIN={DOMAIN}","-e","NGINX_ENVSUBST_FILTER=^AXON_DOMAIN$",
                            *mount(template,"/etc/nginx/templates/axon.conf.template"),
                            *mount(empty,"/etc/nginx/conf.d/default.conf"),
                            *mount(certs,"/etc/nginx/certs"),IMAGE]
                    cid=docker(*common,timeout=30).stdout.strip()
                    assert re.fullmatch(r"[0-9a-f]{64}",cid) and port_of(cid,443)==tls_port
                    for _ in range(30):
                        try:
                            if request(tls_port,"/api/csrf",ctx=ctx)[0]==200:break
                        except OSError:pass
                        time.sleep(.1)
                    else:raise AssertionError("TLS proxy could not reach production app over loopback")
                    check(tls_port,ctx,pin,upstream)
                finally:
                    if cid and re.fullmatch(r"[0-9a-f]{64}",cid):
                        inspected=docker("inspect",cid,"--format",f"{{{{.Id}}}} {{{{index .Config.Labels \"{LABEL}\"}}}}",check=False)
                        if inspected.returncode==0 and inspected.stdout.strip()==f"{cid} {token}":
                            docker("stop","--time","3",cid,check=False,timeout=15)
                        elif inspected.returncode==0:raise AssertionError("Refused to stop mismatched container")
                    server.shutdown();thread.join()
        finally:connections.close_all()


if __name__=="__main__":main()

