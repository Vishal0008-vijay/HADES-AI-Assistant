"""Find, open, create and organize files. Anything that moves or deletes asks first."""
from __future__ import annotations

import difflib
import logging
import os
import re
import shutil
import time
from pathlib import Path

from . import ToolError, tool

log = logging.getLogger(__name__)

SHELL_FOLDERS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
KNOWN = {
    "desktop": "Desktop", "documents": "Personal", "my documents": "Personal", "docs": "Personal",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}", "download": "{374DE290-123F-4565-9164-39C4925E467B}",
    "pictures": "My Pictures", "photos": "My Pictures", "music": "My Music", "videos": "My Video",
}
SKIP_DIRS = {
    "node_modules", ".git", "__pycache__", ".venv", "venv", "env", "appdata", "$recycle.bin",
    "windows", "program files", "program files (x86)", "programdata", "system volume information",
    ".cache", "site-packages", ".gradle", ".m2", ".nuget", "recovery", "$windows.~ws", "msocache",
}
CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".heic", ".ico", ".tiff"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt",
                  ".pptx", ".md", ".epub"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"},
    "Installers": {".exe", ".msi", ".msix", ".appx"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs",
             ".json", ".xml", ".yaml", ".yml", ".ipynb", ".sql", ".sh", ".bat", ".ps1"},
}
ORDINALS = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3,
            "three": 3, "fourth": 4, "4th": 4, "four": 4, "fifth": 5, "5th": 5, "five": 5, "last": -1}


def known_folder(name: str) -> Path | None:
    key = KNOWN.get((name or "").lower().strip().removeprefix("my ").removesuffix(" folder").strip())
    if not key:
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SHELL_FOLDERS) as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, key)[0]))
    except OSError:
        fallback = {"Personal": "Documents", "My Pictures": "Pictures", "My Music": "Music",
                    "My Video": "Videos"}.get(key, "Downloads" if key.startswith("{") else key)
        return Path.home() / fallback


def resolve_location(loc: str | None) -> Path:
    if not loc:
        return known_folder("desktop")
    k = known_folder(loc)
    if k:
        return k
    s = loc.strip().strip('"')
    m = re.fullmatch(r"(?:the )?([a-z])(?::| drive)\\?", s, re.I)
    if m:
        return Path(f"{m.group(1).upper()}:\\")
    if s.lower() in ("home", "my home folder", "user folder"):
        return Path.home()
    p = Path(s).expanduser()
    if p.is_absolute() and p.exists():
        return p
    raise ToolError(f"I don't know where {loc} is.")


def _target(ctx, path: str) -> Path:
    """A path the user refers to: a full path, a result number, or 'it'."""
    s = str(path).strip().strip('"')
    low = s.lower().removeprefix("the ").removeprefix("number ").strip()
    low = re.sub(r"\s+(?:one|result|file|folder|match)$", "", low)
    results = ctx.state.get("results") or []
    idx = int(low) if low.isdigit() else ORDINALS.get(low)
    if idx is not None and results:
        if idx == -1:
            return Path(results[-1])
        if 1 <= idx <= len(results):
            return Path(results[idx - 1])
        raise ToolError(f"I only found {len(results)} results.")
    if low in ("it", "that", "this", "last", "that file", "that folder") and ctx.state.get("last_path"):
        return Path(ctx.state["last_path"])
    k = known_folder(s)
    if k:
        return k
    p = Path(s).expanduser()
    if p.is_absolute() and p.exists():
        return p
    desk = known_folder("desktop")
    if desk and (desk / s).exists():
        return desk / s
    raise ToolError(f"I'm not sure which file you mean by {path}. Ask me to find it first.")


def search_roots(ctx) -> list[Path]:
    roots = [Path(r).expanduser() for r in ctx.cfg["paths"]["search_roots"]]
    if roots:
        return [r for r in roots if r.exists()]
    out = [known_folder(n) for n in ("desktop", "documents", "downloads", "pictures", "music", "videos")]
    out.append(Path.home())
    try:
        import psutil

        for part in psutil.disk_partitions(all=False):
            if "fixed" in part.opts:
                drive = Path(part.mountpoint)
                if drive.drive.upper() != Path(os.environ.get("SystemDrive", "C:") + "\\").drive.upper():
                    out.append(drive)
    except Exception:
        log.debug("drive listing failed", exc_info=True)
    return [r for r in out if r and r.exists()]


