"""신청서 보관(M5) 시험. 기준: docs/m0/parts/C-메일-예약작업-보관.md 7절, archive.php, 결정 P007·P008·P009
(docs/m5/기록-P007-P009.md: 제출마다 한 판·결과 때 한 판 내보내기, 회차가 끝날 때 삭제, 시간 기한 없음, 사이트에는 기록만).

보관소 쪽 받는 프로그램(hpc-site/tools/k8-archive/Pull-HpcArchive.ps1)은 돌리지 않는다(내보내기가 Docker 볼륨 밖으로 나가면 안 된다).
대신 그 프로그램의 검사(Test-Bundle)와 확인 파일 쓰기(Send-Control)를 한 줄씩 옮긴 가짜 받는 쪽(FakeReceiver)을 쓴다.
문서 변환은 느리므로 대부분의 시험에서 가짜 문서로 바꾸고, 진짜 변환은 EndToEndTests 하나에서 돈다.
"""
import hashlib
import json
import os
import re
import time
from unittest import mock

from django.utils import timezone

from accounts import withdrawal
from accounts.errors import Refused
from applications import archive, config, mailer, rules, service, uploads
from applications.models import Application, Archive, BulkCampaign, Digest, Mail, Scan, Setting

from .base import AppTestCase, form, member, no_round, open_round, set_round, set_settings

DAY = 86400
PAST = "2020-01-31 18:00"  # 이미 지난 접수 마감


def later(extra=3600):
    """지금보다 조금 뒤. 내보내기는 기한을 기다리지 않으므로(P009) 다음 예약 작업이 도는 때면 된다."""
    return int(time.time()) + extra


class FakeReceiver:
    """보관소 쪽 받는 프로그램의 검사를 그대로 옮긴 것(Pull-HpcArchive.ps1의 Test-Bundle, Send-Control)."""

    def __init__(self, private):
        self.outbox = os.path.join(private, "outbox")
        self.ack_dir = os.path.join(private, "outbox-ack")
        self.vault = {}  # 접수번호 → 마지막으로 받은 묶음 정보
        self.editions = {}  # 접수번호 → 받은 판 전부(차례대로)
        self.shelf = {}  # (연도, 접수번호) → 그 경로에 놓인 판
        self.superseded = []  # 옛 판으로 밀려난 것: ((연도, 접수번호), 세대)

    def names(self):
        if not os.path.isdir(self.outbox):
            return []
        return sorted(n for n in os.listdir(self.outbox) if re.fullmatch(r"HPC-[A-Z0-9-]+-g\d+", n))

    def test_bundle(self, folder):
        assert os.path.isdir(folder) and not os.path.islink(folder)
        sums_path = os.path.join(folder, "SHA256SUMS")
        listed = {}
        with open(sums_path, encoding="utf-8") as fh:
            for line in fh.read().splitlines():
                m = re.fullmatch(r"([a-f0-9]{64})  ([a-zA-Z0-9_.-]+)", line)
                assert m, "해시 목록 형식 오류"
                assert m.group(2) not in ("SHA256SUMS", ".", "..") and m.group(2) not in listed, "해시 목록 중복 오류"
                listed[m.group(2)] = m.group(1)
        actual = os.listdir(folder)
        assert len(actual) == len(listed) + 1, "파일 목록 불일치"
        for name in actual:
            path = os.path.join(folder, name)
            assert not os.path.islink(path) and not os.path.isdir(path), "하위 폴더 금지"
            assert name == "SHA256SUMS" or name in listed, "추가 파일 발견"
        computed = {}
        for name, digest in listed.items():
            with open(os.path.join(folder, name), "rb") as fh:
                computed[name] = hashlib.sha256(fh.read()).hexdigest()
            assert computed[name] == digest, "파일 해시 불일치"
        for required in ("application.hwpx", "data.json", "history.json", "audit.json"):
            assert required in listed, "필수 파일 없음"
        with open(os.path.join(folder, "audit.json"), encoding="utf-8") as fh:
            audit = json.load(fh)
        assert "application.pdf" in listed or audit["hwpx_only"], "PDF 없음"
        assert re.fullmatch(r"HPC-[A-Z0-9-]+", audit["receipt"]) and int(audit["gen"]) >= 1, "묶음 식별자 오류"
        assert re.fullmatch(r"\d{4}", str(audit["decision_year"])), "묶음 식별자 오류"
        assert int(audit["retention_until"]) > 0 and int(audit["version"]) >= 0
        with open(sums_path, "rb") as fh:
            return {"hash": hashlib.sha256(fh.read()).hexdigest(), "files": computed, "audit": audit}

    def control(self, name, value):
        os.makedirs(self.ack_dir, exist_ok=True)
        blob = json.dumps(value, separators=(",", ":"))
        assert len(blob) <= 16384
        with open(os.path.join(self.ack_dir, name + ".tmp"), "w", encoding="utf-8") as fh:
            fh.write(blob)
        os.rename(os.path.join(self.ack_dir, name + ".tmp"), os.path.join(self.ack_dir, name))

    def pull(self):
        """outbox의 묶음을 모두 받아 본다. 맞으면 .ack, 아니면 .nack. (성공 수, 실패 수)"""
        ok = bad = 0
        for name in self.names():
            try:
                bundle = self.test_bundle(os.path.join(self.outbox, name))
                audit = bundle["audit"]
                assert name == f'{audit["receipt"]}-g{audit["gen"]}', "폴더 식별자 불일치"
                # 보관 경로는 {연도}\\{접수번호}. 같은 경로에 이미 있으면 세대가 더 커야 하고(아니면 「세대 역전 또는 같은 세대 충돌」),
                # 옛 판은 {접수번호}-superseded-g{세대}로 옮겨 둔다(지우지 않는다).
                key = (str(audit["decision_year"]), audit["receipt"])
                old = self.shelf.get(key)
                if old and old["hash"] != bundle["hash"]:
                    assert int(old["audit"]["gen"]) < int(audit["gen"]), "세대 역전 또는 같은 세대 충돌"
                    self.superseded.append((key, int(old["audit"]["gen"])))
                self.shelf[key] = bundle
                self.vault[audit["receipt"]] = bundle
                self.editions.setdefault(audit["receipt"], []).append(bundle)
                self.control(name + ".ack", {"bundle_sha256": bundle["hash"], "file_sha256": bundle["files"],
                                             "k8_path": f'{audit["decision_year"]}\\{audit["receipt"]}', "verified_at": int(time.time())})
                ok += 1
            except (AssertionError, OSError, ValueError, KeyError):
                self.control(name + ".nack", {"error_code": "verification_failed", "at": int(time.time())})
                bad += 1
        return ok, bad


class ArchiveCase(AppTestCase):
    fake_documents = True

    def setUp(self):
        super().setUp()
        self.receiver = FakeReceiver(self.private)
        self.now = later()
        if self.fake_documents:
            patcher = mock.patch("applications.archive.documents.document", side_effect=self.fake_document)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_document(self, app, fmt):
        if rules.is_purged(app):
            raise Refused("보관 완료 신청은 내려받을 수 없습니다.")
        folder = os.path.join(self.private, "generated", f"{app.pk}-{'0' * 16}-r11")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "application." + fmt)
        with open(path, "wb") as fh:
            fh.write(b"FAKE-" + fmt.encode() + b"-" + json.dumps(app.data, ensure_ascii=False, sort_keys=True).encode())
        return path

    def settle(self, app):
        """보관 준비가 끝난 상태로: 첨부는 검사 통과, 처리 상태 안내는 보냄."""
        app = self.fresh(app)
        self.mark_clean(app)
        Mail.objects.filter(application=app).update(status=Mail.SENT)
        return app

    def decided(self, state="selected", **over):
        app = self.settle(self.build(state, **over))
        return app, Archive.objects.get(pk=app.pk)

    def row(self, app):
        return Archive.objects.filter(pk=app.pk).first()

    def state(self, app):
        row = self.row(app)
        return row.state if row else None

    def bundle(self, app, name=None):
        row = self.row(app)
        return os.path.join(self.private, "outbox", name or f"{row.receipt}-g{row.gen}")

    def read(self, app, name):
        with open(os.path.join(self.bundle(app), name), encoding="utf-8") as fh:
            return json.load(fh) if name.endswith(".json") else fh.read()

    def purge_on(self, on=True, round_over=True):
        """삭제 스위치. 결과가 난 신청은 그 회차가 끝나야 지워지므로(P009) 켤 때 기본으로 회차도 끝난 것으로 만든다.
        회차가 끝나면 접수가 닫히니 새 신청은 이 앞에서 만든다. 회차 시점을 보는 시험은 round_over=False로 부른다."""
        set_settings(site_purge=on)
        if on and round_over:
            self.end_round()

    def end_round(self):
        open_round(end=PAST)

    def cycle(self, app, now=None):
        """내보내기 → 받는 쪽 수신 → 수신 확인까지 한 바퀴."""
        now = now or self.now
        archive.run(now)
        self.receiver.pull()
        archive.run(now)
        return self.row(app)

    def export_off(self):
        Setting.objects.update_or_create(key="archive_settings", defaults={"value": {"export": False}})

    def to_exported(self, state="selected", **over):
        app, _row = self.decided(state, **over)
        self.now = later()
        archive.run(self.now)
        self.assertEqual(self.state(app), "exported")
        return app

    def to_verified(self, state="selected", **over):
        app = self.to_exported(state, **over)
        self.assertEqual(self.receiver.pull(), (1, 0))
        archive.run(self.now)
        self.assertEqual(self.state(app), "verified")
        return app


# ── 언제 내보내는가(P007·P008·P009: 시간 기한 없음) ──────────────────────

