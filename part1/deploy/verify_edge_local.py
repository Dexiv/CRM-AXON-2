"""Isolated real nginx/TLS acceptance using a previously cached official image.

No pull, production settings, certificates, credentials, or existing containers.
The checked template is rendered by the official entrypoint, changing only its
upstream to a local nginx echo fixture. This verifies edge policy, not an app or
full Compose deployment. Run: python -B part1/deploy/verify_edge_local.py
"""
import contextlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
DOMAIN = "axon-edge.test"
IMAGE = "nginx@sha256:0dcc88822d45581e65ae329f8be769762bf628d3b2bb7d2a077d4aa5c98b30e3"
DIGEST = IMAGE.split("@",1)[1]
LABEL = "org.axon.edge-test"
CACHE = "public, max-age=2592000, immutable"


def command(*args, check=True, timeout=40):
    return subprocess.run(list(args),check=check,timeout=timeout,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,text=True,encoding="utf-8",errors="replace")


def docker(*args, **kwargs):
    return command("docker",*args,**kwargs)


def openssl_path():
    p=shutil.which("openssl")
    if p:return p
    for path in (Path(os.environ.get("ProgramFiles","C:/Program Files"))/"Git/mingw64/bin/openssl.exe",
                 Path(os.environ.get("ProgramFiles","C:/Program Files"))/"Git/usr/bin/openssl.exe"):
        if path.is_file():return str(path)
    raise RuntimeError("OpenSSL not available; no certificate created")


def mount(path, target):
    if "," in str(path):raise ValueError("Temporary mount path contains a comma")
    return ["--mount",f"type=bind,src={path.resolve()},dst={target},readonly"]


def port_of(cid, port):
    result=docker("port",cid,f"{port}/tcp").stdout.strip()
    match=re.fullmatch(r"127\.0\.0\.1:(\d+)",result)
    if not match:raise AssertionError("Test container was not bound exclusively to the loopback interface")
    return int(match.group(1))


class BoundHTTPS(http.client.HTTPSConnection):
    def connect(self):
        sock=socket.create_connection(("127.0.0.1",self.port),self.timeout)
        self.sock=self._context.wrap_socket(sock,server_hostname=self.host)


def request(port,path,method="GET",body=None,headers=None,ctx=None,sni=DOMAIN,plain=False):
    extra={"Host":DOMAIN,**(headers or {})}
    connection=http.client.HTTPConnection("127.0.0.1",port,timeout=4) if plain else BoundHTTPS(sni,port,context=ctx,timeout=4)
    try:
        connection.request(method,path,body=body,headers=extra)
        resp=connection.getresponse()
        data=resp.read()
        return resp.status,{k.lower():v for k,v in resp.getheaders()},data
    finally:connection.close()


def secured(headers):
    assert headers.get("strict-transport-security")=="max-age=31536000", "HSTS missing"
    assert headers.get("x-content-type-options")=="nosniff", "nosniff missing"
    assert headers.get("x-frame-options")=="DENY", "frame protection missing"
    assert headers.get("referrer-policy")=="same-origin", "referrer policy missing"
    policy=headers.get("content-security-policy","")
    assert "default-src 'self'" in policy and "script-src 'self';" in policy and "frame-ancestors 'none'" in policy and "form-action 'self'" in policy
    assert re.fullmatch(r"[0-9a-f]{32}",headers.get("x-request-id","")), "request correlation missing"


