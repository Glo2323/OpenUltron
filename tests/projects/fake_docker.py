"""Stands in for Docker in tests: one compose file, one database service. "Up" really
opens the published port, so an app can only reach it when it is really started."""

import json
import re
import socket
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
STATE = HERE / "running.json"
ARGS = sys.argv[1:]


def config():
    text = Path("docker-compose.yml").read_text()
    port = int(re.search(r'"(\d+):5432"', text)[1])
    env = dict(re.findall(r"(POSTGRES_\w+): (\S+)", text))
    return {
        "services": {
            "postgres": {
                "environment": env,
                "ports": [{"target": 5432, "published": str(port)}],
            }
        }
    }


def main():
    if ARGS[:1] == ["serve"]:
        server = socket.create_server(("127.0.0.1", int(ARGS[1])))
        while True:
            client, _ = server.accept()
            client.sendall(b"RIGHT\n")
            client.close()
    if ARGS[:1] == ["info"]:
        print("29.0")
        return 0
    with (HERE / "docker-calls.txt").open("a") as f:
        f.write(" ".join(ARGS) + "\n")
    if ARGS[:2] == ["compose", "config"]:
        print(json.dumps(config()))
    elif ARGS[:2] == ["compose", "ps"]:
        state = "running" if STATE.exists() else "created"
        print(json.dumps({"Service": "postgres", "State": state}))
    elif ARGS[:3] == ["compose", "up", "-d"]:
        port = config()["services"]["postgres"]["ports"][0]["published"]
        child = subprocess.Popen(
            [sys.executable, __file__, "serve", port],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )  # fmt: skip
        STATE.write_text(json.dumps({"pid": child.pid}))
    else:
        print("not in this stand-in", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