class DueTests(ArchiveCase):
    def ts(self, text):
        from datetime import datetime

        return int(datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=archive.KST).timestamp())

    def test_calendar_months_in_seoul_time(self):
        cases = [("2026-01-15 10:20:30", "2026-07-15 10:20:30"), ("2026-08-31 09:00:00", "2027-02-28 09:00:00"),
                 ("2027-08-31 09:00:00", "2028-02-29 09:00:00"),  # 윤년
                 ("2026-12-31 23:59:59", "2027-06-30 23:59:59"), ("2026-03-31 00:00:00", "2026-09-30 00:00:00"),
                 ("2026-07-01 00:00:00", "2027-01-01 00:00:00")]
        for start, end in cases:
            self.assertEqual(archive.add_months(self.ts(start), 6), self.ts(end), start)
        self.assertEqual(archive.add_months(self.ts("2026-02-28 12:00:00"), 12), self.ts("2027-02-28 12:00:00"))
        self.assertEqual(archive.add_months(self.ts("2028-02-29 12:00:00"), 12), self.ts("2029-02-28 12:00:00"))
        # 보관소 쪽 3년(P007)은 이 계산으로 센다: 같은 날·같은 시각, 윤일은 2월 28일
        self.assertEqual(archive.RETENTION_MONTHS, 36)
        self.assertEqual(archive.add_months(self.ts("2026-11-24 15:00:00"), 36), self.ts("2029-11-24 15:00:00"))
        self.assertEqual(archive.add_months(self.ts("2028-02-29 12:00:00"), 36), self.ts("2031-02-28 12:00:00"))

    def test_result_asks_for_an_export_at_once_and_records_the_result_time(self):
        for i, state in enumerate(("selected", "rejected", "withdrawn")):
            app = self.build(state, project=f"과제 {state}", project_no=f"PJ-{i:06d}")
            row = self.row(app)
            event = rules.last_event(app, state)
            at = int(rules.event_time(event).timestamp())
            self.assertEqual((row.state, row.decision, row.decided_at), ("waiting", state, at), state)
            self.assertLessEqual(abs(row.due_at - int(time.time())), 5)  # 기한을 기다리지 않는다(6개월·180일 규칙은 없다)
            self.assertEqual(row.receipt, app.receipt)

    def test_result_time_comes_from_history_not_from_last_change(self):
        app = self.build("selected")
        history = list(app.history)
        for e in history:
            if e["type"] == "selected":
                e["at"] = "2026-01-10 09:00:00"
        Application.objects.filter(pk=app.pk).update(history=history)
        Archive.objects.filter(pk=app.pk).delete()
        archive.backfill(int(time.time()))
        row = self.row(app)
        self.assertEqual(row.decided_at, self.ts("2026-01-10 09:00:00"))
        self.assertEqual(archive.decision_year(row), "2026")

    def test_submission_is_exported_at_the_next_run_without_waiting(self):
        app = self.settle(self.build("submitted"))
        row = self.row(app)
        submitted = int(rules.event_time(rules.last_event(app, "submitted")).timestamp())
        self.assertEqual((row.state, row.decision, row.decided_at, row.gen), ("waiting", "", submitted, 1))
        now = int(time.time()) + 1
        archive.run(now)
        row = self.row(app)
        self.assertEqual((row.state, row.exported_at, row.version), ("exported", now, app.version))
        self.assertEqual(self.receiver.names(), [f"{app.receipt}-g1"])
        self.assertEqual(self.receiver.pull(), (1, 0))

    def test_no_time_limit_removes_anything(self):
        """결과 + 6개월·180일 규칙은 없다(P009-3). 회차가 끝나지 않았으면 몇 해가 지나도 지우지 않는다."""
        app = self.to_verified("selected")
        self.purge_on(round_over=False)
        for days in (15, 181, 366, 3 * 366):
            archive.run(self.now + days * DAY)
            self.assertEqual(self.state(app), "verified", days)
        fresh = self.fresh(app)
        self.assertFalse(rules.is_purged(fresh))
        self.assertEqual((fresh.data, fresh.files, fresh.history), (app.data, app.files, app.history))

    def test_withdrawing_the_account_changes_nothing(self):
        app, row = self.decided("rejected")
        withdrawal.withdraw(self.owner, password="correct horse battery staple", confirmed=True)
        after = self.row(app)
        self.assertEqual((after.state, after.due_at, after.decided_at), (row.state, row.due_at, row.decided_at))
        archive.run(later())  # 탈퇴자의 신청도 같은 규칙으로 내보낸다
        self.assertEqual(self.state(app), "exported")
        self.assertEqual(self.read(app, "audit.json")["owner"], self.owner.pk)

    def test_undecided_applications_get_one_edition_per_submission_and_nothing_by_time(self):
        """결과가 없는 신청은 시간이 지났다고 내보내거나 지우지 않는다. 제출한 것만 제출 때 한 판 나간다."""
        draft = self.build("draft")
        submitted = self.settle(self.build("submitted", project="제출 과제", project_no="PJ-000002"))
        revision = self.settle(self.build("needs_revision", project="보완 과제", project_no="PJ-000003"))
        self.purge_on(round_over=False)
        for days in (0, 200, 400):
            archive.run(self.now + days * DAY)
        self.assertIsNone(self.row(draft))  # 한 번도 제출하지 않은 신청은 보관 표에 들어오지 않는다
        for app in (submitted, revision):
            row = self.row(app)
            self.assertEqual((row.state, row.gen, row.decision), ("exported", 1, ""), app.state)
            self.assertFalse(rules.is_purged(self.fresh(app)))
        self.assertEqual(self.receiver.names(), [f"{submitted.receipt}-g1", f"{revision.receipt}-g1"])

    def test_never_submitted_draft_is_never_exported(self):
        """P007-1: 작성 중 신청은 내보내지 않는다(옛 규칙의 HPC-DRAFT 번호 묶음은 없어졌다)."""
        app = self.build("draft")
        archive.run(later())
        archive.run(later() + 400 * DAY)
        self.assertIsNone(self.row(app))
        self.assertEqual(self.fresh(app).receipt, "")
        self.assertEqual(self.receiver.names(), [])
        self.assertFalse(Archive.objects.filter(receipt__startswith="HPC-DRAFT").exists())

    def test_amending_holds_the_export_until_resubmitted_or_cancelled(self):
        """제출한 뒤 내보내기 전에 고치기 시작하면(수정 중) 고치던 내용이 나가지 않게 미룬다."""
        app = self.settle(self.build("submitted"))
        service.process(self.owner, {**form(), "id": str(app.pk), "version": str(self.fresh(app).version), "purpose": "고치는 중",
                                     "confirm_duplicate": "1"}, {})
        self.assertEqual(self.fresh(app).state, "amending")
        archive.run(self.now)
        self.assertEqual((self.state(app), self.receiver.names()), ("waiting", []))
        self.act(self.owner, "cancel_amend", app)  # 수정 취소 → 제출본으로 돌아감 → 그 판이 나간다
        archive.run(self.now)
        self.assertEqual(self.state(app), "exported")
        self.assertEqual(self.read(app, "data.json")["purpose"], app.data["purpose"])
        self.assertNotEqual(self.read(app, "data.json")["purpose"], "고치는 중")

    def test_edition_identity_is_fixed_under_the_lock_when_exporting(self):
        """대기 행을 만든 뒤 신청이 바뀌었는데 보관 표가 그대로여도, 내보내는 순간의 신청으로 결과·기준 시각을 다시 적는다."""
        app = self.settle(self.build("submitted"))
        Archive.objects.filter(pk=app.pk).update(decision="selected", decided_at=1)  # 맞지 않는 값
        archive.run(self.now)
        row = self.row(app)
        submitted = int(rules.event_time(rules.last_event(app, "submitted")).timestamp())
        self.assertEqual((row.state, row.decision, row.decided_at), ("exported", "", submitted))
        audit = self.read(app, "audit.json")
        self.assertEqual((audit["decision"], audit["decided_at"], audit["state"]), ("", None, "submitted"))

    def test_in_review_applications_are_never_removed_only_listed_after_the_round(self):
        states = ("submitted", "needs_revision", "received", "review", "committee", "withdraw_requested")
        apps = {state: self.settle(self.build(state, project=f"과제 {state}", project_no=f"PJ-{i:06d}"))
                for i, state in enumerate(states)}
        self.purge_on(round_over=False)
        self.cycle(apps["review"])
        self.assertEqual(archive.round_over_undecided(self.now), [])  # 회차가 끝나기 전에는 목록에 없다
        self.end_round()
        for _ in range(3):
            archive.run(self.now + 400 * DAY)
        for state, app in apps.items():
            self.assertEqual(self.state(app), "verified", state)
            fresh = self.fresh(app)
            self.assertFalse(rules.is_purged(fresh), state)
            self.assertEqual((fresh.data, fresh.files), (app.data, app.files))
        self.assertEqual(sorted(a.pk for a in archive.round_over_undecided(self.now)), sorted(a.pk for a in apps.values()))

    def test_leaving_the_result_keeps_the_application_and_a_new_result_makes_a_new_edition(self):
        app = self.to_verified("selected")
        self.purge_on()
        admin = member("admin2@example.org", is_staff=True, name="가상 관리자")
        # 담당자가 요청하고 다른 관리자가 승인(요청자와 승인자가 달라야 한다): 선정 → 전문가 검토
        self.act(self.staff, "correction_request", app, correction_reason="가상 정정")
        self.act(admin, "correction_decide", app, decision="approve", correction_to="review", correction_note="가상 사유")
        self.assertEqual(self.fresh(app).state, "review")
        row = self.cycle(app)  # 정정 요청으로 생긴 새 판(결과가 없는 판)이 나간다
        self.assertEqual((row.state, row.gen, row.decision), ("verified", 2, ""))
        archive.run(self.now + 400 * DAY)
        self.assertEqual(self.state(app), "verified")  # 심사 중으로 돌아갔으므로 회차가 끝나도 지우지 않는다
        self.assertFalse(rules.is_purged(self.fresh(app)))
        self.assertEqual([a.pk for a in archive.round_over_undecided(self.now)], [app.pk])
        app = self.move(self.move(self.fresh(app), "committee"), "rejected")
        row = self.row(app)
        self.assertEqual((row.state, row.gen), ("waiting", 3))
        self.settle(app)
        archive.run(self.now)
        self.assertEqual((self.row(app).decision, self.read(app, "audit.json")["decision"]), ("rejected", "rejected"))

    def test_old_result_is_exported_with_retention_counted_from_the_export(self):
        """옛 규칙은 결과 + 1년이 지난 신청을 담당자 확인(legacy_expired)으로 돌렸다. 이제 보관소 3년은 내보낸 때부터 센다."""
        app = self.build("selected")
        history = list(app.history)
        for e in history:
            if e["type"] == "selected":
                e["at"] = "2020-01-10 09:00:00"
        Application.objects.filter(pk=app.pk).update(history=history)
        Archive.objects.filter(pk=app.pk).delete()
        self.settle(app)
        now = int(time.time())
        archive.run(now)
        row = self.row(app)
        self.assertEqual((row.state, row.error_code, archive.decision_year(row)), ("exported", "", "2020"))
        self.assertEqual(row.retention_until, archive.add_months(now, 36))
        self.assertEqual(self.read(app, "audit.json")["retention_until"], archive.add_months(now, 36))
        self.assertEqual(self.receiver.pull(), (1, 0))


# ── 흐름: 상태 × 동작 ──────────────────────────────────────────────────

