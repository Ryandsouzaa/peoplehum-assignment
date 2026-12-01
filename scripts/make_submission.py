"""Build the submission zip and check it against the brief's checklist.

    make submission NAME=firstname-lastname

Includes the .git folder (the brief asks for it) and leaves out virtualenvs,
caches, runtime data, logs and any .env file. Warns about anything that
still needs doing before you upload.
"""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIMIT_MB = 25
SKIP_DIRS = {".venv", "venv", "__pycache__", ".pytest_cache", "data", "logs", "node_modules", ".idea", ".vscode"}
SKIP_FILES = {".env", ".DS_Store", "Thumbs.db"}
REQUIRED = ["README.md", "BRIEF.md", "DECISIONS.md", "AI_LOG.md", "Makefile", ".env.example",
            "eval_results.json", "world.yaml", "RULES.md", ".git"]


def included(path: Path) -> bool:
    parts = path.relative_to(ROOT).parts
    if any(part in SKIP_DIRS for part in parts):
        return False
    if path.name in SKIP_FILES or path.suffix in {".zip", ".pyc"}:
        return False
    return path.is_file()


def warnings() -> list[str]:
    found = []
    for name in REQUIRED:
        if not (ROOT / name).exists():
            found.append(f"missing {name}" + (" (run `make eval` with the model)" if name == "eval_results.json" else ""))
    for doc in ("README.md", "AI_LOG.md", "BRIEF.md", "DECISIONS.md"):
        path = ROOT / doc
        if path.exists() and "TODO" in path.read_text(encoding="utf-8"):
            found.append(f"{doc} still has TODO markers")
    results = ROOT / "eval_results.json"
    if results.exists() and "mock" in results.read_text(encoding="utf-8")[:300].lower():
        found.append("eval_results.json looks like a mock run; run `make eval` with the model")
    readme = (ROOT / "README.md").read_text(encoding="utf-8") if (ROOT / "README.md").exists() else ""
    if not re.search(r"(youtube\.com|youtu\.be|drive\.google\.com)", readme):
        found.append("README.md has no demo video link yet")
    return found


def main() -> None:
    name = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    if not re.fullmatch(r"[a-z]+(-[a-z]+)+", name or ""):
        raise SystemExit("usage: make submission NAME=firstname-lastname  (lower case, e.g. ada-lovelace)")
    out = ROOT.parent / f"{name}.zip"
    files = sorted(p for p in ROOT.rglob("*") if included(p))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, Path(name) / path.relative_to(ROOT))
    size_mb = out.stat().st_size / 1_000_000
    print(f"wrote {out} ({len(files)} files, {size_mb:.1f} MB)")
    problems = warnings()
    if size_mb >= LIMIT_MB:
        problems.insert(0, f"zip is {size_mb:.1f} MB; the limit is {LIMIT_MB} MB")
    if problems:
        print("\nBefore you upload:")
        for problem in problems:
            print(f"  - {problem}")
    else:
        print("All checks passed.")


if __name__ == "__main__":
    main()
