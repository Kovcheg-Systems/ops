import datetime as dt
import json
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backup.backup import load_config, run_backup, verify_backup, BackupError, copy_inputs, main


@pytest.fixture
def setup(tmp_path, monkeypatch):
    source = tmp_path / "source.db"
    conn = sqlite3.connect(source)
    conn.execute("create table sample(value text)")
    conn.execute("insert into sample values ('hello')")
    conn.commit()
    conn.close()
    secret = "VERY_SECRET_SHOULD_NEVER_LEAK"
    monkeypatch.setenv("RESTIC_REPOSITORY", "s3:private/repository")
    monkeypatch.setenv("RESTIC_PASSWORD_FILE", "/protected/password-file")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", secret)
    config_sources = []
    for name in ("gateway.env", "compose.yml", "bot.env"):
        config_source = tmp_path / name
        config_source.write_text("SECRET=" + secret, encoding="utf-8")
        config_sources.append({"name": name, "source": str(config_source)})
    config = {
        "temp_parent": str(tmp_path / "tmp"),
        "event_file": str(tmp_path / "events" / "event.json"),
        "databases": [{"name": "sample.db", "source": str(source)}],
        "config_files": config_sources,
    }
    return tmp_path, config, secret


def test_online_sqlite_copy_integrity_and_success_event(setup):
    root, config, _ = setup
    seen = []
    def fake(args, env=None, capture=True):
        seen.append(args)
        if args[1] == "backup":
            db_dir = Path(args[3])
            assert db_dir.name == "databases"
            assert sorted(p.name for p in db_dir.parent.iterdir()) == ["databases"]
            assert args[4:] == [item["source"] for item in config["config_files"]]
            assert all(Path(path).is_file() for path in args[4:])
            conn = sqlite3.connect(db_dir / "sample.db")
            try:
                assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            finally:
                conn.close()
            return SimpleNamespace(stdout=json.dumps({"message_type": "summary", "snapshot_id": "abc123"}))
        return SimpleNamespace(stdout="")
    now = dt.datetime(2026, 12, 11, 3, tzinfo=dt.timezone.utc)
    assert run_backup(config, command=fake, clock=lambda: 10.0, now=lambda: now) == 0
    event_text = Path(config["event_file"]).read_text()
    event = json.loads(event_text)
    assert event["status"] == "backup_success"
    assert event["snapshot_id"] == "abc123"
    assert event["error_stage"] is None
    assert event["time"] == "2026-12-11T03:00:00+00:00"
    assert event["duration_seconds"] == 0.0
    assert len(seen) == 2
    assert seen[1][1] == "forget"
    assert "--keep-daily" in seen[1] and seen[1][seen[1].index("--keep-daily")+1] == "7"
    assert "--keep-weekly" in seen[1] and seen[1][seen[1].index("--keep-weekly")+1] == "4"
    assert "--keep-monthly" in seen[1] and seen[1][seen[1].index("--keep-monthly")+1] == "6"
    assert list((root / "tmp").iterdir()) == []


def test_failure_cleans_temp_and_event_has_no_secrets_or_environment(setup, capsys):
    root, config, secret = setup
    def fail(args, env=None, capture=True):
        raise subprocess.CalledProcessError(9, args, stderr=secret)
    assert run_backup(config, command=fail, clock=lambda: 1.0,
                      now=lambda: dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)) == 9
    event_text = Path(config["event_file"]).read_text()
    logs = capsys.readouterr()
    combined = event_text + logs.out + logs.err
    assert "backup_failed" in event_text
    for forbidden in (secret, "s3:private/repository", "/protected/password-file",
                      "AWS_SECRET_ACCESS_KEY", "RESTIC_PASSWORD_FILE"):
        assert forbidden not in combined
    assert list((root / "tmp").iterdir()) == []


def test_freshness_and_restic_check(setup):
    _, _, _ = setup
    now = dt.datetime(2026, 12, 11, 3, tzinfo=dt.timezone.utc)
    calls = []
    def fake(args, env=None, capture=True):
        calls.append(args)
        if args[1] == "snapshots":
            return SimpleNamespace(stdout=json.dumps([{"time": "2026-12-10T02:00:00+00:00"}]))
        return SimpleNamespace(stdout="")
    assert verify_backup(command=fake, now=lambda: now) == 0
    assert calls[-1] == ["restic", "check", "--read-data-subset=5%"]


def test_stale_snapshot_fails_before_integrity_check(setup):
    _, _, _ = setup
    def fake(args, env=None, capture=True):
        return SimpleNamespace(stdout=json.dumps([{"time": "2026-12-09T00:00:00+00:00"}]))
    assert verify_backup(command=fake, now=lambda: dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc)) == 1


@pytest.mark.parametrize("payload", [
    {},
    {"databases": [], "config_files": [], "event_file": "x", "temp_parent": "y"},
    {"databases": [{"name": "../bad", "source": "/x"}], "config_files": [], "event_file": "x", "temp_parent": "y"},
])
def test_bad_config_rejected(tmp_path, payload):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(BackupError):
        load_config(path)


def test_missing_environment_emits_failed_event(setup, monkeypatch):
    _, config, _ = setup
    monkeypatch.delenv("RESTIC_REPOSITORY")
    assert run_backup(config, clock=lambda: 0.0,
                      now=lambda: dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)) == 2
    event = json.loads(Path(config["event_file"]).read_text())
    assert event["status"] == "backup_failed"
    assert event["error_stage"] == "environment"


def test_copy_inputs_stages_only_sqlite_databases(setup, tmp_path):
    _, config, _ = setup
    staging = tmp_path / "manual-staging"
    staging.mkdir()
    copy_inputs(config, staging)
    assert sorted(p.name for p in staging.iterdir()) == ["databases"]
    assert sorted(p.name for p in (staging / "databases").iterdir()) == ["sample.db"]


def test_earliest_config_validation_failure_writes_event_when_path_is_known(tmp_path, capsys):
    event_path = tmp_path / "events" / "early.json"
    config_path = tmp_path / "bad-but-readable.json"
    config_path.write_text(json.dumps({
        "event_file": str(event_path),
        "temp_parent": str(tmp_path / "tmp"),
        "databases": [],
        "config_files": [],
    }), encoding="utf-8")
    assert main(["run", "--config", str(config_path)]) == 2
    event = json.loads(event_path.read_text(encoding="utf-8"))
    assert event["status"] == "backup_failed"
    assert event["error_stage"] == "config"
    assert event["error_class"] == "BackupError"
