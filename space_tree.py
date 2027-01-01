"""Recursive folder-tree scanner and safe deletion helpers for DiskSprite Space Hogs."""

from __future__ import annotations

from dataclasses import dataclass, field
import ctypes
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
    val = float(max(0, num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(val) < 1024.0:
            return f"{val:6.1f} {unit}"
        val /= 1024.0
    return f"{val:6.1f} PB"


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
        node = SpaceNode(path=path, name=display_name, is_dir=True, parent=parent)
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
                            sz = entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            node.error_count += 1
                            continue
                        file_node = SpaceNode(
                            path=child_path,
                            name=entry.name,
                            is_dir=False,
                            size_bytes=sz,
                            file_count=1,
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
        try:
            sz = os.lstat(root_resolved).st_size
        except OSError:
            pass
        node = SpaceNode(
            path=root_resolved,
            name=root_resolved.name or str(root_resolved),
            is_dir=False,
            is_link=is_reparse_or_link(root_resolved),
            size_bytes=sz,
            file_count=0 if is_reparse_or_link(root_resolved) else 1,
        )
        return ScanResult(root=node, cancelled=False, elapsed_sec=time.monotonic() - start)

    root_node = walk_dir(root_resolved, None)
    emit(str(root_resolved), force=True)
    return ScanResult(root=root_node, cancelled=cancelled, elapsed_sec=time.monotonic() - start)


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


@dataclass
class DeleteReport:
    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    dry_run: bool = False


def delete_paths(paths: list[Path], dry_run: bool = False) -> DeleteReport:
    """Safely delete selected files/folders without following symlinks or junctions."""
    report = DeleteReport(dry_run=dry_run)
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
                    # On Windows, directory junctions are removed via os.rmdir without touching the target.
                    os.rmdir(target)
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
