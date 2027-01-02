"""Settings persistence, expanded Clean presets, grouped duplicates, and Warp recovery helpers."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any, Callable

from space_tree import is_reparse_or_link


# ---------- Persistent Settings ----------

def default_settings_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        return base / "DiskSprite" / "settings.json"
    return Path.home() / ".config" / "disksprite" / "settings.json"


def default_app_settings() -> dict[str, Any]:
    return {
        "theme": "ATOMIC AGE (1950s)",
        "audio_on": True,
        "scanlines_on": True,
        "dry_run": False,
        "use_recycle_bin": True,
        "hogs_auto_expand": True,
        "hogs_dir": str(Path.home()),
        "dupes_dir": str(Path.home() / "Downloads"),
    }


def load_app_settings(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or default_settings_path()
    merged = default_app_settings()
    if not path.exists():
        return merged
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, default_val in merged.items():
                if key in raw and isinstance(raw[key], type(default_val)):
                    merged[key] = raw[key]
    except Exception:
        pass
    return merged


def save_app_settings(settings: dict[str, Any], config_path: Path | None = None) -> Path:
    path = config_path or default_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = default_app_settings()
    for key in clean:
        if key in settings:
            clean[key] = settings[key]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


# ---------- Expanded Deep Clean Presets ----------

@dataclass(frozen=True)
class CleanPresetDef:
    key: str
    label: str
    default_on: bool = False


CLEAN_PRESETS: tuple[CleanPresetDef, ...] = (
    CleanPresetDef("temp", "Temp Folders", True),
    CleanPresetDef("recycle", "Recycle Bin", False),
    CleanPresetDef("winupd", "Win Update Cache", False),
    CleanPresetDef("delivery_opt", "Delivery Opt Cache", False),
    CleanPresetDef("shaders", "GPU Shader Cache", False),
    CleanPresetDef("browser", "Browser Caches", False),
    CleanPresetDef("crash", "Crash Dumps & WER", False),
    CleanPresetDef("dev", "Dev/AI Caches", False),
)


def _browser_cache_dirs(local: Path, home: Path) -> list[Path]:
    dirs: list[Path] = []
    # Chromium-based browsers: strictly cache subdirectories only (never cookies/profiles/logins).
    for base in (
        local / "Google" / "Chrome" / "User Data",
        local / "Microsoft" / "Edge" / "User Data",
        local / "BraveSoftware" / "Brave-Browser" / "User Data",
    ):
        if base.exists():
            try:
                for profile in base.iterdir():
                    if not profile.is_dir():
                        continue
                    for sub in ("Cache", "Code Cache", "GPUCache"):
                        cand = profile / sub
                        if cand.exists():
                            dirs.append(cand)
            except OSError:
                pass
    # Firefox cache2/entries only
    ff_base = local / "Mozilla" / "Firefox" / "Profiles"
    if ff_base.exists():
        try:
            for profile in ff_base.iterdir():
                cand = profile / "cache2" / "entries"
                if cand.exists():
                    dirs.append(cand)
        except OSError:
            pass
    return dirs


def dirs_for_clean_preset(key: str) -> list[Path]:
    """Return existing cache directories associated with clean preset *key*."""
    local = Path(os.environ.get("LOCALAPPDATA", "")) if os.environ.get("LOCALAPPDATA") else Path.home() / ".cache"
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    progdata = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    home = Path.home()

    candidates: list[Path] = []
    if key == "temp":
        candidates = [Path(tempfile.gettempdir()), windir / "Temp"]
    elif key == "winupd":
        candidates = [windir / "SoftwareDistribution" / "Download"]
    elif key == "delivery_opt":
        candidates = [
            windir / "ServiceProfiles" / "NetworkService" / "AppData" / "Local" / "Microsoft" / "Windows" / "DeliveryOptimization" / "Cache",
            progdata / "Microsoft" / "Windows" / "DeliveryOptimization" / "Cache",
        ]
    elif key == "shaders":
        candidates = [local / "AMD" / "DxCache", local / "NVIDIA" / "DXCache", local / "D3DSCache"]
    elif key == "browser":
        candidates = _browser_cache_dirs(local, home)
    elif key == "crash":
        candidates = [
            windir / "Minidump",
            local / "CrashDumps",
            progdata / "Microsoft" / "Windows" / "WER" / "ReportQueue",
            progdata / "Microsoft" / "Windows" / "WER" / "Temp",
        ]
    elif key == "dev":
        candidates = [
            local / "pip" / "Cache",
            local / "npm-cache",
            local / "Yarn" / "Cache",
            local / "pnpm-store",
            home / ".gradle" / "caches",
            home / ".cache" / "huggingface" / "hub",
            home / ".cargo" / "registry" / "cache",
            home / ".nuget" / "packages",
        ]

    seen: set[str] = set()
    existing: list[Path] = []
    for d in candidates:
        if d.exists() and d.is_dir():
            norm = os.path.normcase(os.path.abspath(str(d)))
            if norm not in seen:
                seen.add(norm)
                existing.append(d)
    return existing


def measure_entry_size(path: Path) -> int:
    """Safely measure file or directory size without following symlinks/junctions."""
    if is_reparse_or_link(path):
        return 0
    try:
        if not path.is_dir():
            return path.stat(follow_symlinks=False).st_size
    except OSError:
        return 0
    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    p = Path(entry.path)
                    if is_reparse_or_link(p, entry):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(p)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


@dataclass
class CleanPresetScan:
    key: str
    items: list[Path] = field(default_factory=list)
    total_bytes: int = 0
    folders_checked: list[Path] = field(default_factory=list)


def scan_clean_presets(
    selected_keys: list[str],
    dirs_provider: Callable[[str], list[Path]] = dirs_for_clean_preset,
) -> dict[str, CleanPresetScan]:
    """Scan each selected clean preset and return per-preset items and exact reclaimable bytes."""
    results: dict[str, CleanPresetScan] = {}
    for key in selected_keys:
        scan = CleanPresetScan(key=key)
        if key == "recycle":
            results[key] = scan
            continue
        for folder in dirs_provider(key):
            scan.folders_checked.append(folder)
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        item = Path(entry.path)
                        scan.items.append(item)
                        scan.total_bytes += measure_entry_size(item)
            except OSError:
                pass
        results[key] = scan
    return results


# ---------- Grouped Duplicate File Hunter ----------

@dataclass(frozen=True)
class DuplicateFile:
    path: Path
    size_bytes: int
    mtime: float


@dataclass(frozen=True)
class DuplicateGroup:
    size_bytes: int
    sha256: str
    files: list[DuplicateFile]

    @property
    def reclaimable_bytes(self) -> int:
        return self.size_bytes * max(0, len(self.files) - 1)


def sha256_file_chunked(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def find_duplicate_groups(
    root: Path,
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> list[DuplicateGroup]:
    """Two-pass (size -> SHA-256) duplicate finder that skips symlinks and junctions."""
    by_size: dict[int, list[DuplicateFile]] = defaultdict(list)
    stack = [Path(os.path.abspath(str(root)))]
    scanned = 0
    last_emit = 0.0

    def emit(msg: str, force: bool = False) -> None:
        nonlocal last_emit
        if progress_cb is None:
            return
        now = time.monotonic()
        if force or (now - last_emit) >= 0.15:
            last_emit = now
            progress_cb(msg)

    emit(f"PASS 1/2: Scanning file sizes in {root}...", force=True)
    while stack:
        if cancel_event is not None and cancel_event.is_set():
            return []
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if cancel_event is not None and cancel_event.is_set():
                        return []
                    p = Path(entry.path)
                    if is_reparse_or_link(p, entry):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(p)
                        else:
                            st = entry.stat(follow_symlinks=False)
                            if st.st_size > 0:
                                by_size[st.st_size].append(DuplicateFile(p, st.st_size, st.st_mtime))
                            scanned += 1
                            emit(f"PASS 1/2: Scanned {scanned:,} files...")
                    except OSError:
                        pass
        except OSError:
            pass

    candidates = [(sz, files) for sz, files in by_size.items() if len(files) >= 2]
    total_to_hash = sum(len(files) for _, files in candidates)
    emit(f"PASS 2/2: Hashing {total_to_hash:,} size-matched files (SHA-256)...", force=True)

    by_hash: dict[tuple[int, str], list[DuplicateFile]] = defaultdict(list)
    hashed = 0
    for sz, files in candidates:
        for df in files:
            if cancel_event is not None and cancel_event.is_set():
                return []
            try:
                digest = sha256_file_chunked(df.path)
                by_hash[(sz, digest)].append(df)
            except OSError:
                pass
            hashed += 1
            emit(f"PASS 2/2: Hashed {hashed:,}/{total_to_hash:,} files...")

    groups: list[DuplicateGroup] = []
    for (sz, digest), files in by_hash.items():
        if len(files) > 1:
            files.sort(key=lambda d: (-d.mtime, str(d.path).lower()))
            groups.append(DuplicateGroup(size_bytes=sz, sha256=digest, files=files))

    groups.sort(key=lambda g: (-g.reclaimable_bytes, -g.size_bytes))
    return groups


def select_duplicates_by_strategy(groups: list[DuplicateGroup], strategy: str) -> set[Path]:
    """Return paths to DELETE according to *strategy* ('keep_newest', 'keep_oldest', 'keep_shortest_path')."""
    to_delete: set[Path] = set()
    for grp in groups:
        if len(grp.files) < 2:
            continue
        if strategy == "keep_newest":
            keeper = max(grp.files, key=lambda f: (f.mtime, -len(str(f.path))))
        elif strategy == "keep_oldest":
            keeper = min(grp.files, key=lambda f: (f.mtime, len(str(f.path))))
        elif strategy == "keep_shortest_path":
            keeper = min(grp.files, key=lambda f: (len(str(f.path)), -f.mtime))
        else:
            raise ValueError(f"Unknown duplicate strategy: {strategy}")
        for f in grp.files:
            if f.path != keeper.path:
                to_delete.add(f.path)
    return to_delete


# ---------- Warp Rollback & Recovery Helpers ----------

@dataclass
class WarpRecordStatus:
    record: dict[str, Any]
    source: Path
    target: Path
    backup: Path | None
    source_is_link: bool
    target_exists: bool
    backup_exists: bool
    backup_bytes: int


def inspect_warp_records(records: list[dict[str, Any]]) -> list[WarpRecordStatus]:
    """Inspect active warp junctions and any retained rollback backup copies."""
    statuses: list[WarpRecordStatus] = []
    for rec in records:
        src = Path(rec.get("source", ""))
        tgt = Path(rec.get("target", ""))
        bak_raw = rec.get("backup")
        bak = Path(bak_raw) if bak_raw else None
        bak_exists = bool(bak is not None and bak.exists())
        bak_bytes = measure_entry_size(bak) if bak_exists and bak is not None else 0
        statuses.append(
            WarpRecordStatus(
                record=rec,
                source=src,
                target=tgt,
                backup=bak,
                source_is_link=is_reparse_or_link(src),
                target_exists=tgt.exists(),
                backup_exists=bak_exists,
                backup_bytes=bak_bytes,
            )
        )
    return statuses


def load_pending_journal(journal_path: Path) -> dict[str, Any] | None:
    if not journal_path.exists():
        return None
    try:
        data = json.loads(journal_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def archive_pending_journal(journal_path: Path) -> Path:
    ts = time.strftime("%Y%m%d_%H%M%S")
    archived = journal_path.with_name(f"{journal_path.stem}.resolved_{ts}{journal_path.suffix}")
    journal_path.replace(archived)
    return archived