def _score(query: str, name: str) -> float:
    n = name.lower()
    stem = n.rsplit(".", 1)[0] if "." in n else n
    if query in (n, stem):
        return 1.0
    if stem.startswith(query):
        return 0.9
    if query in n:
        return 0.8
    q2, s2 = query.replace(" ", ""), re.sub(r"[\s_.-]", "", stem)
    if q2 and q2 in s2:
        return 0.78
    r = difflib.SequenceMatcher(None, query, stem).ratio()
    return r if r >= 0.8 else 0.0


def search(ctx, name: str, kind: str = "any", limit: int = 5) -> list[Path]:
    query = re.sub(r"^(?:my|the)\s+", "", name.lower().strip())
    deadline = time.monotonic() + float(ctx.cfg["paths"]["max_search_s"])
    hits: list[tuple[float, int, Path]] = []
    seen: set[str] = set()
    for root in search_roots(ctx):
        stack = [(root, 0)]
        while stack and time.monotonic() < deadline:
            d, depth = stack.pop()
            key = str(d).lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir and (e.name.lower() in SKIP_DIRS or e.name.startswith(".")):
                    continue
                if kind == "any" or (kind == "folder") == is_dir:
                    s = _score(query, e.name)
                    if s:
                        hits.append((s, depth, Path(e.path)))
                if is_dir and depth < 6:
                    stack.append((Path(e.path), depth + 1))
    hits.sort(key=lambda h: (-h[0], h[1]))
    unique, out = set(), []
    for _, _, p in hits:
        if str(p).lower() not in unique:
            unique.add(str(p).lower())
            out.append(p)
    return out[:limit]


def _where(p: Path) -> str:
    return f"{p.name} in {p.parent.name or p.parent}"


@tool("find_files", "Search the computer for files or folders by name; results are numbered for later steps.",
      {"name": "name or part of it", "kind": "file, folder or any", "open_first": "true to open the best match"})
def find_files(ctx, name: str, kind: str = "any", open_first: bool = False):
    kind = {"directory": "folder", "document": "file"}.get(kind.lower(), kind.lower())
    if kind not in ("file", "folder", "any"):
        kind = "any"
    results = search(ctx, name, kind)
    ctx.state["results"] = [str(p) for p in results]
    if not results:
        raise ToolError(f"I couldn't find anything called {name}.")
    ctx.state["last_path"] = str(results[0])
    if str(open_first).lower() in ("true", "1", "yes"):
        os.startfile(results[0])
        return f"Opening {_where(results[0])}."
    if len(results) == 1:
        return f"I found {_where(results[0])}. Say open it to open it."
    listed = ". ".join(f"{i}: {_where(p)}" for i, p in enumerate(results[:3], 1))
    return f"I found {len(results)} matches. {listed}. Which one should I open?"


@tool("open_path", "Open a file or folder: a full path, a known folder (desktop, downloads...), "
                   "a find_files result number, or 'it' for the last one.", {"path": "what to open"})
def open_path(ctx, path: str):
    p = _target(ctx, path)
    if not p.exists():
        raise ToolError(f"{p.name} doesn't exist anymore.")
    os.startfile(p)
    ctx.state["last_path"] = str(p)
    return None


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    for i in range(2, 1000):
        cand = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not cand.exists():
            return cand
    raise ToolError("Too many files with that name already.")


def _safe_name(name: str) -> str:
    n = re.sub(r'[<>:"/\\|?*]', "", name).strip().strip(".")
    if not n:
        raise ToolError("That isn't a valid file name.")
    return n


@tool("create_file", "Create a new file. Name must include the extension (e.g. notes.txt, main.py).",
      {"name": "file name", "location": "desktop, documents, downloads or a full folder path",
       "content": "optional starting text", "open": "true to open it afterwards"})
