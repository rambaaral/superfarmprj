# hpc-portal 소스 패키지

> 이 문서는 [`최종제출파일/hpc-portal-source-20261129-d241093/README.md`](최종제출파일/hpc-portal-source-20261129-d241093/README.md)와 같은 내용입니다. 아래의 명령과 파일 경로는 그 폴더를 기준으로 합니다. 중간 발표 제출물은 [`중간발표제출파일/`](중간발표제출파일/)에 있습니다.

슈퍼컴퓨팅센터의 이용자 포털(안내·사용 교육·이용신청·심사·Q&A·포럼·AI 챗봇) 웹 사이트의 소스다. Python 3.13과 Django 6.1.3으로 만들었고 DB는 MariaDB를 쓴다.
원래 사이트에서 돌던 코드(원본 커밋 `d241093` — `BUILD-INFO.txt`)를 그대로 담고, 받는 기관이 자기 서버에 설치할 수 있게 Docker 구성·설명서·환경 파일 본보기·초기 자료·실행 묶음을 더했다. 풀면 약 314MB이고 그 가운데 실행 묶음(`runtime/`)이 약 276MB다(zip으로 묶어도 크게 줄지 않는다 — 대부분 이미 압축된 실행 파일·글꼴이다).

- **회원 정보, Q&A·포럼 글, 이용신청 자료, 메일, 비밀값은 들어 있지 않다.** Q&A·포럼은 기능만 있고 빈 게시판으로 시작한다.
- 원래 사이트의 **공지 2·FAQ 15(분류 5)·일정 3·알림판 2**와 그 첨부 파일은 초기 자료로 들어 있다(`initial-data/`). 안내 페이지 본문과 사용 교육·사용 모의 내용은 코드 안에 있다.
- 문서 변환 도구(RHWP 실행 묶음과 PDF 글꼴, `runtime/rhwp/`)와 사용 모의의 실제 실행 묶음(Pyodide·webR, `runtime/hpc-runtime/v1/`)이 **들어 있다.** 빼고 설치하는 법(지울 폴더와 끌 설정)은 [`docs/포함-제외-목록.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/포함-제외-목록.md) 4절.
- 화면의 기관 이름·문의처·도메인은 원래 센터의 것이다. 바꿔야 할 곳: [`docs/바꿔야-할-곳.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/바꿔야-할-곳.md).
- 이 프로젝트 자체에는 라이선스가 없다(아래 「받는 분께」 1). 남의 것은 [`docs/오픈소스-구성요소.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/오픈소스-구성요소.md).

## 받는 분께: 확인이 필요한 것

설치하기 전에 아래를 확인해 주십시오. 제공하는 쪽이 아직 정하지 않았거나, 받는 기관이 판단해야 하는 것입니다.

1. **이 프로젝트에는 라이선스가 없다.** 이 프로젝트 자체의 코드(가져온 오픈소스 등을 뺀 나머지)에 정해진 라이선스가 없고, 패키지에 라이선스 파일도 없다. 그래서 이 패키지는 **제출·검토·설치를 위해 넘기는 것**이며, 그 밖의 이용 조건(다른 곳에 다시 배포, 고친 것의 공개 등)은 제출처와 따로 정해야 한다. 가져와 쓴 오픈소스와 그 라이선스는 [`docs/오픈소스-구성요소.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/오픈소스-구성요소.md)(GPL·LGPL·MPL 계열 설명 포함).
2. **출처나 라이선스 기록이 없는 자산**(`docs/오픈소스-구성요소.md` 8절):
   - 사이트 틀의 참고 자산 `app/core/static/theme/naas/`(원래 기관 누리집에서 가져온 배경 사진·아이콘 등, 라이선스 표기 없음)
   - 사이트 아이콘·대표 그림 `app/core/static/theme/assets/`(favicon, `apple-touch-icon.png`, `icon-512.png`, `og-default.jpg` — 출처 기록 없음)
   - 문서 변환 실행 파일 `runtime/rhwp/bin/rhwp.bin`: 묶음의 `licenses/rhwp-LICENSE.txt`에 rhwp 프로젝트(github.com/edwardkim/rhwp)의 MIT 라이선스가 있으나, 이 실행 파일이 그 소스의 어느 판에서 빌드됐는지는 바이트 단위로 확인되지 않았다(**출처·라이선스 확인 필요**)
