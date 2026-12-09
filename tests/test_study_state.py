import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/study_state.py"


def png(red):
    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, red, 0, 0]))) + chunk(b"IEND", b""))


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="exam-test-", dir=Path(__file__).parent)
        self.base = Path(self.tmp.name)
        self.root = self.base / "课程 甲"
        self.photos = self.base / "原始 照片"
        self.photos.mkdir()
        (self.photos / "a.png").write_bytes(png(1))
        (self.photos / "copy-a.png").write_bytes(png(1))
        (self.photos / "b.png").write_bytes(png(2))
        (self.photos / "ignore.txt").write_text("not a photo")
        self.call("init", "--course", "高等数学")
        self.call("ingest", str(self.photos))
        self.identity = self.lib()["workspace_id"]
        self.sid = next(sid for sid, s in self.lib()["sources"].items() if any(Path(x).name == "a.png" for x in s["aliases"]))

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, command, *args, code=0, root=None):
        result = subprocess.run([sys.executable, str(SCRIPT), command, str(root or self.root), *map(str, args)], text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout if code in (0, 2) else result.stderr)

    def lib(self):
        return json.loads((self.root / "library.json").read_text())

    def progress(self):
        return json.loads((self.root / "progress.json").read_text())

    def patch(self, patch, kind="apply", code=0, expected=None):
        patch = {"workspace_id": self.identity, **patch}
        path = self.base / "patch.json"
        path.write_text(json.dumps(patch, ensure_ascii=False))
        revision = self.lib()["revision"] if kind == "apply" else self.progress()["revision"]
        return self.call(kind, "--input", path, "--expect-revision", revision if expected is None else expected, code=code)

    def prepare_question(self):
        self.patch({"questions": {"Q001": {
            "statement": "解方程 x² = 4。", "extraction_status": "confirmed", "type_ids": ["T001"],
            "source_refs": [{"source_id": self.sid, "locator": "上半部第1题"}],
            "solution": {"based_on_content_revision": 1, "status": "checked", "text": "x=2 或 x=-2",
                         "checks": [{"method": "代回和因式分解", "outcome": "pass", "evidence": "两候选均满足；二次因式分解覆盖所有实根"}]} }},
            "topics": {"T001": {"label": "平方型方程", "status": "ready", "card": "先整理为零，再因式分解，最后代回。",
                                   "question_dependencies": [{"question_id": "Q001", "question_revision": 1}], "prerequisites": []}},
            "sources": {self.sid: {"status": "complete", "coverage_note": "只有第1题，已检查四周无截断"}}})

    def cursor(self):
        return {"topic_id": "T001", "question_id": "Q001", "question_revision": 1,
                "objective": "独立解方程", "step": "第2步因式分解", "next_action": "让学生补出两个因式"}

    def evidence(self, **changes):
        return {"question_id": "Q001", "question_revision": 1, "hints": 0, "answer_seen": False,
                "result": "correct", "kind": "parameter", "method_hidden": False,
                "session_id": "session-1", "at": "2026-12-09T10:00:00Z", "observation": "学生独立写出两个根并代回", **changes}

    def test_exact_duplicates_and_no_false_ocr(self):
        lib = self.lib()
        self.assertEqual(len(lib["sources"]), 2)
        self.assertEqual(len(lib["sources"][self.sid]["aliases"]), 2)
        self.assertEqual(set(s["status"] for s in lib["sources"].values()), {"pending"})
        self.assertEqual(self.call("status")["questions"], 0)
        self.assertEqual(len(self.call("next", "--limit", 1)["sources"]), 1)

    def test_new_batch_keeps_old_ids_and_progress(self):
        self.prepare_question()
        self.patch({"mode": "learning", "current": self.cursor()}, kind="checkpoint")
        before = self.progress()
        (self.photos / "c.png").write_bytes(png(3))
        self.call("ingest", self.photos)
        self.assertEqual(len(self.lib()["sources"]), 3)
        self.assertIn(self.sid, self.lib()["sources"])
        self.assertEqual(self.progress(), before)

    def test_reimport_idempotent(self):
        previous = self.lib()
        self.call("ingest", self.photos)
        self.assertEqual(previous, self.lib())

    def test_init_refuses_overwrite(self):
        before = self.progress()
        self.call("init", "--course", "其他课", code=1)
        self.assertEqual(before, self.progress())

    def test_workspace_reimport_rejected(self):
        self.call("ingest", self.root, code=1)

    def test_checked_solution_without_checks_rejected_atomically(self):
        self.prepare_question()
        old = self.lib()
        self.patch({"questions": {"Q001": {"solution": {"status": "checked", "text": "x=2", "based_on_content_revision": 1, "checks": []}}}}, code=1)
        self.assertEqual(old, self.lib())

    def test_failed_check_cannot_be_labelled_checked(self):
        self.prepare_question()
        self.patch({"questions": {"Q001": {"solution": {"status": "checked", "text": "x=2", "based_on_content_revision": 1,
            "checks": [{"method": "代回", "outcome": "fail", "evidence": "矛盾"}]}}}}, code=1)

    def test_bad_reference_and_coverage_rejected(self):
        self.patch({"sources": {self.sid: {"status": "complete", "coverage_note": "看完了"}}}, code=1)
        self.patch({"questions": {"Q999": {"statement": "题目", "source_refs": [{"source_id": "missing", "locator": "top"}]}}}, code=1)

    def test_revision_guard_and_course_isolation(self):
        self.patch({"scope": {"coverage": "provisional"}}, expected=0, code=1)
        self.patch({"workspace_id": "another-course", "last_action": "覆盖"}, kind="checkpoint", code=1)

    def test_nested_questions_restore_exact_main_cursor(self):
        self.prepare_question()
        current = self.cursor()
        first = {"id": "B1", "question": "移项为什么变号？", "next_action": "让学生两边减4",
                 "return_to": {"kind": "main", "cursor": current}}
        second = {"id": "B2", "question": "等式是什么意思？", "next_action": "用天平解释",
                  "return_to": {"kind": "branch", "branch_id": "B1", "step": "解释两边同时减4"}}
        self.patch({"mode": "learning", "current": current, "branches": [first, second]}, kind="checkpoint")
        # Each CLI invocation is a fresh process, exercising persisted recovery.
        self.assertEqual(self.call("status")["branches"][-1]["id"], "B2")
        self.patch({"branches": [first]}, kind="checkpoint")
        self.assertEqual(self.call("status")["branches"][-1]["id"], "B1")
        self.patch({"branches": []}, kind="checkpoint")
        restored = self.call("status")
        self.assertEqual(restored["current"], current)
        self.assertEqual(restored["current"]["step"], "第2步因式分解")

    def test_open_branch_prevents_silent_main_advance(self):
        self.prepare_question()
        current = self.cursor()
        branch = {"id": "B1", "question": "为什么？", "next_action": "解释", "return_to": {"kind": "main", "cursor": current}}
        self.patch({"mode": "learning", "current": current, "branches": [branch]}, kind="checkpoint")
        advanced = {**current, "step": "下一题"}
        self.patch({"current": advanced}, kind="checkpoint", code=1)

    def test_bad_nested_return_rejected(self):
        self.prepare_question()
        current = self.cursor()
        branch = {"id": "B1", "question": "为什么？", "next_action": "解释", "return_to": {"kind": "branch", "branch_id": "missing", "step": "错误"}}
        self.patch({"mode": "learning", "current": current, "branches": [branch]}, kind="checkpoint", code=1)

    def test_cannot_master_by_saying_understood(self):
        self.prepare_question()
        self.patch({"mastery": {"T001": {"level": "L4", "evidence": []}}}, kind="checkpoint", code=1)
        self.patch({"mastery": {"T001": {"level": "L2", "evidence": [self.evidence(hints=1)]}}}, kind="checkpoint", code=1)
        self.patch({"mastery": {"T001": {"level": "L2", "evidence": [self.evidence(answer_seen=True)]}}}, kind="checkpoint", code=1)

    def test_mastery_evidence_and_delayed_review(self):
        self.prepare_question()
        self.patch({"mastery": {"T001": {"level": "L2", "evidence": [self.evidence()]}}}, kind="checkpoint")
        earlier = self.evidence(kind="mixed", method_hidden=True)
        later = self.evidence(kind="mixed", method_hidden=True, session_id="session-2", at="2026-12-10T10:00:00Z", delayed=True, delay_note="次日回测")
        self.patch({"mastery": {"T001": {"level": "L4", "evidence": [earlier, later]}}}, kind="checkpoint")
        self.assertEqual(self.progress()["mastery"]["T001"]["level"], "L4")

    def test_new_session_name_alone_is_not_retention(self):
        self.prepare_question()
        evidence = [self.evidence(kind="mixed", method_hidden=True), self.evidence(kind="mixed", method_hidden=True, session_id="session-2")]
        self.patch({"mastery": {"T001": {"level": "L4", "evidence": evidence}}}, kind="checkpoint", code=1)

    def test_correction_marks_all_dependencies_stale(self):
        self.prepare_question()
        self.patch({"mode": "learning", "current": self.cursor(), "mastery": {"T001": {"level": "L2", "evidence": [self.evidence()]}}}, kind="checkpoint")
        self.patch({"questions": {"Q002": {"origin": "generated", "statement": "解x²=9", "parent_question_ids": ["Q001"], "parent_question_revisions": {"Q001": 1}}}})
        self.patch({"questions": {"Q001": {"statement": "解方程 x² = 16。"}}})
        status = self.call("audit", code=2)
        self.assertEqual(set(status["warnings"]), {"stale_solution:Q001", "stale_card:T001:Q001", "stale_cursor:Q001", "stale_evidence:T001:Q001", "stale_generated:Q002:Q001"})
        self.assertEqual(self.lib()["questions"]["Q001"]["content_revision"], 2)
        self.assertEqual(self.lib()["questions"]["Q001"]["extraction_status"], "needs_confirmation")
        self.assertTrue(status["current_mastery"]["needs_review"])

    def test_backup_and_corruption_do_not_reset(self):
        self.prepare_question()
        self.patch({"last_action": "saved"}, kind="checkpoint")
        self.assertEqual(json.loads((self.root / "progress.json.bak").read_text())["revision"], 0)
        (self.root / "progress.json").write_text("{broken")
        response = self.call("status", code=1)
        self.assertIn("do not silently reset", response["error"])
        self.assertEqual((self.root / "progress.json").read_text(), "{broken")

    def test_moving_workspace_preserves_sources(self):
        target = self.base / "移到别处"
        shutil.copytree(self.root, target)
        shutil.rmtree(self.photos)
        status = self.call("audit", root=target)
        self.assertEqual(status["warnings"], [])
        candidate = self.call("next", root=target)["sources"][0]
        self.assertTrue(Path(candidate["absolute_path"]).is_file())

    def test_changed_source_is_not_silently_overwritten(self):
        stored = self.root / self.lib()["sources"][self.sid]["path"]
        stored.write_bytes(png(200))
        response = self.call("ingest", self.photos, code=1)
        self.assertIn("Stored source changed", response["error"])
        self.assertEqual(stored.read_bytes(), png(200))

    def test_many_files_can_be_processed_in_small_batches(self):
        for value in range(3, 103):
            (self.photos / f"{value:03}.png").write_bytes(png(value))
        self.call("ingest", self.photos)
        self.assertEqual(len(self.lib()["sources"]), 102)
        batch = self.call("next", "--limit", 5)
        self.assertEqual(batch["remaining_candidates"], 102)
        self.assertEqual(len(batch["sources"]), 5)
        for source in batch["sources"]:
            self.assertEqual(source["status"], "pending")

    def test_prerequisite_cycles_rejected(self):
        self.patch({"topics": {"T001": {"prerequisites": ["T002"]}, "T002": {"prerequisites": ["T001"]}}}, code=1)

    def test_source_path_cannot_escape_workspace(self):
        self.patch({"sources": {self.sid: {"path": "../outside.png"}}}, code=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