def create_file(ctx, name: str, location: str = "desktop", content: str = "", open: bool = False):
    folder = resolve_location(location)
    n = _safe_name(name)
    if "." not in n:
        n += ".txt"
    p = _unique(folder / n)
    p.write_text(content or "", encoding="utf-8")
    ctx.state["last_path"] = str(p)
    if str(open).lower() in ("true", "1", "yes"):
        os.startfile(p)
    return f"Created {p.name} in {folder.name or folder}."


@tool("create_folder", "Create a new folder.", {"name": "folder name", "location": "where"})
def create_folder(ctx, name: str, location: str = "desktop"):
    folder = resolve_location(location)
    p = _unique(folder / _safe_name(name))
    p.mkdir(parents=True)
    ctx.state["last_path"] = str(p)
    return f"Created the folder {p.name} in {folder.name or folder}."


@tool("list_folder", "Say what's in a folder.", {"path": "folder"})
def list_folder(ctx, path: str = "desktop"):
    p = _target(ctx, path)
    if not p.is_dir():
        raise ToolError(f"{p.name} isn't a folder.")
    items = sorted(p.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True)
    ctx.state["results"] = [str(i) for i in items]
    if not items:
        return f"{p.name} is empty."
    names = ", ".join(i.name for i in items[:5])
    return f"{p.name} has {len(items)} items. The newest are {names}."


def _delete_q(ctx, path: str) -> str:
    return f"Move {_target(ctx, path).name} to the Recycle Bin?"


@tool("delete_path", "Move a file or folder to the Recycle Bin.", {"path": "what to delete"},
      risky=True, confirm=_delete_q)
def delete_path(ctx, path: str):
    from send2trash import send2trash

    p = _target(ctx, path)
    send2trash(str(p))
    return f"Moved {p.name} to the Recycle Bin."


def _move_q(ctx, source: str, destination: str) -> str:
    return f"Move {_target(ctx, source).name} to {resolve_location(destination).name}?"


@tool("move_path", "Move a file or folder into another folder.",
      {"source": "what to move", "destination": "target folder"}, risky=True, confirm=_move_q)
def move_path(ctx, source: str, destination: str):
    src, dest = _target(ctx, source), resolve_location(destination)
    if not dest.is_dir():
        raise ToolError(f"{dest.name} isn't a folder.")
    new = _unique(dest / src.name)
    shutil.move(str(src), str(new))
    ctx.state["last_path"] = str(new)
    return f"Moved {src.name} to {dest.name}."


def _rename_q(ctx, path: str, new_name: str) -> str:
    return f"Rename {_target(ctx, path).name} to {new_name}?"


@tool("rename_path", "Rename a file or folder.", {"path": "what to rename", "new_name": "new name"},
      risky=True, confirm=_rename_q)
def rename_path(ctx, path: str, new_name: str):
    p = _target(ctx, path)
    n = _safe_name(new_name)
    if p.is_file() and "." not in n:
        n += p.suffix
    new = p.with_name(n)
    if new.exists():
        raise ToolError(f"There's already something called {n}.")
    p.rename(new)
    ctx.state["last_path"] = str(new)
    return f"Renamed it to {n}."


def _category(p: Path) -> str:
    ext = p.suffix.lower()
    return next((c for c, exts in CATEGORIES.items() if ext in exts), "Other")


def _organize_q(ctx, location: str = "downloads") -> str:
    folder = resolve_location(location)
    n = sum(1 for p in folder.iterdir() if p.is_file())
    return f"Sort the {n} loose files in {folder.name} into folders by type?"


@tool("organize_folder", "Sort a folder's loose files into subfolders by type (Images, Documents, ...).",
      {"location": "folder, e.g. downloads or desktop"}, risky=True, confirm=_organize_q)
def organize_folder(ctx, location: str = "downloads"):
    folder = resolve_location(location)
    moved = 0
    for p in list(folder.iterdir()):
        if not p.is_file() or p.name.lower() in ("desktop.ini", "thumbs.db") or p.suffix.lower() == ".lnk":
            continue
        dest = folder / _category(p)
        dest.mkdir(exist_ok=True)
        try:
            shutil.move(str(p), str(_unique(dest / p.name)))
            moved += 1
        except OSError:
            log.warning("could not move %s (in use?)", p)
    return f"Done. I sorted {moved} files in {folder.name}."
