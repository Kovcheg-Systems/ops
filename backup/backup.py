#!/usr/bin/env python3
"""Безопасный runner резервного копирования на стандартной библиотеке Python."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

RETENTION = ("--keep-daily", "7", "--keep-weekly", "4", "--keep-monthly", "6")
FRESHNESS_HOURS = 26


class BackupError(RuntimeError):
    def __init__(self, stage: str, message: str, exit_code: int = 1):
        super().__init__(message)
        self.stage = stage
        self.exit_code = exit_code


def load_config(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupError("config", f"invalid configuration ({type(exc).__name__})", 2) from None
    if not isinstance(data, dict):
        raise BackupError("config", "configuration root must be an object", 2)
    for key in ("databases", "config_files", "event_file", "temp_parent"):
        if key not in data:
            raise BackupError("config", f"missing setting: {key}", 2)
    if not isinstance(data["databases"], list) or not data["databases"]:
        raise BackupError("config", "databases must be a non-empty list", 2)
    if not isinstance(data["config_files"], list):
        raise BackupError("config", "config_files must be a list", 2)
    for group in ("databases", "config_files"):
        for item in data[group]:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k] for k in ("name", "source")):
                raise BackupError("config", f"invalid {group} entry", 2)
            if Path(item["name"]).name != item["name"]:
                raise BackupError("config", "entry name must be a filename", 2)
    if not isinstance(data["event_file"], str) or not isinstance(data["temp_parent"], str):
        raise BackupError("config", "event_file and temp_parent must be paths", 2)
    return data


def run_command(args: list[str], *, env: dict[str, str] | None = None,
                capture: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, check=True, text=True, capture_output=capture, env=env)
    except FileNotFoundError:
        raise BackupError("restic", "required executable is unavailable", 127) from None
    except subprocess.CalledProcessError as exc:
        raise BackupError("restic", "external command failed", exc.returncode or 1) from None


def restic_env() -> dict[str, str]:
    if not os.environ.get("RESTIC_REPOSITORY") or not os.environ.get("RESTIC_PASSWORD_FILE"):
        raise BackupError("environment", "required restic environment is missing", 2)
    return os.environ.copy()


def sqlite_snapshot(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise BackupError("sqlite", "database source is unavailable")
    try:
        src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            dst = sqlite3.connect(destination)
            try:
                src.backup(dst)
                result = dst.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise BackupError("sqlite", "database integrity check failed")
            finally:
                dst.close()
        finally:
            src.close()
    except sqlite3.Error:
        raise BackupError("sqlite", "SQLite backup failed") from None


def copy_inputs(config: dict[str, Any], staging: Path) -> None:
    db_dir = staging / "databases"
    db_dir.mkdir(mode=0o700)
    for item in config["databases"]:
        sqlite_snapshot(Path(item["source"]), db_dir / item["name"])


def write_event(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def timestamp(now: dt.datetime) -> str:
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    return now.astimezone(dt.timezone.utc).isoformat()


def run_backup(config: dict[str, Any], *, command: Callable = run_command,
               clock: Callable[[], float] = time.time,
               now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc)) -> int:
    started, started_at = clock(), now()
    status, stage, error_class, exit_code = "backup_failed", "prepare", None, 1
    snapshot_id, size, temp_dir = None, 0, None
    event_write_failed = False
    try:
        env = restic_env()
        parent = Path(config["temp_parent"])
        parent.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(tempfile.mkdtemp(prefix="backup-", dir=parent))
        os.chmod(temp_dir, 0o700)
        stage = "collect"
        copy_inputs(config, temp_dir)
        size = sum(p.stat().st_size for p in temp_dir.rglob("*") if p.is_file())
        stage = "restic-backup"
        try:
            backup_paths = [str(temp_dir / "databases"), *(item["source"] for item in config["config_files"])]
            result = command(["restic", "backup", "--json", *backup_paths], env=env)
        except BackupError as exc:
            raise BackupError(stage, "restic backup command failed", exc.exit_code) from None
        except subprocess.CalledProcessError as exc:
            raise BackupError(stage, "restic backup command failed", exc.returncode or 1) from None
        for line in (result.stdout or "").splitlines():
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if payload.get("message_type") == "summary":
                snapshot_id = payload.get("snapshot_id")
        if not snapshot_id:
            raise BackupError(stage, "snapshot id missing from restic response")
        stage = "forget"
        try:
            command(["restic", "forget", *RETENTION, "--prune"], env=env)
        except BackupError as exc:
            raise BackupError(stage, "restic retention command failed", exc.exit_code) from None
        except subprocess.CalledProcessError as exc:
            raise BackupError(stage, "restic retention command failed", exc.returncode or 1) from None
        status, stage, exit_code = "backup_success", None, 0
    except BackupError as exc:
        stage, error_class, exit_code = exc.stage, type(exc).__name__, exc.exit_code
    except Exception as exc:
        stage, error_class, exit_code = stage, type(exc).__name__, 1
    finally:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
        event = {
            "status": status, "time": timestamp(started_at),
            "duration_seconds": round(max(0.0, clock() - started), 3),
            "size_bytes": size, "snapshot_id": snapshot_id,
            "error_stage": stage, "error_class": error_class, "exit_code": exit_code,
        }
        try:
            write_event(Path(config["event_file"]), event)
        except OSError:
            event_write_failed = True
    return 3 if event_write_failed else exit_code


def latest_snapshot_time(command: Callable, env: dict[str, str]) -> dt.datetime:
    result = command(["restic", "snapshots", "--latest", "1", "--json"], env=env)
    try:
        data = json.loads(result.stdout or "[]")
        raw = data[0]["time"]
        value = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    except (ValueError, TypeError, KeyError, IndexError, json.JSONDecodeError):
        raise BackupError("freshness", "latest snapshot metadata is unavailable") from None


def verify_backup(*, command: Callable = run_command,
                  now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc)) -> int:
    try:
        env = restic_env()
        latest = latest_snapshot_time(command, env)
        current = now()
        if current.tzinfo is None:
            current = current.replace(tzinfo=dt.timezone.utc)
        age = current.astimezone(dt.timezone.utc) - latest.astimezone(dt.timezone.utc)
        if age.total_seconds() < 0 or age > dt.timedelta(hours=FRESHNESS_HOURS):
            raise BackupError("freshness", "latest snapshot outside allowed age")
        command(["restic", "check", "--read-data-subset=5%"], env=env)
        return 0
    except BackupError as exc:
        print(f"verify failed: {exc.stage} ({type(exc).__name__})", file=sys.stderr)
        return exc.exit_code


def drill_plan(config: dict[str, Any]) -> int:
    plan = {"mode": "drill-plan", "steps": [
        "Проверить наличие RESTIC_PASSWORD_FILE без вывода ключа.",
        "Выполнить restic restore latest в отдельный пустой каталог.",
        "Для восстановленных SQLite выполнить PRAGMA integrity_check.",
        "Проверить конфигурацию и права, не выводя секреты.",
        "Записать длительность и фактические RPO/RTO.",
    ], "event_file": config["event_file"]}
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


def write_early_failure_event(config_path: Path, exc: BackupError) -> None:
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        event_path = raw.get("event_file") if isinstance(raw, dict) else None
        if not isinstance(event_path, str) or not event_path:
            return
        write_event(Path(event_path), {
            "status": "backup_failed",
            "time": timestamp(dt.datetime.now(dt.timezone.utc)),
            "duration_seconds": 0.0,
            "size_bytes": 0,
            "snapshot_id": None,
            "error_stage": exc.stage,
            "error_class": type(exc).__name__,
            "exit_code": exc.exit_code,
        })
    except (OSError, ValueError, TypeError):
        return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("run", "verify", "drill-plan"))
    parser.add_argument("--config", default=str(Path(__file__).with_name("config.json")))
    args = parser.parse_args(argv)
    try:
        config = load_config(Path(args.config))
        if args.mode == "run":
            return run_backup(config)
        if args.mode == "verify":
            return verify_backup()
        return drill_plan(config)
    except BackupError as exc:
        if args.mode == "run":
            write_early_failure_event(Path(args.config), exc)
        print(f"backup failed: {exc.stage} ({type(exc).__name__})", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
