#!/usr/bin/env python3
"""Portable single-agent exam-study state. Python standard library only; no OCR."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif",
              ".tiff", ".heic", ".heif", ".pdf"}
SOURCE_STATES = {"pending", "inspected", "partial", "complete", "blocked", "excluded"}
TABLES = {"sources", "questions", "topics", "papers"}
CONTENT_FIELDS = {"statement", "source_refs", "assets", "subquestions", "origin", "parent_question_ids", "parent_question_revisions"}
PROGRESS_KEYS = {"mode", "current", "branches", "route", "mastery", "review_queue",
                 "parked", "session_id", "last_action"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read {path}: {exc}. If present, inspect {path}.bak; do not silently reset.") from exc


def atomic_write(path, data, backup=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if backup and path.exists():
        # Preserve the previous complete JSON before replacing the live file.
        atomic_write(Path(str(path) + ".bak"), read_json(path), backup=False)
    handle, temp = tempfile.mkstemp(prefix=".exam-study-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def within(path, parent):
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def copy_source(path, target, full_hash):
    if target.exists():
        require(digest(target) == full_hash, f"Stored source changed: {target}; inspect and restore the original before retrying")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".source-", dir=target.parent)
    os.close(handle)
    try:
        shutil.copyfile(path, temp)
        require(digest(temp) == full_hash, f"Copied source hash mismatch: {path}")
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def natural_key(value):
    return tuple((0, int(x)) if x.isdigit() else (1, x.casefold())
                 for x in re.split(r"(\d+)", str(value or "")))


def ready(question):
    solution = question.get("solution", {})
    checks = solution.get("checks", [])
    return (question.get("extraction_status") == "confirmed"
            and solution.get("status") == "checked"
            and solution.get("based_on_content_revision") == question.get("content_revision")
            and bool(checks) and all(c.get("outcome") == "pass" for c in checks))


def validate_library(lib):
    require(lib.get("schema_version") == 1 and nonempty(lib.get("workspace_id")), "Invalid library identity")
    require(nonempty(lib.get("course")), "Course is required")
    for table in TABLES:
        require(isinstance(lib.get(table), dict), f"{table} must be an object keyed by IDs")
        for key, record in lib[table].items():
            require(isinstance(record, dict) and record.get("id") == key, f"Invalid {table} ID: {key}")
    for sid, source in lib["sources"].items():
        require(source.get("status") in SOURCE_STATES, f"Invalid source status: {sid}")
        if source.get("path"):
            path = Path(source["path"])
            require(not path.is_absolute() and ".." not in path.parts, f"Source path must stay inside the workspace: {sid}")
        if source["status"] in {"complete", "excluded", "blocked", "partial"}:
            require(nonempty(source.get("coverage_note")), f"{sid} needs a coverage_note")
        if source.get("paper_id"):
            require(source["paper_id"] in lib["papers"], f"Unknown paper for {sid}")
    for qid, question in lib["questions"].items():
        require(nonempty(question.get("statement")), f"{qid} needs a statement; record uncertainty explicitly")
        require(question.get("extraction_status") in {"draft", "confirmed", "needs_confirmation"}, f"Invalid extraction status: {qid}")
        require(question.get("visibility", "teaching") in {"teaching", "holdout"}, f"Invalid visibility: {qid}")
        refs = question.get("source_refs", [])
        require(isinstance(refs, list), f"{qid} source_refs must be a list")
        if question.get("origin") != "generated":
            require(bool(refs), f"{qid} needs original source references")
        else:
            require(bool(question.get("parent_question_ids")), f"Generated {qid} needs parent_question_ids")
            versions = question.get("parent_question_revisions", {})
            require(isinstance(versions, dict) and set(versions) == set(question["parent_question_ids"])
                    and all(isinstance(v, int) for v in versions.values()), f"Generated {qid} needs parent_question_revisions")
        for parent in question.get("parent_question_ids", []):
            require(parent in lib["questions"] and parent != qid, f"Unknown/self parent: {qid}/{parent}")
        for ref in refs:
            require(isinstance(ref, dict) and ref.get("source_id") in lib["sources"]
                    and nonempty(ref.get("locator")), f"Invalid source reference: {qid}")
        if question.get("paper_id"):
            require(question["paper_id"] in lib["papers"], f"Unknown paper: {qid}")
        for tid in question.get("type_ids", []):
            require(tid in lib["topics"], f"Unknown topic: {qid}/{tid}")
        solution = question.get("solution", {})
        require(isinstance(solution, dict), f"Invalid solution: {qid}")
        if solution:
            require(solution.get("status") in {"draft", "checked", "unresolved"}, f"Invalid solution status: {qid}")
            require(isinstance(solution.get("based_on_content_revision"), int), f"Missing solution version: {qid}")
        if solution.get("status") == "checked":
            checks = solution.get("checks", [])
            require(nonempty(solution.get("text")) and isinstance(checks, list) and bool(checks), f"Checked solution lacks evidence: {qid}")
            require(all(isinstance(c, dict) and nonempty(c.get("method")) and
                        c.get("outcome") == "pass" and nonempty(c.get("evidence")) for c in checks),
                    f"Checked solution has missing/failed/inconclusive checks: {qid}")
    for sid, source in lib["sources"].items():
        if source["status"] == "complete":
            require(any(any(r["source_id"] == sid for r in q.get("source_refs", []))
                        for q in lib["questions"].values()), f"Complete source has no extracted question: {sid}; use excluded for non-question material")
    for tid, topic in lib["topics"].items():
        require(topic.get("status", "draft") in {"draft", "ready"}, f"Invalid topic status: {tid}")
        for parent in topic.get("prerequisites", []):
            require(parent in lib["topics"] and parent != tid, f"Unknown/self prerequisite: {tid}/{parent}")
        for dep in topic.get("question_dependencies", []):
            require(dep.get("question_id") in lib["questions"] and isinstance(dep.get("question_revision"), int), f"Invalid question dependency: {tid}")
        if topic.get("status") == "ready":
            require(nonempty(topic.get("card")) and bool(topic.get("question_dependencies")), f"Ready topic needs card and versioned examples: {tid}")
    # Prerequisite cycles cannot be followed as a learning route.
    active, done = set(), set()

    def visit(tid):
        require(tid not in active, f"Prerequisite cycle at {tid}")
        if tid in done:
            return
        active.add(tid)
        for parent in lib["topics"][tid].get("prerequisites", []):
            visit(parent)
        active.remove(tid)
        done.add(tid)

    for tid in lib["topics"]:
        visit(tid)


def validate_cursor(cursor, lib):
    require(isinstance(cursor, dict), "Cursor must be an object")
    for field in ("objective", "step", "next_action"):
        require(nonempty(cursor.get(field)), f"Cursor needs {field}")
    if cursor.get("topic_id"):
        require(cursor["topic_id"] in lib["topics"], "Cursor refers to unknown topic")
    if cursor.get("question_id"):
        require(cursor["question_id"] in lib["questions"] and isinstance(cursor.get("question_revision"), int), "Cursor needs valid question and version")


def independent(evidence):
    return (evidence.get("result") == "correct" and evidence.get("hints") == 0
            and evidence.get("answer_seen") is False
            and evidence.get("kind") in {"parameter", "condition", "mixed", "recall"})


def validate_progress(progress, lib):
    require(progress.get("schema_version") == 1 and progress.get("workspace_id") == lib["workspace_id"], "Progress belongs to a different workspace")
    require(progress.get("mode") in {"intake", "learning", "review", "paused"}, "Invalid mode")
    current = progress.get("current")
    if current is not None:
        validate_cursor(current, lib)
    if progress["mode"] in {"learning", "review"}:
        require(current is not None, "Learning/review requires an exact current cursor")
    branches = progress.get("branches", [])
    require(isinstance(branches, list), "branches must be a stack/list")
    branch_ids = set()
    for index, branch in enumerate(branches):
        bid = branch.get("id")
        require(nonempty(bid) and bid not in branch_ids and nonempty(branch.get("question"))
                and nonempty(branch.get("next_action")), "Branch needs unique ID, question and next_action")
        branch_ids.add(bid)
        target = branch.get("return_to", {})
        if index == 0:
            require(current is not None and target.get("kind") == "main" and target.get("cursor") == current,
                    "First branch must preserve the exact current main cursor")
        else:
            require(target.get("kind") == "branch" and target.get("branch_id") == branches[index - 1]["id"]
                    and nonempty(target.get("step")), "Nested branch must return to the immediate parent step")
    require(isinstance(progress.get("mastery"), dict), "mastery must be an object")
    for tid, record in progress["mastery"].items():
        require(tid in lib["topics"], f"Unknown mastery topic: {tid}")
        level = record.get("level")
        require(level in {"L0", "L1", "L2", "L3", "L4"}, f"Invalid mastery level: {tid}")
        evidence = record.get("evidence", [])
        require(isinstance(evidence, list), f"Evidence must be a list: {tid}")
        for item in evidence:
            require(item.get("question_id") in lib["questions"] and isinstance(item.get("question_revision"), int), f"Evidence needs question/version: {tid}")
            require(isinstance(item.get("hints"), int) and item["hints"] >= 0
                    and isinstance(item.get("answer_seen"), bool)
                    and nonempty(item.get("session_id")) and nonempty(item.get("at"))
                    and nonempty(item.get("observation")), f"Evidence lacks actual observation/context: {tid}")
        if level != "L0":
            require(bool(evidence), f"{level} needs evidence: {tid}")
        successes = [e for e in evidence if independent(e)]
        if level in {"L2", "L3", "L4"}:
            require(bool(successes), f"{level} needs zero-hint unseen-answer success: {tid}")
        if level in {"L3", "L4"}:
            require(any(e.get("method_hidden") is True and e.get("kind") in {"condition", "mixed", "recall"}
                        for e in successes), f"{level} needs hidden-method evidence: {tid}")
        if level == "L4":
            mixed = [e for e in successes if e.get("kind") == "mixed" and e.get("method_hidden") is True]
            require(any(e.get("delayed") is True and nonempty(e.get("delay_note"))
                        and any(p.get("session_id") != e.get("session_id") and p.get("at") != e.get("at") for p in mixed)
                        for e in mixed), f"L4 needs mixed plus delayed evidence, not a new session label alone: {tid}")
    for item in progress.get("route", []):
        require(item.get("topic_id") in lib["topics"], "Route contains unknown topic")
    for item in progress.get("review_queue", []):
        require(item.get("topic_id") in lib["topics"] and nonempty(item.get("trigger"))
                and nonempty(item.get("task")), "Review item needs topic, trigger and task")


def load_workspace(root):
    lib = read_json(root / "library.json")
    progress = read_json(root / "progress.json")
    validate_library(lib)
    validate_progress(progress, lib)
    return lib, progress


def warnings(root, lib, progress):
    issues = []
    for sid, source in lib["sources"].items():
        if source.get("path") and not (root / source["path"]).is_file():
            issues.append(f"missing_source:{sid}")
    for qid, question in lib["questions"].items():
        solution = question.get("solution", {})
        if solution and solution.get("based_on_content_revision") != question.get("content_revision"):
            issues.append(f"stale_solution:{qid}")
        for parent, version in question.get("parent_question_revisions", {}).items():
            if lib["questions"][parent]["revision"] != version:
                issues.append(f"stale_generated:{qid}:{parent}")
    for tid, topic in lib["topics"].items():
        for dep in topic.get("question_dependencies", []):
            question = lib["questions"][dep["question_id"]]
            if dep["question_revision"] != question["revision"]:
                issues.append(f"stale_card:{tid}:{question['id']}")
            elif topic.get("status") == "ready" and not ready(question):
                issues.append(f"unready_example:{tid}:{question['id']}")
    cursors = [progress.get("current")]
    cursors += [x.get("current") for x in progress.get("parked", []) if isinstance(x, dict)]
    for cursor in cursors:
        if cursor and cursor.get("question_id") in lib["questions"]:
            if cursor.get("question_revision") != lib["questions"][cursor["question_id"]]["revision"]:
                issues.append(f"stale_cursor:{cursor['question_id']}")
    for tid, record in progress["mastery"].items():
        for evidence in record.get("evidence", []):
            if evidence["question_revision"] != lib["questions"][evidence["question_id"]]["revision"]:
                issues.append(f"stale_evidence:{tid}:{evidence['question_id']}")
    return sorted(set(issues))


def init_workspace(root, course):
    require(nonempty(course), "Course cannot be empty")
    require(not (root / "library.json").exists() and not (root / "progress.json").exists(), "Workspace already exists or initialization is incomplete; inspect existing files instead of overwriting")
    root.mkdir(parents=True, exist_ok=True)
    identity = str(uuid4())
    lib = {"schema_version": 1, "workspace_id": identity, "course": course, "revision": 0,
           "scope": {"deadline": None, "priorities": [], "coverage": "provisional"},
           **{table: {} for table in sorted(TABLES)}}
    progress = {"schema_version": 1, "workspace_id": identity, "revision": 0,
                "session_id": "session-1", "mode": "intake", "current": None,
                "branches": [], "route": [], "mastery": {}, "review_queue": [],
                "parked": [], "last_action": "已建立课程工作目录，等待材料", "updated_at": now()}
    atomic_write(root / "library.json", lib)
    atomic_write(root / "progress.json", progress)
    return {"workspace_id": identity, "course": course, "directory": str(root)}


def ingest(root, lib, inputs):
    files = []
    for entry in inputs:
        path = Path(entry).expanduser().resolve()
        require(path.exists(), f"Input not found: {path}")
        if path.is_dir():
            require(not within(root, path) and not within(path, root), "Use an external source folder; importing the workspace recursively would re-import its own copies")
            files.extend(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSIONS)
        else:
            require(path.suffix.lower() in EXTENSIONS, f"Unsupported input extension: {path.suffix}")
            files.append(path)
    added, aliases = [], 0
    (root / "materials").mkdir(exist_ok=True)
    for path in sorted(set(files)):
        full_hash = digest(path)
        sid = "S-" + full_hash[:20]
        if sid in lib["sources"]:
            source = lib["sources"][sid]
            require(source.get("sha256") == full_hash, f"Source ID collision: {sid}")
            if str(path) not in source.get("aliases", []):
                source.setdefault("aliases", []).append(str(path))
                aliases += 1
            target = root / source["path"]
            copy_source(path, target, full_hash)
            continue
        relative = Path("materials") / (sid + path.suffix.lower())
        target = root / relative
        copy_source(path, target, full_hash)
        lib["sources"][sid] = {"id": sid, "sha256": full_hash, "path": relative.as_posix(),
                               "aliases": [str(path)], "status": "pending", "paper_id": None,
                               "page_label": None, "visible_numbers": [], "issues": [], "coverage_note": ""}
        added.append(sid)
    if added or aliases:
        lib["revision"] += 1
        validate_library(lib)
        atomic_write(root / "library.json", lib)
    return {"new_sources": added, "new_aliases": aliases, "unique_sources": len(lib["sources"]),
            "library_revision": lib["revision"], "note": "Files copied/indexed only; no image was read or OCR performed."}


def apply_library(root, lib, progress, patch, expected):
    require(expected == lib["revision"], "Library revision changed; reload before applying")
    require(isinstance(patch, dict) and patch.get("workspace_id") == lib["workspace_id"], "Patch belongs to another workspace")
    require(not (set(patch) - TABLES - {"workspace_id", "scope"}), "Unknown library patch field")
    updated = copy.deepcopy(lib)
    for table in sorted(TABLES):
        values = patch.get(table, {})
        require(isinstance(values, dict), f"Patch {table} must be keyed by IDs")
        for key, values_for_record in values.items():
            require(isinstance(values_for_record, dict), f"Record patch must be an object: {key}")
            require(not ({"id", "revision", "content_revision"} & set(values_for_record)), f"IDs/revisions are managed automatically: {key}")
            old = updated[table].get(key, {})
            defaults = {}
            if table == "sources":
                defaults = {"status": "pending", "issues": [], "coverage_note": ""}
            if table == "questions":
                defaults = {"origin": "past_paper", "visibility": "teaching", "extraction_status": "draft",
                            "source_refs": [], "knowledge_tags": [], "method_tags": [], "type_ids": [], "issues": []}
            new = {**defaults, **old, **values_for_record, "id": key}
            if new == old:
                continue
            new["revision"] = old.get("revision", 0) + 1
            if table == "questions":
                changed = bool(old) and any(old.get(k) != new.get(k) for k in CONTENT_FIELDS)
                new["content_revision"] = old.get("content_revision", 0) + (1 if not old or changed else 0)
                if changed and "extraction_status" not in values_for_record:
                    new["extraction_status"] = "needs_confirmation"
            updated[table][key] = new
    if "scope" in patch:
        require(isinstance(patch["scope"], dict), "scope must be an object")
        updated["scope"].update(patch["scope"])
    validate_library(updated)
    validate_progress(progress, updated)
    updated["revision"] += 1
    atomic_write(root / "library.json", updated)
    return {"library_revision": updated["revision"], "warnings": warnings(root, updated, progress)}


def checkpoint(root, lib, progress, patch, expected):
    require(expected == progress["revision"], "Progress revision changed; reload before saving")
    require(isinstance(patch, dict) and patch.get("workspace_id") == lib["workspace_id"], "Checkpoint belongs to another workspace")
    require(not (set(patch) - PROGRESS_KEYS - {"workspace_id"}), "Unknown checkpoint field")
    result = copy.deepcopy(progress)
    for key in PROGRESS_KEYS & set(patch):
        if key == "mastery":
            require(isinstance(patch[key], dict), "mastery must be an object")
            result[key].update(patch[key])
        else:
            result[key] = patch[key]
    result["revision"] += 1
    result["updated_at"] = now()
    validate_progress(result, lib)
    atomic_write(root / "progress.json", result)
    return {"progress_revision": result["revision"], "current": result["current"],
            "active_branch": result["branches"][-1] if result["branches"] else None,
            "warnings": warnings(root, lib, result)}


def status(root, lib, progress):
    tid = (progress.get("current") or {}).get("topic_id")
    issues = warnings(root, lib, progress)
    mastery = copy.deepcopy(progress["mastery"].get(tid))
    if mastery:
        mastery["evidence_total"] = len(mastery.get("evidence", []))
        mastery["evidence"] = mastery.get("evidence", [])[-5:]
        mastery["needs_review"] = any(w.startswith(f"stale_evidence:{tid}:") for w in issues)
    return {"workspace_id": lib["workspace_id"], "course": lib["course"],
            "library_revision": lib["revision"], "progress_revision": progress["revision"],
            "scope": lib["scope"], "source_counts": dict(Counter(s["status"] for s in lib["sources"].values())),
            "questions": len(lib["questions"]), "ready_teaching_questions": sum(ready(q) and q.get("visibility") != "holdout" for q in lib["questions"].values()),
            "mode": progress["mode"], "session_id": progress["session_id"], "current": progress["current"],
            "branches": progress["branches"], "current_mastery": mastery,
            "review_queue_preview": progress["review_queue"][:8], "review_queue_total": len(progress["review_queue"]),
            "last_action": progress["last_action"], "warnings": issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    init = subs.add_parser("init", help="Create a new, separate course workspace")
    init.add_argument("directory")
    init.add_argument("--course", required=True)
    imp = subs.add_parser("ingest", help="Copy/index images and PDFs; does not read their content")
    imp.add_argument("directory")
    imp.add_argument("inputs", nargs="+")
    for name in ("status", "audit"):
        subs.add_parser(name).add_argument("directory")
    nxt = subs.add_parser("next", help="List candidate source paths; keep linked pages together")
    nxt.add_argument("directory")
    nxt.add_argument("--phase", choices=["inspect", "extract"], default="inspect")
    nxt.add_argument("--limit", type=int, default=8)
    show = subs.add_parser("show", help="Read one record without loading the entire library into context")
    show.add_argument("directory")
    show.add_argument("section", choices=sorted(TABLES | {"scope", "progress"}))
    show.add_argument("--id")
    for name in ("apply", "checkpoint"):
        command = subs.add_parser(name)
        command.add_argument("directory")
        command.add_argument("--input", required=True)
        command.add_argument("--expect-revision", required=True, type=int)
    args = parser.parse_args()
    root = Path(args.directory).expanduser().resolve()
    if args.command == "init":
        result = init_workspace(root, args.course)
    else:
        lib, progress = load_workspace(root)
        if args.command == "ingest":
            result = ingest(root, lib, args.inputs)
        elif args.command == "apply":
            result = apply_library(root, lib, progress, read_json(args.input), args.expect_revision)
        elif args.command == "checkpoint":
            result = checkpoint(root, lib, progress, read_json(args.input), args.expect_revision)
        elif args.command in {"status", "audit"}:
            result = status(root, lib, progress)
        elif args.command == "show":
            result = progress if args.section == "progress" else lib[args.section]
            if args.id:
                require(isinstance(result, dict) and args.id in result, "Record not found")
                result = result[args.id]
        else:
            require(args.limit > 0, "limit must be positive")
            states = {"pending"} if args.phase == "inspect" else {"inspected", "partial"}
            candidates = [s for s in lib["sources"].values() if s["status"] in states]
            candidates.sort(key=lambda s: (str(s.get("paper_id") or ""), natural_key(s.get("page_label")), s["id"]))
            result = {"phase": args.phase, "remaining_candidates": len(candidates),
                      "sources": [{**s, "absolute_path": str(root / s["path"]) if s.get("path") else None}
                                  for s in candidates[:args.limit]],
                      "note": "Candidates only; manually include related pages before extracting cross-page questions."}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "audit" and result["warnings"]:
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
