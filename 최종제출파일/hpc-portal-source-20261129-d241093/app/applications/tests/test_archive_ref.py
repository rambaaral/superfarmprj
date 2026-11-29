"""내보내기 묶음을 운영 PHP(archive.php) 기준값과 견준다.

기준값: `docker compose run --rm php-archive-ref`(docs/m5/php-ref/archiveref.php)가 운영 소스 archive.php를 고치지 않고 불러
같은 신청(testdata/archive-cases.json)으로 hpca_export·hpca_ack_valid·hpca_purged_marker·hpca_purge를 돌린 결과
(testdata/php-archive-ref/archive-ref.json). 문서 파일과 첨부는 양쪽이 같은 정해진 글자를 쓴다.

견주는 것: 묶음 이름, 파일 이름 목록, 첨부·문서 파일의 해시, data.json·history.json(읽은 값), audit.json(바로잡은 항목을 뺀 나머지),
SHA256SUMS의 줄 모양, 수신 확인 판정 15가지, 삭제 표식, 삭제 뒤 신청 행, 상태 이름과 다음 상태 표, 재시도 거절 문구.
일부러 다르게 한 것(docs/m5/기록.md의 표): audit.json의 plugin_version·web_only_fields·files·template_revision·created_at과
새로 더한 decision·state, 삭제 뒤 project_key. data.json·history.json은 글자까지 같다.
P007·P009로 바뀐 것(docs/m5/기록-P007-P009.md): audit.json의 retention_until(PHP는 결과 + 1년, 지금은 내보낸 시각 + 3년),
삭제 뒤 owner는 다시 PHP처럼 남긴다. 여기서 견주는 세 사례는 모두 결과가 든 마지막 판이다.
"""
import hashlib
import json
import os
from datetime import datetime
from unittest import mock

from django.utils import timezone

from accounts.errors import Refused
from accounts.models import User
from applications import archive, mailer, uploads
from applications.models import Application, Archive, Mail, Scan

from .base import TESTDATA, AppTestCase

CORRECTED = ("plugin_version", "web_only_fields", "files", "template_revision", "created_at", "retention_until")
EXPORTED_AT = 1_800_000_000
ADDED = ("decision", "state")


def load():
    cases = json.loads((TESTDATA / "archive-cases.json").read_text(encoding="utf-8"))["cases"]
    ref = json.loads((TESTDATA / "php-archive-ref" / "archive-ref.json").read_text(encoding="utf-8"))
    return cases, ref


