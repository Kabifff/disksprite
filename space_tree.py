"""Recursive folder-tree scanner, filters, treemap, snapshots, and safe deletion for DiskSprite."""

from __future__ import annotations

from dataclasses import dataclass, field
import ctypes
from datetime import datetime, timezone
import fnmatch
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import threading
import time
from typing import Callable, Iterator


ProgressCallback = Callable[[int, int, int, str], None]

_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


def format_size(num: int) -> str:
    sign = "-" if num < 0 else ""
    val = float(abs(num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(val) < 1024.0:
            return f"{sign}{val:6.1f} {unit}"
        val /= 1024.0
    return f"{sign}{val:6.1f} PB"


def is_drive_root(path: Path) -> bool:
    """Return True if *path* is a filesystem/drive root such as C:\\ or /."""
    try:
        resolved = Path(os.path.abspath(str(path)))
    except Exception:
        resolved = path
    return resolved.parent == resolved


def is_critical_system_path(path: Path) -> bool:
    """Return True if *path* is a top-level Windows/OS system directory."""
    norm = os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")
    if sys.platform == "win32":
        windir = os.path.normcase(os.environ.get("WINDIR", r"C:\Windows")).rstrip("\\/")
        critical = {
            windir,
            os.path.normcase(r"C:\Program Files"),
            os.path.normcase(r"C:\Program Files (x86)"),
            os.path.normcase(r"C:\Users"),
            os.path.normcase(r"C:\ProgramData"),
            os.path.normcase(r"C:\System Volume Information"),
            os.path.normcase(r"C:\$Recycle.Bin"),
        }
        return norm in critical
    return norm in {"", "/", "/bin", "/boot", "/etc", "/lib", "/proc", "/root", "/sbin", "/sys", "/usr", "/var"}


def is_reparse_or_link(path: Path, entry: os.DirEntry | None = None) -> bool:
    """Detect symlinks and Windows NTFS junctions/reparse points without following them."""
    try:
        if entry is not None and entry.is_symlink():
            return True
    except OSError:
        pass
    try:
        if path.is_symlink():
            return True
    except OSError:
        pass
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(path):
                return True
        except OSError:
            pass
    try:
        st = entry.stat(follow_symlinks=False) if entry is not None else os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs and (attrs & _REPARSE_ATTR):
            return True
    except OSError:
        pass
    return False


@dataclass
class SpaceNode:
    """A single file or folder in a scanned directory tree."""

    path: Path
    name: str
    is_dir: bool
    is_link: bool = False
    size_bytes: int = 0
    file_count: int = 0
    dir_count: int = 0
    error_count: int = 0
    mtime: float = 0.0
    children: list["SpaceNode"] = field(default_factory=list)
    parent: "SpaceNode | None" = field(default=None, repr=False, compare=False)

    def sort_children(self) -> None:
        self.children.sort(key=lambda n: (-n.size_bytes, not n.is_dir, n.name.lower()))

    def sort_recursive(self) -> None:
        self.sort_children()
        for child in self.children:
            if child.is_dir and child.children:
                child.sort_recursive()

    def iter_dirs(self) -> Iterator["SpaceNode"]:
        if self.is_dir:
            yield self
            for child in self.children:
                if child.is_dir:
                    yield from child.iter_dirs()

    def iter_files(self) -> Iterator["SpaceNode"]:
        if not self.is_dir and not self.is_link:
            yield self
            return
        for child in self.children:
            if child.is_dir:
                yield from child.iter_files()
            elif not child.is_link:
                yield child

    def find_by_path(self, target: Path) -> "SpaceNode | None":
        target_key = os.path.normcase(os.path.abspath(str(target)))
        return self._find_key(target_key)

    def _find_key(self, target_key: str) -> "SpaceNode | None":
        if os.path.normcase(os.path.abspath(str(self.path))) == target_key:
            return self
        if not self.is_dir:
            return None
        for child in self.children:
            hit = child._find_key(target_key)
            if hit is not None:
                return hit
        return None

    def remove_node(self, target: "SpaceNode") -> bool:
        """Detach *target* from its parent and update all ancestor totals in place."""
        parent = target.parent
        if parent is None:
            return False
        try:
            parent.children.remove(target)
        except ValueError:
            return False
        target.parent = None

        delta_size = target.size_bytes
        delta_files = target.file_count
        delta_dirs = (1 + target.dir_count) if target.is_dir else 0
        delta_errors = target.error_count

        cur: SpaceNode | None = parent
        while cur is not None:
            cur.size_bytes = max(0, cur.size_bytes - delta_size)
            cur.file_count = max(0, cur.file_count - delta_files)
            cur.dir_count = max(0, cur.dir_count - delta_dirs)
            cur.error_count = max(0, cur.error_count - delta_errors)
            cur.sort_children()
            cur = cur.parent
        return True

    def replace_node(self, old_node: "SpaceNode", new_node: "SpaceNode") -> bool:
        """Replace *old_node* with a freshly scanned *new_node* and propagate deltas."""
        parent = old_node.parent
        if parent is None:
            return False
        try:
            idx = parent.children.index(old_node)
        except ValueError:
            return False

        old_dirs = (1 + old_node.dir_count) if old_node.is_dir else 0
        new_dirs = (1 + new_node.dir_count) if new_node.is_dir else 0

        delta_size = new_node.size_bytes - old_node.size_bytes
        delta_files = new_node.file_count - old_node.file_count
        delta_dirs = new_dirs - old_dirs
        delta_errors = new_node.error_count - old_node.error_count

        new_node.parent = parent
        parent.children[idx] = new_node
        old_node.parent = None

        cur: SpaceNode | None = parent
        while cur is not None:
            cur.size_bytes = max(0, cur.size_bytes + delta_size)
            cur.file_count = max(0, cur.file_count + delta_files)
            cur.dir_count = max(0, cur.dir_count + delta_dirs)
            cur.error_count = max(0, cur.error_count + delta_errors)
            cur.sort_children()
            cur = cur.parent
        return True


@dataclass
class ScanResult:
    root: SpaceNode
    cancelled: bool = False
    elapsed_sec: float = 0.0


def scan_tree(
    root_path: Path,
    cancel_event: threading.Event | None = None,
    progress_cb: ProgressCallback | None = None,
    progress_interval: float = 0.15,
) -> ScanResult:
    """Scan *root_path* recursively without following symlinks or NTFS junctions."""
    start = time.monotonic()
    last_emit = 0.0
    scanned_dirs = 0
    scanned_files = 0
    scanned_bytes = 0
    cancelled = False

    def emit(current: str, force: bool = False) -> None:
        nonlocal last_emit
        if progress_cb is None:
            return
        now = time.monotonic()
        if force or (now - last_emit) >= progress_interval:
            last_emit = now
            progress_cb(scanned_dirs, scanned_files, scanned_bytes, current)

    def walk_dir(path: Path, parent: SpaceNode | None) -> SpaceNode:
        nonlocal scanned_dirs, scanned_files, scanned_bytes, cancelled
        display_name = path.name or str(path)
        try:
            dir_mtime = os.lstat(path).st_mtime
        except OSError:
            dir_mtime = 0.0
        node = SpaceNode(path=path, name=display_name, is_dir=True, mtime=dir_mtime, parent=parent)
        scanned_dirs += 1
        emit(str(path))

        try:
            with os.scandir(path) as it:
                for entry in it:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    child_path = Path(entry.path)
                    if is_reparse_or_link(child_path, entry):
                        link_node = SpaceNode(
                            path=child_path,
                            name=entry.name,
                            is_dir=False,
                            is_link=True,
                            size_bytes=0,
                            file_count=0,
                            parent=node,
                        )
                        node.children.append(link_node)
                        continue
                    try:
                        is_sub = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        node.error_count += 1
                        continue
                    if is_sub:
                        child = walk_dir(child_path, node)
                        node.children.append(child)
                        node.size_bytes += child.size_bytes
                        node.file_count += child.file_count
                        node.dir_count += 1 + child.dir_count
                        node.error_count += child.error_count
                    else:
                        try:
                            st = entry.stat(follow_symlinks=False)
                            sz = st.st_size
                            mt = st.st_mtime
                        except OSError:
                            node.error_count += 1
                            continue
                        file_node = SpaceNode(
                            path=child_path,
                            name=entry.name,
                            is_dir=False,
                            size_bytes=sz,
                            file_count=1,
                            mtime=mt,
                            parent=node,
                        )
                        node.children.append(file_node)
                        node.size_bytes += sz
                        node.file_count += 1
                        scanned_files += 1
                        scanned_bytes += sz
                        emit(str(path))
        except OSError:
            node.error_count += 1

        node.sort_children()
        return node

    root_resolved = Path(os.path.abspath(str(root_path)))
    if not root_resolved.exists():
        raise FileNotFoundError(f"Path does not exist: {root_resolved}")
    if root_resolved.is_file() or is_reparse_or_link(root_resolved):
        sz = 0
        mt = 0.0
        try:
            st = os.lstat(root_resolved)
            sz = st.st_size
            mt = st.st_mtime
        except OSError:
            pass
        is_lnk = is_reparse_or_link(root_resolved)
        node = SpaceNode(
            path=root_resolved,
            name=root_resolved.name or str(root_resolved),
            is_dir=False,
            is_link=is_lnk,
            size_bytes=0 if is_lnk else sz,
            file_count=0 if is_lnk else 1,
            mtime=mt,
        )
        return ScanResult(root=node, cancelled=False, elapsed_sec=time.monotonic() - start)

    root_node = walk_dir(root_resolved, None)
    emit(str(root_resolved), force=True)
    return ScanResult(root=root_node, cancelled=cancelled, elapsed_sec=time.monotonic() - start)


def _matches_query(name: str, query: str) -> bool:
    q = query.strip().lower()
    if not q:
        return True
    lower = name.lower()
    if any(ch in q for ch in ("*", "?", "[")):
        return fnmatch.fnmatch(lower, q)
    return q in lower


def _matches_age(mtime: float, min_age_days: int, now_ts: float) -> bool:
    if min_age_days <= 0:
        return True
    if mtime <= 0:
        return False
    return (now_ts - mtime) >= (min_age_days * 86400.0)


def filter_tree(
    root: SpaceNode,
    query: str = "",
    min_bytes: int = 0,
    min_age_days: int = 0,
    now_ts: float | None = None,
) -> SpaceNode | None:
    """Return a filtered copy of *root* matching name/glob, minimum size, and minimum age."""
    q = query.strip()
    if not q and min_bytes <= 0 and min_age_days <= 0:
        return root

    now = time.time() if now_ts is None else now_ts

    def clone_filtered(node: SpaceNode, parent: SpaceNode | None, ancestor_matched: bool) -> SpaceNode | None:
        name_hit = _matches_query(node.name, q) if q else True
        if not node.is_dir:
            if node.is_link:
                if q and not (name_hit or ancestor_matched):
                    return None
                if min_bytes > 0 or min_age_days > 0:
                    return None
                return SpaceNode(
                    path=node.path,
                    name=node.name,
                    is_dir=False,
                    is_link=True,
                    size_bytes=0,
                    file_count=0,
                    mtime=node.mtime,
                    parent=parent,
                )
            if not (name_hit or ancestor_matched):
                return None
            if node.size_bytes < min_bytes:
                return None
            if not _matches_age(node.mtime, min_age_days, now):
                return None
            return SpaceNode(
                path=node.path,
                name=node.name,
                is_dir=False,
                size_bytes=node.size_bytes,
                file_count=1,
                mtime=node.mtime,
                parent=parent,
            )

        dir_match = bool(q) and name_hit
        copy_node = SpaceNode(
            path=node.path,
            name=node.name,
            is_dir=True,
            mtime=node.mtime,
            parent=parent,
        )
        for child in node.children:
            kept = clone_filtered(child, copy_node, ancestor_matched or dir_match)
            if kept is not None:
                copy_node.children.append(kept)
                copy_node.size_bytes += kept.size_bytes
                copy_node.file_count += kept.file_count
                if kept.is_dir:
                    copy_node.dir_count += 1 + kept.dir_count

        if copy_node.children:
            copy_node.sort_children()
            return copy_node
        if dir_match and node.size_bytes >= min_bytes and _matches_age(node.mtime, min_age_days, now):
            return copy_node
        if parent is None:
            return copy_node
        return None

    return clone_filtered(root, None, False)


def top_largest_files(
    root: SpaceNode,
    limit: int = 100,
    query: str = "",
    min_bytes: int = 0,
    min_age_days: int = 0,
    now_ts: float | None = None,
) -> list[SpaceNode]:
    """Return the largest individual files in *root* matching optional filters."""
    now = time.time() if now_ts is None else now_ts
    q = query.strip()
    hits: list[SpaceNode] = []
    for f in root.iter_files():
        if q and not (_matches_query(f.name, q) or _matches_query(str(f.path), q)):
            continue
        if f.size_bytes < min_bytes:
            continue
        if not _matches_age(f.mtime, min_age_days, now):
            continue
        hits.append(f)
    hits.sort(key=lambda n: (-n.size_bytes, str(n.path).lower()))
    return hits[: max(1, limit)]


@dataclass(frozen=True)
class TreemapRect:
    node: SpaceNode
    x: float
    y: float
    w: float
    h: float
    color_index: int


def compute_treemap_rects(
    nodes: list[SpaceNode],
    x: float,
    y: float,
    w: float,
    h: float,
    max_items: int = 45,
) -> list[TreemapRect]:
    """Compute balanced squarified treemap rectangles for *nodes* inside (x, y, w, h)."""
    if w <= 1 or h <= 1:
        return []
    positive = [n for n in nodes if n.size_bytes > 0]
    if not positive:
        return []
    positive.sort(key=lambda n: -n.size_bytes)
    items = positive[: max(1, max_items)]
    total = float(sum(n.size_bytes for n in items))
    if total <= 0:
        return []

    total_area = w * h
    scaled = [(n, (n.size_bytes / total) * total_area, idx) for idx, n in enumerate(items)]
    rects: list[TreemapRect] = []

    rx, ry, rw, rh = float(x), float(y), float(w), float(h)

    def worst_aspect(row: list[tuple[SpaceNode, float, int]], side: float) -> float:
        if not row or side <= 0:
            return float("inf")
        s = sum(area for _, area, _ in row)
        if s <= 0:
            return float("inf")
        max_a = max(area for _, area, _ in row)
        min_a = min(area for _, area, _ in row)
        if min_a <= 0:
            return float("inf")
        side_sq = side * side
        s_sq = s * s
        return max((side_sq * max_a) / s_sq, s_sq / (side_sq * min_a))

    def layout_row(row: list[tuple[SpaceNode, float, int]]) -> None:
        nonlocal rx, ry, rw, rh
        row_area = sum(area for _, area, _ in row)
        if row_area <= 0 or rw <= 0 or rh <= 0:
            return
        if rw >= rh:
            col_w = min(rw, row_area / rh)
            cy = ry
            for node, area, cidx in row:
                box_h = area / col_w if col_w > 0 else 0
                rects.append(TreemapRect(node, rx, cy, col_w, box_h, cidx))
                cy += box_h
            rx += col_w
            rw = max(0.0, rw - col_w)
        else:
            row_h = min(rh, row_area / rw)
            cx = rx
            for node, area, cidx in row:
                box_w = area / row_h if row_h > 0 else 0
                rects.append(TreemapRect(node, cx, ry, box_w, row_h, cidx))
                cx += box_w
            ry += row_h
            rh = max(0.0, rh - row_h)

    current_row: list[tuple[SpaceNode, float, int]] = []
    for entry in scaled:
        short_side = min(rw, rh)
        if not current_row:
            current_row.append(entry)
            continue
        if worst_aspect(current_row + [entry], short_side) <= worst_aspect(current_row, short_side):
            current_row.append(entry)
        else:
            layout_row(current_row)
            current_row = [entry]
    if current_row:
        layout_row(current_row)
    return rects


@dataclass(frozen=True)
class GrowthEntry:
    path: str
    old_bytes: int
    new_bytes: int
    delta_bytes: int


def save_snapshot(root: SpaceNode, dest_path: Path) -> Path:
    """Save folder sizes from *root* as a compact JSON snapshot for later growth comparison."""
    folders: dict[str, list[int]] = {}
    for d in root.iter_dirs():
        folders[str(d.path)] = [d.size_bytes, d.file_count]
    payload = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "root": str(root.path),
        "total_bytes": root.size_bytes,
        "folders": folders,
    }
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_path.with_suffix(dest_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(dest_path)
    return dest_path


def load_snapshot(src_path: Path) -> dict:
    data = json.loads(src_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "folders" not in data:
        raise ValueError("Invalid DiskSprite snapshot file.")
    return data


def diff_snapshots(old_snapshot: dict, current_root: SpaceNode, limit: int = 100) -> list[GrowthEntry]:
    """Compare a saved snapshot against *current_root* and return biggest folder size changes."""
    old_folders: dict[str, list[int]] = old_snapshot.get("folders", {})
    old_norm = {os.path.normcase(k): (k, int(v[0])) for k, v in old_folders.items() if isinstance(v, list) and v}

    cur_norm: dict[str, tuple[str, int]] = {}
    for d in current_root.iter_dirs():
        cur_norm[os.path.normcase(str(d.path))] = (str(d.path), d.size_bytes)

    entries: list[GrowthEntry] = []
    all_keys = set(old_norm.keys()) | set(cur_norm.keys())
    for key in all_keys:
        old_label, old_sz = old_norm.get(key, ("", 0))
        cur_label, cur_sz = cur_norm.get(key, ("", 0))
        delta = cur_sz - old_sz
        if delta != 0:
            entries.append(
                GrowthEntry(
                    path=cur_label or old_label,
                    old_bytes=old_sz,
                    new_bytes=cur_sz,
                    delta_bytes=delta,
                )
            )
    entries.sort(key=lambda e: (-e.delta_bytes, -abs(e.delta_bytes), e.path.lower()))
    return entries[: max(1, limit)]


def list_available_drives() -> list[tuple[str, Path, int, int]]:
    """Return available drives as (label, root_path, free_bytes, total_bytes)."""
    drives: list[tuple[str, Path, int, int]] = []
    if sys.platform == "win32":
        bitmask = 0
        try:
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        except Exception:
            bitmask = 0
        for idx in range(26):
            letter = chr(ord("A") + idx)
            if bitmask and not (bitmask & (1 << idx)):
                continue
            root = Path(f"{letter}:\\")
            if not root.exists():
                continue
            try:
                usage = shutil.disk_usage(root)
                label = f"{letter}:\\  ({format_size(usage.free).strip()} free / {format_size(usage.total).strip()})"
                drives.append((label, root, usage.free, usage.total))
            except OSError:
                drives.append((f"{letter}:\\", root, 0, 0))
    else:
        for candidate in (Path("/"), Path.home()):
            if candidate.exists():
                try:
                    usage = shutil.disk_usage(candidate)
                    label = f"{candidate}  ({format_size(usage.free).strip()} free / {format_size(usage.total).strip()})"
                    drives.append((label, candidate, usage.free, usage.total))
                except OSError:
                    drives.append((str(candidate), candidate, 0, 0))
    return drives


def find_low_space_drives(
    drives: list[tuple[str, Path, int, int]],
    threshold_pct: float = 10.0,
) -> list[tuple[Path, float, int, int]]:
    """Return drives whose free space percentage is below *threshold_pct*."""
    alerts: list[tuple[Path, float, int, int]] = []
    seen: set[str] = set()
    for _, root, free_b, total_b in drives:
        if total_b <= 0:
            continue
        key = os.path.normcase(str(root))
        if key in seen:
            continue
        seen.add(key)
        free_pct = (free_b / total_b) * 100.0
        if free_pct < threshold_pct:
            alerts.append((root, free_pct, free_b, total_b))
    alerts.sort(key=lambda item: item[1])
    return alerts


def deduplicate_nested_paths(paths: list[Path]) -> list[Path]:
    """Drop paths that are descendants of another selected path to avoid double deletion."""
    normalized = [(Path(os.path.abspath(str(p))), p) for p in paths]
    normalized.sort(key=lambda pair: len(pair[0].parts))
    kept: list[tuple[Path, Path]] = []
    for abs_p, orig_p in normalized:
        if any(abs_p == existing or existing in abs_p.parents for existing, _ in kept):
            continue
        kept.append((abs_p, orig_p))
    return [orig for _, orig in kept]


def _handle_remove_readonly(func, path, exc):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        raise exc


def _send_to_recycle_bin_win32(path: Path) -> None:
    """Move *path* to the Windows Recycle Bin using SHFileOperationW (FOF_ALLOWUNDO)."""
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400

    abs_str = os.path.abspath(str(path))
    p_from = ctypes.create_unicode_buffer(abs_str + "\0\0")
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(p_from, wintypes.LPCWSTR)
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT

    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if res != 0 or op.fAnyOperationsAborted:
        raise OSError(f"Recycle Bin operation failed (code {res})")


def _recycle_path(path: Path) -> None:
    if sys.platform == "win32":
        _send_to_recycle_bin_win32(path)
        return
    raise NotImplementedError("Recycle Bin is only supported on Windows.")


@dataclass
class DeleteReport:
    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    dry_run: bool = False
    recycled: bool = False


def delete_paths(
    paths: list[Path],
    dry_run: bool = False,
    use_recycle_bin: bool = False,
) -> DeleteReport:
    """Safely delete (or recycle on Windows) selected files/folders without following links."""
    report = DeleteReport(dry_run=dry_run, recycled=use_recycle_bin and sys.platform == "win32")
    allowed: list[Path] = []
    for p in paths:
        if is_drive_root(p):
            report.failed.append((p, "Refusing to delete a drive root."))
        else:
            allowed.append(p)
    targets = deduplicate_nested_paths(allowed)

    for target in targets:
        if dry_run:
            report.deleted.append(target)
            continue
        try:
            if is_reparse_or_link(target):
                try:
                    os.unlink(target)
                except OSError:
                    # On Windows, directory junctions/symlinks are removed via os.rmdir without touching the target.
                    os.rmdir(target)
            elif use_recycle_bin and sys.platform == "win32":
                _recycle_path(target)
            elif target.is_dir():
                shutil.rmtree(target, onexc=_handle_remove_readonly)
            else:
                try:
                    target.unlink()
                except PermissionError:
                    os.chmod(target, stat.S_IWRITE)
                    target.unlink()
            report.deleted.append(target)
        except Exception as exc:
            report.failed.append((target, str(exc)))

    return report


def format_tree_report(root: SpaceNode, max_depth: int | None = 4) -> str:
    """Render a scanned SpaceNode tree as an indented text report for log export."""
    lines = [
        f"DISKSPRITE SPACE HOGS REPORT // {root.path}",
        f"TOTAL: {format_size(root.size_bytes).strip()}  |  "
        f"FOLDERS: {root.dir_count:,}  |  FILES: {root.file_count:,}  |  "
        f"SKIPPED: {root.error_count:,}",
        "-" * 78,
    ]
    total = max(root.size_bytes, 1)

    def emit(node: SpaceNode, depth: int) -> None:
        pct = (node.size_bytes / total) * 100.0
        indent = "  " * depth
        kind = "[LINK]" if node.is_link else ("[DIR]" if node.is_dir else "[FILE]")
        lines.append(f"{format_size(node.size_bytes)}  ({pct:5.1f}%)  {indent}{kind} {node.name}")
        if node.is_dir and (max_depth is None or depth < max_depth):
            for child in node.children:
                emit(child, depth + 1)

    emit(root, 0)
    return "\n".join(lines) + "\n"
