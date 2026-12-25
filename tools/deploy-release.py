"""Release an existing Frontiers image. On the workstation, run with --remote."""

import argparse
import base64
import getpass
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
from copy import deepcopy
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

PINNED_IMAGE = re.compile(r"ghcr\.io/nuber3000/frontiers:sha-[0-9a-f]{40}")


def remote_deploy(revision, reconfigure=False):
    script = Path(__file__).resolve()
    smoke = script.parents[1] / "tests" / "container_smoke.py"
    files = {
        file.name: base64.b64encode(file.read_bytes()).decode("ascii")
        for file in (script, smoke)
    }
    # Keep the deployment running if the workstation loses its SSH connection.
    launcher = """
import base64
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

stage = Path(tempfile.mkdtemp(prefix="frontiers-release-"))
for name, data in files.items():
    (stage / name).write_bytes(base64.b64decode(data))
console = stage / "console.log"
with console.open("w", encoding="utf-8") as log:
    process = subprocess.Popen(
        [sys.executable, "-u", str(stage / "deploy-release.py"), revision, "--wait", *flags],
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
print(f"Server release log: {console}", flush=True)
status = process.wait()
print(console.read_text(encoding="utf-8"), end="", flush=True)
shutil.rmtree(stage)
raise SystemExit(status)
"""
    return subprocess.run(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "frontiers-admin",
            "sudo -n python3 -",
        ],
        input=f"files = {files!r}\nrevision = {revision!r}\nflags = {['--reconfigure'] if reconfigure else []!r}\n"
        + launcher,
        encoding="utf-8",
        check=False,
    ).returncode


def remove_previous_image(run, previous, replacement_id):
    old_id = previous["Image"]
    tag = previous["Config"]["Image"]
    if old_id == replacement_id:
        return "same_image"
    if not PINNED_IMAGE.fullmatch(tag):
        return "not_pinned_frontiers"
    current_id = run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", tag], capture=True
    )
    if current_id != old_id:
        return "tag_changed"
    if run(["docker", "ps", "-aq", "--filter", f"ancestor={old_id}"], capture=True):
        return "in_use"
    run(["docker", "image", "rm", "--no-prune", tag])
    return "removed"


def ask_bot_token():
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive server terminal")
    token = getpass.getpass("BotFather token (hidden): ").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
        raise SystemExit("Invalid bot token format")
    try:
        for method in ("getMe", "getWebhookInfo"):
            conn = HTTPSConnection("api.telegram.org", timeout=10)
            try:
                conn.request("POST", f"/bot{token}/{method}", b"")
                data = json.loads(conn.getresponse().read(65536))
            finally:
                conn.close()
            if not data.get("ok"):
                raise SystemExit("Bot API rejected the token")
            if method == "getMe":
                print("Telegram bot: @" + data["result"]["username"])
            elif data["result"].get("url"):
                raise SystemExit(
                    "Bot already has a webhook. Configure a dedicated bot."
                )
    except (OSError, HTTPException, ValueError, KeyError):
        raise SystemExit("Cannot verify the Telegram bot") from None
    return token


def release_override(existing, image, has_data_mount=False, bot_token=None):
    """Keep app and any enabled bot on the same release, preserving host settings."""
    if not PINNED_IMAGE.fullmatch(image):
        raise ValueError("Expected a pinned Frontiers revision")
    result = deepcopy(existing)
    app = result.setdefault("services", {}).setdefault("app", {})
    environment = app.setdefault("environment", {})
    if not isinstance(environment, dict):
        raise TypeError("Review the non-mapping environment override before deploying")
    app["image"] = image
    environment["FRONTIERS_DATA_DIR"] = "/data"
    if bot_token:
        if "telegram-service" in result["services"]:
            raise ValueError("Telegram service is already configured")
        # This override stays root-only on the host. No secrets in command arguments.
        private = {
            "FRONTIERS_TELEGRAM_BOT_TOKEN": bot_token,
            "FRONTIERS_TELEGRAM_SERVICE_KEY": secrets.token_urlsafe(32),
        }
        environment.update(
            private, FRONTIERS_TELEGRAM_SERVICE_URL="http://telegram-service:8010"
        )
        result["services"]["telegram-service"] = {
            "environment": private,
            "command": [
                "uvicorn",
                "frontiers.telegram_service:create_service",
                "--factory",
                "--host",
                "0.0.0.0",
                "--port",
                "8010",
                "--no-access-log",
            ],
            "restart": "unless-stopped",
            "read_only": True,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "healthcheck": {
                "test": [
                    "CMD",
                    "python",
                    "-c",
                    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/healthz',timeout=3).close()",
                ],
                "interval": "5s",
                "timeout": "5s",
                "retries": 8,
            },
        }
    if "telegram-service" in result["services"]:
        result["services"]["telegram-service"]["image"] = image
    if not has_data_mount:
        volumes = app.setdefault("volumes", [])
        if any(
            (isinstance(v, dict) and v.get("target") == "/data")
            or (isinstance(v, str) and v.split(":")[1:2] == ["/data"])
            for v in volumes
        ):
            raise ValueError("Unexpected existing data mount")
        volumes.append(
            {"type": "volume", "source": "frontiers_data", "target": "/data"}
        )
        definitions = result.setdefault("volumes", {})
        definitions.setdefault("frontiers_data", {})
    return result


