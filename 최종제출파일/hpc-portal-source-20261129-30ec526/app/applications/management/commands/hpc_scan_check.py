"""첨부 검사 5경로 확인(실제 clamscan). 가능성 시험의 scan_probe와 같은 것.

    python manage.py hpc_scan_check

정상 파일 통과, 표준 시험 문자열(EICAR) 파일 차단, 없는 파일 오류, 멈춘 검사기 제한 시간, 실행할 수 없는 검사기.
시험 문자열 파일은 임시 폴더에만 만들고 끝나면 지운다. 실패가 있으면 종료 코드 1.
"""
import os
import shutil
import stat
import sys
import tempfile
import time

from django.core.management.base import BaseCommand

from accounts.errors import Refused
from applications import scanner, uploads

# 표준 시험 문자열(EICAR). 진짜 악성 코드가 아니다. 호스트 백신이 이 소스 파일을 잡지 않게 둘로 나눠 둔다.
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-" + "ANTIVIRUS-TEST-FILE!$H+H*"


def cases(work, binary):
    clean = os.path.join(work, "clean.pdf")
    with open(clean, "w") as fh:
        fh.write(scanner.PROBE_TEXT)
    bad = os.path.join(work, "alert.pdf")
    with open(bad, "w") as fh:
        fh.write(EICAR)
    slow = os.path.join(work, "slow-scanner.sh")
    with open(slow, "w") as fh:
        fh.write("#!/bin/sh\nsleep 30\n")
    os.chmod(slow, stat.S_IRWXU)
    return [
        ("정상 파일", scanner.scan_args(binary, clean), scanner.SCAN_SECONDS, "clean", "scan_passed"),
        ("시험 문자열 파일", scanner.scan_args(binary, bad), scanner.SCAN_SECONDS, "blocked", "scanner_alert"),
        ("없는 파일", scanner.scan_args(binary, os.path.join(work, "missing.pdf")), scanner.SCAN_SECONDS, "error", "scanner_error"),
        ("멈춘 검사기(3초 제한)", [slow], 3, "error", "timeout"),
        ("실행할 수 없는 검사기", [os.path.join(work, "no-such-bin")], 3, "error", "start_failed"),
    ]


def run_cases(write=lambda line: None):
    """다섯 경로를 돌리고 [(이름, 통과 여부, 결과, 초)]를 돌려준다. 검사기가 없으면 None."""
    binary = scanner.scanner()
    if not binary:
        return None
    # 시험 파일과 「멈춘 검사기」 스크립트는 비공개 폴더 안에 둔다. 운영 호스팅의 /tmp는 실행이 막혀 있어 거기 둔 스크립트는
    # 뜨지 못하고, 시간 초과 경로가 「실행 불가」로 잘못 나온다(2026-11-25 운영에서 확인).
    base = None
    try:
        base = uploads.private_dir("preview")
        os.makedirs(base, mode=0o700, exist_ok=True)
    except (Refused, OSError):
        base = None
    work = tempfile.mkdtemp(prefix="scan-check-", dir=base)
    results = []
    try:
        for label, args, seconds, state, result in cases(work, binary):
            started = time.monotonic()
            got = scanner.run_scan(args, seconds)
            ok = got == {"state": state, "result": result}
            took = time.monotonic() - started
            results.append((label, ok, got, took))
            write("%s  %s → %s/%s (%.1f초)" % ("통과" if ok else "실패", label, got["state"], got["result"], took))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return results


class Command(BaseCommand):
    help = "첨부 검사 경로 확인: 정상·차단·오류·시간 초과·실행 불가. 예약 작업처럼 명령줄에서 돌린다."

    def handle(self, *args, **options):
        binary = scanner.scanner()
        if not binary:
            self.stdout.write("실패  검사기 없음")
            sys.exit(1)
        self.stdout.write("검사기 " + binary)
        self.stdout.write("--cvdcertsdir 지원: %s" % scanner.scanner_supports(binary, "--cvdcertsdir"))
        self.stdout.write("서명 DB: " + scanner.database_text())
        failed = sum(0 if ok else 1 for _label, ok, _got, _took in run_cases(self.stdout.write))
        self.stdout.write("실패 %d건" % failed)
        if failed:
            sys.exit(1)
