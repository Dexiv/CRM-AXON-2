"""Validate deployment Compose wiring with disposable dummy inputs; no containers or real env files.

Run: python -B part1/deploy/verify_compose_config.py
Docker Compose CLI required; the daemon and base images are not needed.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
DUMMY_MODEL="synthetic_model_key_not_a_real_credential"
DUMMY_RUNTIME="synthetic_runtime_not_a_real_credential"
DUMMY_OWNER="synthetic_owner_not_a_real_credential"


def clean_environment():
    # No project .env, channel files or AXON/provider variables inherited from the user's shell.
    allowed={"PATH","PATHEXT","SYSTEMROOT","WINDIR","COMSPEC","USERPROFILE","HOME","APPDATA",
             "LOCALAPPDATA","TEMP","TMP","PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMDATA",
             "HOMEDRIVE","HOMEPATH","LANG","LC_ALL"}
    return {k:v for k,v in os.environ.items() if k.upper() in allowed}


def config(root, env, *files, fail=False):
    deploy=root/"part1/deploy"
    args=["docker","compose","--env-file",str(env),"--profile","channels"]
    for f in files:args.extend(["-f",str(deploy/f)])
    args.extend(["config","--format","json"])
    result=subprocess.run(args,env=clean_environment(),cwd=root,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,text=True,encoding="utf-8",errors="replace",timeout=45)
    if fail:
        assert result.returncode and "AXON_DOMAIN" in result.stderr,"required domain did not fail closed"
        return None
    if result.returncode:raise AssertionError("Dummy Compose validation failed (no real configuration inspected).")
    return json.loads(result.stdout)


def verify(data):
    services=data["services"]
    assert set(services)=={"db","migrate","app","channel-worker","delivery-worker","recovery","proxy"}
    assert not services["db"].get("ports") and not services["app"].get("ports")
    assert {int(p["target"]) for p in services["proxy"]["ports"]}=={80,443}
    assert data["networks"]["data"]["internal"] is True
    net=lambda n:set(services[n]["networks"])
    assert net("db")==net("migrate")==net("recovery")=={"data"}
    assert net("app")=={"edge","data"} and net("proxy")=={"edge"}
    assert net("channel-worker")==net("delivery-worker")=={"data","egress"}
    assert services["migrate"]["depends_on"]["db"]["condition"]=="service_healthy"
    assert services["app"]["depends_on"]["migrate"]["condition"]=="service_completed_successfully"
    assert services["proxy"]["depends_on"]["app"]["condition"]=="service_healthy"
    for name,s in services.items():
        assert s["logging"]["driver"]=="local" and s["logging"]["options"]=={"max-size":"10m","max-file":"5"},name
        if name not in {"db","proxy"}:
            assert s["init"] is True and s["environment"]["AXON_PASSWORD"]==DUMMY_RUNTIME
        if name not in {"db","migrate"}:
            assert "AXON_OWNER_PASSWORD" not in s.get("environment",{}) and "BOOTSTRAP_ADMIN_PASSWORD" not in s.get("environment",{}),name
        if name not in {"app","channel-worker","delivery-worker"}:
            assert "AXON_OPENAI_API_KEY" not in s.get("environment",{}),name
    for name in ("app","channel-worker","delivery-worker"):
        assert services[name]["environment"]["AXON_OPENAI_API_KEY"]==DUMMY_MODEL
    assert services["migrate"]["environment"]["AXON_OWNER_PASSWORD"]==DUMMY_OWNER
    assert services["migrate"]["restart"]=="no"
    assert "_health/ready" in " ".join(services["app"]["healthcheck"]["test"])


def main():
    with tempfile.TemporaryDirectory(prefix="axon-compose-check-") as tmp:
        root=Path(tmp); deploy=root/"part1/deploy"; deploy.mkdir(parents=True)
        for f in ("docker-compose.yml","compose.inventory-readonly.yml","compose.acme-webroot.yml"):
            shutil.copy2(HERE/f,deploy/f)
        (root/"pms").mkdir();(root/"acme").mkdir()
        env=deploy/"synthetic.env"
        vals={"AXON_DOMAIN":"axon.example.invalid","AXON_SECRET_KEY":"a"*60,
              "AXON_RUNTIME_PASSWORD":DUMMY_RUNTIME,"AXON_OWNER_PASSWORD":DUMMY_OWNER,
              "AXON_ORG_SLUG":"synthetic-org","AXON_OPENAI_API_KEY":DUMMY_MODEL,
              "AXON_OPENAI_MODEL":"synthetic-model","AXON_MODEL_ORGS":"",
              "AXON_PMS_EXPORT_DIR":(root/"pms").as_posix(),"AXON_ACME_WEBROOT":(root/"acme").as_posix()}
        env.write_text("".join(f"{k}={v}\n" for k,v in vals.items()),encoding="utf-8")
        data=config(root,env,"docker-compose.yml");verify(data)
        overlay=config(root,env,"docker-compose.yml","compose.inventory-readonly.yml","compose.acme-webroot.yml")
        verify(overlay)
        for n in ("app","channel-worker","delivery-worker"):
            s=overlay["services"][n];matches=[v for v in s["volumes"] if v["target"]=="/run/axon/inventory"]
            assert len(matches)==1 and matches[0]["read_only"] and matches[0]["bind"].get("create_host_path",False) is False
            assert s["environment"]["AXON_INVENTORY_SNAPSHOT_DIR"]=="/run/axon/inventory"
        acme=[v for v in overlay["services"]["proxy"]["volumes"] if v["target"]=="/var/www/certbot"]
        assert len(acme)==1 and acme[0]["read_only"] and acme[0]["bind"].get("create_host_path",False) is False
        env.write_text("".join(f"{k}={v}\n" for k,v in vals.items() if k!="AXON_DOMAIN"),encoding="utf-8")
        config(root,env,"docker-compose.yml",fail=True)
    print("PASS: dummy Compose validation; required variables; only proxy ports; edge/data/egress isolation; dependency health; per-service credential scope; rotation; read-only PMS/ACME overlays. No containers or real env files.")


if __name__=="__main__":
    main()