class ArchiveRefTests(AppTestCase):
    def fake_document(self, app, fmt):
        path = os.path.join(self.private, f"doc-{app.pk}.{fmt}")
        with open(path, "wb") as fh:
            fh.write(b"FAKE-" + fmt.encode())
        return path

    def make(self, case):
        a = case["app"]
        os.makedirs(os.path.join(self.private, "uploads"), exist_ok=True)
        for entry in a["files"]:
            with open(os.path.join(self.private, "uploads", f'{entry["token"]}.{entry["ext"]}'), "wb") as fh:
                fh.write(b"UPLOAD-" + entry["token"].encode())
            Scan.objects.create(token=entry["token"], ext=entry["ext"], sha=entry["sha256"], state="clean", result="scan_passed")
        now = timezone.now()
        owner = User.objects.create(pk=a["owner"], username=f'ref{a["owner"]}', email=f'ref{a["owner"]}@example.org')
        app = Application.objects.create(pk=a["id"], owner=owner, state=a["state"], version=a["version"], receipt=a["receipt"],
                                         data=a["data"], files=a["files"], history=a["history"], project_key="key", created=now,
                                         updated=now)
        row = Archive.objects.create(app=app, state="exporting", receipt=a["receipt"], decision=a["state"], decided_at=case["decided_at"],
                                     due_at=case["decided_at"], retention_until=case["retention_until"], gen=case["gen"],
                                     hwpx_only=bool(case["hwpx_only"]), lock_owner="a" * 32, lock_until=archive.now_ts() + 600)
        return app, row

    def test_bundle_matches_php(self):
        cases, ref = load()
        self.assertEqual(len(cases), 3)
        compared = 0
        for case in cases:
            expected = ref["cases"][case["name"]]
            app, row = self.make(case)
            with mock.patch("applications.archive.documents.document", side_effect=self.fake_document):
                archive.export(row, app, EXPORTED_AT)
            name = archive.bundle_name(row)
            folder = os.path.join(self.private, "outbox", name)
            self.assertEqual(name, expected["bundle"])
            self.assertEqual(sorted(os.listdir(folder)), sorted(expected["names"]))
            for item, digest in expected["binary"].items():  # 문서와 첨부(같은 글자를 넣었으므로 해시가 같아야 한다)
                with open(os.path.join(folder, item), "rb") as fh:
                    self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), digest, item)
                compared += 1
            texts = {}
            for item in ("data.json", "history.json", "audit.json", "SHA256SUMS"):
                with open(os.path.join(folder, item), encoding="utf-8") as fh:
                    texts[item] = fh.read()
            for item in ("data.json", "history.json"):
                self.assertEqual(json.loads(texts[item]), json.loads(expected["text"][item]), item)
                # 글자까지 같다(4칸 들여쓰기, 한글 그대로, 빗금 앞 역빗금)
                self.assertEqual(texts[item], expected["text"][item], item)
                compared += 2
            mine, theirs = json.loads(texts["audit.json"]), json.loads(expected["text"]["audit.json"])
            for key in theirs:
                if key in CORRECTED:
                    continue
                self.assertEqual(mine[key], theirs[key], key)
                compared += 1
            self.assertEqual(set(mine) - set(theirs), set(ADDED))
            self.assertEqual(set(theirs) - set(mine), {"web_only_fields"})
            # 바로잡은 항목: PHP는 data 전체를 한 번 더 넣고, 넣지 않은 첨부도 구별 없이 clean으로 적는다
            self.assertEqual(theirs["web_only_fields"], json.loads(expected["text"]["data.json"]))
            self.assertEqual(theirs["plugin_version"], "0.6.0-archive1")
            # 보관소 쪽 기한: PHP는 결과 + 1년(사례에 적힌 값), 새 사이트는 내보낸 시각 + 3년(P007)
            self.assertEqual(theirs["retention_until"], case["retention_until"])
            self.assertEqual(mine["retention_until"], archive.add_months(EXPORTED_AT, 36))
            self.assertEqual((mine["decided_at"], mine["decision"], mine["state"]), (case["decided_at"], case["app"]["state"],
                                                                                 case["app"]["state"]))
            compared += 3
            self.assertEqual([(f["type"], f["name"], f["sha256"]) for f in mine["files"]],
                             [(f["type"], f["name"], f["sha256"]) for f in theirs["files"]])
            self.assertEqual({f["scan"] for f in theirs["files"]}, {"clean"})
            included = sorted(f["file"] for f in mine["files"] if f["included"])
            self.assertEqual(included, sorted(n for n in expected["names"] if n.split(".")[0] in archive.ATTACH_TYPES))
            # SHA256SUMS: 같은 파일 이름·같은 순서, 「해시␠␠이름」 줄. 문서·첨부 줄은 글자까지 같다
            mine_lines, their_lines = texts["SHA256SUMS"].splitlines(), expected["text"]["SHA256SUMS"].splitlines()
            self.assertEqual([line.split("  ")[1] for line in mine_lines], [line.split("  ")[1] for line in their_lines])
            for a, b in zip(mine_lines, their_lines):
                if a.split("  ")[1] in expected["binary"]:
                    self.assertEqual(a, b)
            self.assertEqual(texts["SHA256SUMS"].endswith("\n"), expected["text"]["SHA256SUMS"].endswith("\n"))
            row.refresh_from_db()
            self.assertEqual((row.state, row.version), (expected["row"]["state"], expected["row"]["version"]))
            self.assertEqual(set(row.file_sha256), set(expected["row"]["file_sha256"]))
        self.assertGreater(compared, 60)

    def acks(self, row):
        good = {"bundle_sha256": row.bundle_sha256, "file_sha256": dict(row.file_sha256),
                "k8_path": archive.decision_year(row) + "\\" + row.receipt, "verified_at": 1700000000}
        missing = dict(good["file_sha256"])
        missing.pop("data.json")
        return {"good": good, "wrong_bundle": {**good, "bundle_sha256": "0" * 64}, "missing_file": {**good, "file_sha256": missing},
                "extra_file": {**good, "file_sha256": {**good["file_sha256"], "more.bin": "0" * 64}},
                "wrong_hash": {**good, "file_sha256": {**good["file_sha256"], "data.json": "0" * 64}},
                "wrong_year": {**good, "k8_path": "1999\\" + row.receipt}, "slash_path": {**good, "k8_path": good["k8_path"].replace("\\", "/")},
                "verified_string": {**good, "verified_at": "1700000000"}, "verified_float": {**good, "verified_at": 1.5},
                "verified_true": {**good, "verified_at": True}, "no_verified": {k: v for k, v in good.items() if k != "verified_at"},
                "bundle_number": {**good, "bundle_sha256": 5}, "files_not_a_map": {**good, "file_sha256": "x"},
                "not_an_object": "ack", "null": None}

    def test_ack_verdicts_marker_and_purge_match_php(self):
        cases, ref = load()
        for case in cases:
            expected = ref["cases"][case["name"]]
            app, row = self.make(case)
            with mock.patch("applications.archive.documents.document", side_effect=self.fake_document):
                archive.export(row, app, EXPORTED_AT)
            row.refresh_from_db()
            verdicts = {name: archive.ack_valid(row, ack) for name, ack in self.acks(row).items()}
            self.assertEqual(verdicts, expected["acks"], case["name"])
            self.assertEqual(len(verdicts), 15)
            # 보관 경로의 연도는 서울 달력이다(첫 사례는 UTC로는 전해 12월 31일)
            self.assertEqual(archive.decision_year(row), json.loads(expected["text"]["audit.json"])["decision_year"])
            # 삭제: 수신 확인 → 지움. 표식 파일은 묶음 해시만 다르다(묶음에 든 audit.json이 다르므로)
            sent = mailer.enqueue(Mail.STATUS, user=app.owner, subject="안내", body="본문", application=app, version=app.version,
                                  dedupe=f"status:{app.pk}:{app.version}")
            Mail.objects.filter(pk=sent.pk).update(status=Mail.SENT)  # 처리 상태 안내는 보낸 것으로(PHP 쪽도 같다)
            Archive.objects.filter(pk=row.pk).update(state="verified", lock_owner="b" * 32)
            row.refresh_from_db()
            archive.purge(row, case["purged_at"])
            with open(os.path.join(self.private, "outbox-ack", archive.bundle_name(row) + ".purged"), encoding="utf-8") as fh:
                marker = json.load(fh)
            self.assertEqual(list(marker), list(expected["marker"]))
            for key in ("receipt", "gen", "version", "purged_at"):
                self.assertEqual(marker[key], expected["marker"][key], key)
            self.assertEqual(marker["bundle_sha256"], row.bundle_sha256)
            left = Application.objects.get(pk=app.pk)
            theirs = expected["purged"]
            self.assertEqual(Archive.objects.get(pk=app.pk).state, theirs["state"])
            self.assertEqual((left.data, left.files, left.state, left.version, left.receipt),
                             (theirs["data"], theirs["files"], theirs["app_state"], theirs["version"], theirs["receipt"]))
            self.assertEqual(left.history, theirs["history"])
            # 소유자 연결은 PHP처럼 남긴다(P007-4. M5는 지웠다). 과제 키만 일부러 다르다: PHP는 남겼고 여기서는 지운다(C 11-12)
            self.assertEqual((theirs["owner"], theirs["project_key"]), (case["app"]["owner"], "key"))
            self.assertEqual((left.owner_id, left.project_key), (case["app"]["owner"], ""))

    def test_labels_next_states_and_messages_match_php(self):
        _cases, ref = load()
        for state, text in ref["labels"].items():
            self.assertEqual(archive.label(state), text, state)
        table = {k: v for k, v in ref["next"].items() if k != "needs_admin"}
        self.assertEqual(archive.NEXT, table)
        self.assertEqual(ref["next"]["needs_admin"], ["verified"])  # 담당자 확인 필요는 돌아갈 상태 하나만
        self.assertEqual(archive.MSG_RETRY, ref["messages"]["retry"])
        with self.assertRaises(Refused):
            archive.retry(999)

    def test_reference_was_made_from_the_same_cases(self):
        cases, ref = load()
        self.assertEqual(sorted(c["name"] for c in cases), sorted(ref["cases"]))
        self.assertEqual(datetime.fromtimestamp(cases[0]["decided_at"], archive.KST).strftime("%Y-%m-%d %H"), "2026-01-01 00")
        for case in cases:
            for entry in case["app"]["files"]:
                self.assertEqual(entry["sha256"], hashlib.sha256(b"UPLOAD-" + entry["token"].encode()).hexdigest())
                self.assertTrue(uploads.TOKEN.match(entry["token"]))