def main():
    # The test deliberately refuses to fetch an image or operate on a deployment.
    observed=docker("image","inspect",IMAGE,"--format","{{.Id}}",check=False)
    if observed.returncode or observed.stdout.strip()!=DIGEST:
        raise SystemExit("Cached exact official nginx image unavailable. No pull attempted.")
    token=uuid4().hex
    cid=None
    with tempfile.TemporaryDirectory(prefix="axon-edge-probe-") as tmp:
        root=Path(tmp);certs=root/"certs";certs.mkdir();assets=root/"assets";assets.mkdir()
        acme=root/"acme";(acme/".well-known/acme-challenge").mkdir(parents=True)
        (acme/".well-known/acme-challenge/probe").write_text("fixture challenge",encoding="utf-8")
        cert=certs/"fullchain.pem";key=certs/"privkey.pem"
        command(openssl_path(),"req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                "-subj",f"/CN={DOMAIN}","-addext",f"subjectAltName=DNS:{DOMAIN}",
                "-keyout",str(key),"-out",str(cert))
        original=(HERE/"nginx/axon.conf.template").read_text(encoding="utf-8")
        assert original.count("server app:8000;")==1
        template=root/"axon.conf.template"
        template.write_text(original.replace("server app:8000;","server 127.0.0.1:18000;"),encoding="utf-8")
        empty=root/"default.conf";empty.write_text("# No default welcome page, like proxy image.\n",encoding="utf-8")
        stub=root/"echo.conf"
        stub.write_text("""server {
 access_log off;
 listen 127.0.0.1:18000;
 location / {
  default_type application/json;
  return 200 '{"host":"$http_host","proto":"$http_x_forwarded_proto","xff":"$http_x_forwarded_for","real":"$http_x_real_ip","forwarded":"$http_forwarded","fhost":"$http_x_forwarded_host","fport":"$http_x_forwarded_port","rid":"$http_x_request_id"}';
 }
}
""",encoding="utf-8")
        (assets/"probe-fakehash.js").write_text("export const test=1;\n",encoding="utf-8")
        common=["run","--rm","--pull=never","--label",f"{LABEL}={token}","-e",f"AXON_DOMAIN={DOMAIN}","-e","NGINX_ENVSUBST_FILTER=^AXON_DOMAIN$",
                *mount(template,"/etc/nginx/templates/axon.conf.template"),
                *mount(empty,"/etc/nginx/conf.d/default.conf"),
                *mount(stub,"/etc/nginx/conf.d/echo.conf"),
                *mount(certs,"/etc/nginx/certs"),*mount(assets,"/usr/share/nginx/axon/assets"),
                *mount(acme,"/var/www/certbot")]
        validated=docker(*common,IMAGE,"nginx","-t",check=False)
        if validated.returncode:
            raise AssertionError("nginx -t failed: "+validated.stderr[-1800:])
        assert "test is successful" in validated.stderr,validated.stderr
        print(f"nginx -t PASS, image {DIGEST}")
        try:
            launched=docker(*common,"-d","--name","axon-edge-probe-"+token[:12],
                            "-p","127.0.0.1::80","-p","127.0.0.1::443",IMAGE)
            cid=launched.stdout.strip()
            assert re.fullmatch(r"[0-9a-f]{64}",cid)
            http_port,https=port_of(cid,80),port_of(cid,443)
            ctx=ssl.create_default_context(cafile=str(cert))
            # Verified trust and certificate name for this disposable endpoint; no insecure normal request.
            for i in range(30):
                try:
                    status,headers,raw=request(https,"/api/edge-probe",ctx=ctx)
                    if status==200:break
                except (OSError,http.client.HTTPException):time.sleep(.1)
            else:raise AssertionError("Loopback TLS proxy did not start")
            secured(headers)
            echo=json.loads(raw)
            assert echo["host"]==DOMAIN and echo["proto"]=="https" and echo["real"]==echo["xff"] and echo["rid"]==headers["x-request-id"]
            status,h,raw=request(https,"/api/edge-probe?q=axon-private-marker-"+token,ctx=ctx,
                headers={"X-Forwarded-For":"198.51.100.7","X-Real-IP":"198.51.100.8","X-Forwarded-Proto":"http","Forwarded":"for=evil","X-Forwarded-Host":"evil.test","X-Forwarded-Port":"9999","X-Request-ID":"caller-id"})
            secured(h);e=json.loads(raw)
            assert status==200 and e["host"]==DOMAIN and e["proto"]=="https"
            assert e["real"]==e["xff"] and e["real"] not in ("198.51.100.7","198.51.100.8")
            assert e["forwarded"]==e["fhost"]==e["fport"]=="" and e["rid"]==h["x-request-id"]!="caller-id"
            st,h,_=request(http_port,"/part1/?x=1",plain=True)
            assert st==308 and h["location"]==f"https://{DOMAIN}/part1/?x=1"
            assert request(http_port,"/",plain=True,headers={"Host":"evil.test"})[0]==421
            assert request(https,"/",ctx=ctx,headers={"Host":"evil.test"})[0]==421
            negative=ssl._create_unverified_context()  # only assert unknown SNI handshake rejection
            try:request(https,"/",ctx=negative,sni="unknown-edge.test")
            except ssl.SSLError:pass
            else:raise AssertionError("Unknown TLS SNI did not fail the handshake")
            st,h,v=request(http_port,"/.well-known/acme-challenge/probe",plain=True)
            assert st==200 and v==b"fixture challenge"
            assert request(http_port,"/.well-known/acme-challenge/missing",plain=True)[0]==404

            st,h,v=request(https,"/part1/assets/probe-fakehash.js",ctx=ctx)
            assert st==200 and h.get("cache-control")==CACHE and b"export" in v;secured(h)
            st,h,_=request(https,"/part1/assets/missing.js",ctx=ctx)
            assert st==404 and h.get("cache-control")!=CACHE;secured(h)
            for route in ("/_health","/_health/live","/_health/ready"):
                st,h,_=request(https,route,ctx=ctx);assert st==404;secured(h)
            st,h,_=request(https,"/api/demo/part1/availability/ask",method="POST",body=b"x"*9000,ctx=ctx)
            assert st==413;secured(h)

            # Synthetic upstream receives no real user requests. One source, bounded rate tests.
            login=[request(https,"/api/login?q=axon-rate-marker-"+token,method="POST",body=b"{}",ctx=ctx) for _ in range(8)]
            assert 200 in [x[0] for x in login] and 429 in [x[0] for x in login]
            for code,h,_ in login:
                assert code in (200,429);secured(h)
            poll=[request(https,"/api/demo/chats/test",ctx=ctx)[0] for _ in range(14)]
            assert set(poll)=={200},poll
            writes=[request(https,"/api/demo/chats/test?q=axon-rate-marker-"+token,method="POST",body=b"{}",ctx=ctx)[0] for _ in range(15)]
            assert 200 in writes and 429 in writes and set(writes)<={200,429},writes
            record=docker("logs",cid);logs=record.stdout+record.stderr
            assert "axon-private-marker-"+token not in logs,"query text leaked into access log"
            assert "axon-rate-marker-"+token not in logs,"rate-limit query marker leaked into normal logs"
            assert e["rid"] in logs,"request id not correlated"
            print("PASS: certificate-valid loopback HTTPS, canonical HTTP redirect, bad Host/SNI rejected, optional ACME fixture, fixed proxy headers, consistent HSTS/CSP/nosniff/frame/referrer + immutable assets, hidden probes, body limit 413, login/chat 429, GET polling not throttled, no query in access log.")
            print("Local nginx echo upstream only; this is not a production app/Compose/TLS deployment.")
        finally:
            if cid and re.fullmatch(r"[0-9a-f]{64}",cid):
                inspected=docker("inspect",cid,"--format",f"{{{{.Id}}}} {{{{index .Config.Labels \"{LABEL}\"}}}}",check=False)
                if inspected.returncode==0 and inspected.stdout.strip()==f"{cid} {token}":
                    docker("stop","--time","3",cid,check=False,timeout=15)
                    # --rm removes our probe; never stop or prune any other container.
                elif inspected.returncode==0:
                    raise AssertionError("Refused to stop container: ownership label did not match")


if __name__=="__main__":
    main()

