"""Start an isolated local server, run k6 and always stop the server afterwards."""

import argparse
import asyncio
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rooms", type=int, choices=range(1, 129), default=5)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--think-ms", type=int, default=2000)
    parser.add_argument("--ramp-seconds", type=int, default=5)
    parser.add_argument("--k6", default="k6")
    parser.add_argument(
        "--docker",
        action="store_true",
        help="Use pinned k6 image (Linux host networking)",
    )
    parser.add_argument("--output", type=Path, default=Path("artifacts/load"))
    args = parser.parse_args()
    if not (
        5 <= args.seconds <= 900
        and 250 <= args.think_ms <= 60000
        and 0 <= args.ramp_seconds <= 300
    ):
        parser.error("Invalid duration, pause or ramp")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    # Do not inherit production credentials, proxy rules, CAPTCHA or database paths.
    env = {key: value for key, value in env.items() if not key.startswith("FRONTIERS_")}
    env.update(
        FRONTIERS_PUBLIC_ORIGIN=base,
        FRONTIERS_LOAD_TEST_MODE="1",
        FRONTIERS_LOAD_TEST_TOKEN=secrets.token_urlsafe(32),
        FRONTIERS_MAX_ROOMS=str(args.rooms),
    )
    script = Path(__file__).with_name("load_game.js").resolve()
    with tempfile.TemporaryDirectory(prefix="frontiers-load-") as temporary:
        env["FRONTIERS_DATA_DIR"] = temporary
        # Keep the local app in a managed thread: terminating the Windows venv
        # launcher does not guarantee graceful shutdown of its interpreter child.
        import uvicorn

        for key in tuple(os.environ):
            if key.startswith("FRONTIERS_"):
                del os.environ[key]
        os.environ.update(
            {key: value for key, value in env.items() if key.startswith("FRONTIERS_")}
        )
        from frontiers.app import app

        logging.basicConfig(
            filename=output / "server.log", level=logging.WARNING, force=True
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_config=None,
                access_log=False,
                timeout_graceful_shutdown=3,
            )
        )
        loop = asyncio.new_event_loop()
        thread = threading.Thread(
            target=lambda: loop.run_until_complete(server.serve()), daemon=True
        )
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while True:
                if not thread.is_alive():
                    raise RuntimeError("Test server stopped; see server.log")
                try:
                    with urlopen(base + "/healthz", timeout=1) as response:
                        if json.load(response)["status"] == "ok":
                            break
                except (URLError, TimeoutError):
                    pass
                if time.monotonic() > deadline:
                    raise RuntimeError("Test server did not start; see server.log")
                time.sleep(0.1)
            env.update(
                BASE_URL=base,
                LOAD_TEST_TOKEN=env["FRONTIERS_LOAD_TEST_TOKEN"],
                ROOMS=str(args.rooms),
                SECONDS=str(args.seconds),
                THINK_MS=str(args.think_ms),
                RAMP_SECONDS=str(args.ramp_seconds),
                REPORT=str(output / "summary.json"),
            )
            if args.docker:
                if sys.platform != "linux":
                    parser.error(
                        "--docker requires Linux host networking; use --k6 on Windows"
                    )
                env["REPORT"] = "/results/summary.json"
                command = [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "host",
                    "--user",
                    f"{os.getuid()}:{os.getgid()}",
                    "--mount",
                    f"type=bind,src={script},dst=/scripts/load_game.js,readonly",
                    "--mount",
                    f"type=bind,src={output},dst=/results",
                ]
                for key in (
                    "BASE_URL",
                    "LOAD_TEST_TOKEN",
                    "ROOMS",
                    "SECONDS",
                    "THINK_MS",
                    "RAMP_SECONDS",
                    "REPORT",
                ):
                    command.extend(["-e", key])
                command.extend(
                    ["grafana/k6:2.3.0", "run", "--quiet", "/scripts/load_game.js"]
                )
            else:
                command = [args.k6, "run", "--quiet", str(script)]
            (output / "run.json").write_text(
                json.dumps(
                    {
                        "rooms": args.rooms,
                        "seconds": args.seconds,
                        "think_ms": args.think_ms,
                        "ramp_seconds": args.ramp_seconds,
                        "origin": base,
                        "isolated": True,
                    },
                    indent=2,
                )
                + "\n"
            )
            with (output / "console.txt").open("w", encoding="utf-8") as console:
                result = subprocess.run(
                    command,
                    check=False,
                    env=env,
                    stdout=console,
                    stderr=subprocess.STDOUT,
                    timeout=args.seconds + args.ramp_seconds + 120,
                )
            print((output / "console.txt").read_text(encoding="utf-8"))
            return result.returncode
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                raise RuntimeError("Test server did not stop")
            loop.close()
            app.state.accounts.db.close()


if __name__ == "__main__":
    raise SystemExit(main())