class FlowTests(ArchiveCase):
    def test_happy_path_with_purge_switch_on(self):
        app, row = self.decided("selected")
        self.purge_on()
        now = later()
        self.assertEqual(archive.run(now)["exported"], 1)
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.version, row.exported_at, row.lock_owner, row.lock_until),
                         ("exported", 1, app.version, now, "", 0))
        self.assertEqual(row.export_fingerprint, archive.fingerprint(app))
        self.assertFalse(rules.is_purged(self.fresh(app)))
        archive.run(now)
        self.assertEqual(self.state(app), "exported")  # 수신 확인이 올 때까지 기다린다
        self.assertEqual(self.receiver.pull(), (1, 0))
        out = archive.run(now)
        self.assertEqual((out["verified"], out["purged"]), (1, 1))  # 확인됨 → 지우는 중 → 지움이 한 번에
        row = self.row(app)
        self.assertEqual((row.state, row.purged_at, row.ack_verified_at, row.k8_path),
                         ("purged", now, now, archive.decision_year(row) + "\\" + app.receipt))
        self.assertTrue(rules.is_purged(self.fresh(app)))

    def test_switch_off_stops_before_export(self):
        app, _row = self.decided("selected")
        self.export_off()
        archive.run(later())
        self.assertEqual(self.state(app), "waiting")
        self.assertEqual(self.receiver.names(), [])

    def test_purge_switch_off_waits_at_verified(self):
        self.assertFalse(archive.purge_on())  # 기본값: 삭제 꺼짐
        self.assertTrue(archive.export_on())  # 기본값: 내보내기 켜짐
        app = self.to_verified()
        self.end_round()  # 회차가 끝났어도 스위치가 꺼져 있으면 지우지 않는다
        for _ in range(3):
            archive.run(self.now + 400 * DAY)
        self.assertEqual(self.state(app), "verified")
        fresh = self.fresh(app)
        self.assertFalse(rules.is_purged(fresh))
        self.assertEqual((fresh.data, fresh.files, fresh.history, fresh.owner_id), (app.data, app.files, app.history, app.owner_id))
        self.assertEqual(self.receiver.names(), [])  # 확인된 묶음은 outbox에서 치운다
        self.assertFalse(os.path.exists(os.path.join(self.private, "outbox-ack", f"{app.receipt}-g1.ack")))
        self.purge_on()
        archive.run(self.now)
        self.assertEqual(self.state(app), "purged")

    def test_export_switch_off_still_takes_acks(self):
        app = self.to_exported()
        self.export_off()
        self.receiver.pull()
        archive.run(self.now)
        self.assertEqual(self.state(app), "verified")

    def test_waits_for_the_status_mail_then_asks_a_person_after_three_days(self):
        app = self.build("rejected")
        self.mark_clean(app)
        mail = Mail.objects.get(dedupe=f"status:{app.pk}:{app.version}")
        self.assertEqual(mail.status, Mail.QUEUED)
        due = self.row(app).due_at
        Mail.objects.filter(pk=mail.pk).update(updated=timezone.datetime.fromtimestamp(due - DAY, timezone.UTC))
        archive.run(due + 1)
        self.assertEqual(self.state(app), "waiting")  # 아직 3일이 안 됨
        archive.run(due + 3 * DAY)
        row = self.row(app)
        self.assertEqual((row.state, row.error_code, row.resume_state), ("needs_admin", "notice_timeout", "waiting"))
        archive.retry(app.pk)  # 다시 시도 = 알림 대기 면제(지금 버전에만)
        row = self.row(app)
        self.assertEqual((row.state, row.notice_waived_version), ("waiting", app.version))
        archive.run(due + 3 * DAY)
        self.assertEqual(self.state(app), "exported")

    def test_failed_mail_counts_as_finished_and_withdrawn_skips_the_check(self):
        app = self.build("rejected")
        self.mark_clean(app)
        Mail.objects.filter(application=app).update(status=Mail.FAILED)
        archive.run(later())
        self.assertEqual(self.state(app), "exported")
        gone = self.build("withdrawn", project="철회 과제", project_no="PJ-000002")
        self.mark_clean(gone)
        self.assertFalse(Mail.objects.filter(application=gone).exists())  # 신청인이 직접 철회하면 안내 메일이 없다
        archive.run(later())
        self.assertEqual(self.state(gone), "exported")

    def test_attachments_must_be_clean(self):
        app = self.build("selected")
        Mail.objects.filter(application=app).update(status=Mail.SENT)
        now = later()
        archive.run(now)
        self.assertEqual(self.state(app), "waiting")  # 검사 대기 → 기다림
        token = app.files[0]["token"]
        Scan.objects.filter(pk=token).update(state="error", result="timeout")
        archive.run(now)
        self.assertEqual(self.state(app), "waiting")  # 다시 검사할 오류 → 기다림
        for state, result in (("blocked", "scanner_alert"), ("error", "permanent_error"), ("error", "file_unavailable"),
                              ("error", "hash_mismatch")):
            Archive.objects.filter(pk=app.pk).update(state="waiting", error_code="")
            Scan.objects.filter(pk=token).update(state=state, result=result)
            archive.run(now)
            row = self.row(app)
            self.assertEqual((row.state, row.error_code, row.resume_state), ("needs_admin", "scan_failed", "waiting"), result)
        Scan.objects.filter(pk=token).update(state="clean", result="scan_passed")
        archive.retry(app.pk)
        archive.run(now)
        self.assertEqual(self.state(app), "exported")

    def test_clean_record_but_tampered_file_is_scan_failed(self):
        app, _row = self.decided("selected")
        with open(uploads.path_for(app.files[0]), "ab") as fh:
            fh.write(b"x")
        archive.run(later())
        self.assertEqual((self.state(app), self.row(app).error_code), ("needs_admin", "scan_failed"))

    def test_bad_acks_are_dropped_and_leave_a_trace(self):
        app = self.to_exported()
        row = self.row(app)
        good = {"bundle_sha256": row.bundle_sha256, "file_sha256": dict(row.file_sha256),
                "k8_path": archive.decision_year(row) + "\\" + row.receipt, "verified_at": 1}
        self.assertTrue(archive.ack_valid(row, good))
        missing = dict(good["file_sha256"])
        missing.pop("data.json")
        bad = [{**good, "bundle_sha256": "0" * 64}, {**good, "file_sha256": missing},
               {**good, "file_sha256": {**good["file_sha256"], "extra.bin": "0" * 64}},
               {**good, "file_sha256": {**good["file_sha256"], "data.json": "0" * 64}},
               {**good, "k8_path": "1999\\" + row.receipt}, {**good, "k8_path": archive.decision_year(row) + "/" + row.receipt},
               {**good, "verified_at": "1"}, {**good, "verified_at": True}, {**good, "verified_at": 1.5},
               {k: v for k, v in good.items() if k != "verified_at"}, {**good, "bundle_sha256": 5}, {**good, "file_sha256": []},
               [], "ack", None]
        for value in bad:
            self.assertFalse(archive.ack_valid(row, value), value)
        path = os.path.join(self.private, "outbox-ack", f"{row.receipt}-g1.ack")
        blobs = [json.dumps(bad[0]), "{not json", json.dumps({**good, "pad": "x" * 17000})]
        for blob in blobs:
            Archive.objects.filter(pk=app.pk).update(error_code="")
            with open(path, "w") as fh:
                fh.write(blob)
            archive.run(self.now)
            row = self.row(app)
            self.assertEqual((row.state, row.error_code), ("exported", "ack_invalid"), blob[:30])
            self.assertFalse(os.path.exists(path))  # 맞지 않는 확인 파일은 지운다
            self.assertEqual(self.receiver.names(), [f"{row.receipt}-g1"])  # 묶음은 그대로 둔다
        os.symlink(os.path.join(self.private, "nowhere"), path)  # 심볼릭 링크는 읽지 않고 지운다
        archive.run(self.now)
        self.assertFalse(os.path.lexists(path))
        self.assertEqual(self.state(app), "exported")
        with open(path, "w") as fh:
            json.dump(good, fh)
        archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.error_code), ("verified", ""))

    def test_ack_for_another_generation_is_ignored(self):
        app = self.to_exported()
        row = self.row(app)
        stray = os.path.join(self.private, "outbox-ack", f"{row.receipt}-g2.ack")
        os.makedirs(os.path.dirname(stray), exist_ok=True)
        with open(stray, "w") as fh:
            json.dump({"bundle_sha256": row.bundle_sha256, "file_sha256": row.file_sha256,
                       "k8_path": archive.decision_year(row) + "\\" + row.receipt, "verified_at": 1}, fh)
        archive.run(self.now)
        self.assertEqual(self.state(app), "exported")

    def test_three_nacks_with_intact_bundle_ask_a_person(self):
        app = self.to_exported()
        row = self.row(app)
        nack = os.path.join(self.private, "outbox-ack", f"{row.receipt}-g1.nack")
        os.makedirs(os.path.dirname(nack), exist_ok=True)
        for n in (1, 2):
            with open(nack, "w") as fh:
                json.dump({"error_code": "verification_failed", "at": 1}, fh)
            archive.run(self.now)
            row = self.row(app)
            self.assertEqual((row.state, row.nacks), ("exported", n))
            self.assertFalse(os.path.exists(nack))
        with open(nack, "w") as fh:
            fh.write("not json")  # 읽을 수 없는 통지는 세지 않는다
        archive.run(self.now)
        self.assertEqual(self.row(app).nacks, 2)
        with open(nack, "w") as fh:
            json.dump({"error_code": "verification_failed"}, fh)
        archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.error_code, row.resume_state, row.nacks), ("needs_admin", "receiver_failed", "exported", 3))
        self.assertEqual(self.receiver.names(), [f"{row.receipt}-g1"])
        archive.retry(app.pk)
        row = self.row(app)
        self.assertEqual((row.state, row.nacks, row.error_code), ("exported", 0, ""))
        self.receiver.pull()
        archive.run(self.now)
        self.assertEqual(self.state(app), "verified")

    def test_three_nacks_with_damaged_bundle_make_a_new_generation(self):
        app = self.to_exported()
        row = self.row(app)
        with open(os.path.join(self.bundle(app), "data.json"), "a") as fh:
            fh.write(" ")
        for n in range(3):
            self.assertEqual(self.receiver.pull(), (0, 1))  # 받는 쪽도 해시가 안 맞아 거절한다
            archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.nacks, row.error_code), ("waiting", 2, 0, "bundle_damaged"))
        self.assertEqual(row.due_at, self.now)
        self.assertEqual(self.receiver.names(), [])
        archive.run(self.now)
        self.assertEqual((self.state(app), self.receiver.names()), ("exported", [f"{row.receipt}-g2"]))
        self.assertEqual(self.read(app, "audit.json")["gen"], 2)
        self.assertEqual(self.receiver.pull(), (1, 0))
        archive.run(self.now)
        self.assertEqual(self.state(app), "verified")

    def test_extra_or_missing_bundle_file_counts_as_damage(self):
        for damage in ("extra", "missing"):
            app = self.to_exported(project="과제 " + damage, project_no="PJ-" + damage)
            if damage == "extra":
                with open(os.path.join(self.bundle(app), "stray.txt"), "w") as fh:
                    fh.write("x")
            else:
                os.unlink(os.path.join(self.bundle(app), "history.json"))
            nack = os.path.join(self.private, "outbox-ack", f"{self.row(app).receipt}-g1.nack")
            for _ in range(3):
                with open(nack, "w") as fh:
                    fh.write("{}")
                archive.run(self.now)
            self.assertEqual((self.state(app), self.row(app).error_code), ("waiting", "bundle_damaged"), damage)
            Archive.objects.filter(pk=app.pk).delete()  # 다음 사례가 같은 실행에서 섞이지 않게
            Application.objects.filter(pk=app.pk).delete()

    def test_export_failure_retries_then_needs_admin_then_hwpx_only(self):
        app, _row = self.decided("selected")
        now = later()

        def broken(a, fmt):
            if fmt == "pdf":
                raise Refused("문서 변환 실패 또는 시간 초과. 관리자에게 알려주세요.")
            return self.fake_document(a, fmt)

        with mock.patch("applications.archive.documents.document", side_effect=broken):
            for n in range(1, 5):
                self.assertEqual(archive.run(now)["failed"], 1)
                row = self.row(app)
                self.assertEqual((row.state, row.attempts, row.error_code, row.resume_state, row.lock_owner),
                                 ("export_failed", n, "export_error", "waiting", ""))
                with self.assertRaises(Refused) as caught:
                    archive.retry(app.pk, hwpx=True)  # 5회 실패 전에는 HWPX 단독 보관을 승인할 수 없다
                self.assertEqual(caught.exception.message, archive.MSG_HWPX)
            archive.run(now)
            row = self.row(app)
            self.assertEqual((row.state, row.attempts, row.error_code), ("needs_admin", 5, "export_error"))
            archive.run(now)
            self.assertEqual(self.row(app).attempts, 5)  # 담당자가 볼 때까지 멈춘다
            self.assertEqual(os.listdir(os.path.join(self.private, "outbox")), [])  # 만들다 만 묶음이 남지 않는다
            archive.retry(app.pk, hwpx=True)
            row = self.row(app)
            self.assertEqual((row.state, row.attempts, row.hwpx_only), ("waiting", 0, True))
            archive.run(now)
        self.assertEqual(self.state(app), "exported")
        self.assertEqual(sorted(os.listdir(self.bundle(app))),
                         ["SHA256SUMS", "application.hwpx", "audit.json", "data.json", "history.json", "signed.pdf"])
        self.assertTrue(self.read(app, "audit.json")["hwpx_only"])
        self.assertEqual(self.receiver.pull(), (1, 0))  # 받는 쪽은 hwpx_only이면 PDF 없이도 받는다

    def test_plain_retry_of_failed_export(self):
        app, _row = self.decided("selected")
        now = later()
        with mock.patch("applications.archive.documents.document", side_effect=Refused("가상 오류")):
            archive.run(now)
        self.assertEqual(self.state(app), "export_failed")
        archive.run(now)  # 다음 실행이 스스로 다시 한다
        self.assertEqual((self.state(app), self.row(app).attempts), ("exported", 0))

    def test_locked_row_is_left_alone_and_cannot_be_retried(self):
        app, row = self.decided("selected")
        now = later()
        Archive.objects.filter(pk=app.pk).update(lock_owner="x" * 32, lock_until=now + 60)
        archive.run(now)
        self.assertEqual(self.state(app), "waiting")
        Archive.objects.filter(pk=app.pk).update(state="needs_admin")
        with self.assertRaises(Refused):
            archive.retry(app.pk, now=now)
        archive.retry(app.pk, now=now + 61)  # 잠금이 풀린 뒤에는 된다
        archive.run(now + 61)  # 10분이 지난 잠금은 넘겨받는다
        self.assertEqual(self.state(app), "exported")

    def test_retry_only_from_states_that_allow_it(self):
        app, _row = self.decided("selected")
        for state in ("waiting", "exporting", "exported", "verified", "purging", "purged", "cancelled"):
            Archive.objects.filter(pk=app.pk).update(state=state)
            self.assertFalse(archive.retryable(self.row(app)))
            with self.assertRaises(Refused) as caught:
                archive.retry(app.pk)
            self.assertEqual(caught.exception.message, "재시도할 수 없는 상태입니다.")
        for state, resume in (("needs_admin", "verified"), ("export_failed", "waiting"), ("purge_failed", "purge_failed")):
            Archive.objects.filter(pk=app.pk).update(state=state, resume_state=resume, attempts=3, nacks=2, error_code="x")
            archive.retry(app.pk)
            row = self.row(app)
            self.assertEqual((row.state, row.attempts, row.nacks, row.error_code), (resume, 0, 0, ""))
        with self.assertRaises(Refused):
            archive.retry(999999)

    def test_content_change_after_export_makes_a_new_generation_instead_of_purging(self):
        """내보낸 뒤 신청이 바뀌었는데 보관 표가 그대로인 경우(안전 조건): 지우기 직전에 지문이 달라 새 세대로 다시 내보낸다."""
        app = self.to_verified("rejected")
        self.purge_on()
        changed = self.fresh(app)
        Application.objects.filter(pk=app.pk).update(data={**changed.data, "purpose": "보관 표 모르게 바뀐 내용"})
        archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.error_code, row.due_at), ("waiting", 2, "content_changed", self.now))
        self.assertFalse(rules.is_purged(self.fresh(app)))
        archive.run(self.now)
        self.assertEqual(self.state(app), "exported")
        self.assertEqual(self.read(app, "data.json")["purpose"], "보관 표 모르게 바뀐 내용")
        self.receiver.pull()
        archive.run(self.now)
        self.assertEqual(self.state(app), "purged")

    def test_change_after_the_result_is_exported_again_and_a_pending_correction_holds_the_purge(self):
        """결과 뒤의 변경(정정 요청·반려)은 그때마다 새 세대로 나간다. 처리를 기다리는 정정 요청이 있으면 지우지 않는다."""
        app = self.to_verified("rejected")
        admin = member("admin2@example.org", is_staff=True, name="가상 관리자")
        self.purge_on()
        self.act(self.owner, "correction_request", app, correction_reason="가상 정정 요청")  # 버전은 그대로, 내용만 바뀐다
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.error_code), ("waiting", 2, ""))
        row = self.cycle(app)
        self.assertEqual((row.state, row.gen), ("verified", 2))
        self.assertEqual(self.receiver.vault[app.receipt]["audit"]["history"][-1]["type"], "correction_requested")
        for _ in range(2):
            archive.run(self.now + 30 * DAY)
        self.assertEqual(self.state(app), "verified")  # 회차가 끝났고 수신 확인도 됐지만 정정 요청이 걸려 있다
        self.assertFalse(rules.is_purged(self.fresh(app)))
        self.act(admin, "correction_decide", app, decision="decline", correction_note="가상 반려")
        self.assertEqual((self.row(app).state, self.row(app).gen), ("waiting", 3))
        archive.run(self.now)
        self.receiver.pull()
        archive.run(self.now)
        self.assertEqual(self.state(app), "purged")
        self.assertEqual([b["audit"]["gen"] for b in self.receiver.editions[app.receipt]], [1, 2, 3])

    def test_staff_values_after_the_result_reopen_exported_and_verified(self):
        fields = dict(alloc_nodes="3", alloc_disk="", fee_final="", issued_account="")
        # 보관 확인 완료: 바로 새 세대의 대기로 돌아간다
        app = self.to_verified(project="다시 열기 verified", project_no="PJ-verified")
        with self.captureOnCommitCallbacks(execute=True):
            self.act(self.staff, "staff", app, **fields)
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.error_code, row.nacks, row.attempts), ("waiting", 2, "content_changed", 0, 0))
        self.assertLessEqual(abs(row.due_at - int(time.time())), 5)  # 바로 다시 내보낸다
        archive.run(int(time.time()) + 1)
        self.assertEqual(self.state(app), "exported")
        self.assertEqual(self.read(app, "data.json")["_staff"]["alloc_nodes"], 3)
        self.assertEqual(self.read(app, "audit.json")["gen"], 2)
        Archive.objects.filter(pk=app.pk).delete()
        Application.objects.filter(pk=app.pk).delete()
        for name in self.receiver.names():
            archive._remove(os.path.join(self.private, "outbox", name))
        # 전송 대기(수신 확인 전): 앞 판을 치우지 않는다. 수신 확인이 온 뒤에 새 세대로 나간다(P008: 내보낸 판을 잃지 않는다)
        app = self.to_exported(project="다시 열기 exported", project_no="PJ-exported")
        name = f"{app.receipt}-g1"
        with self.captureOnCommitCallbacks(execute=True):
            self.act(self.staff, "staff", app, **fields)
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.export_again), ("exported", 1, True))
        self.assertIn(name, self.receiver.names())
        archive.run(self.now)
        self.assertEqual(self.state(app), "exported")  # 수신 확인이 올 때까지 기다린다
        self.assertEqual(self.receiver.pull(), (1, 0))
        archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.export_again, row.due_at), ("waiting", 2, False, self.now))
        archive.run(self.now)
        self.assertEqual((self.state(app), self.receiver.names()), ("exported", [f"{app.receipt}-g2"]))
        self.assertEqual(self.read(app, "data.json")["_staff"]["alloc_nodes"], 3)
        self.assertEqual(self.read(app, "audit.json")["gen"], 2)

    def test_staff_values_before_the_result_do_not_make_an_edition(self):
        app = self.settle(self.build("received"))
        row = self.cycle(app)
        self.assertEqual((row.state, row.gen), ("verified", 1))
        self.act(self.staff, "staff", app, alloc_nodes="3", alloc_disk="", fee_final="", issued_account="")
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.export_again), ("verified", 1, False))  # 다음 제출·결과 때 함께 나간다

    def test_correction_approval_reopens_with_the_new_result(self):
        app = self.to_verified("selected")
        admin = member("admin2@example.org", is_staff=True, name="가상 관리자")
        self.act(self.staff, "correction_request", app, correction_reason="가상 정정")
        self.act(admin, "correction_decide", app, decision="approve", correction_to="rejected", correction_note="가상 사유")
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.decision), ("waiting", 2, "rejected"))
        self.assertLessEqual(abs(row.due_at - int(time.time())), 5)  # 새 결과가 든 판을 바로 다시 내보낸다(기한을 세지 않는다)
        self.settle(app)
        archive.run(int(time.time()) + 1)
        audit = self.read(app, "audit.json")
        self.assertEqual((audit["gen"], audit["decision"], audit["decided_at"]), (2, "rejected", self.row(app).decided_at))

    def test_reopen_refused_while_processing_or_after_purge(self):
        app, _row = self.decided("selected")
        fields = dict(alloc_nodes="3", alloc_disk="", fee_final="", issued_account="")
        for state, resume in (("exporting", "x"), ("purging", "x"), ("purge_failed", "x"), ("needs_admin", "purge_failed")):
            Archive.objects.filter(pk=app.pk).update(state=state, resume_state=resume)
            with self.assertRaises(Refused) as caught:
                self.act(self.staff, "staff", app, **fields)
            self.assertEqual(caught.exception.message, archive.MSG_BUSY, state)
        Archive.objects.filter(pk=app.pk).update(state="exported", lock_until=int(time.time()) + 300)
        with self.assertRaises(Refused) as caught:
            self.act(self.staff, "staff", app, **fields)  # 작업자가 잡고 있는 동안
        self.assertEqual(caught.exception.message, archive.MSG_BUSY)
        Archive.objects.filter(pk=app.pk).update(state="purged", lock_until=0)
        with self.assertRaises(Refused) as caught:
            self.act(self.staff, "staff", app, **fields)
        self.assertEqual(caught.exception.message, archive.MSG_PURGED)
        self.assertNotIn("_staff", self.fresh(app).data)
        # 내보내기에 실패해 다시 시도를 기다리는 동안에는 된다(다시 내보낼 때 바뀐 내용이 나간다). 옛 규칙에서는 거절했다
        Archive.objects.filter(pk=app.pk).update(state="export_failed", resume_state="waiting")
        self.act(self.staff, "staff", app, **fields)
        self.assertEqual((self.state(app), self.fresh(app).data["_staff"]["alloc_nodes"]), ("export_failed", 3))

    def test_changes_refused_only_while_the_archive_job_holds_the_application(self):
        """묶음을 만드는 중과 사이트 삭제가 시작된 뒤에는 저장·제출·전이·철회를 거절한다.
        그 밖의 보관 상태(대기·전송 대기·보관 확인 완료·실패 뒤 대기)에서는 심사가 그대로 이어진다(P008: 제출마다 내보낸다)."""
        needs = self.settle(self.build("needs_revision"))
        sent = self.settle(self.build("submitted", project="제출 과제", project_no="PJ-000003"))
        self.assertEqual((self.state(needs), self.state(sent)), ("waiting", "waiting"))
        tries = [lambda: service.process(self.owner, {**form(), "id": str(needs.pk), "version": str(self.fresh(needs).version),
                                                      "confirm_duplicate": "1"}, {}),
                 lambda: self.act(self.owner, "submit", needs, attest="1"),
                 lambda: self.act(self.owner, "withdraw", needs, confirm_withdraw="1"),
                 lambda: self.act(self.staff, "transition", sent, next="received"),
                 lambda: self.act(self.owner, "withdraw", sent, confirm_withdraw="1")]
        for state, resume in (("exporting", "x"), ("purging", "x"), ("purge_failed", "x"), ("purged", "x"),
                              ("needs_admin", "purge_failed")):
            Archive.objects.all().update(state=state, resume_state=resume)
            for attempt in tries:
                with self.assertRaises(Refused) as caught:
                    attempt()
                self.assertEqual(caught.exception.message, "보관이 시작된 신청은 변경할 수 없습니다.", state)
        for state, resume in (("waiting", "x"), ("exported", "x"), ("verified", "x"), ("export_failed", "waiting"), ("cancelled", "x"),
                              ("needs_admin", "waiting"), ("needs_admin", "exported"), ("needs_admin", "verified")):
            Archive.objects.all().update(state=state, resume_state=resume)
            self.assertFalse(archive.started(sent), state)
            service.process(self.owner, {**form(), "id": str(needs.pk), "version": str(self.fresh(needs).version),
                                         "purpose": "고침 " + state + resume, "confirm_duplicate": "1"}, {})
        self.act(self.staff, "transition", sent, next="received")
        self.assertEqual(self.fresh(sent).state, "received")

    def test_review_goes_on_after_the_submission_edition_is_exported(self):
        """옛 규칙에서는 내보낸 신청을 더 처리할 수 없었다. 이제 제출 직후에 내보내므로 심사는 그 뒤에 이어진다."""
        app = self.settle(self.build("submitted"))
        archive.run(self.now)
        self.assertEqual(self.state(app), "exported")
        app = self.move(app, "received")  # 수신 확인 전에도 된다
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.export_again), ("exported", 1, False))  # 심사 단계 이동은 새 판을 만들지 않는다
        self.receiver.pull()
        archive.run(self.now)
        app = self.move(self.move(app, "review"), "committee")
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.export_again), ("verified", 1, False))
        app = self.settle(self.move(app, "selected"))
        row = self.row(app)
        self.assertEqual((row.state, row.gen), ("waiting", 2))  # 결과가 정해지면 마지막 판을 한 번 더
        row = self.cycle(app)
        self.assertEqual((row.state, row.gen, row.decision), ("verified", 2, "selected"))

    def test_account_withdrawal_deletes_a_never_submitted_draft_as_before(self):
        draft = self.build("draft")
        archive.run(later())
        self.assertIsNone(self.row(draft))  # 작성 중 신청은 보관 절차에 들어오지 않는다(옛 규칙에서는 6개월 뒤 내보냈다)
        fresh = self.build("draft", user=self.other)
        withdrawal.withdraw(self.owner, password="correct horse battery staple", confirmed=True)
        self.assertFalse(Application.objects.filter(pk=draft.pk).exists())
        withdrawal.withdraw(self.other, password="correct horse battery staple", confirmed=True)
        self.assertFalse(Application.objects.filter(pk=fresh.pk).exists())

    def test_purge_failure_then_recovery_and_purging_finishes_with_switch_off(self):
        app = self.to_verified()
        other = self.build("draft", user=self.other)
        self.purge_on()
        # 다른 신청이 같은 파일을 가리킴(회차 표시를 떼어 「회차가 끝난 작성 중 신청」으로 지워지지 않게 한다)
        Application.objects.filter(pk=other.pk).update(files=[dict(app.files[0])], data={"_template_id": 1})
        self.assertEqual(archive.run(self.now)["failed"], 1)
        row = self.row(app)
        self.assertEqual((row.state, row.attempts, row.error_code, row.resume_state), ("purge_failed", 1, "purge_error", "purge_failed"))
        self.assertTrue(os.path.isfile(uploads.path_for(app.files[0])))
        self.assertTrue(rules.is_purged(self.fresh(app)))  # 신청 행은 이미 비웠고 지울 파일 목록은 보관 표에 남아 있다
        self.assertEqual(row.cleanup_files, app.files)
        Application.objects.filter(pk=other.pk).update(files=[])
        self.purge_on(False)  # 스위치를 꺼도 이미 지우기 시작한 것은 끝낸다
        archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.cleanup_files, row.attempts, row.error_code), ("purged", [], 0, ""))
        self.assertFalse(os.path.exists(uploads.path_for(app.files[0])))

    def test_five_purge_failures_need_a_person(self):
        app = self.to_verified()
        other = self.build("draft", user=self.other)
        self.purge_on()
        Application.objects.filter(pk=other.pk).update(files=[dict(app.files[0])], data={"_template_id": 1})
        for _ in range(5):
            archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.attempts, row.error_code, row.resume_state), ("needs_admin", 5, "purge_error", "purge_failed"))
        Application.objects.filter(pk=other.pk).update(files=[])
        archive.retry(app.pk)
        archive.run(self.now)
        self.assertEqual(self.state(app), "purged")

    def test_purged_marker_is_written_and_restored(self):
        app = self.to_verified()
        self.purge_on()
        archive.run(self.now)
        row = self.row(app)
        marker = os.path.join(self.private, "outbox-ack", f"{row.receipt}-g{row.gen}.purged")
        with open(marker, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"receipt": row.receipt, "gen": 1, "version": app.version,
                                             "bundle_sha256": row.bundle_sha256, "purged_at": self.now})
        os.unlink(marker)
        archive.run(self.now)
        self.assertTrue(os.path.isfile(marker))

    def test_states_where_the_worker_and_control_files_do_nothing(self):
        """작업자가 손대지 않는 상태: 기한 전 대기, 취소, 담당자 확인 필요, 확인됨(삭제 꺼짐), 지움.
        전송 대기가 아닌 행 앞으로 온 .ack·.nack은 읽지도 지우지도 않는다."""
        app, row = self.decided("selected")
        now = later()
        ack_dir = os.path.join(self.private, "outbox-ack")
        os.makedirs(ack_dir, exist_ok=True)
        name = f"{app.receipt}-g1"
        cases = [("waiting", "waiting", row.due_at - 10), ("cancelled", "waiting", now), ("needs_admin", "waiting", now),
                 ("needs_admin", "exported", now), ("needs_admin", "verified", now), ("verified", "waiting", now),
                 ("purged", "waiting", now)]
        for state, resume, when in cases:
            Archive.objects.filter(pk=app.pk).update(state=state, resume_state=resume, nacks=0, error_code="", bundle_sha256="0" * 64)
            for kind in ("ack", "nack"):
                with open(os.path.join(ack_dir, f"{name}.{kind}"), "w") as fh:
                    json.dump({"bundle_sha256": "0" * 64, "file_sha256": {}, "k8_path": "x", "verified_at": 1}, fh)
            out = archive.run(when)
            after = self.row(app)
            self.assertEqual((after.state, after.resume_state, after.nacks, after.error_code, after.lock_owner),
                             (state, resume, 0, "", ""), state)
            self.assertEqual(out, {"exported": 0, "verified": 0, "purged": 0, "failed": 0, "drafts": 0}, state)
            for kind in ("ack", "nack"):
                self.assertTrue(os.path.isfile(os.path.join(ack_dir, f"{name}.{kind}")), (state, kind))
            self.assertFalse(rules.is_purged(self.fresh(app)))
            self.assertEqual(self.receiver.names(), [])

    def test_backfill_adds_a_row_for_every_submitted_application_without_one(self):
        """이 규칙 전에 제출된 신청·옮겨 온 신청: 접수번호가 있는데 보관 행이 없으면 채워서 지금 내용을 한 판 내보낸다.
        (옛 규칙의 채우기는 결과가 난 것과 6개월 멈춘 것만 대상이었다.)"""
        sent = self.settle(self.build("review"))
        done = self.settle(self.build("rejected", project="둘째", project_no="PJ-000002"))
        draft = self.build("draft", project="셋째", project_no="PJ-000003")
        gone = self.settle(self.build("submitted", project="넷째", project_no="PJ-000004"))
        Archive.objects.all().delete()
        Application.objects.filter(pk=gone.pk).update(data={"_template_id": 1, "_purged": True, "_round": "base"}, files=[])
        self.export_off()
        archive.run(self.now)
        self.assertEqual((self.state(sent), self.state(done), self.state(draft), self.state(gone)), ("waiting", "waiting", None, None))
        self.assertEqual((self.row(sent).decision, self.row(done).decision), ("", "rejected"))
        Setting.objects.filter(pk="archive_settings").delete()
        archive.run(self.now)
        self.assertEqual((self.state(sent), self.state(done)), ("exported", "exported"))

    def test_every_observed_move_is_in_the_php_table(self):
        """hpca_status()의 다음 상태 표를 기준으로, 작업자가 만드는 전이를 한 번씩 밟아 본다."""
        seen = set()

        def step(app, act):
            before = self.row(app)
            act()
            after = self.row(app)
            if after.state != before.state:
                # 한 실행 안에서 여러 단계를 지나가므로 표를 따라 닿을 수 있는 상태인지 본다
                reach, edge = set(), [before.resume_state] if before.state == "needs_admin" else list(archive.NEXT[before.state])
                while edge:
                    state = edge.pop()
                    if state not in reach:
                        reach.add(state)
                        edge += archive.NEXT.get(state, [])
                self.assertIn(after.state, reach, (before.state, after.state))
                seen.add((before.state, after.state))

        app, _row = self.decided("selected")
        now = later()
        self.purge_on()
        with mock.patch("applications.archive.documents.document", side_effect=Refused("가상 오류")):
            step(app, lambda: archive.run(now))  # waiting → (exporting →) export_failed: 한 실행 안에서 지나간다
        self.assertEqual(self.state(app), "export_failed")
        step(app, lambda: archive.run(now))  # export_failed → exported
        step(app, lambda: (self.receiver.pull(), archive.run(now)))  # exported → verified → purging → purged
        self.assertEqual(self.state(app), "purged")
        step(app, lambda: archive.run(now))
        self.assertEqual(archive.NEXT["purged"], [])
        self.assertEqual(self.state(app), "purged")
        self.purge_on(False)
        open_round()  # 회차를 다시 열어 둘째 신청을 만든다
        b, _row = self.decided("rejected", project="둘째", project_no="PJ-000009")
        Archive.objects.filter(pk=b.pk).update(state="exporting")  # 내보내는 중에 멈춘 행은 다음 실행이 이어서 한다
        step(b, lambda: archive.run(now))
        self.assertEqual(self.state(b), "exported")
        step(b, lambda: (self.receiver.pull(), archive.run(now)))
        self.assertEqual(self.state(b), "verified")
        step(b, lambda: self.act(self.owner, "correction_request", b, correction_reason="가상"))  # verified → waiting(결과 뒤에 바뀜)
        self.assertEqual(self.state(b), "waiting")
        self.assertTrue({("waiting", "export_failed"), ("export_failed", "exported"), ("exporting", "exported"),
                         ("exported", "purged"), ("exported", "verified"), ("verified", "waiting")} <= seen, seen)


