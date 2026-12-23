"""Exercise the actual Unix gateway using local, synthetic federated identities."""

import argparse
import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory

import engine
import gateway


def credentials(root, users, teams, duration):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    public["kid"] = "local"
    subjects = {f"user{i}": [teams[i % len(teams)]] for i in range(users)}
    issuer = root / "issuer"
    issuer.write_text(
        json.dumps(
            dict(
                issuer="https://local.example",
                audience="depvoyage",
                subjects=subjects,
                jwks={"keys": [public]},
            )
        )
    )
    now = int(time.time())
    tokens = []
    for sub in subjects:
        claims = dict(
            iss="https://local.example",
            sub=sub,
            aud="depvoyage",
            iat=now,
            exp=now + duration + 600,
            scope="depvoyage:read",
            client_id="local",
            jti=sub,
        )
        tokens.append(jwt.encode(claims, key, algorithm="RS256", headers={"typ": "at+jwt", "kid": "local"}))
    return issuer, tokens


def read(address, token, team, i, gate, mixed):
    if gate and i < gate.parties:
        gate.wait(timeout=20)
    start = time.monotonic()
    request = dict(
        jsonrpc="2.0",
        id=i,
        method="tools/call",
        params=dict(name="expand_node", arguments=dict(node="topic:order.cancelled", depth=2)),
    )
    if mixed:
        name, arguments = [
            ("expand_node", dict(node="topic:order.cancelled", depth=2)),
            ("inspect_flow", dict(path=team + "/run.py", line=3)),
            ("investigate_change", dict(requirement="order cancellation")),
            ("diagnose_incident", dict(trace="a" * 32, environment="test")),
        ][i % 4]
        request["params"] = dict(name=name, arguments=arguments)
    with gateway.connect(address) as conn:
        conn.sendall(f"Bearer {token}\n{json.dumps(request)}\n".encode())
        with conn.makefile("rb") as reader:
            reply = json.loads(reader.readline())
    if reply.get("id") != i or reply.get("result", {}).get("isError") or "error" in reply:
        raise RuntimeError("Gateway request failed")
    result = json.loads(reply["result"]["content"][0]["text"])
    if "items" in result:
        facts = [p for item in result["items"] for p in item.get("proofs", [])]
        if result["assessment"] != "blocked":
            raise RuntimeError("Expected team policy blocker")
    elif "nodes" in result:
        facts = [result]
    else:
        facts = result["evidence"]
        for link in result.get("reconciliation", []):
            if link["status"] != "endpoint_match":
                raise RuntimeError("Expected endpoint match")
            facts.extend(link["callers"])
    if not facts or any(not f["path"].startswith(team + "/") for f in facts):
        raise RuntimeError("Missing or out-of-scope evidence")
    return (time.monotonic() - start) * 1000


def benchmark(users=550, clients=32, teams=55, duration=0, interval=60, workers=16, mixed=False, extra=0):
    if min(users, clients, teams, interval) < 1 or duration < 0:
        raise ValueError("Invalid load parameters")
    with TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        db, policy, log, address = [root / name for name in ("db", "policy", "log", "socket")]
        db.touch(mode=0o600)
        names = [f"team{i}" for i in range(teams)]
        policy.write_text(json.dumps({"users": {str(os.getuid()): names}}))
        issuer, tokens = credentials(root, users, names, duration)
        src = root / "src"
        for name in names:
            folder = src / name
            folder.mkdir(parents=True)
            (folder / "run.py").write_text(
                '@broker.subscriber("order.cancelled")\ndef release(event):\n'
                f'    requests.post("https://{name}.example/release", json=event)\n'
            )
            if mixed:
                url = f"https://{name}.example/release"
                cap = "capability:order cancellation"
                rules = [
                    dict(source=cap, relation="implements", target="topic:order.cancelled"),
                    dict(source="url:" + url, relation="blocks", target=cap),
                ]
                (folder / "rules.depvoyage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rules))
                (folder / "state.incident.jsonl").write_text(
                    json.dumps(
                        dict(
                            kind="span",
                            trace="a" * 32,
                            span="b" * 16,
                            at=1000000000,
                            environment="test",
                            service=name,
                            error=True,
                            url=url,
                        )
                    )
                )
            for j in range(extra):
                (folder / f"extra{j}.py").write_text(
                    f'def unrelated_{j}(event):\n    broker.publish("other.{j}",event)\n'
                )
        with closing(sqlite3.connect(db)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            engine.index(writer, src)
            with gateway.Gateway(address, db, policy, log, issuer, workers=workers) as server:
                thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
                thread.start()
                try:
                    begin = time.monotonic()
                    rounds = 0
                    with ThreadPoolExecutor(max_workers=clients) as pool:
                        while True:
                            start = time.monotonic()
                            gate = threading.Barrier(min(users, clients)) if rounds == 0 else None
                            futures = [
                                pool.submit(read, address, token, names[i % teams], i, gate, mixed)
                                for i, token in enumerate(tokens)
                            ]
                            (src / names[0] / "version.py").write_text(f"version = {rounds}\n")
                            engine.index(writer, src)
                            times = sorted(f.result() for f in futures)
                            rounds += 1
                            print(
                                json.dumps(
                                    dict(
                                        round=rounds,
                                        users=users,
                                        clients=clients,
                                        teams=teams,
                                        workers=workers,
                                        mixed=mixed,
                                        extra=extra,
                                        seconds=round(time.monotonic() - start, 3),
                                        **{
                                            f"p{p}_ms": round(times[ceil(p * users / 100) - 1], 2)
                                            for p in (50, 95, 99, 100)
                                        },
                                    )
                                ),
                                flush=True,
                            )
                            if time.monotonic() - begin >= duration:
                                break
                            time.sleep(max(0, start + interval - time.monotonic()))
                finally:
                    server.shutdown()
                    thread.join()
        with log.open() as handle:
            events = sum(json.loads(line)["outcome"] == "ok" for line in handle)
        if events != rounds * users:
            raise RuntimeError("Audit mismatch")
        print(json.dumps(dict(verified_requests=events)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mixed", action="store_true")
    for name, default in dict(
        extra=0, users=550, clients=32, teams=55, duration=0, interval=60, workers=16
    ).items():
        parser.add_argument("--" + name, type=int, default=default)
    benchmark(**vars(parser.parse_args()))
