"""Проверки инфраструктуры; внешние зависимости не используются."""
import json
import shutil
import socket
import ssl
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

TIMEOUT = 5


def http_check(url, health_json=False, opener=None):
    request = urllib.request.Request(url, headers={"User-Agent": "Storozh/1.0"})
    try:
        with (opener or urllib.request.build_opener()).open(request, timeout=TIMEOUT) as response:
            status, body = response.status, response.read(65536)
        if health_json:
            payload = json.loads(body.decode("utf-8"))
            good = status == 200 and payload.get("status") == "ok"
        else:
            good = 200 <= status < 400
        return (True, "") if good else (False, "unexpected response")
    except Exception as exc:
        return False, type(exc).__name__


def tls_check(host, now=None, socket_factory=socket.create_connection):
    now = time.time() if now is None else now
    try:
        context = ssl.create_default_context()
        with socket_factory((host, 443), timeout=TIMEOUT) as raw:
            with context.wrap_socket(raw, server_hostname=host) as wrapped:
                cert = wrapped.getpeercert()
        expires = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc).timestamp()
        bad = expires - now < 14 * 86400
        return not bad, "certificate expires in less than 14 days" if bad else ""
    except Exception as exc:
        return False, type(exc).__name__


def disk_check(path="/"):
    try:
        usage = shutil.disk_usage(path)
        bad = usage.used / usage.total > 0.85
        return not bad, "disk usage exceeds 85%" if bad else ""
    except Exception as exc:
        return False, type(exc).__name__


def memory_check(meminfo="/proc/meminfo"):
    try:
        values = {}
        for line in Path(meminfo).read_text(encoding="ascii").splitlines():
            key, value = line.split(":", 1)
            values[key] = int(value.strip().split()[0])
        bad = values["MemAvailable"] / values["MemTotal"] < 0.15
        return not bad, "MemAvailable below 15%" if bad else ""
    except Exception as exc:
        return False, type(exc).__name__


def containers_check(path="/run/storozh/containers.txt", expected=(), now=None):
    now = time.time() if now is None else now
    try:
        source = Path(path)
        if now - source.stat().st_mtime > 180:
            return False, "containers dump is stale"
        actual = {}
        for line in source.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) != 2:
                raise ValueError("invalid dump")
            actual[parts[0]] = parts[1].lower()
        failed = [name for name in expected if actual.get(name) != "running"]
        return (not failed, "expected containers unavailable" if failed else "")
    except Exception as exc:
        return False, type(exc).__name__


def build_checks(config):
    checks = {}
    for item in config["endpoints"]:
        checks[item["name"]] = lambda item=item: http_check(item["url"], item.get("health_json", False))
    for host in config["tls_hosts"]:
        checks["tls:" + host] = lambda host=host: tls_check(host)
    checks["disk"] = lambda: disk_check(config.get("disk_path", "/"))
    checks["memory"] = lambda: memory_check(config.get("meminfo_path", "/proc/meminfo"))
    checks["containers"] = lambda: containers_check(config.get("containers_file", "/run/storozh/containers.txt"), config["expected_containers"])
    return checks