# ── 묶음 내용 ──────────────────────────────────────────────────────────

class BundleTests(ArchiveCase):
    def test_files_and_modes(self):
        app = self.to_exported()
        folder = self.bundle(app)
        self.assertEqual(sorted(os.listdir(folder)),
                         ["SHA256SUMS", "application.hwpx", "application.pdf", "audit.json", "data.json", "history.json", "signed.pdf"])
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)
        for name in os.listdir(folder):
            self.assertEqual(os.stat(os.path.join(folder, name)).st_mode & 0o777, 0o600, name)
        with open(os.path.join(folder, "signed.pdf"), "rb") as fh, open(uploads.path_for(app.files[0]), "rb") as original:
            self.assertEqual(fh.read(), original.read())

    def test_sums_and_recorded_hashes(self):
        app = self.to_exported()
        row = self.row(app)
        sums = self.read(app, "SHA256SUMS")
        lines = sums.splitlines()
        names = [line.split("  ")[1] for line in lines]
        self.assertEqual(names, sorted(names))
        self.assertNotIn("SHA256SUMS", names)
        for line in lines:
            digest, name = line.split("  ")
            with open(os.path.join(self.bundle(app), name), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), digest)
        self.assertTrue(sums.endswith("\n"))
        self.assertEqual(row.bundle_sha256, hashlib.sha256(sums.encode()).hexdigest())
        self.assertEqual(row.file_sha256, {line.split("  ")[1]: line.split("  ")[0] for line in lines})

    def test_json_contents(self):
        app = self.to_exported("rejected")
        row = self.row(app)
        self.assertEqual(self.read(app, "data.json"), app.data)
        history = self.read(app, "history.json")
        self.assertEqual(history, [{k: v for k, v in e.items() if k != "previous_data"} for e in app.history
                                   if e["type"] != "amend_snapshot"])
        decided = [e for e in history if e["type"] == "rejected"][0]
        self.assertEqual((decided["reason"], decided["message"]), ("기타", "가상 사유"))  # 결정 사유는 보관 자료에 남는다
        audit = self.read(app, "audit.json")
        self.assertEqual(audit["history"], history)
        expected = {"receipt": app.receipt, "app_id": app.pk, "owner": self.owner.pk, "version": app.version, "gen": 1,
                    "template_id": 1, "decided_at": row.decided_at, "decision_year": archive.decision_year(row),
                    "retention_until": row.retention_until, "created_at": self.now, "plugin_version": archive.BUNDLE_VERSION,
                    "consent_version": app.data.get("consent_version"), "consented_at": app.data.get("consented_at"),
                    "usage_rules_version": app.data["_usage_rules_version"], "usage_rules_at": app.data["_usage_rules_at"],
                    "hwpx_only": False, "decision": "rejected", "state": "rejected"}
        for key, value in expected.items():
            self.assertEqual(audit[key], value, key)
        self.assertNotIn("web_only_fields", audit)  # 신청 내용을 두 번 넣지 않는다(C 11-26)
        self.assertNotEqual(audit["plugin_version"], "0.6.0-archive1")  # 고정값이 아니다(C 11-14)
        # 받는 쪽이 이 값으로 보관 만료를 본다: 내보낸 시각 + 3년(P007)
        self.assertEqual(audit["retention_until"], archive.add_months(self.now, 36))
        self.assertEqual(row.retention_until, archive.add_months(self.now, 36))
        self.assertRegex(audit["decision_year"], r"^\d{4}$")

    def test_json_is_pretty_and_keeps_korean(self):
        app = self.to_exported()
        with open(os.path.join(self.bundle(app), "data.json"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('\n    "project": "시험용 가상 과제"', text)
        self.assertNotIn("\\u", text)

    def test_amend_snapshot_is_left_out(self):
        app = self.settle(self.build("amending"))
        self.assertTrue(any(e["type"] == "amend_snapshot" and "previous_data" in e for e in app.history))
        archive.run(later())
        self.assertEqual(self.state(app), "waiting")  # 수정 중에는 내보내지 않는다. 다시 제출하면 나간다
        app = self.settle(self.submit(app))
        self.assertTrue(any(e["type"] == "amend_snapshot" for e in app.history))
        archive.run(later())
        self.assertEqual(self.state(app), "exported")
        history = self.read(app, "history.json")
        self.assertFalse(any(e["type"] == "amend_snapshot" or "previous_data" in e for e in history))
        audit = self.read(app, "audit.json")
        self.assertEqual((audit["decision"], audit["decided_at"], audit["state"]), ("", None, "submitted"))
        self.assertEqual(self.read(app, "data.json")["purpose"], "고친 목적")

    def test_latest_attachment_per_type_and_honest_audit_list(self):
        app = self.build("needs_revision")
        from .base import HWP, upload

        self.act(self.owner, "submit", app, files={"signed": upload("둘째.hwp", HWP), "extra": upload("추가.pdf")}, attest="1")
        app = self.settle(self.fresh(app))
        app = self.settle(self.move(self.move(self.move(self.move(app, "received"), "review"), "committee"), "selected"))
        self.assertEqual([f["type"] for f in app.files], ["signed", "signed", "extra"])
        archive.run(later())
        self.assertEqual(self.state(app), "exported")
        names = os.listdir(self.bundle(app))
        self.assertIn("signed.hwp", names)
        self.assertNotIn("signed.pdf", names)  # 같은 종류는 가장 나중 것만 넣는다
        self.assertIn("extra.pdf", names)
        files = self.read(app, "audit.json")["files"]
        self.assertEqual([(f["type"], f["included"], f.get("file"), f["scan"]) for f in files],
                         [("signed", False, None, "clean"), ("signed", True, "signed.hwp", "clean"), ("extra", True, "extra.pdf", "clean")])
        self.assertEqual([f["sha256"] for f in files], [f["sha256"] for f in app.files])
        self.assertEqual(self.receiver.pull(), (1, 0))

    def test_unknown_attachment_type_stops_the_export(self):
        app, _row = self.decided("selected")
        files = [dict(app.files[0], type="strange")]
        Application.objects.filter(pk=app.pk).update(files=files)
        archive.run(later())
        self.assertEqual((self.state(app), self.row(app).error_code), ("export_failed", "export_error"))

    def test_existing_bundle_folder_bumps_the_generation_before_building(self):
        app, row = self.decided("selected")
        os.makedirs(os.path.join(self.private, "outbox", f"{app.receipt}-g1"))
        archive.run(later())
        self.assertEqual((self.state(app), self.row(app).gen), ("exported", 2))
        self.assertEqual(self.read(app, "audit.json")["gen"], 2)  # 폴더 이름과 audit.json의 세대가 같다
        with open(os.path.join(self.private, "outbox", f"{app.receipt}-g1", "x"), "w") as fh:
            fh.write("x")
        self.assertEqual(self.receiver.pull(), (1, 1))

    def test_receiver_accepts_every_kind(self):
        kinds = ("selected", "rejected", "withdrawn", "submitted", "needs_revision", "received", "review", "committee",
                 "withdraw_requested")
        apps = [self.settle(self.build(state, project=f"과제 {state}", project_no=f"PJ-{i:06d}")) for i, state in enumerate(kinds)]
        draft = self.build("draft", project="과제 draft", project_no="PJ-000100")
        amending = self.settle(self.build("amending", project="과제 amending", project_no="PJ-000101"))
        archive.run(later())
        self.assertEqual([self.state(a) for a in apps], ["exported"] * len(apps))
        self.assertEqual((self.state(draft), self.state(amending)), (None, "waiting"))  # 작성 중은 내보내지 않고, 수정 중은 미룬다
        self.assertEqual(self.receiver.pull(), (len(apps), 0))
        archive.run(later())
        self.assertEqual([self.state(a) for a in apps], ["verified"] * len(apps))
        for app in apps:  # 결과가 없는 판은 결과 칸이 비어 있고, 연도 폴더는 제출 연도다
            audit = self.receiver.vault[app.receipt]["audit"]
            decided = app.state in archive.TERMINAL
            self.assertEqual((audit["decision"], audit["state"]), (app.state if decided else "", app.state))
            self.assertEqual(audit["decided_at"] is None, not decided, app.state)
            self.assertRegex(audit["decision_year"], r"^\d{4}$")

    def test_fingerprint_follows_content(self):
        app, _row = self.decided("selected")
        first = archive.fingerprint(app)
        self.assertEqual(first, archive.fingerprint(self.fresh(app)))
        changed = self.fresh(app)
        changed.data = {**changed.data, "purpose": "다른 목적"}
        self.assertNotEqual(first, archive.fingerprint(changed))
        self.assertRegex(first, r"^[a-f0-9]{64}$")


# ── 삭제 뒤 남는 것·지워지는 것 ──────────────────────────────────────────

NAME, EMAIL, TITLE, PHONE = "센티넬이름", "sentinel-applicant@example.org", "센티넬과제명", "9999"


class PurgeContentTests(ArchiveCase):
    def records(self, app):
        """그 신청에 딸린 알림 기록을 종류별로 만든다: 접수 확인, 처리 상태 안내, 묶음 알림(+메일), 일괄 메일 받는 사람."""
        now = timezone.now()
        mailer.enqueue(Mail.RECEIPT, user=app.owner, subject=mailer.RECEIPT_SUBJECT, body="접수 " + app.receipt, application=app,
                       version=1, dedupe=f"receipt:{app.pk}:1", meta={"receipt": app.receipt})
        at = int(now.timestamp())
        items = [{"id": app.pk, "receipt": app.receipt, "title": TITLE, "kind": "submit", "at": at, "state": "submitted"},
                 {"id": 999, "receipt": "HPC-DEMO-999999", "title": "남의 과제", "kind": "submit", "at": at, "state": "submitted"}]
        digest = Digest.objects.create(day=now.date(), window_from=now, window_to=now, count=2, items=items,
                                       to_addr=["office@example.org"], status="sent", updated=now)
        body = mailer.digest_body(now, now, items)
        assert TITLE in body
        mailer.enqueue(Mail.DIGEST, to="office@example.org", subject="묶음", body=body, digest=digest)
        campaign = BulkCampaign.objects.create(token="a" * 32, by=self.staff, created=now, subject="안내 {이름}", body="{과제명} 안내",
                                               filter={}, apps=1, n=1, status="done", updated=now)
        person = {"name": NAME, "receipts": [app.receipt], "titles": [TITLE]}
        row = mailer.enqueue(Mail.BULK, user=app.owner, to=self.owner.email, subject=mailer.bulk_subject("안내 {이름}", person),
                             body=mailer.bulk_body("{과제명} 안내", person), campaign=campaign,
                             meta={"i": 1, "name": NAME, "ids": [app.pk], "receipts": [app.receipt], "titles": [TITLE]})
        Mail.objects.filter(pk=row.pk).update(status=Mail.SENT)
        other = mailer.enqueue(Mail.BULK, user=self.other, to=self.other.email, subject="안내 다른 회원", body="다른 과제 안내",
                               campaign=campaign, meta={"i": 2, "name": "다른 회원", "ids": [999], "receipts": [], "titles": ["남"]})
        Mail.objects.filter(pk=other.pk).update(status=Mail.SENT)
        return digest, campaign, row, other

    def dump(self):
        out = []
        for model in (Application, Mail, Digest, Archive, Scan, BulkCampaign):
            for row in model.objects.all().values():
                out.append(json.dumps(row, ensure_ascii=False, default=str))
        for base, _dirs, files in os.walk(self.private):
            for name in files:
                out.append(name)
                with open(os.path.join(base, name), "rb") as fh:
                    out.append(fh.read().decode("utf-8", "replace"))
        return "\n".join(out)

    def test_what_stays_and_what_goes(self):
        app = self.settle(self.build("rejected", name=NAME, email=EMAIL, project=TITLE, phone_2=PHONE))
        digest, campaign, bulk_row, other_row = self.records(app)
        before = self.fresh(app)
        self.assertNotEqual(before.project_key, "")
        text = self.dump()
        for needle in (NAME, EMAIL, TITLE, self.owner.email, "가상 사유"):
            self.assertIn(needle, text)
        self.purge_on()
        now = later()
        archive.run(now)
        self.receiver.pull()
        vault = self.receiver.vault[app.receipt]
        archive.run(now)
        self.assertEqual(self.state(app), "purged")
        after = self.fresh(app)
        # 남는 것: 행, 상태, 버전, 접수번호, 만든 때·바뀐 때, 최소 data, 이력의 종류·시각·처리자
        self.assertEqual((after.pk, after.state, after.version, after.receipt, after.created, after.updated),
                         (before.pk, "rejected", before.version, before.receipt, before.created, before.updated))
        self.assertEqual(after.data, {"_template_id": 1, "_purged": True, "_round": "base"})
        self.assertEqual(after.files, [])
        self.assertEqual(after.history, [{"type": e["type"], "at": e["at"], "by": e["by"]} for e in before.history
                                         if e["type"] != "amend_snapshot"])
        # 소유자 연결은 남는다(P007-4. M5는 지웠다). 과제 키는 과제명 해시라 지운다
        self.assertEqual(after.owner_id, self.owner.pk)
        self.assertEqual(after.project_key, "")
        # 파일: 첨부, 검사 기록, 만든 문서, outbox 묶음
        self.assertFalse(os.path.exists(uploads.path_for(before.files[0])))
        self.assertFalse(Scan.objects.filter(pk=before.files[0]["token"]).exists())
        self.assertEqual(os.listdir(os.path.join(self.private, "generated")), [])
        self.assertEqual(os.listdir(os.path.join(self.private, "outbox")), [])
        self.assertEqual(os.listdir(os.path.join(self.private, "uploads")), [])
        # 알림 기록(C 11-11)
        self.assertFalse(Mail.objects.filter(application_id=app.pk).exists())  # 처리 상태 안내·접수 확인
        items = Digest.objects.get(pk=digest.pk).items
        self.assertEqual([(i["id"], i["title"]) for i in items], [(app.pk, ""), (999, "남의 과제")])  # 남의 것은 그대로
        bulk = Mail.objects.get(pk=bulk_row.pk)
        self.assertEqual((bulk.to, bulk.user_id, bulk.meta["name"], bulk.meta["titles"], bulk.meta["scrubbed"]),
                         (mailer.bulk_mask(self.owner.email), None, "", [], 1))
        self.assertEqual(bulk.subject, mailer.MAIL_PREFIX + "안내 {이름}")  # 바꿔 넣기 전 글로 되돌린다
        self.assertEqual(bulk.meta["receipts"], [app.receipt])  # 접수번호와 발송 결과는 남는다
        self.assertEqual(bulk.status, Mail.SENT)
        untouched = Mail.objects.get(pk=other_row.pk)
        self.assertEqual((untouched.to, untouched.subject, untouched.user_id), (self.other.email, "안내 다른 회원", self.other.pk))
        # 보관 표는 남는다
        row = self.row(app)
        self.assertEqual((row.receipt, row.decision, row.purged_at, row.cleanup_files), (app.receipt, "rejected", now, []))
        # 사이트 어디에도 이름·주소·과제명·사유가 남지 않는다(회원 표는 따로: 탈퇴 1년 규칙)
        text = self.dump()
        self.assertIn("과제: (제목 없음)", Mail.objects.get(kind=Mail.DIGEST).body)  # 묶음 알림 본문도 과제명 없이 다시 만든다
        self.assertIn("남의 과제", Mail.objects.get(kind=Mail.DIGEST).body)
        for needle in (NAME, EMAIL, TITLE, PHONE + "-", self.owner.email, "가상 사유"):
            self.assertNotIn(needle, text, needle)
        # 보관소가 받은 묶음에는 모두 들어 있다
        self.assertEqual(vault["audit"]["receipt"], app.receipt)
        self.assertEqual(set(vault["files"]), {"application.hwpx", "application.pdf", "audit.json", "data.json", "history.json",
                                               "signed.pdf"})
        # 신청인은 자기 목록에서 그 신청을 계속 본다
        from django.test import Client

        owner = Client()
        owner.force_login(self.owner)
        page = owner.get("/application-status/")
        self.assertContains(page, f"보관 완료 신청 · {app.receipt}")
        self.assertNotContains(page, TITLE)

    def test_scrub_plain_campaign_has_no_prefix_or_footer(self):
        """P029: 새 묶음(filter.plain)은 가릴 때도 쓴 그대로의 글로 되돌린다(머리말·꼬리말 없음)."""
        app = self.settle(self.build("rejected", name=NAME, email=EMAIL, project=TITLE, phone_2=PHONE))
        now = timezone.now()
        campaign = BulkCampaign.objects.create(token="d" * 32, by=self.staff, created=now, subject="안내 {이름}", body="{과제명} 안내\n\n담당자",
                                               filter={"plain": 1}, apps=1, n=1, status="done", updated=now)
        person = {"name": NAME, "receipts": [app.receipt], "titles": [TITLE]}
        row = mailer.enqueue(Mail.BULK, user=app.owner, to=self.owner.email, subject=mailer.bulk_subject("안내 {이름}", person),
                             body=mailer.bulk_body("{과제명} 안내\n\n담당자", person), campaign=campaign,
                             meta={"i": 1, "name": NAME, "ids": [app.pk], "receipts": [app.receipt], "titles": [TITLE]})
        Mail.objects.filter(pk=row.pk).update(status=Mail.SENT)
        archive.scrub_records(app.pk)
        row = Mail.objects.get(pk=row.pk)
        self.assertEqual((row.subject, row.body, row.to), ("안내 {이름}", "{과제명} 안내\n\n담당자", mailer.bulk_mask(self.owner.email)))

    def test_screens_after_purge(self):
        from django.test import Client

        app = self.to_verified("selected")
        self.purge_on()
        archive.run(self.now)
        staff, owner = Client(), Client()
        staff.force_login(self.staff)
        owner.force_login(self.owner)
        detail = staff.get(f"/application-status/?view=detail&id={app.pk}")
        self.assertContains(detail, f"보관 완료 신청 · {app.receipt}")
        self.assertContains(detail, '<p role="status">보관 완료 신청</p>', html=True)
        self.assertNotContains(detail, "홍길동")
        self.assertContains(staff.get("/application-status/"), '<span class="status-badge">보관 완료 신청</span>', html=True)
        # 신청인은 자기 목록·상세에서 「보관 완료 신청」으로 계속 본다(P007-4). 내용·내려받기·처리 양식은 없다
        mine = owner.get(f"/application-status/?view=detail&id={app.pk}")
        self.assertContains(mine, f"보관 완료 신청 · {app.receipt}")
        self.assertContains(mine, '<p role="status">보관 완료 신청</p>', html=True)
        body = mine.content.decode().split('<div class="portal-service">')[1].split("</main>")[0]
        for gone in ("홍길동", "시험용 가상 과제", "view=download", "<form", "<details", "제출본"):
            self.assertNotIn(gone, body)
        listing = owner.get("/application-status/")
        self.assertContains(listing, f"보관 완료 신청 · {app.receipt}")
        self.assertContains(listing, '<span class="status-badge">보관 완료 신청</span>', html=True)
        mypage = owner.get("/my-page/")  # 마이페이지의 「나의 신청 내역」도 같은 목록이다
        self.assertEqual(mypage.status_code, 200)
        self.assertContains(mypage, f"보관 완료 신청 · {app.receipt}")
        for gone in ("시험용 가상 과제", "view=download"):
            self.assertNotContains(mypage, gone)
        stranger = Client()
        stranger.force_login(self.other)
        self.assertContains(stranger.get(f"/application-status/?view=detail&id={app.pk}"), rules.T("t202554b62f8a9ebfa058"), status_code=403)
        self.assertNotContains(stranger.get("/application-status/"), app.receipt)
        for url in (f"/application-status/?view=download&id={app.pk}&format=hwpx",
                    f"/application-status/?view=download&id={app.pk}&file={app.files[0]['token']}"):
            self.assertEqual(staff.get(url).status_code, 400)
            self.assertEqual(owner.get(url).status_code, 400)
        for op, fields in (("correction_request", dict(correction_reason="x")), ("withdraw", dict(confirm_withdraw="1"))):
            with self.assertRaises(Refused):
                self.act(self.owner, op, app, **fields)
        for op, fields in (("staff", dict(alloc_nodes="1", alloc_disk="", fee_final="", issued_account="")),
                           ("correction_request", dict(correction_reason="x"))):
            with self.assertRaises(Refused):
                self.act(self.staff, op, app, **fields)

    def test_banner_and_badge_before_purge(self):
        from django.test import Client

        app, row = self.decided("selected")
        sent = self.build("submitted", project="심사 중 과제", project_no="PJ-000007")
        draft = self.build("draft", project="띠 없는 작성 중", project_no="PJ-000008")
        self.assertEqual(self.state(sent), "waiting")
        owner = Client()
        owner.force_login(self.owner)
        url = f"/application-status/?view=detail&id={app.pk}"
        detail = owner.get(url)
        self.assertContains(detail, '<p role="status">보관 대기</p>', html=True)
        for old in ("14일 뒤 센터 보관소", "6개월", "전에 문서를 내려받으세요"):  # 옛 14일·6개월 문장은 없다
            self.assertNotContains(detail, old)
        # 배지와 띠는 결과가 난 신청에만 보인다. 제출 직후에 보관 행이 생겨도(P008) 심사 중 화면은 그대로다
        self.assertContains(owner.get("/application-status/"), '<span class="status-badge">보관 대기</span>', count=1, html=True)
        for other in (sent, draft):
            self.assertNotContains(owner.get(f"/application-status/?view=detail&id={other.pk}"), 'role="status">보관')
        # 삭제 스위치가 켜져 있으면 언제 지워지는지 알린다: 그 신청의 회차가 끝날 때(P009)
        self.purge_on(round_over=False)
        self.assertContains(owner.get(url), '<p role="status">보관 대기 · 접수 회차가 끝나면(2099-12-31) 신청 내용을 사이트에서 삭제합니다. '
                                            "그 전에 문서를 내려받으세요.</p>", html=True)
        self.end_round()
        self.assertContains(owner.get(url), '<p role="status">보관 대기 · 접수 회차가 끝나 곧 신청 내용을 사이트에서 삭제합니다. '
                                            "필요한 문서는 지금 내려받으세요.</p>", html=True)
        Application.objects.filter(pk=app.pk).update(data={k: v for k, v in app.data.items() if k != "_round"})
        self.assertContains(owner.get(url), '<p role="status">보관 대기</p>', html=True)  # 회차 표시가 없으면 자동으로 지우지 않는다

    def test_receipt_numbers_are_not_reused_even_if_the_row_is_gone(self):
        app = self.to_verified()
        number = int(app.receipt.rsplit("-", 1)[1])
        from applications.models import Counter

        Application.objects.filter(pk=app.pk).update(receipt="")  # 신청 쪽 번호가 없어져도 보관 표의 번호를 본다
        Counter.objects.filter(pk__startswith="receipt_seq_").update(value=number - 1)
        again = self.build("submitted", project="새 과제", project_no="PJ-000777")
        self.assertNotEqual(again.receipt, self.row(app).receipt)
        self.assertGreater(int(again.receipt.rsplit("-", 1)[1]), number)


# ── 판(P007·P008): 제출마다 한 판, 결과 때 한 판 ─────────────────────────

class EditionTests(ArchiveCase):
    def test_one_edition_per_submission_then_one_with_the_result(self):
        app = self.settle(self.build("submitted"))  # 처음 제출
        row = self.cycle(app)
        self.assertEqual((row.state, row.gen, row.decision), ("verified", 1, ""))
        service.process(self.owner, {**form(), "id": str(app.pk), "version": str(self.fresh(app).version), "purpose": "고친 목적",
                                     "confirm_duplicate": "1"}, {})
        self.assertEqual((self.row(app).state, self.row(app).gen), ("verified", 1))  # 저장만으로는 새 판이 없다
        app = self.settle(self.submit(app))  # 수정 재제출
        self.assertEqual((self.row(app).state, self.row(app).gen), ("waiting", 2))
        self.assertEqual(self.cycle(app).state, "verified")
        app = self.move(self.move(app, "received"), "needs_revision")
        self.assertEqual((self.row(app).state, self.row(app).gen), ("verified", 2))  # 접수 확인·보완 요청은 새 판을 만들지 않는다
        app = self.settle(self.submit(app))  # 보완 재제출
        self.assertEqual((self.row(app).state, self.row(app).gen), ("waiting", 3))
        self.assertEqual(self.cycle(app).state, "verified")
        app = self.move(self.move(self.fresh(app), "review"), "committee")
        self.assertEqual((self.row(app).state, self.row(app).gen), ("verified", 3))
        app = self.settle(self.move(app, "selected"))  # 결과
        self.assertEqual((self.row(app).state, self.row(app).gen), ("waiting", 4))
        row = self.cycle(app)
        self.assertEqual((row.state, row.gen, row.decision, row.version), ("verified", 4, "selected", app.version))
        audits = [b["audit"] for b in self.receiver.editions[app.receipt]]
        self.assertEqual([a["gen"] for a in audits], [1, 2, 3, 4])
        self.assertEqual([a["decision"] for a in audits], ["", "", "", "selected"])
        self.assertEqual([a["decided_at"] for a in audits], [None, None, None, row.decided_at])  # 결과 없는 판은 결과 칸이 비어 있다
        self.assertEqual([a["state"] for a in audits], ["submitted", "submitted", "received", "selected"])
        self.assertEqual([a["version"] for a in audits], sorted({a["version"] for a in audits}))  # 판마다 버전이 다르다
        self.assertEqual({a["retention_until"] for a in audits}, {archive.add_months(self.now, 36)})  # 내보낸 시각 + 3년
        self.assertEqual({a["decision_year"] for a in audits}, {timezone.localtime().strftime("%Y")})
        self.assertEqual([len(a["files"]) for a in audits], [1, 2, 3, 3])  # 그때까지 올린 서명본 목록(묶음에는 가장 나중 것)
        for bundle in self.receiver.editions[app.receipt]:
            self.assertIn("signed.pdf", bundle["files"])
        # 받는 쪽은 같은 경로의 옛 판을 지우지 않고 「superseded」로 옮겨 둔다
        self.assertEqual([gen for _key, gen in self.receiver.superseded], [1, 2, 3])
        self.assertEqual(self.receiver.names(), [])  # 수신 확인된 묶음은 outbox에 남지 않는다

    def test_a_new_edition_waits_for_the_ack_of_the_one_before(self):
        """판이 겹칠 때: 앞 판이 아직 수신 확인 전이면 그 판을 지우지 않고, 확인이 온 뒤에 새 세대로 내보낸다."""
        app = self.settle(self.build("needs_revision"))
        archive.run(self.now)
        self.assertEqual((self.state(app), self.receiver.names()), ("exported", [f"{app.receipt}-g1"]))
        app = self.settle(self.submit(app))  # 재제출
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.export_again), ("exported", 1, True))
        for _ in range(2):
            archive.run(self.now)
        self.assertEqual((self.state(app), self.receiver.names()), ("exported", [f"{app.receipt}-g1"]))  # 한 번에 한 판만 놓인다
        self.assertEqual(self.receiver.pull(), (1, 0))
        archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.gen, row.export_again, row.error_code), ("waiting", 2, False, ""))
        archive.run(self.now)
        self.assertEqual((self.state(app), self.receiver.names()), ("exported", [f"{app.receipt}-g2"]))
        self.assertEqual(self.read(app, "audit.json")["version"], app.version)
        self.assertEqual(self.receiver.pull(), (1, 0))  # 받는 쪽에서 세대가 거꾸로 들어오는 일이 없다
        archive.run(self.now)
        self.assertEqual((self.state(app), [b["audit"]["gen"] for b in self.receiver.editions[app.receipt]]), ("verified", [1, 2]))

    def test_export_switch_off_piles_up_and_overlapping_requests_become_one_edition(self):
        self.export_off()
        app = self.settle(self.build("needs_revision"))
        app = self.settle(self.submit(app))  # 내보내기 전에 한 번 더 제출
        done = self.settle(self.build("rejected", project="둘째", project_no="PJ-000002"))
        for _ in range(3):
            archive.run(self.now + DAY)
        self.assertEqual((self.state(app), self.state(done), self.receiver.names()), ("waiting", "waiting", []))  # 대기로 쌓인다
        self.assertEqual((self.row(app).gen, self.row(done).gen), (1, 1))
        Setting.objects.filter(pk="archive_settings").delete()
        archive.run(self.now + DAY)
        self.assertEqual(self.receiver.names(), [f"{app.receipt}-g1", f"{done.receipt}-g1"])  # 겹친 요청은 그때 내용으로 한 판
        audit = self.read(app, "audit.json")
        self.assertEqual((audit["version"], [f["included"] for f in audit["files"]]), (app.version, [False, True]))
        self.assertEqual(len(self.read(app, "data.json")["_versions"]), 2)  # 제출본 둘의 내용은 data.json에 다 들어 있다

    def test_failed_export_of_a_submission_edition_retries_and_the_review_is_not_blocked(self):
        app = self.settle(self.build("submitted"))
        with mock.patch("applications.archive.documents.document", side_effect=Refused("가상 오류")):
            archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.attempts, row.error_code), ("export_failed", 1, "export_error"))
        app = self.move(app, "received")  # 실패해 다시 시도를 기다리는 동안에도 심사는 이어진다
        archive.run(self.now)
        self.assertEqual((self.state(app), self.read(app, "audit.json")["state"]), ("exported", "received"))

    def test_rejected_edition_stops_the_next_one_until_a_person_looks(self):
        """수신 거절: 묶음이 멀쩡한데 세 번 못 받았다고 하면 담당자 확인으로 가고, 그동안 생긴 새 판은 기다린다."""
        app = self.settle(self.build("needs_revision"))
        archive.run(self.now)
        nack = os.path.join(self.private, "outbox-ack", f"{app.receipt}-g1.nack")
        os.makedirs(os.path.dirname(nack), exist_ok=True)
        for _ in range(3):
            with open(nack, "w") as fh:
                json.dump({"error_code": "verification_failed", "at": 1}, fh)
            archive.run(self.now)
        row = self.row(app)
        self.assertEqual((row.state, row.error_code, row.resume_state), ("needs_admin", "receiver_failed", "exported"))
        app = self.settle(self.submit(app))  # 그 사이 재제출: 거절되지 않는다
        self.assertTrue(self.row(app).export_again)
        archive.retry(app.pk)
        self.receiver.pull()
        archive.run(self.now)
        self.assertEqual((self.state(app), self.row(app).gen), ("waiting", 2))
        archive.run(self.now)
        self.assertEqual(self.receiver.names(), [f"{app.receipt}-g2"])

    def test_result_in_a_later_year_lands_in_another_year_folder(self):
        """결과가 없는 판의 연도 폴더는 제출 연도, 결과가 든 판은 결과 연도(PHP와 같음)다. 해를 넘기면 받는 쪽에서 두 폴더로 갈린다
        (docs/m5/기록-P007-P009.md 「보관소 쪽에서 맞춰야 하는 것」)."""
        app = self.settle(self.build("committee"))
        first = self.cycle(app)
        year = timezone.localtime().strftime("%Y")
        self.assertEqual((first.k8_path, archive.decision_year(first)), (year + "\\" + app.receipt, year))
        app = self.settle(self.move(app, "selected"))
        history = list(app.history)
        history[-1]["at"] = "2031-03-02 10:00:00"
        Application.objects.filter(pk=app.pk).update(history=history)
        row = self.cycle(app)
        self.assertEqual((row.state, row.gen, row.k8_path), ("verified", 2, "2031\\" + app.receipt))
        self.assertEqual(sorted(self.receiver.shelf), sorted([("2031", app.receipt), (year, app.receipt)]))
        self.assertEqual(self.receiver.superseded, [])  # 폴더가 달라 받는 쪽은 앞 판을 옛 판으로 표시하지 않는다

    def test_rows_that_can_only_wait_do_not_hold_back_the_ones_with_work(self):
        """제출마다 내보내므로 첨부 검사를 기다리는 행·수신 확인을 기다리는 행이 늘 많다. 한 번에 10건이라는 한도를
        기다리기만 하는 행이 다 차지해, 할 일이 있는 뒤의 행이 밀리면 안 된다."""
        waiting = [self.build("submitted", project=f"검사 대기 {i}", project_no=f"PJ-1{i:05d}") for i in range(12)]
        ready = self.settle(self.build("submitted", project="준비된 과제", project_no="PJ-200000"))
        out = archive.run(self.now)  # 앞의 12건은 첨부 검사 대기다
        self.assertEqual((out["exported"], self.state(ready)), (1, "exported"))
        self.assertEqual({self.state(a) for a in waiting}, {"waiting"})
        for app in waiting:
            self.mark_clean(app)
        self.assertEqual([archive.run(self.now)["exported"] for _ in range(3)], [10, 2, 0])  # 내보내기는 한 번에 10건
        self.assertEqual(self.receiver.pull(), (13, 0))
        os.unlink(os.path.join(self.private, "outbox-ack", f"{waiting[0].receipt}-g1.ack"))  # 한 건은 아직 못 받았다
        self.assertEqual(archive.run(self.now)["verified"], 12)  # 확인 파일이 온 행은 한 번에 받는다
        self.assertEqual((self.state(waiting[0]), self.state(ready)), ("exported", "verified"))


