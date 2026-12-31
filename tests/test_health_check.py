import asyncio
from datetime import datetime, timedelta

import pytest

from app.config import settings
from app.health_check import HealthMonitor, KST


def test_cron_requires_five_valid_fields():
    for cron in ("", "@daily", "0 25 * * *", "0 9 * * * *"):
        with pytest.raises(ValueError):
            HealthMonitor(cron, None)
    assert HealthMonitor("0 9 * * *", None).cron == "0 9 * * *"


def test_schedule_waits_until_next_korean_time(monkeypatch):
    import app.health_check as health

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 31, 8, 30, tzinfo=KST)

    delays = []

    async def stop_sleep(delay):
        delays.append(delay)
        raise asyncio.CancelledError

    monitor = HealthMonitor("0 9 * * *", None)
    monkeypatch.setattr(health, "datetime", FixedDatetime)
    monkeypatch.setattr(health.asyncio, "sleep", stop_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.run())
    assert delays == [1800]


def test_failure_recovery_and_delivery_retry(monkeypatch):
    monkeypatch.setattr(settings, "telegram_allowed_chat_ids", "123,456")
    outcomes = iter([True, False, False, True, True])
    delivered = []
    failed_delivery = False

    def check():
        if not next(outcomes):
            raise RuntimeError("sensitive response")

    async def send(chat_id, message):
        nonlocal failed_delivery
        if chat_id == 456 and not failed_delivery:
            failed_delivery = True
            raise RuntimeError("token must not be logged")
        delivered.append((chat_id, message))

    monitor = HealthMonitor("0 9 * * *", send)
    monkeypatch.setattr(monitor, "_check_sync", check)

    async def run():
        for _ in range(5):
            await monitor.check_once()

    asyncio.run(run())
    assert [chat for chat, _ in delivered] == [123, 456, 123, 456]
    assert all("실패" in message for _, message in delivered[:2])
    assert all("복구" in message for _, message in delivered[2:])
    assert all("sensitive response" not in message for _, message in delivered)


def test_check_uses_tomorrows_route_and_accepts_no_results(monkeypatch):
    from korail_py_sdk import KorailNoResultsError

    import app.health_check as health

    calls = []

    class FakeService:
        def login(self, session):
            calls.append(("login", session))

        def search(self, session):
            calls.append(("search", session))
            raise KorailNoResultsError("NO_RESULTS", "No trains")

        def close(self):
            calls.append(("close", None))

    monkeypatch.setattr(health, "KorailService", FakeService)
    HealthMonitor._check_sync()
    session = calls[0][1]
    assert (session.source_station, session.destination_station) == ("서울", "부산")
    assert session.departure_date == (datetime.now(KST).date() + timedelta(days=1)).strftime("%Y%m%d")
    assert [name for name, _ in calls] == ["login", "search", "close"]


def test_login_failure_is_not_treated_as_empty_search(monkeypatch):
    import app.health_check as health
    from korail_py_sdk import KorailNoResultsError

    closed = []

    class FakeService:
        def login(self, session):
            raise KorailNoResultsError("NO_RESULTS", "Login failure")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(health, "KorailService", FakeService)
    with pytest.raises(KorailNoResultsError):
        HealthMonitor._check_sync()
    assert closed == [True]


@pytest.mark.parametrize("docker,enabled,expected", [(False, True, False), (True, False, False), (True, True, True)])
def test_monitor_only_runs_in_enabled_docker(monkeypatch, docker, enabled, expected):
    import importlib
    from types import SimpleNamespace

    main_module = importlib.import_module("app.main")
    import app.health_check as health

    monkeypatch.setattr(settings, "telegram_bot_token", "test")
    monkeypatch.setattr(settings, "telegram_allowed_chat_ids", "123")
    monkeypatch.setattr(settings, "korail_id", "test")
    monkeypatch.setattr(settings, "korail_password", "test")
    monkeypatch.setattr(settings, "korail_auto_payment_enabled", False)
    monkeypatch.setattr(settings, "korail_health_check_enabled", enabled)
    started = []

    class FakeBot:
        def __init__(self):
            self.application = SimpleNamespace(bot=SimpleNamespace(send_message=None))

        async def run(self):
            pass

        async def stop(self):
            pass

    class FakeMonitor:
        def __init__(self, cron, send_message):
            pass

        async def run(self):
            started.append(True)
            await asyncio.Event().wait()

    monkeypatch.setattr(main_module, "TelegramBot", FakeBot)
    monkeypatch.setattr(health, "HealthMonitor", FakeMonitor)

    async def run():
        task = asyncio.create_task(main_module.main(docker=docker))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        task.cancel()
        await task

    asyncio.run(run())
    assert bool(started) is expected
