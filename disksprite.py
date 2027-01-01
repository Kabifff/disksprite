import ctypes
from folder_move import transfer
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk

from updater import (
    RELEASES_PAGE_URL,
    UPDATE_INTERVAL_24H,
    UPDATE_INTERVAL_LABELS,
    UPDATE_MODE_AUTO_CHECK,
    UPDATE_MODE_AUTO_INSTALL,
    UPDATE_MODE_LABELS,
    UPDATE_MODE_MANUAL,
    VALID_UPDATE_INTERVALS,
    UpdateCheckResult,
    check_for_updates,
    download_update_asset,
    launch_windows_update_install,
    load_local_build_info,
    load_update_config,
    normalize_update_interval,
    normalize_update_mode,
    save_update_config,
    should_run_scheduled_check,
    update_storage_dir,
)

try:
    import winsound
except ImportError:
    winsound = None

VERSION = "1.3.0"
WARP_DB = Path("warped_folders.json")
DEFAULT_THEME = "ATOMIC AGE (1950s)"

# "accents" gives each tab its own color. "retro" switches on the 1950s styling:
# script wordmark, sunburst banner, period fonts and labels without brackets.
THEMES = {
    DEFAULT_THEME: {
        "bg": "#efe3c8",
        "panel": "#faf2de",
        "fg": "#3b2e2a",
        "dim": "#d9c9a3",
        "scan": "#4f8a87",
        "sweep": "#619a95",
        "accent": "#3b2e2a",
        "warn": "#9a3d2c",
        "border": "#3b2e2a",
        "banner_fg": "#faf0da",
        "accents": ["#dc8f79", "#e0b75f", "#a9b685", "#86b3ab", "#97b4c6", "#bfa3b9", "#e3ad9f"],
        "retro": True,
    },
    "PIP-GREEN (FO3/4)": {
        "bg": "#0a120a",
        "panel": "#101f10",
        "fg": "#39ff14",
        "dim": "#1f7a1f",
        "scan": "#0d1a0d",
        "sweep": "#1a3d1a",
        "accent": "#80ff66",
        "warn": "#ffcc00",
        "border": "#2ea02e",
    },
    "MOJAVE AMBER (FNV)": {
        "bg": "#140e05",
        "panel": "#211608",
        "fg": "#ffb642",
        "dim": "#8c5d19",
        "scan": "#1a1106",
        "sweep": "#3b250a",
        "accent": "#ffd27f",
        "warn": "#ff5533",
        "border": "#cc8422",
    },
    "VAULT-TEC (BLUE/GOLD)": {
        "bg": "#081426",
        "panel": "#0f2342",
        "fg": "#ffd43b",
        "dim": "#3b82f6",
        "scan": "#0b1b33",
        "sweep": "#193b6b",
        "accent": "#60a5fa",
        "warn": "#ff6b6b",
        "border": "#eab308",
    },
}


def resource_path(filename: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / filename


def load_fonts():
    """Make the bundled fonts available to this process only, without installing them."""
    if sys.platform != "win32":
        return
    for path in resource_path("assets/fonts").glob("*.ttf"):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, 0)  # FR_PRIVATE
        except Exception:
            pass


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def format_bytes(num: int) -> str:
    val = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(val) < 1024.0:
            return f"{val:6.1f} {unit}"
        val /= 1024.0
    return f"{val:6.1f} PB"


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


class DiskSpriteApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"DiskSprite {VERSION}")
        self.geometry("1040x780")
        self.minsize(900, 660)

        ico = resource_path("disksprite.ico")
        if ico.exists():
            try:
                self.iconbitmap(default=str(ico))
            except Exception:
                pass

        self.current_theme = tk.StringVar(value=DEFAULT_THEME)
        self.scanlines_on = tk.BooleanVar(value=True)
        self.dry_run = tk.BooleanVar(value=False)
        self.audio_on = tk.BooleanVar(value=True)
        self.sweep_y = 0
        self.orbit = 0.0
        self.tab_buttons = []
        try:
            self.sprite_img = tk.PhotoImage(file=str(resource_path("assets/sprite.png")))
        except tk.TclError:
            self.sprite_img = None

        self.style = ttk.Style(self)
        self.style.theme_use("clam")

        self.warp_records = self._load_warp_db()
        self.dupe_paths = []
        self.update_config = load_update_config()
        self.last_update_result: UpdateCheckResult | None = None
        self._update_busy = False
        self._update_dialog = None
        self._build_ui()
        self.apply_theme()
        self._animate_crt()
        self.after(3500, lambda: self._maybe_run_auto_update_check(is_startup=True))
        self._schedule_update_heartbeat()

    # ---------- Helpers ----------
    def beep(self, freq: int = 880, dur: int = 35):
        if self.audio_on.get() and winsound:
            threading.Thread(target=lambda: self._safe_beep(freq, dur), daemon=True).start()

    @staticmethod
    def _safe_beep(freq: int, dur: int):
        try:
            winsound.Beep(freq, dur)
        except Exception:
            pass

    def relaunch_as_admin(self):
        if is_admin():
            return
        self.beep(660, 60)
        try:
            params = " ".join(f'"{a}"' for a in sys.argv)
            ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
            self.destroy()
        except Exception as exc:
            messagebox.showerror("ELEVATION FAILED", str(exc))

    def _export_text(self, content: str, prefix: str):
        self.beep(1040, 40)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            initialfile=f"DiskSprite_{prefix}_{ts}.txt",
            filetypes=[("Holotape Log (*.txt)", "*.txt"), ("All Files", "*.*")],
        )
        if path:
            Path(path).write_text(content, encoding="utf-8")
            self.status_var.set(f"HOLOTAPE EXPORTED: {path}")

    def _load_warp_db(self) -> list:
        if WARP_DB.exists():
            try:
                return json.loads(WARP_DB.read_text(encoding="utf-8"))
            except Exception:
                return []
        return []

    def _save_warp_db(self):
        temp = WARP_DB.with_suffix(".tmp")
        temp.write_text(json.dumps(self.warp_records, indent=2), encoding="utf-8")
        temp.replace(WARP_DB)

    # ---------- UI Construction ----------
    def _build_ui(self):
        self.crt_canvas = tk.Canvas(self, height=58, highlightthickness=2, bd=0)
        self.crt_canvas.pack(fill="x", padx=10, pady=(10, 4))
        self.crt_canvas.bind("<Configure>", lambda e: self._draw_crt_banner())

        self.header = tk.Frame(self, bd=2, relief="ridge", padx=10, pady=5)
        self.header.pack(fill="x", padx=10, pady=(0, 4))

        if is_admin():
            self.admin_widget = tk.Label(self.header, text="[ ADMIN: GRANTED ]", font=("Consolas", 10, "bold"))
        else:
            self.admin_widget = tk.Button(
                self.header,
                text="[ ADMIN: LIMITED — CLICK TO ELEVATE ]",
                command=self.relaunch_as_admin,
                font=("Consolas", 9, "bold"),
                relief="ridge",
                bd=2,
                cursor="hand2",
            )
        self.admin_widget.label = self.admin_widget.cget("text").strip("[ ]")
        self.admin_widget.pack(side="left")

        right_hdr = tk.Frame(self.header)
        right_hdr.pack(side="right")

        self.dry_chk = tk.Checkbutton(right_hdr, text="DRY RUN", variable=self.dry_run, font=("Consolas", 9, "bold"))
        self.dry_chk.pack(side="left", padx=(0, 10))

        self.audio_chk = tk.Checkbutton(right_hdr, text="AUDIO", variable=self.audio_on, font=("Consolas", 9, "bold"))
        self.audio_chk.pack(side="left", padx=(0, 10))

        self.crt_chk = tk.Checkbutton(
            right_hdr, text="CRT", variable=self.scanlines_on, command=self._draw_crt_banner, font=("Consolas", 9, "bold")
        )
        self.crt_chk.pack(side="left", padx=(0, 10))

        self.theme_menu = ttk.Combobox(
            right_hdr,
            textvariable=self.current_theme,
            values=list(THEMES.keys()),
            state="readonly",
            width=22,
            font=("Consolas", 9, "bold"),
        )
        self.theme_menu.pack(side="left")
        self.theme_menu.bind("<<ComboboxSelected>>", lambda e: self.apply_theme())

        self.update_btn = self._make_btn(right_hdr, "UPDATES", self.open_update_dialog)
        self.update_btn.pack(side="left", padx=(8, 0))

        self.tab_strip = tk.Frame(self)
        self.tab_strip.pack(fill="x", padx=10, pady=(6, 0))
        self.accent_bar = tk.Frame(self, height=6)
        self.accent_bar.pack(fill="x", padx=10)

        # The strip above replaces the notebook's own tabs, which cannot be colored one by one.
        self.style.layout("Strip.TNotebook.Tab", [])
        self.nb = ttk.Notebook(self, style="Strip.TNotebook")
        self.nb.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self.nb.enable_traversal()
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._paint_tabs())

        self.tab_clean = tk.Frame(self.nb)
        self.tab_warp = tk.Frame(self.nb)
        self.tab_opt = tk.Frame(self.nb)
        self.tab_hogs = tk.Frame(self.nb)
        self.tab_unwarp = tk.Frame(self.nb)
        self.tab_dupes = tk.Frame(self.nb)
        self.tab_health = tk.Frame(self.nb)

        pages = (
            (self.tab_clean, "CLEAN"), (self.tab_warp, "WARP"), (self.tab_opt, "OPTIMIZE"),
            (self.tab_hogs, "SPACE HOGS"), (self.tab_unwarp, "UNWARP"),
            (self.tab_dupes, "DUPLICATES"), (self.tab_health, "DRIVE CND"),
        )
        for i, (page, name) in enumerate(pages):
            self.nb.add(page, text=name)
            page.accent_index = i
            btn = tk.Button(
                self.tab_strip, command=lambda p=page: self.nb.select(p), font=("Consolas", 9, "bold"),
                relief="flat", bd=0, pady=7, cursor="hand2",
            )
            btn.label = name
            btn.pack(side="left", fill="both", expand=True, padx=(0 if i == 0 else 3, 0))
            self.tab_buttons.append(btn)

        self._build_clean_tab()
        self._build_warp_tab()
        self._build_optimize_tab()
        self._build_hogs_tab()
        self._build_unwarp_tab()
        self._build_dupes_tab()
        self._build_health_tab()

        self.status_var = tk.StringVar(value=f"READY // DISKSPRITE v{VERSION} ONLINE")
        self.status_bar = tk.Label(
            self, textvariable=self.status_var, anchor="w", font=("Consolas", 10), bd=2, relief="sunken", padx=10, pady=5
        )
        self.status_bar.pack(side="bottom", fill="x", padx=10, pady=(2, 10), before=self.nb)

    def _draw_crt_banner(self):
        t = THEMES[self.current_theme.get()]
        c = self.crt_canvas
        if t.get("retro"):
            self._draw_retro_banner(t)
            return
        w = max(c.winfo_width(), 900)
        h = 58
        c.delete("all")
        c.configure(bg=t["panel"], highlightbackground=t["border"])
        if self.scanlines_on.get():
            c.create_rectangle(0, self.sweep_y, w, self.sweep_y + 10, fill=t["sweep"], outline="")
            for y in range(0, h, 3):
                c.create_line(0, y, w, y, fill=t["scan"])
        c.create_text(
            16, 20, anchor="w",
            text=f">> DISKSPRITE v{VERSION} // ROBCO INDUSTRIES UNIFIED STORAGE CONSOLE",
            fill=t["accent"], font=("Consolas", 13, "bold"),
        )
        c.create_text(
            16, 42, anchor="w",
            text="OS: WINDOWS 11   |   MODULES: CLEAN • WARP • TRIM • HOGS • DUPES • CND   |   GPL-3.0",
            fill=t["fg"], font=("Consolas", 9),
        )

    def _draw_retro_banner(self, t):
        c = self.crt_canvas
        w, h = max(c.winfo_width(), 200), 96
        c.delete("all")
        c.configure(bg=t["scan"], highlightbackground=t["border"])
        cx, cy = 62, 50
        for i in range(18):
            a, b = math.tau * i / 18, math.tau * (i + 0.5) / 18
            c.create_polygon(cx, cy, cx + 2200 * math.cos(a), cy + 2200 * math.sin(a),
                             cx + 2200 * math.cos(b), cy + 2200 * math.sin(b), fill=t["sweep"], outline="")
        coral, mustard, _, _, blue, _, rose = t["accents"]
        if w > 760:
            for x, y, size, color, flip in ((w - 70, 26, 34, coral, 1), (w - 150, 66, 28, mustard, -1),
                                            (w - 232, 28, 24, rose, 1)):
                self._boomerang(x, y, size, color, flip)
            for x, y, size, color in ((w - 28, 70, 15, mustard), (w - 196, 72, 10, t["banner_fg"]),
                                      (w - 112, 24, 9, t["banner_fg"]), (w - 270, 66, 12, blue)):
                self._starburst(x, y, size, color)
        if self.sprite_img:
            c.create_image(cx, cy - 1, image=self.sprite_img)
        c.create_text(122, 38, anchor="w", text="DiskSprite", fill=t["banner_fg"], font=("Yellowtail", 34))
        c.create_text(124, 76, anchor="w", text="THE MODERN WAY TO A TIDY DRIVE", fill=t["banner_fg"],
                      font=("Jost", 10, "bold"))
        self._move_satellite(t)

    def _boomerang(self, x, y, size, color, flip):
        shape = ((-1, 0.55), (-0.35, -0.5), (0, -0.72), (0.35, -0.5), (1, 0.55), (0.78, 0.66), (0, -0.08), (-0.78, 0.66))
        points = [v for px, py in shape for v in (x + px * size, y + py * size * flip)]
        self.crt_canvas.create_polygon(points, fill=color, outline="", smooth=True)

    def _starburst(self, x, y, size, color):
        for i in range(8):
            r = size if i % 2 == 0 else size * 0.6
            dx, dy = r * math.cos(math.pi * i / 8), r * math.sin(math.pi * i / 8)
            self.crt_canvas.create_line(x - dx, y - dy, x + dx, y + dy, fill=color, width=2)

    def _move_satellite(self, t):
        """A small satellite that crosses the banner's lower edge on a shallow arc."""
        c = self.crt_canvas
        c.delete("satellite")
        if not self.scanlines_on.get():
            return
        left, right = 440, max(c.winfo_width(), 200) - 300
        if right - left < 80:
            return
        x = left + (right - left) * self.orbit
        y = 72 - 40 * math.sin(math.pi * self.orbit)
        for dx, dy in ((-15, 5), (-15, -1), (-12, -8)):
            c.create_line(x, y, x + dx, y + dy, fill=t["banner_fg"], width=1, tags="satellite")
        c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=t["accents"][1], outline="", tags="satellite")

    def _animate_crt(self):
        t = THEMES[self.current_theme.get()]
        if t.get("retro"):
            self.orbit = (self.orbit + 0.006) % 1.0
            self._move_satellite(t)
        elif self.scanlines_on.get():
            self.sweep_y = (self.sweep_y + 2) % 58
            self._draw_crt_banner()
        self.after(90, self._animate_crt)

    def _make_btn(self, parent, text, command):
        def wrapped():
            self.beep(880, 28)
            command()
        btn = tk.Button(
            parent, text=f"[ {text} ]", command=wrapped, font=("Consolas", 9, "bold"),
            relief="ridge", bd=2, padx=8, pady=4, cursor="hand2",
        )
        btn.label = text
        btn.danger = text in ("PURGE SELECTED", "DELETE SELECTED")
        return btn

    def _pick_dir(self, entry):
        path = filedialog.askdirectory()
        if path:
            entry.delete(0, "end")
            entry.insert(0, path)

    # ---------- Tab 1: CLEAN (Deep Cache Presets) ----------
    def _build_clean_tab(self):
        top = tk.Frame(self.tab_clean, padx=12, pady=8)
        top.pack(fill="x")
        tk.Label(top, text="DEEP CACHE & JUNK PRESETS", font=("Consolas", 11, "bold")).pack(side="left")
        self._make_btn(top, "PURGE SELECTED", self.purge_junk).pack(side="right", padx=4)
        self._make_btn(top, "SCAN PRESETS", self.scan_junk).pack(side="right", padx=4)

        presets = tk.Frame(self.tab_clean, padx=12, pady=4)
        presets.pack(fill="x")
        self.chk_temp = tk.BooleanVar(value=True)
        self.chk_recycle = tk.BooleanVar(value=False)
        self.chk_winupd = tk.BooleanVar(value=False)
        self.chk_shaders = tk.BooleanVar(value=False)
        self.chk_dev = tk.BooleanVar(value=False)

        for text, var in (
            ("Temp Folders", self.chk_temp),
            ("Recycle Bin", self.chk_recycle),
            ("Win Update Cache", self.chk_winupd),
            ("GPU Shader Cache", self.chk_shaders),
            ("Dev/AI Caches (pip/Gradle/HF)", self.chk_dev),
        ):
            tk.Checkbutton(presets, text=text, variable=var, font=("Consolas", 9, "bold")).pack(side="left", padx=8)

        self.clean_log = tk.Text(self.tab_clean, font=("Consolas", 10), bd=2, relief="sunken")
        self.clean_log.pack(fill="both", expand=True, padx=12, pady=(4, 12))
        self.junk_files = []

    def _selected_clean_dirs(self) -> list[Path]:
        dirs = []
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        home = Path.home()
        if self.chk_temp.get():
            dirs += [Path(tempfile.gettempdir()), Path(os.environ.get("WINDIR", "C:\\Windows")) / "Temp"]
        if self.chk_winupd.get():
            dirs.append(Path(os.environ.get("WINDIR", "C:\\Windows")) / "SoftwareDistribution" / "Download")
        if self.chk_shaders.get():
            dirs += [local / "AMD" / "DxCache", local / "NVIDIA" / "DXCache", local / "D3DSCache"]
        if self.chk_dev.get():
            dirs += [local / "pip" / "Cache", home / ".gradle" / "caches", home / ".cache" / "huggingface" / "hub"]
        return [d for d in dirs if d.exists()]

    def scan_junk(self):
        self.clean_log.delete("1.0", "end")
        self.junk_files.clear()
        total = 0
        for folder in self._selected_clean_dirs():
            self.clean_log.insert("end", f">> SCANNING: {folder}\n")
            for item in folder.glob("*"):
                try:
                    size = item.stat().st_size if item.is_file() else 0
                    self.junk_files.append(item)
                    total += size
                except Exception:
                    pass
        if self.chk_recycle.get():
            self.clean_log.insert("end", ">> QUEUED: Windows Recycle Bin\n")
        self.clean_log.insert("end", f"\nFOUND {len(self.junk_files)} ITEMS // EST. {format_bytes(total)}\n")
        self.status_var.set(f"CLEAN SCAN COMPLETE: {len(self.junk_files)} ITEMS")

    def purge_junk(self):
        if self.dry_run.get():
            self.clean_log.insert("end", f"\n[DRY RUN] WOULD PURGE {len(self.junk_files)} ITEMS"
                                         f"{' + RECYCLE BIN' if self.chk_recycle.get() else ''}.\n")
            self.status_var.set("DRY RUN: NO FILES DELETED")
            return
        removed = 0
        for item in list(self.junk_files):
            try:
                if item.is_file() or item.is_symlink():
                    item.unlink()
                elif item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                removed += 1
            except Exception:
                pass
        if self.chk_recycle.get():
            subprocess.run(["powershell", "-NoProfile", "-Command", "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"], capture_output=True)
            self.clean_log.insert("end", ">> EMPTIED RECYCLE BIN.\n")
        self.clean_log.insert("end", f"\n>> PURGED {removed} ITEMS.\n")
        self.status_var.set(f"PURGE COMPLETE: {removed} ITEMS REMOVED")
        self.beep(1100, 60)

    # ---------- Tab 2: WARP ----------
    def _build_warp_tab(self):
        frm = tk.Frame(self.tab_warp, padx=16, pady=16)
        frm.pack(fill="both", expand=True)

        tk.Label(frm, text="SOURCE FOLDER (TO RELOCATE):", font=("Consolas", 10, "bold")).grid(row=0, column=0, sticky="w", pady=6)
        self.warp_src = tk.Entry(frm, width=62, font=("Consolas", 10))
        self.warp_src.grid(row=0, column=1, padx=8)
        self._make_btn(frm, "BROWSE", lambda: self._pick_dir(self.warp_src)).grid(row=0, column=2)

        tk.Label(frm, text="DESTINATION PARENT DRIVE/DIR:", font=("Consolas", 10, "bold")).grid(row=1, column=0, sticky="w", pady=6)
        self.warp_dst = tk.Entry(frm, width=62, font=("Consolas", 10))
        self.warp_dst.grid(row=1, column=1, padx=8)
        self._make_btn(frm, "BROWSE", lambda: self._pick_dir(self.warp_dst)).grid(row=1, column=2)

        self._make_btn(frm, "EXECUTE WARP (ROBOCOPY + MKLINK /J)", self.run_warp).grid(row=2, column=1, sticky="w", pady=14)

        self.warp_log = tk.Text(frm, height=16, font=("Consolas", 10), bd=2, relief="sunken")
        self.warp_log.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=8)
        frm.rowconfigure(3, weight=1)
        frm.columnconfigure(1, weight=1)

    def run_warp(self):
        src = Path(self.warp_src.get().strip())
        dst_parent = Path(self.warp_dst.get().strip())
        if not src.exists() or not dst_parent.exists():
            messagebox.showerror("WARP ERROR", "Select valid source and destination directories.")
            return
        target = dst_parent / src.name
        if self.dry_run.get():
            self.warp_log.insert("end", f"[DRY RUN] WOULD ROBOCOPY: {src} -> {target}\n")
            self.warp_log.insert("end", f"[DRY RUN] WOULD MKLINK /J: {src} ==> {target}\n")
            return
        self.warp_log.insert("end", f">> WARPING {src} -> {target}\n")

        self._move_folder(src, target)

    def _move_folder(self, src, target, record=None):
        journal = WARP_DB.with_suffix(".pending.json")
        if journal.exists():
            messagebox.showerror("Recovery needed", f"Check the interrupted move in {journal.resolve()} before moving more folders.")
            return
        if not messagebox.askokcancel("Move folder", "Close programs using these files. A rollback copy will remain until you verify the new folder and remove the copy yourself."):
            return

        def finish(backup):
            try:
                if record is None:
                    self.warp_records.append({"source": str(src), "target": str(target)})
                else:
                    self.warp_records.remove(record)
                self._save_warp_db()
                journal.unlink()
                self.refresh_unwarp_list()
            except Exception as exc:
                messagebox.showerror("Recovery needed", f"{exc}. See {journal.resolve()}")
                return
            text = f"Move complete. Rollback copy retained at {backup}"
            self.status_var.set(text)
            self.warp_log.insert("end", text + "\n")
            messagebox.showinfo("Move complete", text)

        def worker():
            try:
                backup = transfer(src, target, journal, undo=record is not None)
            except Exception as exc:
                self.after(0, messagebox.showerror, "Move stopped", str(exc))
                return
            self.after(0, finish, backup)

        threading.Thread(target=worker, daemon=True).start()

    # ---------- Tab 3: OPTIMIZE ----------
    def _build_optimize_tab(self):
        frm = tk.Frame(self.tab_opt, padx=16, pady=16)
        frm.pack(fill="both", expand=True)

        top = tk.Frame(frm)
        top.pack(fill="x", pady=(0, 10))
        tk.Label(top, text="DRIVE LETTER (e.g. C:):", font=("Consolas", 10, "bold")).pack(side="left")
        self.opt_drive = tk.Entry(top, width=8, font=("Consolas", 11, "bold"))
        self.opt_drive.insert(0, "C:")
        self.opt_drive.pack(side="left", padx=8)
        self._make_btn(top, "RUN DEFRAG /O (TRIM / OPTIMIZE)", self.run_optimize).pack(side="left", padx=6)

        self.opt_log = tk.Text(frm, font=("Consolas", 10), bd=2, relief="sunken")
        self.opt_log.pack(fill="both", expand=True)

    def run_optimize(self):
        drive = self.opt_drive.get().strip()
        if self.dry_run.get():
            self.opt_log.insert("end", f"[DRY RUN] WOULD RUN: defrag.exe {drive} /O\n")
            return
        self.opt_log.insert("end", f">> OPTIMIZING {drive} (REQUIRES ADMIN)...\n")

        def worker():
            res = subprocess.run(["defrag.exe", drive, "/O"], capture_output=True, text=True)
            self.opt_log.insert("end", res.stdout + res.stderr + "\n>> DONE.\n")
            self.beep(1100, 60)

        threading.Thread(target=worker, daemon=True).start()

    # ---------- Tab 4: SPACE HOGS ----------
    def _build_hogs_tab(self):
        top = tk.Frame(self.tab_hogs, padx=12, pady=10)
        top.pack(fill="x")
        self.hogs_dir = tk.Entry(top, width=48, font=("Consolas", 10))
        self.hogs_dir.insert(0, str(Path.home()))
        self.hogs_dir.pack(side="left", padx=(0, 8))
        self._make_btn(top, "BROWSE", lambda: self._pick_dir(self.hogs_dir)).pack(side="left", padx=4)
        self._make_btn(top, "SCAN TOP FOLDERS", self.scan_hogs).pack(side="left", padx=4)
        self._make_btn(top, "EXPORT LOG", lambda: self._export_text(self.hogs_log.get("1.0", "end"), "SpaceHogs")).pack(side="right", padx=4)

        self.hogs_log = tk.Text(self.tab_hogs, font=("Consolas", 10), bd=2, relief="sunken")
        self.hogs_log.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    def scan_hogs(self):
        root = Path(self.hogs_dir.get().strip())
        if not root.exists():
            return
        self.hogs_log.delete("1.0", "end")
        self.hogs_log.insert("end", f">> ANALYZING {root}...\n")

        def worker():
            sizes = []
            for entry in root.iterdir():
                if entry.is_dir():
                    total = 0
                    for r, _, files in os.walk(entry):
                        for f in files:
                            try:
                                total += (Path(r) / f).stat().st_size
                            except Exception:
                                pass
                    sizes.append((total, entry.name))
            sizes.sort(reverse=True)
            for sz, name in sizes[:25]:
                self.hogs_log.insert("end", f"{format_bytes(sz)}  |  {name}\n")
            self.status_var.set("SPACE HOGS SCAN COMPLETE")
            self.beep(1100, 60)

        threading.Thread(target=worker, daemon=True).start()

    # ---------- Tab 5: UNWARP ----------
    def _build_unwarp_tab(self):
        top = tk.Frame(self.tab_unwarp, padx=12, pady=10)
        top.pack(fill="x")
        tk.Label(top, text="ACTIVE WARPED JUNCTIONS", font=("Consolas", 10, "bold")).pack(side="left")
        self._make_btn(top, "EXPORT LOG", lambda: self._export_text("\n".join(self.unwarp_list.get(0, "end")), "Unwarp")).pack(side="right", padx=4)
        self._make_btn(top, "REFRESH", self.refresh_unwarp_list).pack(side="right", padx=4)
        self._make_btn(top, "UNWARP SELECTED", self.run_unwarp).pack(side="right", padx=4)

        self.unwarp_list = tk.Listbox(self.tab_unwarp, font=("Consolas", 10), bd=2, relief="sunken")
        self.unwarp_list.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.refresh_unwarp_list()

    def refresh_unwarp_list(self):
        self.unwarp_list.delete(0, "end")
        for rec in self.warp_records:
            self.unwarp_list.insert("end", f"{rec['source']}  <==>  {rec['target']}")

    def run_unwarp(self):
        sel = self.unwarp_list.curselection()
        if not sel:
            return
        idx = sel[0]
        rec = self.warp_records[idx]
        src, tgt = Path(rec["source"]), Path(rec["target"])
        if self.dry_run.get():
            self.status_var.set(f"[DRY RUN] WOULD UNWARP: {tgt} -> {src}")
            return

        self._move_folder(src, tgt, rec)

    # ---------- Tab 6: DUPLICATE FILE HUNTER ----------
    def _build_dupes_tab(self):
        top = tk.Frame(self.tab_dupes, padx=12, pady=10)
        top.pack(fill="x")
        self.dupes_dir = tk.Entry(top, width=44, font=("Consolas", 10))
        self.dupes_dir.insert(0, str(Path.home() / "Downloads"))
        self.dupes_dir.pack(side="left", padx=(0, 8))
        self._make_btn(top, "BROWSE", lambda: self._pick_dir(self.dupes_dir)).pack(side="left", padx=4)
        self._make_btn(top, "SCAN DUPES", self.scan_dupes).pack(side="left", padx=4)
        self._make_btn(top, "DELETE SELECTED", self.delete_selected_dupes).pack(side="right", padx=4)

        self.dupes_list = tk.Listbox(self.tab_dupes, selectmode="extended", font=("Consolas", 9), bd=2, relief="sunken")
        self.dupes_list.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    def scan_dupes(self):
        root = Path(self.dupes_dir.get().strip())
        if not root.exists():
            return
        self.dupes_list.delete(0, "end")
        self.dupe_paths.clear()
        self.status_var.set(f"PASS 1/2: GROUPING BY SIZE IN {root}...")

        def worker():
            by_size = defaultdict(list)
            for r, _, files in os.walk(root):
                for f in files:
                    p = Path(r) / f
                    try:
                        sz = p.stat().st_size
                        if sz > 0:
                            by_size[sz].append(p)
                    except Exception:
                        pass

            self.status_var.set("PASS 2/2: HASHING SIZE MATCHES (SHA-256)...")
            by_hash = defaultdict(list)
            for sz, paths in by_size.items():
                if len(paths) < 2:
                    continue
                for p in paths:
                    try:
                        by_hash[(sz, sha256_file(p))].append(p)
                    except Exception:
                        pass

            found = 0
            for (sz, _), paths in by_hash.items():
                if len(paths) > 1:
                    for p in paths[1:]:  # Keep first copy, list extra duplicates
                        self.dupe_paths.append(p)
                        self.dupes_list.insert("end", f"{format_bytes(sz)}  |  {p}")
                        found += 1
            self.status_var.set(f"DUPLICATE SCAN COMPLETE: {found} EXTRA COPIES FOUND")
            self.beep(1100, 60)

        threading.Thread(target=worker, daemon=True).start()

    def delete_selected_dupes(self):
        idxs = list(self.dupes_list.curselection())
        if not idxs:
            return
        if self.dry_run.get():
            self.status_var.set(f"[DRY RUN] WOULD DELETE {len(idxs)} DUPLICATE FILES")
            return
        if not messagebox.askyesno("CONFIRM DELETE", f"Permanently delete {len(idxs)} selected duplicate file(s)?"):
            return
        deleted = 0
        for idx in reversed(idxs):
            p = self.dupe_paths[idx]
            try:
                p.unlink()
                self.dupe_paths.pop(idx)
                self.dupes_list.delete(idx)
                deleted += 1
            except Exception:
                pass
        self.status_var.set(f"DELETED {deleted} DUPLICATE FILE(S)")
        self.beep(1100, 60)

    # ---------- Tab 7: DRIVE HEALTH (CND BARS) ----------
    def _build_health_tab(self):
        top = tk.Frame(self.tab_health, padx=12, pady=10)
        top.pack(fill="x")
        tk.Label(top, text="PHYSICAL DRIVE CONDITION (S.M.A.R.T. / CND)", font=("Consolas", 11, "bold")).pack(side="left")
        self._make_btn(top, "REFRESH CND", self.scan_health).pack(side="right", padx=4)

        self.health_log = tk.Text(self.tab_health, font=("Consolas", 10), bd=2, relief="sunken")
        self.health_log.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.after(400, self.scan_health)

    def scan_health(self):
        self.health_log.delete("1.0", "end")
        self.health_log.insert("end", ">> QUERYING WINDOWS STORAGE RELIABILITY COUNTERS...\n\n")

        def worker():
            ps = (
                "Get-PhysicalDisk | ForEach-Object { "
                "$c = $_ | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; "
                "[PSCustomObject]@{ Name=$_.FriendlyName; Health=$_.HealthStatus; Media=$_.MediaType; "
                "SizeGB=[math]::Round($_.Size/1GB,1); Temp=$c.Temperature; Wear=$c.Wear } "
                "} | ConvertTo-Json"
            )
            res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
            try:
                data = json.loads(res.stdout) if res.stdout.strip() else []
                if isinstance(data, dict):
                    data = [data]
                for d in data:
                    wear = d.get("Wear")
                    cnd = max(0, 100 - int(wear)) if isinstance(wear, (int, float)) else (100 if d.get("Health") == "Healthy" else 40)
                    bars = max(1, min(20, cnd // 5))
                    gauge = "█" * bars + "░" * (20 - bars)
                    temp = f"{d['Temp']}°C" if d.get("Temp") is not None else "N/A"
                    self.health_log.insert(
                        "end",
                        f"DRIVE : {d.get('Name')} ({d.get('Media')}, {d.get('SizeGB')} GB)\n"
                        f"STATUS: {d.get('Health')}   |   TEMP: {temp}\n"
                        f"CND   : [{gauge}] {cnd}%\n"
                        f"{'-' * 66}\n",
                    )
            except Exception as exc:
                self.health_log.insert("end", f"!! UNABLE TO PARSE DRIVE DATA: {exc}\n{res.stderr}\n")

        threading.Thread(target=worker, daemon=True).start()

    # ---------- Software Updates (Manual, Opt-in Auto-Check, Opt-in Auto-Install) ----------
    def _schedule_update_heartbeat(self):
        self.after(15 * 60 * 1000, self._on_update_heartbeat)

    def _on_update_heartbeat(self):
        self._maybe_run_auto_update_check(is_startup=False)
        self._schedule_update_heartbeat()

    def _save_update_prefs(self, mode: str, check_on_startup: bool, interval_key: str):
        self.update_config["update_mode"] = normalize_update_mode(mode)
        self.update_config["update_check_on_startup"] = bool(check_on_startup)
        self.update_config["update_check_interval"] = normalize_update_interval(interval_key)
        save_update_config(self.update_config)
        self.status_var.set(
            f"UPDATE POLICY SAVED // {UPDATE_MODE_LABELS[self.update_config['update_mode']]}"
        )
        if (
            self.update_config["update_mode"] != UPDATE_MODE_MANUAL
            and self.last_update_result is None
            and self.update_config["update_check_on_startup"]
        ):
            self.after(300, lambda: self._maybe_run_auto_update_check(is_startup=True))

    def _maybe_run_auto_update_check(self, is_startup: bool = False):
        if self._update_busy:
            return
        if not should_run_scheduled_check(
            mode=self.update_config.get("update_mode", UPDATE_MODE_MANUAL),
            check_on_startup=bool(self.update_config.get("update_check_on_startup", True)),
            interval_key=str(self.update_config.get("update_check_interval", UPDATE_INTERVAL_24H)),
            last_check_ts=float(self.update_config.get("last_update_check_ts") or 0.0),
            now_ts=time.time(),
            is_startup=is_startup,
        ):
            return
        self._start_update_check(interactive=False)

    def _refresh_update_button(self):
        t = THEMES[self.current_theme.get()]
        retro = t.get("retro", False)
        res = self.last_update_result
        has_upd = bool(res and res.update_available and not res.skipped)
        lbl = "★ UPDATE READY" if has_upd else "UPDATES"
        self.update_btn.label = lbl
        self.update_btn.configure(
            text=lbl if retro else f"[ {lbl} ]",
            bg=t["warn"] if has_upd else (t["accents"][1] if retro else t["panel"]),
            fg=t["banner_fg"] if (has_upd and retro) else (t["bg"] if has_upd else t["fg"]),
        )

    def _start_update_check(self, interactive: bool = True):
        if self._update_busy:
            if interactive:
                self.open_update_dialog()
            return
        self._update_busy = True
        if interactive:
            self.status_var.set("CHECKING GITHUB RELEASES FOR DISKSPRITE UPDATES...")
            self._set_update_dialog_busy(True, "Checking GitHub Releases for DiskSprite updates...")

        cfg_snap = dict(self.update_config)

        def worker():
            try:
                result = check_for_updates(VERSION, config=cfg_snap)
                self.after(0, lambda r=result: self._on_update_check_ok(r, interactive))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda e=err: self._on_update_check_err(e, interactive))

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_check_ok(self, result: UpdateCheckResult, interactive: bool):
        self._update_busy = False
        self.last_update_result = result
        self.update_config["last_update_check_ts"] = time.time()
        save_update_config(self.update_config)
        self._refresh_update_button()
        self._refresh_update_dialog()

        if result.update_available:
            self.status_var.set(result.summary)
            if not interactive and result.skipped:
                return
            mode = self.update_config.get("update_mode", UPDATE_MODE_MANUAL)
            if not interactive and mode == UPDATE_MODE_AUTO_INSTALL:
                self._download_and_install_update(silent=True)
            elif interactive and (self._update_dialog is None or not self._update_dialog.winfo_exists()):
                self.open_update_dialog()
        elif interactive:
            self.status_var.set(result.summary)
            if self._update_dialog is None or not self._update_dialog.winfo_exists():
                messagebox.showinfo("DiskSprite Updates", result.summary)

    def _on_update_check_err(self, err: str, interactive: bool):
        self._update_busy = False
        self._set_update_dialog_busy(False, f"Update check failed: {err}")
        if interactive:
            self.status_var.set(f"UPDATE CHECK FAILED: {err}")
            if self._update_dialog is None or not self._update_dialog.winfo_exists():
                messagebox.showerror("DiskSprite Updates", f"Could not check for updates:\n{err}")

    def _download_and_install_update(self, silent: bool = False):
        res = self.last_update_result
        if self._update_busy or res is None or res.remote_info is None:
            return
        self._update_busy = True
        release = res.remote_info
        local_info = res.local_info
        updates_dir = update_storage_dir(local_info.is_installed) / "updates"
        self.status_var.set(f"DOWNLOADING {release.asset_name}...")
        self._set_update_dialog_busy(True, f"Downloading {release.asset_name}...", pct=0)

        def worker():
            try:
                def on_prog(frac: float, msg: str):
                    self.after(0, lambda f=frac, m=msg: self._set_update_dialog_busy(True, m, pct=int(f * 100)))

                downloaded = download_update_asset(release, updates_dir, on_progress=on_prog)
                action = launch_windows_update_install(downloaded, local_info, updates_dir, silent=silent)
                self.after(0, lambda p=downloaded, a=action: self._on_update_install_ready(release, p, a, silent))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda e=err: self._on_update_install_err(e, silent))

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_install_ready(self, release, downloaded: Path, action: str, silent: bool):
        self._update_busy = False
        if release.sha256:
            self.update_config["last_installed_update_sha256"] = release.sha256
        self.update_config["skipped_update_id"] = ""
        save_update_config(self.update_config)

        if action == "restart_required":
            self.status_var.set(f"APPLYING {release.version_label} — RESTARTING DISKSPRITE...")
            self.after(350, self.destroy)
        else:
            msg = f"Verified update downloaded to:\n{downloaded}\n\n(Auto-swap applies when running packaged Windows builds.)"
            self.status_var.set(f"UPDATE DOWNLOADED: {downloaded}")
            self._set_update_dialog_busy(False, f"Downloaded & verified: {downloaded}")
            if not silent:
                messagebox.showinfo("DiskSprite Update Downloaded", msg)

    def _on_update_install_err(self, err: str, silent: bool):
        self._update_busy = False
        self._set_update_dialog_busy(False, f"Update failed: {err}")
        self.status_var.set(f"UPDATE FAILED: {err}")
        if not silent:
            messagebox.showerror("DiskSprite Update Error", err)

    def _skip_current_update(self):
        res = self.last_update_result
        if not res or not res.remote_info:
            return
        remote_id = (res.remote_info.sha256 or res.remote_info.tag_name).lower()
        self.update_config["skipped_update_id"] = remote_id
        save_update_config(self.update_config)
        self.last_update_result = UpdateCheckResult(
            update_available=True,
            local_info=res.local_info,
            remote_info=res.remote_info,
            summary=f"Skipped {res.remote_info.version_label} — click Check Now anytime to install.",
            skipped=True,
        )
        self._refresh_update_button()
        self._refresh_update_dialog()

    def open_update_dialog(self):
        if self._update_dialog is not None and self._update_dialog.winfo_exists():
            self._update_dialog.lift()
            self._update_dialog.focus_force()
            self._refresh_update_dialog()
            return

        dlg = tk.Toplevel(self)
        dlg.title("DiskSprite Software Updates")
        dlg.geometry("660x540")
        dlg.minsize(580, 460)
        dlg.transient(self)
        self._update_dialog = dlg

        dlg.mode_var = tk.StringVar(value=self.update_config.get("update_mode", UPDATE_MODE_MANUAL))
        dlg.startup_var = tk.BooleanVar(value=bool(self.update_config.get("update_check_on_startup", True)))
        cur_int = normalize_update_interval(self.update_config.get("update_check_interval", UPDATE_INTERVAL_24H))
        dlg.interval_label_var = tk.StringVar(value=UPDATE_INTERVAL_LABELS[cur_int])
        label_to_key = {UPDATE_INTERVAL_LABELS[k]: k for k in VALID_UPDATE_INTERVALS}

        def sync_schedule_state(*_args):
            auto_on = dlg.mode_var.get() != UPDATE_MODE_MANUAL
            dlg.startup_chk.configure(state="normal" if auto_on else "disabled")
            dlg.interval_cb.configure(state="readonly" if auto_on else "disabled")

        def on_pref_change(*_args):
            sync_schedule_state()
            key = label_to_key.get(dlg.interval_label_var.get(), UPDATE_INTERVAL_24H)
            self._save_update_prefs(dlg.mode_var.get(), dlg.startup_var.get(), key)

        root = tk.Frame(dlg, padx=14, pady=12)
        root.pack(fill="both", expand=True)
        dlg.root_frame = root

        dlg.title_lbl = tk.Label(root, text="DISKSPRITE SOFTWARE UPDATES", font=("Consolas", 12, "bold"), anchor="w")
        dlg.title_lbl.pack(fill="x", pady=(0, 8))

        policy_frame = tk.LabelFrame(root, text=" Update Preference (Automatic Checking Is Opt-In) ", padx=10, pady=8)
        policy_frame.pack(fill="x", pady=(0, 8))
        dlg.policy_frame = policy_frame

        dlg.radios = []
        for mode_key in (UPDATE_MODE_MANUAL, UPDATE_MODE_AUTO_CHECK, UPDATE_MODE_AUTO_INSTALL):
            rb = tk.Radiobutton(
                policy_frame,
                text=UPDATE_MODE_LABELS[mode_key],
                variable=dlg.mode_var,
                value=mode_key,
                command=on_pref_change,
                anchor="w",
                justify="left",
            )
            rb.pack(fill="x", pady=2)
            dlg.radios.append(rb)

        sched_row = tk.Frame(policy_frame)
        sched_row.pack(fill="x", pady=(6, 2), padx=(18, 0))
        dlg.sched_row = sched_row

        dlg.startup_chk = tk.Checkbutton(
            sched_row,
            text="Check on startup",
            variable=dlg.startup_var,
            command=on_pref_change,
        )
        dlg.startup_chk.pack(side="left", padx=(0, 12))

        dlg.int_lbl = tk.Label(sched_row, text="Check interval:")
        dlg.int_lbl.pack(side="left", padx=(0, 6))

        dlg.interval_cb = ttk.Combobox(
            sched_row,
            textvariable=dlg.interval_label_var,
            values=[UPDATE_INTERVAL_LABELS[k] for k in VALID_UPDATE_INTERVALS],
            state="readonly",
            width=30,
        )
        dlg.interval_cb.pack(side="left", fill="x", expand=True)
        dlg.interval_cb.bind("<<ComboboxSelected>>", on_pref_change)

        dlg.status_lbl = tk.Label(root, text="Click 'Check Now' to query GitHub Releases.", anchor="w", justify="left", wraplength=610)
        dlg.status_lbl.pack(fill="x", pady=(4, 4))

        dlg.progress = ttk.Progressbar(root, mode="determinate", maximum=100)
        dlg.progress.pack(fill="x", pady=(0, 6))

        dlg.details_txt = tk.Text(root, height=10, wrap="word", state="disabled")
        dlg.details_txt.pack(fill="both", expand=True, pady=(0, 10))

        btn_row1 = tk.Frame(root)
        btn_row1.pack(fill="x", pady=(0, 6))
        dlg.btn_row1 = btn_row1
        dlg.check_btn = self._make_btn(btn_row1, "CHECK NOW", lambda: self._start_update_check(interactive=True))
        dlg.check_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        dlg.install_btn = self._make_btn(btn_row1, "DOWNLOAD & INSTALL", lambda: self._download_and_install_update(silent=False))
        dlg.install_btn.pack(side="left", fill="x", expand=True)

        btn_row2 = tk.Frame(root)
        btn_row2.pack(fill="x")
        dlg.btn_row2 = btn_row2
        dlg.github_btn = self._make_btn(
            btn_row2,
            "VIEW ON GITHUB",
            lambda: webbrowser.open(
                self.last_update_result.remote_info.html_url
                if self.last_update_result and self.last_update_result.remote_info
                else RELEASES_PAGE_URL
            ),
        )
        dlg.github_btn.pack(side="left", padx=(0, 6))
        dlg.skip_btn = self._make_btn(btn_row2, "SKIP BUILD", self._skip_current_update)
        dlg.skip_btn.pack(side="left", padx=(0, 6))
        dlg.close_btn = self._make_btn(btn_row2, "CLOSE", dlg.destroy)
        dlg.close_btn.pack(side="right")

        sync_schedule_state()
        self._retheme_update_dialog()
        self._refresh_update_dialog()

    def _set_update_dialog_busy(self, busy: bool, message: str = "", pct: int | None = None):
        dlg = self._update_dialog
        if dlg is None or not dlg.winfo_exists():
            return
        if message:
            dlg.status_lbl.configure(text=message)
        dlg.check_btn.configure(state="disabled" if busy else "normal")
        if busy:
            dlg.install_btn.configure(state="disabled")
            dlg.skip_btn.configure(state="disabled")
        if pct is None:
            if busy:
                dlg.progress.configure(mode="indeterminate")
                dlg.progress.start(12)
            else:
                dlg.progress.stop()
                dlg.progress.configure(mode="determinate", value=0)
        else:
            dlg.progress.stop()
            dlg.progress.configure(mode="determinate", value=max(0, min(100, int(pct))))

    def _refresh_update_dialog(self):
        dlg = self._update_dialog
        if dlg is None or not dlg.winfo_exists():
            return
        res = self.last_update_result
        local = res.local_info if res else load_local_build_info(VERSION)
        edition = "Windows Installed (Setup)" if local.is_installed else "Windows Portable"
        lines = [
            f"Current Edition:  {edition}",
            f"Current Version:  v{local.version}",
        ]
        if res is None:
            dlg.status_lbl.configure(text="No update check run yet this session. Click 'CHECK NOW' to check GitHub Releases.")
            dlg.install_btn.configure(state="disabled")
            dlg.skip_btn.configure(state="disabled")
            dlg.progress.stop()
            dlg.progress.configure(mode="determinate", value=0)
            lines.append("")
            lines.append("Automatic checking is opt-in. Select an automatic mode above to schedule checks on startup or every 6h / 12h / 24h / weekly.")
        else:
            dlg.status_lbl.configure(text=res.summary)
            dlg.progress.stop()
            dlg.progress.configure(mode="determinate", value=0)
            dlg.check_btn.configure(state="normal")
            can_install = bool(res.update_available and res.remote_info is not None)
            dlg.install_btn.configure(state="normal" if can_install else "disabled")
            dlg.skip_btn.configure(state="normal" if can_install else "disabled")
            if res.remote_info:
                r = res.remote_info
                mb = r.size_bytes / (1024 * 1024) if r.size_bytes > 0 else 0.0
                lines.extend(
                    [
                        "",
                        f"Latest Release:   {r.release_name} ({r.tag_name})",
                        f"Asset Package:    {r.asset_name} ({mb:.1f} MB)",
                        f"Updated (UTC):    {r.updated_at or 'N/A'}",
                        f"SHA-256 Digest:   {r.sha256[:24] + '…' if r.sha256 else 'Not published'}",
                    ]
                )
                if r.notes:
                    lines.extend(["", "Release Notes:", r.notes])

        dlg.details_txt.configure(state="normal")
        dlg.details_txt.delete("1.0", "end")
        dlg.details_txt.insert("end", "\n".join(lines))
        dlg.details_txt.configure(state="disabled")

    def _retheme_update_dialog(self):
        dlg = self._update_dialog
        if dlg is None or not dlg.winfo_exists():
            return
        t = THEMES[self.current_theme.get()]
        retro = t.get("retro", False)
        body_font = ("Jost", 10) if retro else ("Consolas", 9)
        bold_font = ("Jost", 10, "bold") if retro else ("Consolas", 9, "bold")
        mono_font = ("Courier Prime", 10) if retro else ("Consolas", 9)
        dlg.configure(bg=t["bg"])
        dlg.root_frame.configure(bg=t["bg"])
        dlg.title_lbl.configure(bg=t["bg"], fg=t["fg"], font=("Jost", 13, "bold") if retro else ("Consolas", 11, "bold"))
        dlg.policy_frame.configure(bg=t["panel"], fg=t["fg"], font=bold_font)
        dlg.sched_row.configure(bg=t["panel"])
        for rb in dlg.radios:
            rb.configure(bg=t["panel"], fg=t["fg"], selectcolor=t["bg"], activebackground=t["panel"], activeforeground=t["accent"], font=body_font)
        dlg.startup_chk.configure(bg=t["panel"], fg=t["fg"], selectcolor=t["bg"], activebackground=t["panel"], activeforeground=t["accent"], font=body_font)
        dlg.int_lbl.configure(bg=t["panel"], fg=t["fg"], font=body_font)
        dlg.status_lbl.configure(bg=t["bg"], fg=t["fg"], font=bold_font)
        dlg.details_txt.configure(bg=t["panel"], fg=t["fg"], font=mono_font, relief="flat" if retro else "sunken")
        for row in (dlg.btn_row1, dlg.btn_row2):
            row.configure(bg=t["bg"])
        for idx, btn in enumerate((dlg.check_btn, dlg.install_btn, dlg.github_btn, dlg.skip_btn, dlg.close_btn)):
            bg = t["accents"][idx % len(t["accents"])] if retro else t["panel"]
            btn.configure(
                text=btn.label if retro else f"[ {btn.label} ]",
                bg=bg,
                fg=t["fg"],
                activebackground=t["fg"],
                activeforeground=t["bg"],
                font=bold_font,
                relief="flat" if retro else "ridge",
                bd=0 if retro else 2,
            )

    # ---------- Theme Engine ----------
    def _paint_tabs(self):
        t = THEMES[self.current_theme.get()]
        retro, accents = t.get("retro"), t.get("accents")
        current = self.nb.index("current")
        for i, btn in enumerate(self.tab_buttons):
            active = i == current
            if retro:
                btn.configure(text=btn.label.title().replace("Cnd", "CND"), bg=accents[i], fg=t["fg"], font=("Jost", 11, "bold" if active else "normal"),
                              activebackground=t["panel"], activeforeground=t["fg"])
                btn.pack_configure(pady=(0 if active else 7, 0))
            else:
                btn.configure(text=f"[{i + 1}] {btn.label}", bg=t["dim"] if active else t["panel"],
                              fg=t["accent"] if active else t["fg"], font=("Consolas", 9, "bold"),
                              activebackground=t["fg"], activeforeground=t["bg"])
                btn.pack_configure(pady=0)
            btn.configure(highlightbackground=t["bg"], highlightcolor=t["fg"], highlightthickness=1)
        self.accent_bar.configure(bg=accents[current] if retro else t["border"])

    def _themed_font(self, widget, retro):
        if not hasattr(widget, "base_font"):
            spec = tkfont.Font(font=widget.cget("font")).actual()
            widget.base_font = (abs(spec["size"]), spec["weight"])
        size, weight = widget.base_font
        if not retro:
            return ("Consolas", size, weight)
        if widget.winfo_class() in ("Text", "Entry", "Listbox"):
            return ("Courier Prime", size + 1, weight)
        return ("Jost", size + 1, weight)

    def apply_theme(self):
        t = THEMES[self.current_theme.get()]
        retro = t.get("retro", False)
        self.configure(bg=t["bg"])
        self.crt_canvas.configure(height=96 if retro else 58)
        self.style.configure("Strip.TNotebook", background=t["bg"], borderwidth=0, tabmargins=0,
                             bordercolor=t["bg"], lightcolor=t["bg"], darkcolor=t["bg"])
        self.style.configure("TCombobox", fieldbackground=t["panel"], background=t["dim"], foreground=t["fg"],
                             arrowcolor=t["fg"], bordercolor=t["border"], lightcolor=t["panel"], darkcolor=t["panel"])
        self.style.map("TCombobox", fieldbackground=[("readonly", t["panel"])], foreground=[("readonly", t["fg"])],
                       selectbackground=[("readonly", t["panel"])], selectforeground=[("readonly", t["fg"])])
        self.theme_menu.configure(font=("Jost", 10) if retro else ("Consolas", 9, "bold"))
        popdown = self.tk.call("ttk::combobox::PopdownWindow", self.theme_menu)
        self.tk.call(f"{popdown}.f.l", "configure", "-background", t["panel"], "-foreground", t["fg"],
                     "-selectbackground", t["dim"], "-selectforeground", t["accent"])

        def recolor(widget, accent):
            cls = widget.winfo_class()
            if cls == "Toplevel":
                return
            if hasattr(widget, "accent_index") and retro:
                accent = t["accents"][widget.accent_index]
            if cls in ("Label", "Checkbutton", "Button", "Text", "Entry", "Listbox"):
                widget.configure(font=self._themed_font(widget, retro))
            if cls in ("Frame", "Tk"):
                widget.configure(bg=t["bg"])
            elif cls == "Label":
                widget.configure(bg=t["bg"], fg=t["fg"])
                if hasattr(widget, "label"):
                    widget.configure(text=widget.label if retro else f"[ {widget.label} ]")
            elif cls == "Checkbutton":
                widget.configure(bg=t["bg"], fg=t["fg"], activebackground=t["panel"], activeforeground=t["accent"], selectcolor=t["panel"],
                                 highlightbackground=t["bg"], highlightcolor=t["fg"])
            elif cls == "Button":
                danger = retro and getattr(widget, "danger", False)
                widget.configure(
                    bg=t["warn"] if danger else accent, fg=t["banner_fg"] if danger else t["fg"],
                    activebackground=t["fg"], activeforeground=t["bg"], highlightbackground=t["border"],
                    relief="flat" if retro else "ridge", bd=0 if retro else 2,
                )
                if hasattr(widget, "label"):
                    widget.configure(text=widget.label if retro else f"[ {widget.label} ]",
                                     padx=14 if retro else 8, pady=5 if retro else 4)
            elif cls in ("Text", "Entry", "Listbox"):
                widget.configure(bg=t["panel"], fg=t["fg"], selectbackground=t["dim"], selectforeground=t["accent"],
                                 relief="flat" if retro else "sunken", bd=0 if retro else 2,
                                 highlightthickness=2 if retro else 0,
                                 highlightbackground=t["dim"], highlightcolor=accent)
                if cls != "Listbox":
                    widget.configure(insertbackground=t["fg"])
                if cls == "Text":
                    widget.configure(padx=12 if retro else 1, pady=10 if retro else 1)
            for child in widget.winfo_children():
                if child is not self.tab_strip:
                    recolor(child, accent)

        recolor(self, t["dim"] if retro else t["panel"])
        self.tab_strip.configure(bg=t["bg"])
        self.header.configure(bg=t["panel"], relief="flat" if retro else "ridge")
        for w in (self.dry_chk, self.audio_chk, self.crt_chk):
            w.master.configure(bg=t["panel"])
            w.configure(bg=t["panel"], highlightbackground=t["panel"])
        self.crt_chk.configure(text="MOTION" if retro else "CRT")
        self.admin_widget.configure(bg=t["panel"], fg=t["warn"] if not is_admin() else t["fg"])
        self.status_bar.configure(relief="flat" if retro else "sunken", bg=t["dim"] if retro else t["bg"])
        self._refresh_update_button()
        self._retheme_update_dialog()
        self._paint_tabs()
        self._draw_crt_banner()


if __name__ == "__main__":
    load_fonts()
    app = DiskSpriteApp()
    app.mainloop()