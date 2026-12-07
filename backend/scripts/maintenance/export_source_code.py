"""
export_source_code.py — Gom toàn bộ mã nguồn của project vào 1 file Markdown.

Cách dùng (chạy ở thư mục gốc project, vd .../backend):
    python scripts/maintenance/export_source_code.py                       # → code_export.md
    python scripts/maintenance/export_source_code.py -o all_code.md        # đổi tên file output
    python scripts/maintenance/export_source_code.py --only app/services   # chỉ export 1 thư mục con
    python scripts/maintenance/export_source_code.py --ext .py .sql        # chỉ lấy một số đuôi file
    python scripts/maintenance/export_source_code.py --no-mask             # KHÔNG che API key (cẩn thận!)
    python scripts/maintenance/export_source_code.py --ext .py --all-files -o code_export_py.md   # mọi file .py, kể cả scripts/, tests/

Đặc điểm:
  - Nếu là git repo: dùng `git ls-files` → tự tôn trọng .gitignore. --all-files: duyệt thẳng thư mục (lấy cả file bị
    .gitignore bỏ qua — scripts/, tests/), vẫn bỏ SKIP_DIRS.
  - Bỏ qua venv, node_modules, __pycache__, .git, crawler_logs, file nhị phân, file quá lớn.
  - Bỏ hẳn file .env và che các chuỗi trông giống API key/password trong code.
  - Đầu file có cây thư mục + thống kê, sau đó là nội dung từng file trong code block.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

DEFAULT_EXTS = {
    ".py", ".ipynb", ".js", ".jsx", ".ts", ".tsx", ".vue", ".html", ".css", ".scss",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".sql", ".sh", ".bat", ".ps1",
    ".md", ".txt", ".env.example", ".dockerfile",
}
DEFAULT_NAMES = {"Dockerfile", "Makefile", "requirements.txt", "Procfile", ".env.example",
                 "docker-compose.yml", "docker-compose.yaml", "pyproject.toml"}
SKIP_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "venv", ".venv", "env", "node_modules", "dist", "build", ".next", ".idea", ".vscode",
    "crawler_logs", "crawler_cache", "logs", "checkpoints", ".ipynb_checkpoints",
}
SKIP_FILES = re.compile(r"(^\.env($|\.(?!example))|\.lock$|package-lock\.json$|\.min\.(js|css)$|"
                        r"\.(pyc|pyo|so|dll|exe|bin|pt|pth|onnx|safetensors|pkl|db|sqlite3?)$)", re.I)
LANG = {".py": "python", ".js": "javascript", ".jsx": "jsx", ".ts": "typescript", ".tsx": "tsx",
        ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".sql": "sql",
        ".sh": "bash", ".bat": "bat", ".ps1": "powershell", ".html": "html", ".css": "css",
        ".scss": "scss", ".md": "markdown", ".vue": "vue", ".ini": "ini", ".cfg": "ini"}

# Che bí mật: key OpenAI/HF/Google/AWS..., và gán kiểu API_KEY = "...."
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"hf_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"""(?i)((?:api[_-]?key|secret|token|password|passwd|pwd)\w*\s*[:=]\s*["'])([^"'\s]{6,})(["'])"""),
    re.compile(r"(?i)(postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^:\s/]+:[^@\s]+@"),
]


def mask(text: str) -> str:
    for rx in SECRET_PATTERNS:
        if rx.groups == 3:
            text = rx.sub(lambda m: f"{m.group(1)}***MASKED***{m.group(3)}", text)
        elif rx.groups == 1:
            text = rx.sub(lambda m: f"{m.group(1)}://***:***@", text)
        else:
            text = rx.sub("***MASKED***", text)
    return text


def list_files(root: Path, all_files: bool = False) -> list[Path]:
    if all_files:
        return walk_files(root)
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=root,
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        files = [root / line for line in out.splitlines() if line.strip()]
        if files:
            return files
    except (OSError, subprocess.CalledProcessError):
        pass
    return walk_files(root)


def walk_files(root: Path) -> list[Path]:
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.endswith(".egg-info")]
        files += [Path(dirpath) / f for f in filenames]
    return files


def wanted(path: Path, root: Path, exts: set[str], max_kb: int, out_file: Path) -> bool:
    rel = path.relative_to(root)
    if path.resolve() == out_file.resolve() or path.name == Path(__file__).name:
        return False
    if any(part in SKIP_DIRS for part in rel.parts[:-1]) or SKIP_FILES.search(path.name):
        return False
    if path.name not in DEFAULT_NAMES and path.suffix.lower() not in exts:
        return False
    try:
        if not path.is_file() or path.stat().st_size > max_kb * 1024:
            return False
        with open(path, "rb") as f:
            if b"\x00" in f.read(4096):  # file nhị phân
                return False
    except OSError:
        return False
    return True


def read_text(path: Path) -> str:
    if path.suffix == ".ipynb":  # chỉ lấy code cell của notebook
        import json
        try:
            nb = json.loads(path.read_text(encoding="utf-8"))
            cells = ["".join(c.get("source", [])) for c in nb.get("cells", []) if c.get("cell_type") == "code"]
            return "\n\n# ---- cell ----\n".join(cells)
        except ValueError:
            pass
    for enc in ("utf-8", "utf-8-sig", "cp1258", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return ""


def tree(rel_paths: list[Path]) -> str:
    lines, printed = [], set()
    for rel in rel_paths:
        for i in range(len(rel.parts)):
            key = rel.parts[: i + 1]
            if key in printed:
                continue
            printed.add(key)
            is_file = i == len(rel.parts) - 1
            lines.append("    " * i + ("" if is_file else "📁 ") + rel.parts[i] + ("" if is_file else "/"))
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Export toàn bộ mã nguồn project ra 1 file Markdown")
    ap.add_argument("--root", default=".", help="thư mục gốc project (mặc định: thư mục hiện tại)")
    ap.add_argument("-o", "--out", default="code_export.md")
    ap.add_argument("--only", nargs="*", default=[], help="chỉ export các thư mục/file con này")
    ap.add_argument("--ext", nargs="*", help="chỉ lấy các đuôi file này, vd: --ext .py .sql")
    ap.add_argument("--max-kb", type=int, default=300, help="bỏ file lớn hơn N KB (mặc định 300)")
    ap.add_argument("--no-mask", action="store_true", help="không che API key/password")
    ap.add_argument("--all-files", action="store_true",
                    help="duyệt cả file bị .gitignore bỏ qua (vd scripts/, tests/), vẫn bỏ venv / node_modules…")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    out_file = Path(args.out)
    if not out_file.is_absolute():
        out_file = root / out_file
    exts = {e if e.startswith(".") else f".{e}" for e in args.ext} if args.ext else DEFAULT_EXTS
    only = [Path(o).as_posix().strip("/") for o in args.only]

    files = [p for p in list_files(root, args.all_files) if wanted(p, root, exts, args.max_kb, out_file)]
    if only:
        files = [p for p in files
                 if any(p.relative_to(root).as_posix() == o or p.relative_to(root).as_posix().startswith(o + "/")
                        for o in only)]
    files.sort(key=lambda p: p.relative_to(root).as_posix().lower())
    rels = [p.relative_to(root) for p in files]

    total_lines, chunks = 0, []
    for p, rel in zip(files, rels):
        text = read_text(p)
        if not args.no_mask:
            text = mask(text)
        total_lines += text.count("\n") + 1
        lang = LANG.get(p.suffix.lower(), "")
        fence = "````" if "```" in text else "```"
        chunks.append(f"\n## `{rel.as_posix()}`\n\n{fence}{lang}\n{text.rstrip()}\n{fence}\n")

    header = (
        f"# Mã nguồn: {root.name}\n\n"
        f"- Xuất lúc: {datetime.now():%Y-%m-%d %H:%M}\n"
        f"- Số file: {len(files)} — tổng {total_lines:,} dòng\n"
        f"- API key/password: {'KHÔNG che' if args.no_mask else 'đã che (***MASKED***)'}; file .env bị bỏ qua\n\n"
        f"## Cấu trúc thư mục\n\n```\n{tree(rels)}\n```\n"
    )
    out_file.write_text(header + "".join(chunks), encoding="utf-8")
    size_kb = out_file.stat().st_size / 1024
    print(f"Đã export {len(files)} file ({total_lines:,} dòng, {size_kb:,.0f} KB) → {out_file}")


if __name__ == "__main__":
    main()