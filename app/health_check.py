"""Scheduled, read-only KORAIL checks for the Docker entry point."""

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from croniter import croniter

from .config import settings
from .korail_service import KorailService
from .models import ConversationSession

log = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")


class HealthMonitor:
    def __init__(self, cron: str, send_message):
        if len(cron.split()) != 5 or not croniter.is_valid(cron):
            raise ValueError("KORAIL_HEALTH_CHECK_CRON은 유효한 5개 필드 크론식이어야 합니다.")
        try:
            croniter(cron, datetime.now(KST)).get_next(datetime)
        except (ValueError, OverflowError) as exc:
            raise ValueError("KORAIL_HEALTH_CHECK_CRON에 실행 가능한 시간이 없습니다.") from exc
        self.cron = cron
        self.send_message = send_message
        # Track delivered alerts per chat so a failed delivery can be retried.
        self.notified_failures: set[int] = set()

    @staticmethod
    def _check_sync():
        from korail_py_sdk import KorailNoResultsError

        session = ConversationSession(
            departure_date=(datetime.now(KST).date() + timedelta(days=1)).strftime("%Y%m%d"),
            source_station="서울",
            destination_station="부산",
            start_time="0000",
        )
        service = KorailService()
        try:
            service.login(session)
            try:
                service.search(session)
            except KorailNoResultsError:
                # A valid response with no trains still proves the search works.
                pass
        finally:
            service.close()

    async def check_once(self):
        try:
            await asyncio.to_thread(self._check_sync)
            healthy = True
            detail = ""
            log.info("KORAIL health check succeeded")
        except Exception as exc:
            healthy = False
            # SDK exceptions can contain raw responses or credentials.
            code = getattr(exc, "code", None)
            safe_code = code if isinstance(code, str) and len(code) <= 20 and (
                code.lstrip("-").isascii() and code.lstrip("-").isdigit()
            ) else None
            detail = type(exc).__name__ + (f" ({safe_code})" if safe_code else "")
            log.warning("KORAIL health check failed: error_type=%s, code=%s", type(exc).__name__, safe_code)

        for chat_id in sorted(settings.allowed_chat_ids()):
            if healthy == (chat_id not in self.notified_failures):
                continue
            message = (
                "✅ 코레일 조회 점검 복구\n서울 → 부산 열차 조회가 정상으로 돌아왔습니다."
                if healthy else
                f"⚠️ 코레일 조회 점검 실패\n서울 → 부산 열차 조회에 실패했습니다.\n오류 유형: {detail}\n"
                "컨테이너 로그와 SDK 버전을 확인해 주세요."
            )
            try:
                await self.send_message(chat_id, message)
            except Exception as exc:
                log.warning("Health notification failed: error_type=%s", type(exc).__name__)
                continue
            if healthy:
                self.notified_failures.discard(chat_id)
            else:
                self.notified_failures.add(chat_id)

    async def run(self):
        log.info("KORAIL health check scheduled: cron=%s, timezone=Asia/Seoul", self.cron)
        while True:
            now = datetime.now(KST)
            next_run = croniter(self.cron, now).get_next(datetime)
            await asyncio.sleep(max(0, (next_run - now).total_seconds()))
            await self.check_once()
