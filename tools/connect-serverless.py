"""Connect the cloud worker to the VPS without printing or committing the shared key."""

import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = r"""
import json,os,secrets,shutil,time
from pathlib import Path
root=Path("/opt/frontiers")
path=root/"compose.override.yaml"
if root.resolve()!=root or path.is_symlink(): raise SystemExit("Check deployment directory")
plan=json.loads(path.read_text())
env=plan["services"]["app"].setdefault("environment",{})
if env.get("FRONTIERS_TELEGRAM_SERVICE_URL"): raise SystemExit("Stop and migrate the old bot worker first")
backup=root/".release-backups"/("serverless-config-"+time.strftime("%Y%m%d-%H%M%S",time.gmtime()))
backup.mkdir(mode=0o700)
shutil.copy2(path,backup/path.name)
key=env.setdefault("FRONTIERS_SERVERLESS_KEY",secrets.token_urlsafe(32))
env["FRONTIERS_SERVERLESS_ENABLED"]="1" if activate else env.get("FRONTIERS_SERVERLESS_ENABLED","0")
env["FRONTIERS_SERVERLESS_ORIGIN"]="https://app9040447466.tgcloud.ai"
fd=os.open(path,os.O_WRONLY|os.O_TRUNC|os.O_NOFOLLOW,0o600)
with os.fdopen(fd,"w") as stream:
    os.fchmod(stream.fileno(),0o600)
    json.dump(plan,stream,indent=2)
print(json.dumps({"key":key,"enabled":env["FRONTIERS_SERVERLESS_ENABLED"]=="1"}))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--activate", action="store_true")
    args = parser.parse_args()
    output = ROOT / "telegram/tgcloud/lib/connection.js"
    if output.is_symlink():
        raise SystemExit("Refusing symlink connection file")
    result = subprocess.run(
        ["ssh", "-T", "-o", "BatchMode=yes", "frontiers-admin", "sudo -n python3 -"],
        input=f"activate = {args.activate!r}\n" + SCRIPT,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if result.returncode:
        raise SystemExit(
            "Could not stage serverless settings. Check server configuration."
        )
    settings = json.loads(result.stdout)
    output.write_text(
        "// Private deployment configuration. Excluded from Git and the frontend.\n"
        "export const origin = 'https://frontiersgame.top';\n"
        "export const appOrigin = 'https://app9040447466.tgcloud.ai';\n"
        "export const key = " + json.dumps(settings["key"]) + ";\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        "Cloud key configured privately. Activation staged."
        if args.activate
        else "Cloud key configured privately. Production activation remains off."
    )


if __name__ == "__main__":
    main()
