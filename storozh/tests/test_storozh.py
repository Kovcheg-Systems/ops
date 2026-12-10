import os
from storozh.state import StateStore, enqueue, transition
from storozh.checks import containers_check, memory_check, http_check, tls_check, disk_check
from storozh.channels import MaxChannel, TelegramChannel
from storozh.__main__ import interval_for


def test_three_failures_then_recovery():
    state = {}
    assert transition(state, "http", False, 10) == []
    assert transition(state, "http", False, 11) == []
    assert transition(state, "http", False, 12) == [{"kind": "bad", "check": "http"}]
    assert transition(state, "http", True, 13) == [{"kind": "recovered", "check": "http", "since": 12}]


def test_six_hour_reminder_even_when_epoch_zero():
    state = {}
    for instant in (0, 1, 2):
        transition(state, "disk", False, instant)
    assert transition(state, "disk", False, 21602) == [{"kind": "reminder", "check": "disk"}]


def test_state_atomic_roundtrip_and_permissions(tmp_path):
    store = StateStore(tmp_path / "state.json")
    with store.locked():
        data = store.load()
        data["checks"]["disk"] = {"status": "OK"}
        store.save(data)
    assert store.load()["checks"]["disk"]["status"] == "OK"
    assert (tmp_path / "state.json").stat().st_mode & 0o777 == 0o600


def test_container_dump_status_and_staleness(tmp_path):
    path = tmp_path / "containers.txt"
    path.write_text("kovcheg-bot running\ngateway exited\n", encoding="utf-8")
    os.utime(path, (1000, 1000))
    assert containers_check(path, ["kovcheg-bot"], now=1001) == (True, "")
    assert containers_check(path, ["gateway"], now=1001)[0] is False
    assert containers_check(path, ["gateway"], now=1181)[0] is False


def test_memory_available_threshold(tmp_path):
    path = tmp_path / "meminfo"
    path.write_text("MemTotal: 1000 kB\nMemAvailable: 140 kB\n", encoding="ascii")
    assert memory_check(path)[0] is False
    path.write_text("MemTotal: 1000 kB\nMemAvailable: 150 kB\n", encoding="ascii")
    assert memory_check(path)[0] is True


def test_http_health_response_is_mocked(monkeypatch):
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return b'{"status":"ok"}'
    class Opener:
        def open(self, request, timeout): return Response()
    assert http_check("https://example.invalid/health", True, Opener()) == (True, "")


def test_max_channel_missing_credentials_is_rejected():
    try:
        MaxChannel("", "").send("test")
    except RuntimeError as error:
        assert "credentials" in str(error)
    else:
        assert False


