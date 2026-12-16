"""Root-only, reversible image release for the existing Frontiers/Caddy deployment.

Preserves the host's Compose/Caddy/secrets. Adds persistent account storage, checks
the image in isolation, refuses to interrupt online games, and inventories disk
usage. It never deletes Docker volumes, images, source files or log history.
"""

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import time
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def release_override(existing, image, has_data_mount=False):
    """Change only the release image and account storage in the private override."""
    if not re.fullmatch(r"ghcr\.io/nuber3000/frontiers:sha-[0-9a-f]{40}", image):
        raise ValueError("Expected a pinned Frontiers revision")
    result = deepcopy(existing)
    app = result.setdefault("services", {}).setdefault("app", {})
    environment = app.setdefault("environment", {})
    if not isinstance(environment, dict):
        raise TypeError("Review the non-mapping environment override before deploying")
    app["image"] = image
    environment["FRONTIERS_DATA_DIR"] = "/data"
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
    parser.add_argument("revision", help="Published main commit, 40 hex characters")
    args = parser.parse_args()
    if os.geteuid() != 0 or not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("Run as root with the published main revision")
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

    def inventory(protected):
        data = {
            "deletion_performed": False,
            "docker": [],
            "unused_frontiers_images": [],
        }
        for line in run(
            ["docker", "system", "df", "--format", "{{json .}}"], capture=True
        ).splitlines():
            data["docker"].append(json.loads(line))
        used = set(run(["docker", "ps", "-aq"], capture=True).splitlines())
        used_images = set()
        for container in used:
            used_images.add(
                json.loads(run(["docker", "inspect", container], capture=True))[0][
                    "Image"
                ]
            )
        for image_id in set(
            run(
                [
                    "docker",
                    "image",
                    "ls",
                    "-q",
                    "--no-trunc",
                    "ghcr.io/nuber3000/frontiers",
                ],
                capture=True,
            ).splitlines()
        ):
            item = json.loads(
                run(["docker", "image", "inspect", image_id], capture=True)
            )[0]
            tags = item.get("RepoTags") or []
            if image_id not in used_images | protected:
                data["unused_frontiers_images"].append(
                    {
                        "id": image_id,
                        "tags": tags,
                        "size_bytes_including_shared_layers": item["Size"],
                        "created": item["Created"],
                    }
                )
        directories = [
            "/opt/frontiers/.git",
            "/opt/frontiers/src",
            "/opt/frontiers/.security-backups",
            "/opt/frontiers/.release-backups",
            "/var/cache/apt/archives",
            "/var/log/journal",
        ]
        data["directories"] = run(
            ["du", "-sh", *[p for p in directories if Path(p).exists()]], capture=True
        )
        disk = shutil.disk_usage(root)
        data["disk_free_bytes"] = disk.free
        data["disk_total_bytes"] = disk.total
        return data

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
            if json.load(response) != {"user": None}:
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
        old_id = app["Image"]
        if online():
            raise RuntimeError(
                "Players are online; no running game was interrupted. Retry later"
            )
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
        image = "ghcr.io/nuber3000/frontiers:sha-" + args.revision
        report["image"] = image
        plan = release_override(existing, image, bool(mounts))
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
        if online():
            raise RuntimeError(
                "Players joined during preparation; no game was interrupted. Retry later"
            )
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
        print(
            "OK: release deployed; persistent database and public security checks passed.",
            flush=True,
        )
        try:
            report["inventory"] = inventory({old_id, metadata["Id"]})
        except Exception as error:  # noqa: BLE001 -- preserve rollback/report for every failure
            report["inventory_error"] = str(error)
        save_report()
        print(
            "Disk inventory saved; no files, images, logs or volumes deleted.",
            flush=True,
        )
    except Exception as error:  # noqa: BLE001 -- preserve rollback/report for every failure
        report["error"] = str(error)
        if app_changed:
            try:
                if (backup / "compose.override.yaml").exists():
                    overlay.write_bytes((backup / "compose.override.yaml").read_bytes())
                    os.chmod(overlay, 0o600)
                else:
                    overlay.unlink(missing_ok=True)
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
    finally:
        log.close()
        os.close(lock)


if __name__ == "__main__":
    main()
