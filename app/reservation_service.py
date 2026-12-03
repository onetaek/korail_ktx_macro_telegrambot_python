import asyncio
import logging
import uuid
import random
from datetime import datetime, timezone

from .config import settings
from .korail_service import KorailService
from .models import JobStatus, PaymentStatus, ReservationJob, ConversationSession
from . import state

log = logging.getLogger(__name__)


class ReservationService:
    def create(self, chat_id: int, session: ConversationSession, card_payment=None) -> ReservationJob:
        job = ReservationJob(str(uuid.uuid4()), chat_id, session, cancel_event=asyncio.Event(), card_payment=card_payment)
        state.reservation_jobs[job.job_id] = job
        log.info("Reservation job created: job_id=%s, chat_id=%s", job.job_id, chat_id)
        return job

    def start(self, job: ReservationJob, notify) -> None:
        task = asyncio.create_task(self._run(job, notify), name=f"reservation-{job.job_id}")
        state.running_tasks[job.job_id] = task

    async def cancel(self, job_id: str) -> bool:
        job = state.reservation_jobs.get(job_id)
        if not job: return False
        if job.status == JobStatus.RESERVED and job.reservation_number:
            service = KorailService()
            try:
                await asyncio.to_thread(service.login, job.session)
                await asyncio.to_thread(service.cancel_reservation, job.reservation_number)
                job.status = JobStatus.CANCELLED
                job.result_message = "예약번호로 미결제 예약을 취소했습니다."
                job.completed_at = datetime.now(timezone.utc)
                log.info("Reserved hold cancelled: job_id=%s", job.job_id)
                return True
            finally:
                await asyncio.to_thread(service.close)
        job.cancel_event.set()
        task = state.running_tasks.get(job_id)
        if not task or task.done():
            job.status = JobStatus.CANCELLED
            job.completed_at = datetime.now(timezone.utc)
        else:
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                pass
        log.info("Reservation job cancelled: job_id=%s", job_id)
        return True

    async def _run(self, job: ReservationJob, notify) -> None:
        job.status = JobStatus.RUNNING
        service = KorailService()
        deadline = asyncio.get_running_loop().time() + settings.korail_max_search_minutes * 60
        try:
            await asyncio.to_thread(service.login, job.session)
            while asyncio.get_running_loop().time() < deadline:
                if job.cancel_event.is_set():
                    job.status = JobStatus.CANCELLED
                    return
                job.attempt_count += 1
                log.info("Reservation attempt started: job_id=%s, attempt=%d", job.job_id, job.attempt_count)
                result = await asyncio.to_thread(service.reserve_once, job.session, job.card_payment)
                if job.cancel_event.is_set():
                    job.status = JobStatus.CANCELLED
                    return
                if result:
                    job.status = JobStatus.RESERVED
                    job.result_message = f"{result.message} (예약 시도 {job.attempt_count}회)"
                    job.reservation_number = result.reservation_number
                    job.payment_status = result.payment_status
                    await notify(job)
                    return
                log.info("No available train; retrying: job_id=%s", job.job_id)
                base_interval = max(0.001, settings.korail_search_interval_seconds)
                jitter_min, jitter_max = settings.search_jitter_range()
                jitter = random.uniform(jitter_min, jitter_max)
                wait_seconds = base_interval + jitter
                log.info("Waiting before next search: base=%.3fs, jitter=%.3fs, total=%.3fs",
                         base_interval, jitter, wait_seconds)
                await asyncio.sleep(wait_seconds)
            job.status = JobStatus.FAILED
            job.result_message = f"검색 시간 내 예약 가능한 열차를 찾지 못했습니다. (예약 시도 {job.attempt_count}회)"
            await notify(job)
        except asyncio.CancelledError:
            job.status = JobStatus.CANCELLED
            raise
        except Exception as exc:
            job.status = JobStatus.FAILED
            job.result_message = (
                "KORAIL 요청 처리 중 오류가 발생했습니다. 계정 정보나 서버 응답은 노출하지 않았습니다. "
                f"(오류 유형: {type(exc).__name__}, 예약 시도 {job.attempt_count}회)"
            )
            log.error("Reservation failed: job_id=%s, error_type=%s", job.job_id, type(exc).__name__)
            await notify(job)
        finally:
            try:
                await asyncio.to_thread(service.close)
            except Exception as exc:
                log.warning("KORAIL client cleanup failed: job_id=%s, error_type=%s",
                            job.job_id, type(exc).__name__)
            job.completed_at = datetime.now(timezone.utc)
            state.running_tasks.pop(job.job_id, None)
