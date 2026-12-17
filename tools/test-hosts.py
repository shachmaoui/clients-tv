#!/usr/bin/env python3
"""Clients TV - host health check.

Reads hosts.tsv (id|base_url|role|label, one host per line), asks each host
{base_url}/player_api.php with the test line, and writes servers.json.

Env: OTT_TEST_USER, OTT_TEST_PASS (optional; without them only reachability
and latency are measured), HOSTS, OUT.
"""
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
USER = os.environ.get("OTT_TEST_USER", "")
PASSWORD = os.environ.get("OTT_TEST_PASS", "")
OUT = os.environ.get("OUT", os.path.join(os.path.dirname(HERE), "servers.json"))
TIMEOUT = 12
UA = "ClientsTV-healthcheck/1.0"


def probe(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as resp:
            status = resp.getcode()
            body = resp.read(4096)
            return {"status": status, "ttfb_ms": round((time.monotonic() - start) * 1000),
                    "body": body, "error": None}
    except urllib.error.HTTPError as e:
        try:
            body = e.read(2048)
        except Exception:
            body = b""
        return {"status": e.code, "ttfb_ms": round((time.monotonic() - start) * 1000),
                "body": body, "error": None}
    except Exception as e:
        return {"status": None, "ttfb_ms": None, "body": b"",
                "error": type(e).__name__ + ": " + str(e)[:160]}


def check(host):
    base = host["base_url"].rstrip("/")
    role = host["role"]

    api = None
    if USER and PASSWORD:
        q = urllib.parse.urlencode({"username": USER, "password": PASSWORD})
        api = probe(base + "/player_api.php?" + q)

    api_ok = bool(api and api["status"] == 200 and api["body"][:1] == b"{")
    plain = None if api_ok else probe(base + "/")

    out = {
        "tested_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "down",
        "reachable": False,
        "http_status": None,
        "ttfb_ms": None,
        "api": False,
        "account": None,
        "error": None,
    }

    if api_ok:
        out.update(reachable=True, http_status=api["status"], ttfb_ms=api["ttfb_ms"], api=True)
        try:
            info = (json.loads(api["body"].decode("utf-8", "replace")).get("user_info") or {})
        except ValueError:
            info = {}
        if info:
            out["account"] = {
                "auth": info.get("auth"),
                "state": info.get("status"),
                "expires": info.get("exp_date"),
                "max_connections": info.get("max_connections"),
                "active_connections": info.get("active_cons"),
            }
        if str(info.get("auth")) == "1":
            out["status"] = "ok"
        else:
            out["status"] = "degraded"
            out["error"] = "player_api answered but the test account was refused"
        return out

    if api and api["status"] is not None:
        out.update(reachable=True, http_status=api["status"], ttfb_ms=api["ttfb_ms"])
        if role == "stream":
            out["status"] = "degraded"
            out["error"] = "player_api.php did not answer with an account (no Xtream API)"
        else:
            out["status"] = "ok" if api["status"] < 500 else "degraded"
            if api["status"] >= 500:
                out["error"] = "HTTP %s on player_api.php" % api["status"]
        return out

    if plain and plain["status"] is not None:
        out.update(reachable=True, http_status=plain["status"], ttfb_ms=plain["ttfb_ms"])
        if plain["status"] < 400:
            out["status"] = "ok"
        elif role == "panel":
            out["status"] = "ok"
            out["error"] = "HTTP %s to a scripted request (a browser challenge is normal on a panel)" % plain["status"]
        else:
            out["status"] = "degraded"
            out["error"] = "HTTP %s on /" % plain["status"]
        return out

    out["error"] = (plain or api or {}).get("error") or "no answer"
    return out


def main():
    src = os.environ.get("HOSTS", os.path.join(HERE, "hosts.tsv"))
    hosts = []
    with open(src, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            p = line.split("|")
            if len(p) < 2:
                continue
            hosts.append({
                "id": p[0],
                "host": p[0],
                "base_url": p[1].rstrip("/"),
                "role": p[2] if len(p) > 2 else "stream",
                "label": p[3] if len(p) > 3 else p[0],
            })

    for h in hosts:
        h.update(check(h))
        print("%-22s %-8s %s ms" % (h["id"], h["status"], h["ttfb_ms"]), file=sys.stderr)

    doc = {
        "schema": 1,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "Clients TV daily host check (from outside Morocco)",
        "count": len(hosts),
        "ok": sum(1 for h in hosts if h["status"] == "ok"),
        "hosts": hosts,
    }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("wrote %s (%d hosts, %d ok)" % (OUT, doc["count"], doc["ok"]), file=sys.stderr)


if __name__ == "__main__":
    main()