# ── 회차와 삭제(P009) ──────────────────────────────────────────────────

class RoundRuleTests(ArchiveCase):
    def ts(self, text):
        from datetime import datetime

        return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=archive.KST).timestamp())

    def test_decided_application_is_purged_when_its_round_ends(self):
        open_round(end="2030-06-30 18:00")
        app = self.to_verified("selected")
        self.purge_on(round_over=False)
        end = self.ts("2030-06-30 18:00")
        self.assertEqual((archive.round_state(app, end), archive.round_state(app, end + 1)), ("open", "ended"))
        archive.run(end)  # 접수 마감 시각까지는 회차가 열려 있다(접수 판정과 같은 경계)
        self.assertEqual(self.state(app), "verified")
        self.assertFalse(rules.is_purged(self.fresh(app)))
        out = archive.run(end + 1)
        self.assertEqual((out["purged"], self.state(app), self.row(app).purged_at), (1, "purged", end + 1))
        self.assertTrue(rules.is_purged(self.fresh(app)))

    def test_result_after_the_round_ended_is_purged_right_after_the_ack_of_the_last_edition(self):
        app = self.settle(self.build("committee"))
        self.assertEqual(self.cycle(app).state, "verified")
        self.purge_on()  # 회차 종료
        archive.run(self.now)
        self.assertEqual(self.state(app), "verified")  # 결과가 없으면 회차가 끝나도 지우지 않는다
        app = self.settle(self.move(app, "selected"))
        self.assertEqual((self.row(app).state, self.row(app).gen), ("waiting", 2))
        for _ in range(2):
            archive.run(self.now)
        self.assertEqual(self.state(app), "exported")
        self.assertFalse(rules.is_purged(self.fresh(app)))  # 마지막 판이 수신 확인되기 전에는 지우지 않는다
        self.assertTrue(os.path.isfile(uploads.path_for(app.files[0])))
        self.receiver.pull()
        out = archive.run(self.now)
        self.assertEqual((out["verified"], out["purged"], self.state(app)), (1, 1, "purged"))

    def test_earlier_verified_edition_is_not_enough_to_purge(self):
        """앞 판(제출 직후)이 수신 확인돼 있어도, 결과가 든 마지막 판이 확인되기 전에는 지우지 않는다."""
        app = self.settle(self.build("committee"))
        self.assertEqual(self.cycle(app).state, "verified")
        self.export_off()
        self.purge_on()
        app = self.settle(self.move(app, "rejected"))
        for _ in range(3):
            archive.run(self.now + 30 * DAY)
        self.assertEqual((self.state(app), self.row(app).gen), ("waiting", 2))
        self.assertFalse(rules.is_purged(self.fresh(app)))
        Setting.objects.filter(pk="archive_settings").delete()
        self.cycle(app, self.now + 30 * DAY)
        self.assertEqual(self.state(app), "purged")

    def test_a_new_round_or_a_cleared_round_ends_the_old_one(self):
        a = self.to_verified("rejected")
        self.purge_on(round_over=False)
        self.assertEqual(archive.round_state(a), "open")
        set_round()  # 다른 코드의 새 회차가 열렸다: 앞 회차는 끝난 것이다
        self.assertEqual(archive.round_state(a), "ended")
        archive.run(self.now)
        self.assertEqual(self.state(a), "purged")
        b = self.to_verified("selected", project="새 회차 과제", project_no="PJ-000002")
        self.assertEqual((archive.round_mark(b), archive.round_state(b)), ("r20270601000000", "open"))
        archive.run(self.now)
        self.assertEqual(self.state(b), "verified")
        no_round()  # 회차 설정 해제: 접수가 닫히고 그 회차는 끝난 것이다
        self.assertEqual(archive.round_state(b), "ended")
        archive.run(self.now)
        self.assertEqual(self.state(b), "purged")

    def test_decided_application_without_a_round_mark_is_listed_not_purged(self):
        app = self.to_verified("selected")
        data = {k: v for k, v in app.data.items() if k not in ("_round", "_usage_period")}  # 회차 설정 전에 만든 옛 신청
        Application.objects.filter(pk=app.pk).update(data=data)
        self.purge_on()
        self.assertEqual(archive.round_state(self.fresh(app)), "none")
        for _ in range(2):
            archive.run(self.now + 400 * DAY)
        row = self.row(app)
        self.assertEqual((row.state, row.gen), ("verified", 1))
        self.assertFalse(rules.is_purged(self.fresh(app)))
        self.assertEqual([a.pk for a in archive.unmarked()], [app.pk])
        self.assertEqual(archive.round_over_undecided(self.now), [])

    def test_never_submitted_draft_is_deleted_with_its_row_when_its_round_ends(self):
        draft = self.build("draft")
        old = self.build("draft", user=self.other, project="옛 작성 중", project_no="PJ-000002")
        sent = self.settle(self.build("submitted", project="제출한 과제", project_no="PJ-000003"))
        Application.objects.filter(pk=old.pk).update(data={k: v for k, v in old.data.items() if k != "_round"})  # 회차 표시 없음
        folder = os.path.join(self.private, "generated", f"{draft.pk}-{'0' * 16}-r11")
        os.makedirs(folder)
        self.assertEqual(archive.round_mark(draft), "base")
        archive.run(self.now + 400 * DAY)  # 시간만으로는 지우지 않는다
        self.purge_on(round_over=False)
        self.assertEqual(archive.run(self.now)["drafts"], 0)  # 회차가 아직 안 끝남
        self.assertTrue(Application.objects.filter(pk=draft.pk).exists())
        set_settings(site_purge=False)
        self.end_round()
        self.assertEqual(archive.run(self.now)["drafts"], 0)  # 회차는 끝났지만 삭제 스위치가 꺼져 있다
        self.assertTrue(Application.objects.filter(pk=draft.pk).exists())
        self.purge_on()
        self.assertEqual(archive.run(self.now)["drafts"], 1)
        self.assertFalse(Application.objects.filter(pk=draft.pk).exists())  # 행까지 지운다
        self.assertFalse(Archive.objects.filter(pk=draft.pk).exists())
        self.assertFalse(os.path.exists(folder))
        self.assertNotIn(draft.pk, [n for n in self.receiver.names()])
        self.assertEqual(self.receiver.names(), [f"{sent.receipt}-g1"])  # 작성 중 신청은 내보내지 않았다
        self.assertTrue(Application.objects.filter(pk=old.pk).exists())  # 회차 표시가 없는 옛 작성 중 신청은 그대로 둔다
        self.assertEqual([a.pk for a in archive.unmarked()], [old.pk])
        self.assertFalse(rules.is_purged(self.fresh(sent)))  # 제출한 신청은 결과가 날 때까지 그대로다
        self.assertEqual([a.pk for a in archive.round_over_undecided(self.now)], [sent.pk])
        self.assertEqual(archive.run(self.now)["drafts"], 0)

    def test_draft_saved_while_no_round_is_set_keeps_its_round_mark(self):
        draft = self.build("draft")
        no_round()
        service.process(self.owner, {**form(), "id": str(draft.pk), "version": str(draft.version), "purpose": "회차 해제 뒤 저장",
                                     "confirm_duplicate": "1"}, {})
        fresh = self.fresh(draft)
        self.assertEqual((fresh.data["_round"], fresh.data["_usage_period"]), (draft.data["_round"], draft.data["_usage_period"]))
        self.assertEqual(archive.round_state(fresh), "ended")
        self.purge_on(round_over=False)
        self.assertEqual(archive.run(self.now)["drafts"], 1)

    def test_what_the_site_keeps_is_only_the_record(self):
        """P007-4: 내용은 지우고 기록만 남긴다 — 접수번호·상태·회차·이력의 단계 이름과 시각, 그리고 소유자 연결."""
        app = self.settle(self.build("rejected"))
        before = self.fresh(app)
        self.purge_on()
        self.cycle(app)
        self.assertEqual(self.state(app), "purged")
        after = self.fresh(app)
        self.assertEqual((after.owner_id, after.receipt, after.state, after.project_key), (self.owner.pk, before.receipt, "rejected", ""))
        self.assertEqual(after.data, {"_template_id": 1, "_purged": True, "_round": "base"})
        self.assertEqual([sorted(e) for e in after.history], [["at", "by", "type"]] * len(after.history))
        self.assertEqual([(e["type"], e["at"]) for e in after.history],
                         [(e["type"], e["at"]) for e in before.history if e["type"] != "amend_snapshot"])
        self.assertEqual([e["type"] for e in after.history if e["type"] in ("submitted", "rejected")], ["submitted", "rejected"])
        text = json.dumps(list(Application.objects.filter(pk=app.pk).values()), ensure_ascii=False, default=str)
        for needle in ("가상 사유", "홍길동", "시험용 가상 과제", "tester@example.org", "제출본 1"):
            self.assertNotIn(needle, text)  # 이력에 든 사유·메시지·요약 글자와 신청 내용이 없다