def test_telegram_failure_does_not_leak_credentials(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("sensitive network detail")
    monkeypatch.setattr("urllib.request.urlopen", fail)
    try:
        TelegramChannel("secret-token", "secret-chat").send("test")
    except RuntimeError as error:
        assert "secret-token" not in str(error)
        assert "secret-chat" not in str(error)
    else:
        assert False


def test_enqueue_creates_independent_channel_items():
    state = {"queue": []}
    enqueue(state, {"kind": "bad", "check": "disk"})
    assert [item["channel"] for item in state["queue"]] == ["telegram", "max"]


def test_check_intervals_match_architecture():
    assert interval_for("gateway") == 60
    assert interval_for("containers") == 60
    assert interval_for("disk") == 300
    assert interval_for("memory") == 300
    assert interval_for("tls:example.invalid") == 21600


def test_tls_threshold_with_fake_certificate(monkeypatch):
    from datetime import datetime, timezone
    import storozh.checks as checks

    class Wrapped:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def getpeercert(self): return {"notAfter": "Dec 23 00:00:00 2026 GMT"}

    class Raw:
        def __enter__(self): return self
        def __exit__(self, *args): pass

    class Context:
        def wrap_socket(self, raw, server_hostname): return Wrapped()

    monkeypatch.setattr(checks.ssl, "create_default_context", lambda: Context())
    now = datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp()
    assert tls_check("example.invalid", now=now, socket_factory=lambda *a, **k: Raw())[0] is False


def test_disk_threshold_with_fake_usage(monkeypatch):
    import collections
    import storozh.checks as checks
    usage = collections.namedtuple("Usage", "total used free")
    monkeypatch.setattr(checks.shutil, "disk_usage", lambda path: usage(1000, 851, 149))
    assert disk_check("/fake")[0] is False
    monkeypatch.setattr(checks.shutil, "disk_usage", lambda path: usage(1000, 850, 150))
    assert disk_check("/fake")[0] is True


def test_daily_summary_is_sent_once_per_day(tmp_path):
    import json
    from storozh.__main__ import run

    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    sent = []

    class FakeChannel:
        def __init__(self, name):
            self.name = name
        def send(self, message):
            sent.append((self.name, message))

    checks = {"synthetic": lambda: (True, "")}
    channels = [FakeChannel("telegram"), FakeChannel("max")]
    run(config, tmp_path / "state.json", now=1700000000, checks=checks, channels=channels)
    run(config, tmp_path / "state.json", now=1700000030, checks=checks, channels=channels)
    assert len(sent) == 2
    assert all(message == "Сторож жив" for _, message in sent)


def test_lock_prevents_parallel_run(tmp_path):
    import pytest
    store = StateStore(tmp_path / "state.json")
    with store.locked():
        with pytest.raises(BlockingIOError):
            with store.locked():
                pass


def test_failed_channel_is_queued_without_blocking_other_channel(tmp_path):
    import json
    from storozh.__main__ import run

    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    delivered = []

    class BrokenTelegram:
        name = "telegram"
        def send(self, message):
            raise OSError("private network error")

    class WorkingMax:
        name = "max"
        def send(self, message):
            delivered.append(message)

    checks = {"synthetic": lambda: (True, "")}
    state_path = tmp_path / "state.json"
    run(config, state_path, now=1700000000, checks=checks, channels=[BrokenTelegram(), WorkingMax()])
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert delivered == ["Сторож жив"]
    assert len(state["queue"]) == 1
    assert state["queue"][0]["channel"] == "telegram"
    assert state["queue"][0]["attempts"] == 1
    assert state["queue"][0]["next_attempt"] == 1700000120



def test_minute_check_runs_again_after_59_seconds(tmp_path):
    import json
    from storozh.__main__ import run

    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    calls = []
    check = lambda: (calls.append(1) or True, "")
    run(config, tmp_path / "state.json", now=1000, checks={"gateway": check}, channels=[])
    run(config, tmp_path / "state.json", now=1059, checks={"gateway": check}, channels=[])
    assert len(calls) == 2


def test_corrupt_state_is_archived_and_alerted(tmp_path):
    import json
    from storozh.__main__ import run

    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    state_path = tmp_path / "state.json"
    state_path.write_text("{broken", encoding="utf-8")
    sent = []

    class FakeChannel:
        name = "telegram"
        def send(self, message):
            sent.append(message)

    run(config, state_path, now=1700000000, checks={"synthetic": lambda: (True, "")}, channels=[FakeChannel()])
    archives = list(tmp_path.glob("state.json.corrupt-*"))
    assert len(archives) == 1
    assert archives[0].read_text(encoding="utf-8") == "{broken"
    assert "Состояние Сторожа повреждено, восстановлено с нуля" in sent
    assert json.loads(state_path.read_text(encoding="utf-8"))["version"] == 1


def test_structurally_invalid_state_is_recovered(tmp_path):
    import json
    store = StateStore(tmp_path / "state.json")
    store.path.write_text(json.dumps({"version": 1, "checks": [], "queue": []}), encoding="utf-8")
    with store.locked():
        state = store.load()
    assert store.recovered_corrupt is True
    assert state["checks"] == {}
    assert len(list(tmp_path.glob("state.json.corrupt-*"))) == 1


def test_configured_channels_require_both_credentials():
    from storozh.channels import configured_channels
    assert configured_channels({"STORAZH_TG_TOKEN": "token"}) == []
    assert configured_channels({"STORAZH_MAX_CHAT": "42"}) == []
    assert [c.name for c in configured_channels({
        "STORAZH_TG_TOKEN": "t", "STORAZH_TG_CHAT": "1",
        "STORAZH_MAX_TOKEN": "m", "STORAZH_MAX_CHAT": "2",
    })] == ["telegram", "max"]


def test_enqueue_only_targets_enabled_channels():
    state = {"queue": []}
    enqueue(state, {"kind": "bad"}, {"telegram"}, now=123)
    assert [item["channel"] for item in state["queue"]] == ["telegram"]


def test_expired_queue_items_are_discarded_with_sanitized_log(tmp_path, caplog):
    import json
    from storozh.__main__ import run, QUEUE_MAX_AGE

    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "version": 1, "checks": {}, "last_checked": {}, "last_daily": __import__("time").strftime("%Y-%m-%d", __import__("time").gmtime(1000 + QUEUE_MAX_AGE + 1)),
        "queue": [{"channel": "telegram", "event": {"text": "PRIVATE EVENT BODY"},
                   "created_at": 1000, "attempts": 0, "next_attempt": 0}],
    }), encoding="utf-8")
    class FakeChannel:
        name = "telegram"
        def send(self, message):
            raise AssertionError("expired item must not be sent")
    run(config, state_path, now=1000 + QUEUE_MAX_AGE + 1, checks={}, channels=[FakeChannel()])
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["queue"] == []
    assert "discarded 1 expired queue item(s)" in caplog.text
    assert "PRIVATE EVENT BODY" not in caplog.text


def test_max_channel_uses_official_request_contract_and_mock_only():
    import json
    from storozh.channels import MaxChannel
    captured = {}
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return b'{"message":{"mid":"mock-id"}}'
    def opener(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = dict(request.header_items())
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return Response()
    MaxChannel("top-secret", "987", opener=opener).send("hello")
    assert captured["url"] == "https://platform-api2.max.ru/messages?chat_id=987"
    assert captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == "top-secret"
    assert captured["body"] == {"text": "hello"}
    assert captured["timeout"] == 5


def test_max_channel_sanitizes_errors():
    class Failing:
        def __call__(self, request, timeout):
            raise OSError("top-secret 987 private details")
    try:
        MaxChannel("top-secret", "987", opener=Failing()).send("hello")
    except RuntimeError as error:
        assert str(error) == "MAX delivery failed"
        assert "top-secret" not in str(error) and "987" not in str(error)
    else:
        assert False


def test_max_channel_personal_dialog_uses_user_id():
    import json
    from storozh.channels import MaxChannel, configured_channels
    captured = {}
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return b'{"message":{"mid":"mock-id"}}'
    def opener(request, timeout):
        captured["url"] = request.full_url
        return Response()
    MaxChannel("tok", "555", opener=opener, user=True).send("hello")
    assert captured["url"] == "https://platform-api2.max.ru/messages?user_id=555"
    channels = configured_channels({"STORAZH_MAX_TOKEN": "m", "STORAZH_MAX_USER": "555"})
    assert [c.name for c in channels] == ["max"] and channels[0].user is True
    assert configured_channels({"STORAZH_MAX_USER": "555"}) == []