def maintenance_config(original):
    marker = "\treverse_proxy app:8000 {"
    if original.count(marker) != 1 or "@frontiers_update" in original:
        raise ValueError("Review the current Caddy configuration before deploying")
    return original.replace(
        marker,
        '\t@frontiers_update path /api/* /ws/rooms/*\n\trespond @frontiers_update `{"detail":"Обновление сервера. Повторите через минуту."}` 503\n'
        + marker,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "revision", nargs="?", help="Published commit, 40 hex characters"
    )
    parser.add_argument(
        "--remote", action="store_true", help="Deploy via the frontiers-admin SSH alias"
    )
    parser.add_argument(
        "--wait", action="store_true", help="Wait for online rooms to empty"
    )
    parser.add_argument(
        "--enable-telegram",
        action="store_true",
        help="Enable registration verification on this host",
    )
    parser.add_argument(
        "--reconfigure",
        action="store_true",
        help="Apply staged host settings on the current release",
    )
    args = parser.parse_args()
    if args.enable_telegram and args.remote:
        parser.error("Enter the bot token directly on the server")
    if args.remote and not args.revision:
        remote = subprocess.check_output(
            ["git", "ls-remote", "--exit-code", "origin", "refs/heads/main"],
            cwd=Path(__file__).resolve().parents[1],
            text=True,
            timeout=30,
        )
        args.revision = remote.split()[0]
    if not args.revision or not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("Expected a published 40-character commit SHA")
    if args.remote:
        raise SystemExit(remote_deploy(args.revision, args.reconfigure))
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        parser.error("Run on the server as root or use --remote")
    import fcntl
    import pwd

    root = Path("/opt/frontiers")
    if root.resolve() != root or not (root / "compose.yaml").is_file():
        raise SystemExit("Unexpected deployment directory")
    for name in ("compose.yaml", "compose.override.yaml", ".env", "Caddyfile"):
        if (root / name).is_symlink():
            raise SystemExit("Refusing symlink: " + name)
    lock = os.open(
        "/run/lock/frontiers-release.lock",
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
        0o600,
    )
    lock_stat = os.fstat(lock)
    if (
        lock_stat.st_uid != 0
        or not stat.S_ISREG(lock_stat.st_mode)
        or lock_stat.st_nlink != 1
    ):
        os.close(lock)
        raise SystemExit("Refusing an untrusted deployment lock")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    backup = root / ".release-backups" / stamp
    if backup.parent.is_symlink():
        raise SystemExit("Refusing symlink backup directory")
    backup.mkdir(parents=True, mode=0o700)
    os.chmod(backup.parent, 0o700)
    for name in ("compose.yaml", "compose.override.yaml", ".env", "Caddyfile"):
        if (root / name).exists():
            shutil.copy2(root / name, backup / name)
            os.chmod(backup / name, 0o600)
    shutil.copyfile(__file__, backup / "deploy-release.py")
    os.chmod(backup / "deploy-release.py", 0o600)
    log = (backup / "deployment.log").open("w", encoding="utf-8")
    os.chmod(backup / "deployment.log", 0o600)
    user = pwd.getpwnam("alex")
    report_path = Path(user.pw_dir) / "frontiers-accounts-result.json"
    report = {"status": "preparing", "revision": args.revision, "backup": str(backup)}
    app_changed = maintenance = False
    overlay = root / "compose.override.yaml"
    caddyfile = root / "Caddyfile"
    original_caddy = caddyfile.read_text(encoding="utf-8")

    def save_report():
        fd = os.open(
            report_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            os.fchown(stream.fileno(), user.pw_uid, user.pw_gid)
            json.dump(report, stream, indent=2)

    def run(command, capture=False, timeout=240):
        result = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        if not capture:
            log.write(result.stdout + result.stderr)
            log.flush()
        if result.returncode:
            raise RuntimeError(
                "Command failed: "
                + " ".join(command[:2])
                + "; details in the private deployment log"
            )
        return result.stdout.strip()

    def compose(*command, capture=False):
        return run(["docker", "compose", *command], capture=capture)

    def inspect(service):
        container = compose("ps", "-q", service, capture=True)
        if not container or "\n" in container:
            raise RuntimeError("Expected one running " + service)
        return json.loads(run(["docker", "inspect", container], capture=True))[0]

    def online():
        code = "import json,urllib.request;print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/stats',timeout=3))['online_rooms'])"
        return int(compose("exec", "-T", "app", "python", "-c", code, capture=True))

    wait_until = time.monotonic() + 1800

    def wait_for_idle():
        if not online():
            return
        if not args.wait:
            raise RuntimeError("Players are online; retry after the rooms empty")
        print("Waiting for players to leave the rooms...", flush=True)
        while time.monotonic() < wait_until:
            time.sleep(15)
            if not online():
                return
        raise RuntimeError("Players are still online after the wait window")

    def write_caddy(text):
        # Preserve the inode: this individual file is already bind-mounted.
        with caddyfile.open("w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())

    def reload_caddy():
        compose(
            "exec",
            "-T",
            "caddy",
            "caddy",
            "reload",
            "--config",
            "/etc/caddy/Caddyfile",
            "--adapter",
            "caddyfile",
        )

    def verify_public():
        with urlopen("https://frontiersgame.top/healthz", timeout=15) as response:
            if json.load(response).get("status") != "ok" or response.headers.get_all(
                "Strict-Transport-Security"
            ) != ["max-age=31536000"]:
                raise RuntimeError("Public health/HSTS check failed")
        with urlopen("https://frontiersgame.top/api/session", timeout=15) as response:
            cookie = next(
                (
                    v
                    for v in response.headers.get_all("Set-Cookie", [])
                    if v.startswith("__Host-frontiers_session=")
                ),
                "",
            )
            if not all(
                part in cookie.lower() for part in ("secure", "httponly", "path=/")
            ):
                raise RuntimeError("Public session cookie check failed")
        with urlopen("https://frontiersgame.top/api/account", timeout=15) as response:
            if json.load(response) not in (
                {"user": None},
                {"user": None, "telegram_required": True},
            ):
                raise RuntimeError("Public account endpoint check failed")
        for path, status in (
            ("/api/account/decks", 401),
            ("/metrics", 401),
            ("/.env", 404),
        ):
            try:
                urlopen("https://frontiersgame.top" + path, timeout=15)
            except HTTPError as error:
                if error.code != status:
                    raise RuntimeError(
                        "Unexpected protection status on " + path
                    ) from None
            else:
                raise RuntimeError("Protected resource is exposed: " + path)
        try:
            urlopen(
                Request(
                    "https://frontiersgame.top/api/account/register",
                    data=b"x" * 65537,
                    headers={"Content-Type": "application/json"},
                ),
                timeout=15,
            )
        except HTTPError as error:
            if error.code != 413:
                raise RuntimeError("Body limit changed") from None
        else:
            raise RuntimeError("Oversized request was accepted")
        report["public_checks"] = (
            "https,hsts,host-cookie,accounts,private-resources,body-limit: ok"
        )

    try:
        save_report()
        app = inspect("app")
        caddy = inspect("caddy")
        report["previous_image"] = app["Config"]["Image"]
        image = "ghcr.io/nuber3000/frontiers:sha-" + args.revision
        report["image"] = image
        if args.enable_telegram and report["previous_image"] != image:
            raise SystemExit("Enable Telegram on the current release only")
        if (
            not args.enable_telegram
            and not args.reconfigure
            and report["previous_image"] == image
            and app["State"].get("Health", {}).get("Status") == "healthy"
            and (app["Config"].get("Labels") or {}).get(
                "org.opencontainers.image.revision"
            )
            == args.revision
        ):
            verify_public()
            report["status"] = "already_deployed"
            save_report()
            print("OK: requested version is already running.", flush=True)
            return
        wait_for_idle()
        if shutil.disk_usage(root).free < 600 * 1024**2:
            raise RuntimeError(
                "Less than 600 MiB free; inspect disk usage before pulling an image"
            )
        current = json.loads(compose("config", "--format", "json", capture=True))
        env = current["services"]["app"].get("environment", {})
        if (
            env.get("FRONTIERS_DATA_DIR", "/data") != "/data"
            or env.get("FRONTIERS_LOAD_TEST_MODE", "0") == "1"
        ):
            raise RuntimeError(
                "Review the existing data directory or test-mode setting"
            )
        mounts = [mount for mount in app["Mounts"] if mount["Destination"] == "/data"]
        existing = (
            json.loads(overlay.read_text(encoding="utf-8")) if overlay.exists() else {}
        )
        if args.enable_telegram and (
            "telegram-service" in current["services"]
            or env.get("FRONTIERS_TELEGRAM_SERVICE_URL")
        ):
            raise RuntimeError("Telegram is already configured")
        plan = release_override(
            existing,
            image,
            bool(mounts),
            ask_bot_token() if args.enable_telegram else None,
        )
        worker = "telegram-service" in plan["services"]
        temporary_caddy = maintenance_config(original_caddy)
        print("Pulling published image; running service remains online...", flush=True)
        report["status"] = "pulling"
        save_report()
        run(["docker", "pull", image], timeout=600)
        metadata = json.loads(run(["docker", "image", "inspect", image], capture=True))[
            0
        ]
        if (
            metadata["Config"]
            .get("Labels", {})
            .get("org.opencontainers.image.revision")
            != args.revision
        ):
            raise RuntimeError("Image revision does not match the release")
        stage = Path(__file__).resolve().parent
        smoke = stage / "container_smoke.py"
        if smoke.is_symlink():
            raise RuntimeError("Refusing symlink runtime check")
        shutil.copyfile(smoke, backup / "container_smoke.py")
        os.chmod(backup / "container_smoke.py", 0o600)
        os.chmod(smoke, 0o644)
        print("Checking the image in an isolated container...", flush=True)
        run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--memory",
                "384m",
                "--mount",
                f"type=bind,src={smoke},dst=/tmp/check_runtime.py,readonly",
                image,
                "python",
                "/tmp/check_runtime.py",
            ]
        )
        candidate = backup / "Caddyfile.maintenance"
        candidate.write_text(temporary_caddy, encoding="utf-8")
        run(
            [
                "docker",
                "cp",
                str(candidate),
                caddy["Id"] + ":/tmp/frontiers-release-Caddyfile",
            ]
        )
        compose(
            "exec",
            "-T",
            "caddy",
            "caddy",
            "validate",
            "--config",
            "/tmp/frontiers-release-Caddyfile",
            "--adapter",
            "caddyfile",
        )
        wait_for_idle()
        if mounts:
            stamp_file = "/data/.before-release-" + stamp + ".sqlite3"
            code = (
                "import sqlite3;from pathlib import Path;p=Path('/data/accounts.sqlite3');q=Path("
                + repr(stamp_file)
                + ");assert not q.exists();\nif p.exists():\n s=sqlite3.connect('file:'+str(p)+'?mode=ro',uri=True);d=sqlite3.connect(q);s.backup(d);d.close();s.close();q.chmod(0o600);print('saved')\nelse:print('absent')"
            )
            saved = compose("exec", "-T", "app", "python", "-c", code, capture=True)
            if saved == "saved":
                run(
                    [
                        "docker",
                        "cp",
                        app["Id"] + ":" + stamp_file,
                        str(backup / "accounts.sqlite3"),
                    ]
                )
                os.chmod(backup / "accounts.sqlite3", 0o600)
                compose(
                    "exec",
                    "-T",
                    "app",
                    "python",
                    "-c",
                    "from pathlib import Path;Path(" + repr(stamp_file) + ").unlink()",
                )
                report["database_backup"] = True
        print("Enabling brief maintenance and persistent storage...", flush=True)
        maintenance = True
        write_caddy(temporary_caddy)
        reload_caddy()
        if online():
            raise RuntimeError(
                "A player connected before maintenance took effect; retry later"
            )
        app_changed = True
        with overlay.open("w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(plan, stream, indent=2)
        compose("config", "--quiet")
        report["status"] = "updating"
        save_report()
        if worker:
            compose(
                "up",
                "-d",
                "--no-deps",
                "--wait",
                "--wait-timeout",
                "90",
                "telegram-service",
            )
        compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "90", "app")
        new = inspect("app")
        if (
            new["Image"] != metadata["Id"]
            or new["State"].get("Health", {}).get("Status") != "healthy"
        ):
            raise RuntimeError("New image is not healthy")
        data = [mount for mount in new["Mounts"] if mount["Destination"] == "/data"]
        if len(data) != 1 or not data[0]["RW"]:
            raise RuntimeError("Persistent storage is not mounted read/write")
        code = "import os,sqlite3;assert os.environ['FRONTIERS_DATA_DIR']=='/data';c=sqlite3.connect('/data/accounts.sqlite3');assert c.execute('PRAGMA user_version').fetchone()[0]==1;assert c.execute(\"SELECT count(*) FROM sqlite_master WHERE name IN ('users','decks','results','rating_changes','match_history')\").fetchone()[0]==5;c.close();print('ok')"
        compose("exec", "-T", "app", "python", "-c", code)
        if worker:
            compose(
                "exec",
                "-T",
                "app",
                "python",
                "-c",
                "import json,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/account', timeout=4))['telegram_required']",
            )
        report["data_mount"] = {
            "type": data[0]["Type"],
            "name": data[0].get("Name", ""),
            "destination": "/data",
        }
        write_caddy(original_caddy)
        reload_caddy()
        maintenance = False
        verify_public()
        if inspect("caddy")["Id"] != caddy["Id"]:
            raise RuntimeError("Caddy was unexpectedly recreated")
        report["status"] = "success"
        save_report()
        print(f"OK: release deployed. Backup: {backup}", flush=True)
    except Exception as error:  # noqa: BLE001 -- preserve rollback/report for every failure
        report["error"] = str(error)
        if app_changed:
            try:
                if args.enable_telegram:
                    try:
                        compose("rm", "-s", "-f", "telegram-service")
                    except (RuntimeError, subprocess.SubprocessError):
                        report["worker_cleanup"] = "check_manually"
                if (backup / "compose.override.yaml").exists():
                    overlay.write_bytes((backup / "compose.override.yaml").read_bytes())
                    os.chmod(overlay, 0o600)
                else:
                    overlay.unlink(missing_ok=True)
                if "telegram-service" in existing.get("services", {}):
                    compose(
                        "up",
                        "-d",
                        "--no-deps",
                        "--wait",
                        "--wait-timeout",
                        "90",
                        "telegram-service",
                    )
                compose(
                    "up", "-d", "--no-deps", "--wait", "--wait-timeout", "90", "app"
                )
                report["rollback"] = "success"
            except Exception as rollback_error:  # noqa: BLE001 -- report rollback failures without hiding the original failure
                report["rollback"] = "failed"
                report["rollback_error"] = str(rollback_error)
        if maintenance or app_changed:
            try:
                write_caddy(original_caddy)
                reload_caddy()
            except Exception as restore_error:  # noqa: BLE001 -- attempt and report all restoration steps
                report["caddy_restore_error"] = str(restore_error)
        report["status"] = "not_deployed"
        save_report()
        raise SystemExit("STOP: " + str(error)) from None
    else:
        # Cleanup failure must never roll back a verified deployment.
        try:
            if report.get("database_backup"):
                report["previous_image_cleanup"] = remove_previous_image(
                    run, app, metadata["Id"]
                )
            else:
                report["previous_image_cleanup"] = "no_database_backup"
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            report["previous_image_cleanup"] = "failed"
            report["cleanup_error"] = str(error)
        save_report()
        print("Previous image cleanup: " + report["previous_image_cleanup"], flush=True)
    finally:
        log.close()
        os.close(lock)


if __name__ == "__main__":
    main()
