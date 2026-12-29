#!/usr/bin/env python3
"""Wait for the guest's easyvm-agent to connect to ehyp's reverse listener and answer /healthz.

ehyp was started by boot.py with `--agent-listen $EHYP_AGENT_LISTEN` (0.0.0.0:47590). The published
easyvm-windows / easyvm-macos disks run `easyvm-agent -connect 172.30.0.1:47590` at boot (a Windows
scheduled task / a macOS LaunchDaemon), so the agent dials the host and ehyp accepts it in-process.
The host asks over the same control API the daemon already exposes:

    POST /api/command {"command":"agent","text":"/healthz"}

A connected agent answers `{"ok":true,"output":...,"status":200}`; until it dials, the daemon
answers `{"ok":false,"error":"the guest agent has not connected yet ..."}`.

Writes $WORK/agent.json {agent, info, elapsed_sec}, $WORK/agent ("true"/"false").
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

WORK = pathlib.Path(os.environ["WORK"])
LISTEN = os.environ.get("EHYP_LISTEN", "127.0.0.1:5997")
TIMEOUT = int(os.environ.get("AGENT_TIMEOUT", "300"))


def cmd(body: dict) -> dict:
    req = urllib.request.Request(
        "http://%s/api/command" % LISTEN, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    started = time.time()
    connected = False
    info = ""
    while time.time() - started < TIMEOUT:
        try:
            # `text` is the path field (agent_path was rejected/ignored after the typed wire schema)
            r = cmd({"command": "agent", "text": "/healthz"})
            if r.get("ok"):
                connected = True
                info = str(r.get("output", ""))
                break
            err = str(r.get("error", ""))
            if "no agent channel" in err or "reverse channel removed" in err:
                # ehyp removed the easyvm-agent reverse channel; EVRP over evio-channel replaces it
                # (the agent leg is only meaningful for disks/agents that still speak it).
                print("::error::%s" % err)
                break
        except Exception as e:
            print("agent poll:", e)
        time.sleep(5)
    elapsed = round(time.time() - started, 1)
    (WORK / "agent.json").write_text(json.dumps(
        {"agent": connected, "info": info, "elapsed_sec": elapsed}, indent=2))
    (WORK / "agent").write_text("true" if connected else "false")
    # stop the daemon now (single boot proved both claims)
    try:
        cmd({"command": "stop"})
    except Exception:
        pass
    pidf = WORK / "ehyp.pid"
    if pidf.exists():
        try:
            os.kill(int(pidf.read_text().strip()), 15)
        except Exception:
            pass
    print("agent connected=%s info=%r elapsed=%ss" % (connected, info[:160], elapsed))
    if not connected:
        print("::error::the guest's easyvm-agent did not connect to %s within %ds" % (LISTEN, TIMEOUT))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
