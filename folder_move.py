"""Two-phase folder moves. Never recursively delete either copy."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import uuid


def snapshot(root):
    result = {}
    def visit(path):
        info = path.lstat()
        if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"Cannot move a link: {path}")
        name = path.relative_to(root)
        if path.is_dir():
            result[name] = None
            for child in path.iterdir():
                visit(child)
        else:
            with path.open("rb") as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                result[name] = digest.digest()
    visit(root)
    return result


def copy_verified(source, dest):
    before = snapshot(source)
    dest.mkdir()
    result = subprocess.run(["robocopy", str(source), str(dest), "/E", "/COPY:DATS",
                             "/XJ", "/R:1", "/W:1"], capture_output=True)
    if result.returncode >= 8 or snapshot(dest) != before or snapshot(source) != before:
        raise OSError(f"Copy incomplete or files changed. Check {dest}")
    return before


def transfer(src, target, journal, undo=False):
    if not src.is_absolute() or not target.is_absolute() or not src.name or not target.name:
        raise ValueError("Select absolute folder paths below the drive root")
    src = src.parent.resolve(strict=True) / src.name
    target = target.parent.resolve(strict=True) / target.name
    if src == target or src in target.parents or target in src.parents:
        raise ValueError("Folders cannot overlap")
    if any(root in journal.resolve().parents for root in (src, target)):
        raise ValueError("Launch DiskSprite outside the selected folders")
    if undo:
        if not os.path.isjunction(src) or not target.is_dir() or target.resolve() != target or not src.samefile(target):
            raise ValueError("The junction no longer matches its recorded target")
    elif not src.is_dir() or os.path.lexists(target):
        raise ValueError("Select an existing source and a new destination")
    backup = src.with_name(src.name + ".rollback-" + uuid.uuid4().hex)
    with journal.open("x", encoding="utf8") as f:
        json.dump(dict(source=str(src), target=str(target), backup=str(backup), undo=undo), f)
        f.flush()
        os.fsync(f.fileno())
    try:
        if undo:
            expected = copy_verified(target, backup)
            if not os.path.isjunction(src) or not src.samefile(target):
                raise ValueError("Junction changed during restore")
            # Rename the junction itself, keeping it available for rollback.
            link = backup.with_name(backup.name + ".junction")
            src.rename(link)
            try:
                if snapshot(target) != expected:
                    raise OSError("Target changed during restore")
                backup.rename(src)
            except Exception:
                link.rename(src)
                raise
            link.rmdir()
            return target
        expected = copy_verified(src, target)
        src.rename(backup)
        try:
            if snapshot(backup) != expected:
                raise OSError("Source changed during move")
            import _winapi
            _winapi.CreateJunction(str(target), str(src))
        except Exception:
            backup.rename(src)
            raise
        return backup
    except Exception:
        # Keep the journal when manual recovery may be needed.
        if (undo and os.path.isjunction(src)) or (not undo and src.is_dir() and not backup.exists()):
            journal.unlink(missing_ok=True)
        raise