# ── 진짜 문서 변환으로 처음부터 끝까지 ──────────────────────────────────

class EndToEndTests(ArchiveCase):
    fake_documents = False

    def test_real_documents_through_purge(self):
        app = self.settle(self.build("selected"))
        self.purge_on()
        now = later()
        archive.run(now)
        self.assertEqual(self.state(app), "exported", self.row(app).error_code)
        folder = self.bundle(app)
        with open(os.path.join(folder, "application.hwpx"), "rb") as fh:
            self.assertEqual(fh.read(2), b"PK")
        with open(os.path.join(folder, "application.pdf"), "rb") as fh:
            self.assertEqual(fh.read(5), b"%PDF-")
        self.assertEqual(self.receiver.pull(), (1, 0))
        archive.run(now)
        self.assertEqual(self.state(app), "purged")
        self.assertEqual(os.listdir(os.path.join(self.private, "generated")), [])


class SettingsTests(ArchiveCase):
    def test_switch_defaults_and_saving(self):
        self.assertEqual(config.archive_settings(), {"export": True})
        self.assertFalse(config.app_settings()["site_purge"])
        config.save_archive_switches({"site_purge": "1"}, self.staff)
        self.assertEqual((archive.export_on(), archive.purge_on()), (False, True))
        config.save_archive_switches({"export": "1"}, self.staff)
        self.assertEqual((archive.export_on(), archive.purge_on()), (True, False))
        from applications.models import SettingLog

        self.assertEqual(SettingLog.objects.filter(key="archive_settings").count(), 2)
        self.assertEqual(SettingLog.objects.filter(key="app_settings").count(), 2)