3. **초기 자료의 공문 PDF에 실명과 연락처가 있다.** `initial-data/media/uploads/2026/10/공문_…수요조사.pdf`(공지 첨부, 원래 사이트에 「대국민 공개」로 올라가 있던 문서)의 2쪽에 결재자 이름 4명과 담당자 업무 이메일·기관 전화·팩스가 있다. 쓰지 않으려면 초기 자료를 넣은 뒤 그 공지의 첨부 링크와 파일을 지운다.
4. **도메인·문의처·기관 이름이 원래 센터의 것이다.** 화면 문구, 안내 페이지, 초기 자료 본문, 설정 기본값(`HPC_CHAT_EMAIL` 등)에 `su-pa-fa-mu.com`·`superfarm@su-pa-fa-mu.com`·국립농업과학원·농촌진흥청이 들어 있다. 바꿀 곳: [`docs/바꿔야-할-곳.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/바꿔야-할-곳.md).
5. **「시험 운영」 표시와 검색엔진 제외(noindex)가 켜져 있다.** 원래 사이트가 시험 운영이었기 때문이다(화면 제목, 메일 제목의 「모의」, 모든 화면의 `noindex`). 바꿀 곳은 같은 문서.

## 구성

| 폴더 | 하는 일 |
|---|---|
| `app/config/` | 설정(`settings.py` — 모든 값은 환경 변수 `HPC_*`로 받는다), 주소, WSGI 시작 파일(`config/wsgi.py`), 환경 파일 읽기(`envfile.py`) |
| `app/core/` | 공통: 사이트 틀·홈 화면·안내 페이지(`data/pages.json`, `templates/pages/` — 센터 소개 `/center/`, 이용 안내 `/guide/`, 연구 및 활용 `/research-use/`, 이용 수칙 `/usage-rules/` 등. 원래 사이트의 옛 한글 주소·워드프레스 시절 주소는 이동하지 않는다)·화면 문구(`data/texts.json`)·보안 머리글·내용 보안 정책·상태 확인 `/healthz`·감사 기록과 보안 경보·파일 무결성 점검(`hpc_fim`) |
| `app/accounts/` | 회원: 가입(이메일 확인)·로그인(이메일로)·마이페이지·비밀번호 찾기·탈퇴, 담당자 역할(그룹 「사이트 관리자」「심사 담당」「내용 담당」), 로그인 횟수 제한·IP 차단 |
| `app/applications/` | 이용신청: 작성·제출·수정·철회, 첨부(검사 뒤 내려받기), 신청서 문서(HWPX·HWP·PDF), 전자서명, 담당자 심사 화면(`/manage/hpc/`), 메일 대기열·알림, 신청서 보관, 예약 작업 `hpc_tick`·`hpc_hourly` |
| `app/content/` | 글: 공지(`/notices/`)·FAQ(`/faq/`)·일정(홈 달력)·알림판(홈), 관리 화면, 공개 미디어(`/media/`) |
| `app/qna/` | Q&A 게시판(`/qna/`): 공개·비밀 질문, 담당자 답변과 답변 알림 메일 |
| `app/forum/` | 이용자 포럼(`/forum/`): 선정된 회원·담당자만 쓴다. `HPC_FORUM_ENABLED=1`일 때만 열린다 |
| `app/staffmail/` | 담당자 메일함(`/manage/hpc/mail/`): 센터 문의 메일함을 IMAP으로 읽고 답한다. 메일함 계정을 넣었을 때만 켜진다 |
| `app/training/` | 사용 교육(`/usage-training/`, 4장)과 사용 모의(`/usage-simulation/`, 브라우저 안 가상 슈퍼컴퓨터 터미널). 이메일 확인 회원 전용 |
| `app/chat/` | AI 챗봇(`/ai-chatbot/`): 사이트 글에서 근거를 찾아 Google Gemini로 답한다. API 키가 없으면 찾은 자료 링크만 보인다 |
| `tools/` | 설치·운영 도구: 초기 자료 넣기(`load_initial_content.py`), 배치 묶음 만들기(`make_bundle.py`)와 대조(`verify_bundle.py`), 교육 자산 해시(`training_manifest.py`), 번역 파일(`compile_mo.py`), 신청서 양식 판 2 만들기(`build_template_v2.py`) |
| `runtime/rhwp/` | 문서 변환 실행 묶음: RHWP(리눅스 x86-64 실행 파일과 자체 glibc 등 라이브러리), PDF 글꼴 Noto Sans·Serif CJK 4개, 라이선스 고지(약 131MB) |
| `runtime/hpc-runtime/v1/` | 사용 모의 실제 실행 묶음: Pyodide(Python 3.14)·webR(R 4.6)·tree-sitter와 꾸러미, `NOTICE.txt`·`LICENSES/`(약 134MB) |
| `initial-data/` | 초기 자료: `content-live.json`(공지·FAQ·일정·알림판, Django 고정 자료)과 `media/`(첨부 PDF·알림판 그림) |
| `Dockerfile`, `compose.yaml`, `docker/` | 로컬 시험·평가용 Docker 구성(웹 + MariaDB) |
| `hpc-portal.env.example` | 서버용 환경 파일 본보기(모든 `HPC_*` 설정의 이름·뜻·기본값) |

## 필요한 것

- Python 3.13, `requirements.txt`의 꾸러미(Django 6.1.3, PyMySQL, lxml, whitenoise, gunicorn 등). DB 드라이버는 PyMySQL이다(`mysqlclient` 빌드가 필요 없다).
- MariaDB(원래 사이트는 11.4, 원본 개발은 10.11에서도 시험). **DB의 기본 글자 집합이 `utf8mb4`, 대조 규칙이 `utf8mb4_unicode_ci`여야 한다.** 아니면 `migrate`가 점검 `hpc.E001`로 멈춘다(표를 만들지 않는다).
- 메일 발송용 SMTP 계정(가입 인증·비밀번호 찾기·심사 알림). 없으면 메일이 나가지 않는다.
- 웹 서버: WSGI(gunicorn + nginx 등, 또는 cPanel의 Passenger). HTTPS.
- 예약 작업(cron) 두 줄.
- 문서 변환 실행 묶음은 **리눅스 x86-64** 서버에서만 돈다(패키지에 든 것).
- 선택: `clamscan`(첨부 검사 — 없으면 올린 첨부가 「검사 대기」에 머물러 내려받을 수 없다), Gemini API 키, 담당자 메일함 IMAP 계정.

## 빠른 시작(Docker, 로컬에서 둘러보기)

Docker와 Docker Compose가 있으면 된다. 이 폴더 밖의 파일에 기대지 않는다.

```sh
cp .env.example .env                       # 값을 바꾼다(특히 HPC_SECRET_KEY, DB 비밀번호). 웹 포트는 HPC_WEB_PORT(기본 8000)
docker compose up -d --build               # 처음 빌드는 ClamAV 서명 DB를 받느라 몇 분 걸린다(HPC_FRESHCLAM=0이면 건너뜀)
docker compose exec web python manage.py migrate
docker compose exec web python ../tools/load_initial_content.py      # 공지·FAQ·일정·알림판과 첨부
docker compose exec web python manage.py createsuperuser             # 첫 관리자(로그인은 이메일로 한다)
docker compose exec web python manage.py collectstatic --noinput
docker compose restart web
docker compose exec web sh -c 'cd /srv/hpc-portal && sha256sum -c --quiet SHA256SUMS.txt'   # 아무것도 나오지 않으면 이미지 안 파일이 패키지와 같다(무엇이 나오면 docs/포함-제외-목록.md 5절의 Docker 주의)
```

- 사이트: `http://127.0.0.1:8000/`, 관리 화면: `http://127.0.0.1:8000/manage/`(담당자만), 상태 확인: `/healthz`.
- 로컬 본보기는 `HPC_DEBUG=1`이다(HTTP에서 로그인되게). 메일은 보내지 않는다.
- 실행 묶음은 이미지에 들어가 따로 손댈 것 없이 켜져 있다: 신청서 HWP·PDF 내려받기, 사용 모의의 실제 Python·R 실행(`/hpc-runtime/v1/`을 앱이 내 준다 — `HPC_DEBUG=1`일 때만).
- 시험 전체: `docker compose exec web python manage.py test`(1,010개, 11분쯤. 결과 — `docs/포함-제외-목록.md` 5절).
- 지우기: `docker compose down -v`(DB와 자료 볼륨까지 지운다).
- 같은 PC에 다른 Docker 구성이 있으면 `docker compose -p <이름>`으로 프로젝트 이름을 따로 준다.

## 설명서

| 문서 | 내용 |
|---|---|
| [`docs/설치.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/설치.md) | 서버 설치 순서(가상 환경, DB, 환경 파일, `migrate`, 초기 자료, 관리자·담당자 그룹, 정적 파일, WSGI, 예약 작업, HTTPS) |
| [`docs/운영.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/운영.md) | 기능 켜고 끄기, 선택 기능(메일·메일함·챗봇·첨부 검사·포럼·사용 모의), 보안 설정, 백업·복원, 판 올리기 |
| [`docs/포함-제외-목록.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/포함-제외-목록.md) | 패키지에 넣은 것과 뺀 것, 초기 자료의 출처, 실행 묶음이 없을 때의 동작, 시험 결과 |
| [`docs/바꿔야-할-곳.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/바꿔야-할-곳.md) | 도메인·문의처·기관 이름·「시험 운영」 표시·그림을 자기 것으로 바꾸는 절차 |
| [`docs/오픈소스-구성요소.md`](최종제출파일/hpc-portal-source-20261129-d241093/docs/오픈소스-구성요소.md) | 가져와 쓴 오픈소스와 남의 것 전체 표(판·자리·라이선스·출처), GPL 등 카피레프트 구성 요소와 지킬 것, GPL 없이 설치하기 |
| [`THIRD-PARTY.md`](최종제출파일/hpc-portal-source-20261129-d241093/THIRD-PARTY.md) | 이 프로젝트의 라이선스 상태와 라이선스 원문의 자리 |
| `hpc-portal.env.example` | 환경 변수 전체 목록 |
| `SHA256SUMS.txt` | 패키지 안 파일의 sha256 |

설명서의 각 명령에는 **이 패키지로 직접 돌려 본 것(✔)과 돌려 보지 않은 것(△)**을 표시했다.

코드 주석에 나오는 `docs/m5/기록.md`, `P031` 같은 표기는 원래 개발 기록의 위치·결정 번호다. 그 기록은 이 패키지에 넣지 않았다(내부 작업 기록).
