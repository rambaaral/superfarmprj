# hpc-portal 로컬 시험·평가용 이미지. 코드(app/)를 이미지 안에 넣는다 — 코드를 고치면 다시 빌드한다(docker compose build web).
# 서버 설치(가상 환경 + WSGI)는 docs/설치.md를 본다. 이 이미지는 운영용으로 다듬은 것이 아니다(아래 gunicorn 설정 참고).
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1 DEBIAN_FRONTEND=noninteractive
# clamav: 첨부 검사(없으면 첨부가 「검사 대기」에 머문다). 문서 변환 도구와 PDF 글꼴은 패키지의 runtime/rhwp/에 들어 있다.
RUN apt-get update && apt-get install -y --no-install-recommends clamav clamav-freshclam ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# ClamAV 서명 DB는 빌드 때 한 번 받는다(HPC_FRESHCLAM=0이면 건너뛴다). 실패해도 빌드는 계속한다.
# 결과 한 줄은 /var/lib/clamav/hpc-build.txt에 남고 `python manage.py hpc_scan_check`와 운영 화면이 보여 준다.
ARG HPC_FRESHCLAM=1
RUN if [ "$HPC_FRESHCLAM" = "1" ] && freshclam --stdout; then echo "freshclam ok" > /var/lib/clamav/hpc-build.txt; \
    else echo "FRESHCLAM_FAILED" > /var/lib/clamav/hpc-build.txt; fi; \
    date -u +%Y-%m-%dT%H:%M:%SZ >> /var/lib/clamav/hpc-build.txt; chmod -R a+rX /var/lib/clamav
ARG REQUIREMENTS=requirements.txt
COPY requirements.in requirements.txt /tmp/req/
RUN pip install --no-cache-dir -r /tmp/req/${REQUIREMENTS}
# 자료 폴더 하나(/var/hpc)에 비공개·미디어·정적·기록 폴더를 둔다. compose.yaml이 이름 붙은 볼륨으로 붙인다.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /var/hpc/private /var/hpc/media /var/hpc/static /var/hpc/logs \
    && chown -R app:app /var/hpc && chmod 700 /var/hpc/private
COPY --chown=app:app . /srv/hpc-portal
# Windows에서 푼 패키지로 빌드해도 문서 변환 도구가 실행되게 실행 권한을 다시 준다(시작 스크립트가 lib/ld-linux를 직접 실행한다).
RUN chmod 755 /srv/hpc-portal/runtime/rhwp/bin/* /srv/hpc-portal/runtime/rhwp/lib/*     && mkdir -p /opt/hpc-runtime-pack && ln -s /srv/hpc-portal/runtime/hpc-runtime/v1 /opt/hpc-runtime-pack/v1
# 위 링크: 시험 하나(training.tests의 런타임 묶음 시험)가 원래 개발 환경의 자리 /opt/hpc-runtime-pack/v1을 본다. 앱은 쓰지 않는다.
WORKDIR /srv/hpc-portal/app
USER app
EXPOSE 8000
# 작업자 제한 시간(120초)은 문서 변환 제한(90초)보다 길어야 한다.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "120"]
