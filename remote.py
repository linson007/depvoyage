"""Select a healthy SSH gateway at MCP session startup. Never replay a tool call."""

import json
import os
import re
import subprocess
import sys


def select(hosts):
    if not hosts or any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", host) for host in hosts):
        raise ValueError("Supply one or more SSH config aliases")
    probe = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
    for host in hosts:
        command = [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "ConnectTimeout=5",
            "-o",
            "ForwardAgent=no",
            host,
            "depvoyage-relay",
        ]
        try:
            response = subprocess.run(command, input=probe, text=True, capture_output=True, timeout=12)
        except subprocess.TimeoutExpired:
            continue
        if response.returncode:
            continue
        reply = json.loads(response.stdout)
        if reply != {"jsonrpc": "2.0", "id": 1, "result": {}}:
            raise PermissionError("Gateway denied or returned an invalid probe")
        return command
    raise ConnectionError("No reachable gateway")


if __name__ == "__main__":
    command = select(sys.argv[1:])
    os.execvp(command[0], command)
