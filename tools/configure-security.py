"""Run on the deployment host; append private settings without displaying secrets."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

parser=argparse.ArgumentParser()
parser.add_argument("--project",type=Path,default=Path(__file__).resolve().parents[1])
args=parser.parse_args()
root=args.project.resolve()
if not (root/"compose.yaml").is_file():
    raise SystemExit("The target must be the Frontiers deployment directory")
path=root/".env"
existing=path.read_text(encoding="utf-8") if path.exists() else ""
keys={line.split("=",1)[0].strip(): line.split("=",1)[1].strip() for line in existing.splitlines() if "=" in line and not line.lstrip().startswith("#")}
# Caddy is a container, not a host service. Trust only its address on the shared network.
proxies=[]
try:
    project=keys.get("COMPOSE_PROJECT_NAME","frontiers")
    def containers(service):
        return subprocess.check_output(["docker","ps","-q","--filter","label=com.docker.compose.project="+project,"--filter","label=com.docker.compose.service="+service],cwd=root,text=True).strip().splitlines()
    def networks(container):
        return json.loads(subprocess.check_output(["docker","inspect",container],text=True))[0]["NetworkSettings"]["Networks"]
    apps=containers("app")
    caddies=containers("caddy")
    if len(apps)!=1 or len(caddies)!=1:
        raise ValueError("Exactly one running app and caddy service is required")
    app_networks=networks(apps[0])
    for name,network in networks(caddies[0]).items():
        if name not in app_networks:
            continue
        for field in ("IPAddress","GlobalIPv6Address"):
            if network.get(field):
                addr=ipaddress.ip_address(network[field])
                proxies.append(f"{addr}/{addr.max_prefixlen}")
    if not proxies:
        raise ValueError("No shared Docker network")
except (OSError,ValueError,KeyError,subprocess.CalledProcessError):
    raise SystemExit("Cannot determine Caddy peer IP. Both app and caddy must be running in one shared Compose network.")
settings={"FRONTIERS_SESSION_SECRET":secrets.token_urlsafe(48),
          "FRONTIERS_REQUIRE_SESSION_SECRET":"1", "FRONTIERS_SECURE_COOKIES":"1",
          "FRONTIERS_TRUSTED_PROXIES":",".join(dict.fromkeys(proxies)),
          "FRONTIERS_MAX_REQUEST_BYTES":"65536", "FRONTIERS_REQUEST_READ_SECONDS":"10",
          "FRONTIERS_WAITING_ROOM_TTL":"900"}
lines=[]
for key,value in settings.items():
    if not keys.get(key):
        # Replace an existing empty assignment instead of creating duplicates.
        existing="\n".join(line for line in existing.splitlines() if not line.startswith(key+"="))
        lines.append(key+"="+value)
if path.is_symlink():
    raise SystemExit("Refusing to replace a symlink .env")
with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=root,prefix=".env.security-",delete=False) as stream:
    temporary=Path(stream.name)
    os.chmod(temporary,0o600)
    stream.write(existing.rstrip()+"\n"+"\n".join(lines)+"\n")
    stream.flush()
    os.fsync(stream.fileno())
os.replace(temporary,path)
print("Security settings saved to .env; no secret values were printed.")
print("Pin the Caddy container IP, or refresh FRONTIERS_TRUSTED_PROXIES after recreating Caddy.")
