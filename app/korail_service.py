import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .config import settings
from .models import ConversationSession, PaymentStatus

log = logging.getLogger(__name__)


class KorailAccessError(RuntimeError):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


@dataclass
class ReservationResult:
    message: str
    reservation_number: str | None = None
    payment_status: PaymentStatus = PaymentStatus.NOT_REQUESTED


class KorailService:
    """Adapter around the KORAIL-py-SDK client.

    The third-party client is synchronous, so calls are executed in a worker
    thread by the async reservation service. No credentials or raw payloads
    are logged here.
    """

    def __init__(self) -> None:
        try:
            import importlib.metadata
            from korail_py_sdk import Korail
        except ImportError as exc:
            raise RuntimeError("korail-py-SDK is not installed") from exc
        self.provider = "korail-py-SDK"
        self.client_version = importlib.metadata.version("korail-py-SDK")
        self.client = Korail()
        log.info("KORAIL client initialized: provider=%s, package_version=%s", self.provider, self.client_version)

    def login(self, session: ConversationSession) -> None:
        log.info("Korail login started: user_type=%s", self._user_type(settings.korail_id))
        self._request("로그인", self.client.login, settings.korail_id, settings.korail_password)
        log.info("Korail login completed: provider=%s", self.provider)

    def _request(self, operation, function, *args, **kwargs):
        from korail_py_sdk import KorailDynaPathError

        try:
            return function(*args, **kwargs)
        except KorailDynaPathError as exc:
            code = getattr(exc, "code", None)
            safe_code = code if isinstance(code, str) and (
                (code.startswith("-") and code[1:].isascii() and code[1:].isdigit())
                or code == "macro_err1"
            ) else "미확인"
            reason = {
                "-8202": "서버가 네트워크 접근 정책에 따라 요청을 거절했습니다.",
                "-8004": "서버가 클라이언트 검증 또는 자동화 관련 요청을 거절했습니다.",
                "macro_err1": "서버가 클라이언트 검증 또는 자동화 관련 요청을 거절했습니다.",
                "-2000": "서버의 프로토콜 검증에서 요청이 거절되었습니다.",
                "-4001": "서버가 요청의 프로토콜 정보를 거절했습니다.",
            }.get(safe_code, "서버가 프로토콜 접근을 거절했습니다.")
            log.warning("KORAIL protocol access rejected: operation=%s, code=%s, sdk_version=%s",
                        operation, safe_code, self.client_version)
            raise KorailAccessError(
                f"{operation} 중 {reason} (코드: {safe_code})\n"
                "정확한 원인은 서버 응답만으로 확정할 수 없습니다. "
                "코레일 공식 앱/웹에서 이용 가능 여부를 확인하세요.",
                safe_code,
            ) from None

    def reserve_once(self, session: ConversationSession, card_payment=None) -> ReservationResult | None:
        from korail_py_sdk import KorailReserveOption, KorailSoldOutError

        trains = self._search_trains(session)
        option_name = {
            "GENERAL_ONLY": "GENERAL_ONLY",
            "SPECIAL_ONLY": "SPECIAL_ONLY",
            "SPECIAL_FIRST": "SPECIAL_FIRST",
        }.get(session.seat_option, "GENERAL_FIRST")
        option = getattr(KorailReserveOption, option_name)
        log.info("Train search started: route=%s->%s, date=%s, start=%s",
                 session.source_station, session.destination_station,
                 session.departure_date, session.start_time)
        filtered = [train for train in trains if self._within_max_time(train, session.max_time)]
        log.info("Search completed: count=%d, filtered_count=%d", len(trains), len(filtered))
        for train in filtered:
            if session.selected_train_numbers and str(self._field(train, "train_no")) not in session.selected_train_numbers:
                continue
            if self._seat_available(train, session.seat_option):
                log.info("Train selected: train_no=%s, departure=%s", self._field(train, "train_no"), self._field(train, "departure_time"))
                log.info("Reservation request started: provider=%s", self.provider)
                try:
                    hold = self._request("예약", self.client.reservations.create,
                        train,
                        passengers=self._passenger_counts(session),
                        option=option,
                    )
                except KorailSoldOutError:
                    log.info("Reservation seat sold out; checking next train: provider=%s", self.provider)
                    continue
                number = self._field(hold, "pnr_no")
                log.info("Reservation completed: provider=%s, reservation_number_present=%s", self.provider, bool(number))
                return self._complete_payment_if_requested(hold, number, card_payment)
        return None

    def cancel_reservation(self, reservation_number: str) -> None:
        """Cancel an existing unpaid reservation by reservation number."""
        if not reservation_number or not reservation_number.isdigit():
            raise ValueError("유효한 예약번호가 필요합니다.")
        reservation = self._request("예약 조회", self.client.reservations.find, reservation_number)
        if reservation is None:
            raise RuntimeError("예약번호에 해당하는 예약을 찾지 못했습니다.")
        self._request("예약 취소", self.client.reservations.cancel, reservation)
        log.info("Reservation cancelled: provider=%s", self.provider)

    def preview(self, session: ConversationSession) -> list[object]:
        self.login(session)
        return self.search(session)

    def search(self, session: ConversationSession) -> list[object]:
        """Search using an authenticated client without creating a reservation."""
        return [train for train in self._search_trains(session) if self._within_max_time(train, session.max_time)]

    @staticmethod
    def _passenger_counts(session: ConversationSession):
        from korail_py_sdk import KorailPassengerCounts

        return KorailPassengerCounts(adult=session.passenger_count)

    def _search_trains(self, session: ConversationSession) -> list[object]:
        departure = datetime.strptime(
            f"{session.departure_date}{session.start_time}", "%Y%m%d%H%M"
        ).replace(tzinfo=timezone(timedelta(hours=9)))
        result = self._request("열차 조회", self.client.trains.search,
            session.source_station,
            session.destination_station,
            depart_after=departure,
            train_group_code="100" if session.train_type == "KTX" else "109",
            passengers=self._passenger_counts(session),
            include_no_seats=True,
        )
        return list(result.trains)

    def _complete_payment_if_requested(self, hold, number: str | None, card_payment=None) -> ReservationResult:
        if card_payment is None:
            return ReservationResult("미결제 예약이 완료되었습니다. 공식 앱/웹에서 결제를 진행하세요.", number)

        from korail_py_sdk import CardPayment

        card = CardPayment(
            card_number=self._card_field(card_payment, "card_number"),
            card_password=self._card_field(card_payment, "card_password"),
            card_expire=self._card_field(card_payment, "card_expire"),
            birthday=self._card_field(card_payment, "birthday"),
            installment=self._card_field(card_payment, "installment") or "0",
            card_type=self._card_field(card_payment, "card_type") or "J",
        )
        log.info("Card payment started: provider=%s, reservation_number_present=%s", self.provider, bool(number))
        try:
            payment = self._request("카드 결제", self.client.reservations.pay, hold, card)
        except Exception as exc:
            log.warning("Card payment request failed; unpaid reservation retained: provider=%s, error_type=%s",
                        self.provider, type(exc).__name__)
            return ReservationResult(
                "예약은 완료되었지만 카드 결제 결과를 확인하지 못했습니다. 코레일 공식 앱/웹에서 결제 상태를 확인하세요.",
                number,
                PaymentStatus.FAILED,
            )
        if getattr(payment, "str_result", None) == "SUCC":
            log.info("Card payment completed: provider=%s, reservation_number_present=%s", self.provider, bool(number))
            return ReservationResult("예약 및 카드 결제가 완료되었습니다.", number, PaymentStatus.PAID)
        message = getattr(payment, "display_message", None) or getattr(payment, "h_msg_txt", None) or "카드 결제가 거절되었습니다."
        log.warning("Card payment failed: provider=%s, reservation_number_present=%s", self.provider, bool(number))
        return ReservationResult(
            f"예약은 완료되었지만 카드 결제에 실패했습니다: {message} 공식 앱/웹에서 결제 상태를 확인하세요.",
            number,
            PaymentStatus.FAILED,
        )

    def train_summary(self, train: object) -> str:
        departure = str(self._field(train, "departure_time") or "")[:4]
        arrival = str(self._field(train, "arrival_time") or "")[:4]
        return (
            f"{self._field(train, 'train_name') or self._field(train, 'train_group_name') or '열차'} "
            f"{self._field(train, 'train_no') or '-'} | "
            f"출발 {self._format_time(departure)} → 도착 {self._format_time(arrival)} | "
            f"{self._duration_text(departure, arrival)}"
        )

    @staticmethod
    def _format_time(value: str) -> str:
        if len(value) == 4 and value.isdigit():
            return f"{value[:2]}시 {value[2:]}분"
        return "시간 미상"

    @staticmethod
    def _duration_text(departure: str, arrival: str) -> str:
        if len(departure) != 4 or len(arrival) != 4 or not departure.isdigit() or not arrival.isdigit():
            return "소요시간 미상"
        departure_minutes = int(departure[:2]) * 60 + int(departure[2:])
        arrival_minutes = int(arrival[:2]) * 60 + int(arrival[2:])
        if arrival_minutes < departure_minutes:
            arrival_minutes += 24 * 60
        duration = arrival_minutes - departure_minutes
        return f"{duration // 60}시간 {duration % 60}분 소요"

    def close(self) -> None:
        try:
            self.client.client.clear_session()
        finally:
            self.client.close()

    @staticmethod
    def _user_type(value: str) -> str:
        return "email" if "@" in value else "phone" if value.count("-") == 2 else "membership"

    @staticmethod
    def _field(obj, name: str):
        value = getattr(obj, name, None)
        if value is None:
            aliases = {
                "train_name": "train_group_name",
                "train_no": "train_no",
                "departure_time": "departure_time",
                "arrival_time": "arrival_time",
                "general_reservation_code": "general_seat",
                "special_reservation_code": "special_seat",
            }
            value = getattr(obj, aliases.get(name, name), None)
        return value if value is not None else getattr(obj, name.replace("_", ""), None)

    def _within_max_time(self, train, max_time: str) -> bool:
        if max_time == "2400":
            return True
        value = str(self._field(train, "departure_time") or "")[:4]
        return value.isdigit() and int(value) <= int(max_time)

    def _seat_available(self, train, option: str) -> bool:
        return self._seat_class_for_train(train, option) is not None

    def _seat_class_for_train(self, train, option: str) -> str | None:
        has_general = getattr(train, "has_general_seat", None)
        has_special = getattr(train, "has_special_seat", None)
        general_code = self._field(train, "general_reservation_code")
        special_code = self._field(train, "special_reservation_code")
        general_flag = self._field(train, "general_reservation_flag")
        special_flag = self._field(train, "special_reservation_flag")
        general = (bool(has_general()) if callable(has_general) else False) or general_code == "11" or general_flag in {"Y", "11"} or self._seat_value_available(general_code)
        special = (bool(has_special()) if callable(has_special) else False) or special_code == "11" or special_flag in {"Y", "11"} or self._seat_value_available(special_code)
        log.info("Seat availability: train_no=%s, general_code=%s, general_flag=%s, special_code=%s, special_flag=%s",
                 self._field(train, "train_no"), general_code, general_flag, special_code, special_flag)
        if option == "GENERAL_ONLY":
            return "GENERAL" if general else None
        if option == "SPECIAL_ONLY":
            return "SPECIAL" if special else None
        if option == "SPECIAL_FIRST":
            if special:
                return "SPECIAL"
            return "GENERAL" if general else None
        if general:
            return "GENERAL"
        return "SPECIAL" if special else None

    @staticmethod
    def _seat_value_available(value) -> bool:
        if value is None:
            return False
        normalized = str(value).strip().upper()
        return normalized in {"Y", "11", "가능", "AVAILABLE"} or "가능" in normalized

    @staticmethod
    def _card_field(card_payment, name: str) -> str:
        value = getattr(card_payment, name, "")
        return str(value or "").strip()
