#!/usr/bin/env python3
"""Build a local evidence-first organizer for one Git workspace."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import quote, unquote, urlsplit

from workspace_files import ARTIFACT_SUFFIXES, EXCLUDED_DIRS, SENSITIVE, git, git_status, safe_file

DOCS = {".md", ".mdx", ".rst"}
ARTIFACTS = ARTIFACT_SUFFIXES | {".jsonl", ".tsv", ".gif", ".webm", ".mp4", ".cast", ".patch", ".diff"}
SKIP = EXCLUDED_DIRS | {".pytest_cache", ".mypy_cache", ".ruff_cache", ".recording", ".git"}
MARKDOWN_LINK = re.compile(r"\[[^\]\n]*\]\(\s*(?:<([^>\n]+)>|([^\s)]+))")
CODE_PATH = re.compile(r"`((?:[./~][^ `\n]+|[\w.-]+(?:/[\w. -]+)+))`")
PATCH_PATH = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)
MAX_DOC = 256_000
MAX_HASH = 16 * 1024 * 1024
MAX_HISTORY = 1000


def candidate(path):
    return path.suffix.lower() in DOCS | ARTIFACTS or path.name in {"AGENTS.md", "CLAUDE.md"}


def file_at(root, path):
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        return None
    if any(part in SKIP for part in Path(relative).parts):
        return None
    return safe_file(root, relative)


def markdown_paths(text):
    for match in MARKDOWN_LINK.finditer(text):
        yield match.start(), match[1] or match[2]
    for match in CODE_PATH.finditer(text):
        yield match.start(), match[1]


def reference_path(raw, parent, home):
    raw = raw.strip()
    if not raw or raw.startswith(("#", "//")):
        return None
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc:
        return None
    value = unquote(parsed.path)
    if not value or "\x00" in value:
        return None
    if value.startswith("~/"):
        return Path(os.path.abspath(home / value[2:]))
    return Path(os.path.abspath(parent / value))


def json_records(path):
    if path.is_symlink():
        return
    try:
        with path.open("rb") as handle:
            for line_number, line in enumerate(handle, 1):
                if len(line) > 2_000_000:
                    continue
                try:
                    row = json.loads(line)
                except (UnicodeError, ValueError):
                    continue
                if isinstance(row, dict):
                    yield line_number, row
    except OSError:
        return


def codex_refs(path, root):
    records = json_records(path)
    _, meta = next(records, (0, {}))
    payload = meta.get("payload")
    if not isinstance(payload, dict) or payload.get("cwd") != str(root):
        return
    yield None, None, "matched session"
    pending = {}
    for line, row in records:
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = payload.get("type")
        if row.get("type") == "event_msg" and kind == "patch_apply_end" and payload.get("success") is True:
            changes = payload.get("changes")
            if isinstance(changes, dict):
                for path_hint in changes:
                    yield line, path_hint, "Completed edit"
        elif kind in ("custom_tool_call", "function_call") and payload.get("name") == "apply_patch":
            body = payload.get("input", payload.get("arguments", ""))
            call = payload.get("call_id")
            if isinstance(body, str) and isinstance(call, str):
                pending[call] = PATCH_PATH.findall(body)
        elif kind in ("custom_tool_call_output", "function_call_output"):
            call = payload.get("call_id")
            paths = pending.pop(call, []) if isinstance(call, str) else []
            output = payload.get("output")
            if isinstance(output, str) and "Success. Updated the following files" in output:
                for item in paths:
                    yield line, item, "Completed edit"
        elif kind == "message" and payload.get("role") == "assistant":
            for block in payload.get("content") or []:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    for _, raw in markdown_paths(block["text"]):
                        yield line, raw, "Mentioned in assistant output"


def claude_refs(path, root):
    pending = {}
    matched = False
    for line, row in json_records(path):
        if row.get("cwd") != str(root):
            continue
        if not matched:
            matched = True
            yield None, None, "matched session"
        message = row.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        for item in message["content"]:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            name = item.get("name")
            tool_id = item.get("id") if kind == "tool_use" else item.get("tool_use_id")
            if kind == "tool_use" and name in ("Write", "Edit", "MultiEdit", "Read"):
                args = item.get("input")
                file_path = args.get("file_path") if isinstance(args, dict) else None
                if isinstance(file_path, str) and isinstance(tool_id, str):
                    pending[tool_id] = (file_path, "Completed read" if name == "Read" else "Completed edit")
            elif kind == "tool_result" and isinstance(tool_id, str):
                found = pending.pop(tool_id, None)
                if found and not item.get("is_error"):
                    yield line, *found
            elif kind == "text" and row.get("type") == "assistant" and isinstance(item.get("text"), str):
                for _, raw in markdown_paths(item["text"]):
                    yield line, raw, "Mentioned in assistant output"


def t3_refs(database, root):
    if not database.is_file() or database.is_symlink():
        return [], 0
    with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=2) as connection:
        threads = connection.execute(
            """select t.thread_id, t.worktree_path from projection_threads t
               left join projection_projects p on t.project_id=p.project_id
               where t.deleted_at is null and (p.workspace_root=? or t.worktree_path=?)
               order by t.updated_at desc limit ?""",
            (str(root), str(root), MAX_HISTORY),
        ).fetchall()
        result = []
        for thread, worktree in threads:
            items = connection.execute(
                """select turn_item_id, payload_json from orchestration_v2_projection_turn_items
                   where thread_id=? and type='file_change' and status='completed'
                   order by ordinal desc limit 500""", (thread,),
            )
            for item, raw in items:
                payload = json.loads(raw)
                name = payload.get("fileName")
                if isinstance(name, str):
                    result.append((Path(worktree) if worktree else root, name, item))
        return result, len(threads)


def agent_roots(options, parser):
    roots = {}
    for value in options:
        label, sep, raw = value.partition("=")
        if not sep or label not in ("T3 Code", "Claude", "Codex") or not raw:
            parser.error('--agent-root expects "T3 Code=/path", "Claude=/path", or "Codex=/path"')
        path = Path(raw).expanduser()
        if path.is_symlink() or not path.is_dir():
            parser.error(f"Artifact root is not a regular directory: {path}")
        roots[path.resolve()] = label
    return roots


def build(root, roots, home, stale_days, use_history, include_ignored=False, ignored_under=()):
    tracked = {os.fsdecode(name) for name in git(root, "ls-files", "-z", "--cached").split(b"\0") if name}
    status = git_status(root)
    ignored = {
        os.fsdecode(name)
        for name in git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard").split(b"\0")
        if name
    }
    warnings = []
    evidence = defaultdict(list)
    missing = defaultdict(list)
    files = {}

    def add_file(path, scope, label=None):
        if not candidate(path) or not file_at(scope, path):
            return
        if path in files:
            if label and files[path]["agent"] is None:
                files[path]["agent"] = label
            return
        inside = path.is_relative_to(root)
        relative = path.relative_to(root if inside else scope).as_posix()
        files[path] = {
            "name": path.name,
            "path": relative if inside else f"{label} / {relative}",
            "url": "file://" + quote(os.fsencode(path), safe="/"),
            "location": ("Tracked" if relative in tracked else "Git-ignored" if relative in ignored else "Untracked") if inside else "Outside repo",
            "agent": label,
            "type": "Markdown" if path.suffix.lower() in DOCS else "Artifact",
            "changed": inside and relative in status,
            "size": path.stat().st_size,
        }

    considered = tracked | set(status)
    considered.update(
        name for name in ignored
        if include_ignored or Path(name).suffix.lower() in DOCS
        or any(Path(name).is_relative_to(folder) for folder in ignored_under)
    )
    for name in sorted(considered):
        add_file(root / name, root)
    for folder, agent in roots.items():
        for directory, children, names in os.walk(folder, followlinks=False):
            children[:] = sorted(d for d in children if d not in SKIP and not d.startswith("."))
            for name in sorted(names):
                add_file(Path(directory) / name, folder, agent)

    def record(path, source, locator, reason):
        fact = {"source": source, "locator": locator, "reason": reason}
        if fact not in evidence[path] and len(evidence[path]) < 12:
            evidence[path].append(fact)

    def resolve_location(path):
        scopes = [root, *(scope for scope in roots if scope != root)]
        return next((scope for scope in scopes if file_at(scope, path)), None)

    doc_paths = [path for path, info in files.items() if info["type"] == "Markdown"]
    for doc in doc_paths:
        with doc.open("rb") as stream:
            body = stream.read(MAX_DOC).decode("utf-8", errors="replace")
        for offset, raw in markdown_paths(body):
            path = reference_path(raw, doc.parent, home)
            if path is None or not candidate(path) or SENSITIVE.search(path.name):
                continue
            if not path.exists() and not raw.startswith(("./", "../")):
                root_candidate = reference_path(raw, root, home)
                if root_candidate and root_candidate.exists():
                    path = root_candidate
            line = body.count("\n", 0, offset) + 1
            locator = f"{files[doc]['path']}:{line}"
            scope = resolve_location(path)
            if scope is not None:
                add_file(path, scope, roots.get(scope))
                record(path, "Markdown", locator, "Referenced from a project document")
            elif path.is_relative_to(root) and not path.exists() and not any(part in SKIP for part in path.relative_to(root).parts):
                missing[path].append({"source": "Markdown", "locator": locator, "reason": "Referenced path was not found"})

    counts = {"Codex": 0, "Claude": 0, "T3 Code": 0}
    if use_history:
        for agent, folder, parser in (
            ("Codex", home / ".codex" / "sessions", codex_refs),
            ("Claude", home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", str(root)), claude_refs),
        ):
            for log in sorted(folder.rglob("*.jsonl"), reverse=True)[:MAX_HISTORY]:
                for line, raw, reason in parser(log, root):
                    if line is None:
                        counts[agent] += 1
                        continue
                    path = reference_path(raw, root, home)
                    scope = resolve_location(path) if path and candidate(path) else None
                    if scope is not None:
                        add_file(path, scope, roots.get(scope))
                        record(path, agent, f"{log.name}:{line}", reason)
        try:
            refs, counts["T3 Code"] = t3_refs(home / ".t3" / "userdata" / "statev2.sqlite", root)
            for cwd, raw, item in refs:
                path = reference_path(raw, cwd, home)
                scope = resolve_location(path) if path and candidate(path) else None
                if scope is not None:
                    add_file(path, scope, roots.get(scope))
                    record(path, "T3 Code", f"Timeline item {item}", "Completed file change")
        except (sqlite3.Error, ValueError):
            warnings.append("T3 Code history could not be read on this installation.")

    same = defaultdict(list)
    for path, item in files.items():
        if item["type"] == "Artifact" and 0 < item["size"] <= MAX_HASH:
            same[item["size"]].append(path)
    duplicates = {}
    for paths in same.values():
        if len(paths) < 2:
            continue
        hashes = defaultdict(list)
        for path in paths:
            with path.open("rb") as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(256 * 1024), b""):
                    digest.update(chunk)
                hashes[digest.hexdigest()].append(path)
        for identical in hashes.values():
            if len(identical) > 1:
                ordered = sorted(identical, key=lambda path: (
                    not bool(evidence[path]), files[path]["location"] != "Tracked", files[path]["path"],
                ))
                for path in ordered[1:]:
                    duplicates[path] = files[ordered[0]]["path"]

    result = []
    for path, item in files.items():
        if item["agent"]:
            record(path, item["agent"], item["path"], "Included from an explicitly selected artifact folder")
        age = max(0, int((time.time() - path.stat().st_mtime) // 86400))
        facts = evidence[path]
        protected = item["location"] == "Tracked" or any(fact["reason"] != "Included from an explicitly selected artifact folder" for fact in facts)
        flags = []
        if item["location"] != "Tracked" and path in duplicates and not protected:
            flags.append(f"Byte-identical to {duplicates[path]}")
        if item["location"] in ("Untracked", "Git-ignored") and not protected and age >= stale_days:
            flags.append(f"{age} days since modification, with no link found in the scanned sources")
        result.append({**item, "age": age, "evidence": facts, "review": flags})
    for path, facts in missing.items():
        result.append({
            "name": path.name, "path": path.relative_to(root).as_posix(), "type": "Missing",
            "location": "Missing", "agent": None, "size": 0, "age": None,
            "evidence": facts[:12], "review": [], "changed": False,
        })
    return {
        "project": root.name,
        "scannedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rows": sorted(result, key=lambda row: (row["type"] != "Markdown", row["path"].casefold())),
        "history": counts, "historyEnabled": use_history,
        "roots": Counter(roots.values()), "warnings": warnings,
        "staleDays": stale_days,
        "ignoredInventory": include_ignored,
        "ignoredUnder": [folder.as_posix() for folder in ignored_under],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--agent-root", action="append", default=[], metavar="AGENT=PATH")
    parser.add_argument("--no-history", action="store_true")
    parser.add_argument("--include-ignored", action="store_true", help="Include ignored artifacts even when no inspected source links them.")
    parser.add_argument("--ignored-under", type=Path, action="append", default=[], metavar="REPO_SUBDIR",
                        help="Include unlinked ignored artifacts only under this project-relative folder.")
    parser.add_argument("--stale-days", type=int, default=30)
    parser.add_argument("--html", required=True, type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.stale_days < 1:
        parser.error("--stale-days must be positive")
    for output in (args.html, args.json):
        if output and (output.exists() or output.is_symlink() or not output.parent.is_dir()):
            parser.error(f"Choose a new filename under an existing directory: {output}")
    root = Path(os.fsdecode(git(args.repo.expanduser(), "rev-parse", "--show-toplevel")).strip()).resolve()
    if any(folder.is_absolute() or ".." in folder.parts or not folder.parts or not (root / folder).is_dir()
           for folder in args.ignored_under):
        parser.error("--ignored-under requires a project-relative directory")
    graph = build(root, agent_roots(args.agent_root, parser), Path.home(), args.stale_days,
                  not args.no_history, args.include_ignored, args.ignored_under)
    encoded = json.dumps(graph, ensure_ascii=True).replace("<", r"\u003c")
    assets = Path(__file__).parent
    template = (assets / "organizer.html").read_text(encoding="utf-8")
    vendor = assets / "vendor"
    modules = (
        ("LICENSE-d3.txt", "d3-hierarchy-3.1.2.min.js"),
        ("LICENSE-d3-path.txt", "d3-path-3.1.0.min.js"),
        ("LICENSE-d3-shape.txt", "d3-shape-3.2.0.min.js"),
    )
    d3_bundle = "\n".join(
        f"/* {(vendor / license_file).read_text(encoding='utf-8')} */\n"
        f"{(vendor / module).read_text(encoding='utf-8')}"
        for license_file, module in modules
    )
    template = template.replace("<!-- D3_BUNDLE -->", d3_bundle)
    template = template.replace("<!-- ORGANIZER_MAP -->", (assets / "organizer_map.js").read_text(encoding="utf-8"))
    os.umask(0o077)
    with args.html.open("x", encoding="utf-8") as file:
        file.write(template.replace("<!-- ORGANIZER_DATA -->", encoded))
    if args.json:
        with args.json.open("x", encoding="utf-8") as file:
            file.write(encoded + "\n")
    print(f"Organized {len(graph['rows'])} entries for {root.name}; kept the workspace read-only.")


if __name__ == "__main__":
    main()
