"""Git inventory and path checks for the workspace scan."""
import os
from pathlib import Path
import re
import subprocess

SENSITIVE = re.compile(r"(^|[/_.-])(\.env|env|secret|secrets|credential|credentials|password|token|private[-_]?key)([./_-]|$)|\.(pem|key|p12|pfx)$", re.I)
ARTIFACT_SUFFIXES = {".json", ".csv", ".parquet", ".arrow", ".png", ".svg", ".pdf", ".html", ".ipynb", ".pt", ".safetensors", ".npz", ".log"}
EXCLUDED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".cache"}


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise ValueError("Git failed: " + result.stderr.decode("utf-8", "replace").strip())
    return result.stdout


def git_status(repo):
    entries = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all").split(b"\0")
    result, i = {}, 0
    while i < len(entries) and entries[i]:
        entry = entries[i]
        if len(entry) < 4 or entry[2:3] != b" ":
            raise ValueError("Unexpected Git status output")
        status, name = entry[:2].decode("ascii"), os.fsdecode(entry[3:])
        i += 1
        if "R" in status or "C" in status:
            if i >= len(entries) or not entries[i]:
                raise ValueError("Incomplete Git rename record")
            i += 1
        result[name] = status
    return result


def safe_file(root, name):
    path = Path(name)
    if not name or path.is_absolute() or any(part in ("..", ".git") for part in path.parts) or SENSITIVE.search(name):
        return None
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            return None
    return current if current.is_file() else None
