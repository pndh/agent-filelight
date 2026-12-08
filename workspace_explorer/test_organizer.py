import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import unittest

from workspace_files import git
from organize import build


def log(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")


class OrganizerTests(unittest.TestCase):
    def test_evidence_scopes_and_protects_local_and_external_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            root, external = home / "repo", home / "agent-outputs"
            root.mkdir()
            external.mkdir()
            git(root, "init", "-q")
            (root / ".gitignore").write_text("out/\n")
            (root / "README.md").write_text("[Result](out/result.json)\n[Missing](lost.md)\n")
            git(root, "add", ".")
            (root / "out").mkdir()
            (root / "out/result.json").write_text("{}")
            (root / "unused.json").write_text("{}")
            (root / "old.md").write_text("Old scratch work")
            past = time.time() - 60 * 86400
            os.utime(root / "old.md", (past, past))
            for name in ("codex.pdf", "claude.pdf", "t3.pdf", "other.pdf", "unapproved.pem"):
                (external / name).write_text(name)
            codex = home / ".codex/sessions"
            for name, cwd, target in (("matched", root, "codex.pdf"), ("other", home, "other.pdf")):
                log(codex / f"{name}.jsonl", [
                    {"type": "session_meta", "payload": {"cwd": str(cwd)}},
                    {"type": "event_msg", "payload": {"type": "patch_apply_end", "success": True,
                                                     "changes": {str(external / target): {}}}},
                ])
            slug = re.sub(r"[^A-Za-z0-9-]", "-", str(root))
            log(home / ".claude/projects" / slug / "session.jsonl", [
                {"type": "assistant", "cwd": str(root), "message": {"content": [
                    {"type": "tool_use", "id": "x", "name": "Write", "input": {"file_path": str(external / "claude.pdf")}},
                    {"type": "tool_use", "id": "bad", "name": "Write", "input": {"file_path": str(external / "other.pdf")}},
                ]}},
                {"type": "user", "cwd": str(root), "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "x"},
                    {"type": "tool_result", "tool_use_id": "bad", "is_error": True},
                ]}},
            ])
            db = home / ".t3/userdata/statev2.sqlite"
            db.parent.mkdir(parents=True)
            with sqlite3.connect(db) as connection:
                connection.executescript("""
                    create table projection_projects(project_id, workspace_root);
                    create table projection_threads(project_id, thread_id, worktree_path, deleted_at, updated_at);
                    create table orchestration_v2_projection_turn_items(thread_id, type, status, ordinal, turn_item_id, payload_json);
                """)
                connection.execute("insert into projection_projects values (?,?)", ("project", str(root)))
                connection.execute("insert into projection_threads values ('project','thread',null,null,1)")
                connection.execute("insert into orchestration_v2_projection_turn_items values ('thread','file_change','completed',1,'item',?)",
                                   (json.dumps({"fileName": str(external / "t3.pdf")}),))
            graph = build(root, {external: "T3 Code"}, home, 30, True)
            rows = {row["name"]: row for row in graph["rows"]}
            self.assertEqual(graph["history"], {"Codex": 1, "Claude": 1, "T3 Code": 1})
            self.assertEqual(rows["result.json"]["location"], "Git-ignored")
            self.assertEqual(rows["result.json"]["evidence"][0]["locator"], "README.md:1")
            self.assertTrue(rows["unused.json"]["review"])
            self.assertTrue(rows["old.md"]["review"])
            self.assertEqual(rows["lost.md"]["type"], "Missing")
            self.assertNotIn("unapproved.pem", rows)
            for name, source in (("codex.pdf", "Codex"), ("claude.pdf", "Claude"), ("t3.pdf", "T3 Code")):
                self.assertEqual(rows[name]["evidence"][0]["source"], source)
                self.assertFalse(rows[name]["review"])
            self.assertEqual(len(rows["other.pdf"]["evidence"]), 1)
