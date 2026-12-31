import asyncio
import logging
from contextlib import suppress

from . import state
from .config import settings
from .telegram_bot import TelegramBot


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)


async def main(*, docker: bool = False) -> None:
    if not settings.telegram_bot_token or not settings.allowed_chat_ids():
        raise RuntimeError("TELEGRAM_BOT_TOKEN과 TELEGRAM_ALLOWED_CHAT_IDS를 설정해야 합니다.")
    if not settings.korail_id or not settings.korail_password:
        raise RuntimeError("KORAIL_ID와 KORAIL_PASSWORD를 설정해야 합니다.")
    try:
        settings.card_payment()
    except ValueError as exc:
        raise RuntimeError(f"자동 결제 환경변수 설정이 잘못되었습니다: {exc}") from exc

    telegram_bot = TelegramBot()
    monitor = None
    if docker and settings.korail_health_check_enabled:
        from .health_check import HealthMonitor

        monitor = HealthMonitor(settings.korail_health_check_cron, telegram_bot.application.bot.send_message)
    await telegram_bot.run()
    log.info("Telegram long polling started")
    monitor_task = asyncio.create_task(monitor.run(), name="korail-health-check") if monitor else None

    try:
        await asyncio.Event().wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        if monitor_task:
            monitor_task.cancel()
            with suppress(asyncio.CancelledError):
                await monitor_task
        for task in list(state.running_tasks.values()):
            task.cancel()
        await telegram_bot.stop()
        log.info("Application stopped")


if __name__ == "__main__":
    asyncio.run(main())
