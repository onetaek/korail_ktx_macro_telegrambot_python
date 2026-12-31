# KORAIL KTX 예약 프로그램

KORAIL 열차를 조회하고 선택한 열차의 미결제 예약을 시도하는 개인용 프로그램입니다.

- GUI 방식: Windows 사용자가 가장 쉽게 사용
- Telegram 방식: Telegram 채팅으로 원격 사용
- 서버 방식: Linux 서버에서 Telegram 봇을 상시 실행
- GUI에서 선택적으로 카드 자동 결제 지원
- GUI에서 선택적으로 Telegram 예약 완료 알림 지원
- 환불은 지원하지 않음
- 예약 상태는 메모리에만 저장

## 1. GUI로 사용하기

가장 쉬운 사용 방법입니다. GUI 실행파일을 사용하면 사용자 PC에 Python이 없어도 됩니다.

### 실행파일 사용

아래 링크를 클릭하면 최신 Release의 GUI 실행파일을 바로 다운로드할 수 있습니다.

[최신 GUI 실행파일 다운로드](https://github.com/onetaek/korail_ktx_macro_telegrambot_python/releases/latest/download/KorailReservationGui.exe)

또는 [Releases 목록](https://github.com/onetaek/korail_ktx_macro_telegrambot_python/releases)에서 원하는 버전을 선택할 수 있습니다.

다운로드한 파일을 실행하면 됩니다.

```text
KorailReservationGui.exe
```

사용자 PC에는 Python, Git, 가상환경, `.env`가 필요하지 않습니다. GUI에서 KORAIL ID·비밀번호와 예약 조건을 직접 입력합니다.

GUI에서 다음 정보를 입력합니다.

- KORAIL ID·비밀번호
- 출발일·출발역·도착역
- 출발·종료 시간
- 열차 종류·좌석 옵션
- 조회 주기·Jitter·최대 실행 시간
- 예약 완료 시 Telegram 알림 여부와 Bot Token·Chat ID
- 예약 완료 후 카드 자동 결제 여부와 카드 정보

사용 순서:

1. `1. 열차 조회` 클릭
2. 조회 결과에서 예약할 열차를 하나 이상 선택
3. 여러 열차는 `Ctrl` 또는 `Shift`로 다중 선택
4. `2. 선택 열차 예약 시작` 클릭
5. 예약을 중지하려면 `3. 예약 취소` 클릭

GUI는 KORAIL 인증정보를 파일에 저장하지 않고 실행 중 메모리에서만 사용합니다.

## 2. Telegram으로 사용하기

Telegram 봇을 통해 원격으로 예약하려는 경우 사용합니다.

### 설치

```powershell
git clone https://github.com/onetaek/korail_ktx_macro_telegrambot_python.git
cd korail_ktx_macro_telegrambot_python

python -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\\.venv\\Scripts\\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

KORAIL 통신은 `korail-py-SDK`를 사용하며, TLS 전송 의존성도 `requirements.txt`에서 함께 설치됩니다.

### 환경변수 설정

```powershell
Copy-Item .env.example .env
notepad .env
```

`.env`에 입력합니다.

```env
TELEGRAM_BOT_TOKEN=BotFather에서_받은_토큰
TELEGRAM_ALLOWED_CHAT_IDS=본인의_숫자_chat_id
KORAIL_ID=코레일_아이디
KORAIL_PASSWORD=코레일_비밀번호
```

`.env`는 비밀번호와 토큰을 포함하므로 GitHub에 올리면 안 됩니다. `.gitignore`에 의해 제외됩니다.

### 실행

```powershell
python -m app.main
```

Telegram 명령:

- `/start`: 예약 조건 입력 시작
- `/status`: 예약 상태 확인
- `/config`: 조회 주기·Jitter·최대 실행 시간 변경
- `/cancel`: 입력 또는 예약 작업 취소
- `/help`: 명령어 안내

## 3. Docker로 서버에 배포하기

서버에는 Docker와 Docker Compose Plugin이 설치되어 있어야 합니다. `Dockerfile`은 Python 3.11 기반 이미지에서 의존성을 설치하고, 비-root 사용자로 Telegram 봇을 실행합니다.

### 서버 준비

Ubuntu 기준으로 Docker를 설치한 뒤 저장소를 받습니다.

```bash
sudo apt update
sudo apt install -y git docker.io docker-compose-plugin
sudo systemctl enable --now docker

git clone https://github.com/onetaek/korail_ktx_macro_telegrambot_python.git
cd korail_ktx_macro_telegrambot_python
```

### 환경변수 설정

```bash
cp .env.example .env
nano .env
```

`.env`에 Telegram과 KORAIL 계정 정보를 입력합니다.

```env
TELEGRAM_BOT_TOKEN=BotFather에서_받은_토큰
TELEGRAM_ALLOWED_CHAT_IDS=본인의_숫자_chat_id
KORAIL_ID=코레일_아이디
KORAIL_PASSWORD=코레일_비밀번호

# Telegram 예약 자동 카드 결제 (선택)
KORAIL_AUTO_PAYMENT_ENABLED=false
KORAIL_CARD_NUMBER=카드번호
KORAIL_CARD_PASSWORD=카드비밀번호앞2자리
KORAIL_CARD_EXPIRE=YYMM
KORAIL_CARD_BIRTHDAY=생년월일또는사업자번호앞6자리
KORAIL_CARD_INSTALLMENT=0
KORAIL_CARD_TYPE=J
```

### Docker 조회 상태 점검

Docker에서만 정해진 시각에 서울 → 부산의 다음 날 열차를 조회할 수 있습니다. 로그인 또는 조회가 실패하면 `TELEGRAM_ALLOWED_CHAT_IDS`에 등록된 채팅으로 최초 실패를 알리고, 정상 조회로 돌아오면 복구를 알립니다. 조회 결과에 열차가 없어도 응답이 정상이면 성공입니다. 예약이나 결제는 실행하지 않습니다.

```env
KORAIL_HEALTH_CHECK_ENABLED=true
KORAIL_HEALTH_CHECK_CRON="0 9 * * *"
```

크론식은 한국 시간 기준 `분 시 일 월 요일`의 5개 필드입니다. 위 예시는 매일 오전 9시입니다. 기본값은 `false`이며 GUI와 로컬 `python -m app.main`에는 적용되지 않습니다. 컨테이너를 재시작하면 장애 알림 상태가 초기화됩니다.

### 이미지 실행

`docker-compose.prod.yml`은 `${IMAGE_NAME}:${IMAGE_TAG}` 이미지를 사용합니다.

```bash
export IMAGE_NAME=your-dockerhub-id/korail-ktx-macro
export IMAGE_TAG=latest

docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

Private Registry 이미지를 사용하는 경우 먼저 로그인합니다.

```bash
docker login
```

상태와 로그 확인:

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f korail-macro
```

중지·재시작:

```bash
docker compose -f docker-compose.prod.yml restart
docker compose -f docker-compose.prod.yml down
```

## 조회 설정

초기값은 `.env`에서 설정합니다.

```env
KORAIL_SEARCH_INTERVAL_SECONDS=1
KORAIL_SEARCH_JITTER_MIN_SECONDS=0.1
KORAIL_SEARCH_JITTER_MAX_SECONDS=0.5
KORAIL_MAX_SEARCH_MINUTES=120
```

GUI에서는 입력창에서 직접 변경할 수 있습니다. Telegram에서는 `/config` 입력 후 기본 주기, Jitter 최소값, Jitter 최대값, 최대 실행 시간을 순서대로 입력합니다.

## 주의 사항

`korail-py-SDK`는 KORAIL의 공식 API가 아닌 비공식 클라이언트입니다. SDK 저장소는 오프라인 테스트로 검증했으며, 실제 KORAIL 서비스의 로그인·예약·결제 성공을 보장하지 않습니다. 첫 적용 후에는 예약 기능을 끈 상태로 조회부터 확인하고, 미결제 예약과 결제 기능은 별도로 점검하세요. SDK의 거래 요청은 자동 재시도되지 않으므로 결과가 불확실하면 공식 앱·웹에서 예약 상태를 확인한 뒤 다음 조치를 결정해야 합니다.

프로그램이 종료되면 메모리에 저장된 대화와 예약 작업은 사라집니다. Telegram 방식에서 `KORAIL_AUTO_PAYMENT_ENABLED=true`인 경우 예약 성공 직후 카드 결제를 시도하며, 카드 정보는 환경변수에서 읽어 메모리에서만 사용합니다. GUI 방식에서는 화면에서 입력한 카드 정보로 자동 결제를 선택할 수 있으며 파일에 저장하지 않습니다. 결제 실패 시 미결제 예약과 예약번호를 유지합니다. 예약 완료 후에는 GUI의 `3. 예약 취소` 버튼 또는 Telegram의 `/cancel` 명령으로 미결제 예약을 취소할 수 있습니다. 환불은 지원하지 않습니다.
