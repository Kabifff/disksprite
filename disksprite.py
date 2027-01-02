import ctypes
from folder_move import transfer
from power_tools import (
    CLEAN_PRESETS,
    DuplicateGroup,
    archive_pending_journal,
    find_duplicate_groups,
    inspect_warp_records,
    load_app_settings,
    load_pending_journal,
    save_app_settings,
    scan_clean_presets,
    select_duplicates_by_strategy,
)
from space_tree import (
    SpaceNode,
    TreemapRect,
    compute_treemap_rects,
    deduplicate_nested_paths,
    delete_paths,
    diff_snapshots,
    filter_tree,
    find_low_space_drives,
    format_tree_report,
    is_critical_system_path,
    is_drive_root,
    list_available_drives,
    load_snapshot,
    save_snapshot,
    scan_tree,
    top_largest_files,
)
import hashlib
import json
import math
import os
import queue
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

VERSION = "1.5.0"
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

        self.app_settings = load_app_settings()
        saved_theme = self.app_settings.get("theme", DEFAULT_THEME)
        if saved_theme not in THEMES:
            saved_theme = DEFAULT_THEME

        self.current_theme = tk.StringVar(value=saved_theme)
        self.scanlines_on = tk.BooleanVar(value=bool(self.app_settings.get("scanlines_on", True)))
        self.dry_run = tk.BooleanVar(value=bool(self.app_settings.get("dry_run", False)))
        self.audio_on = tk.BooleanVar(value=bool(self.app_settings.get("audio_on", True)))
        self.use_recycle_bin = tk.BooleanVar(value=bool(self.app_settings.get("use_recycle_bin", True)))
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
        self.dupe_groups: list[DuplicateGroup] = []
        self.dupe_marked_paths: set[Path] = set()
        self.dupe_iid_to_path: dict[str, Path] = {}
        self.dupe_cancel_event: threading.Event | None = None
        self.hogs_root: SpaceNode | None = None
        self.hogs_display_root: SpaceNode | None = None
        self.hogs_treemap_node: SpaceNode | None = None
        self.hogs_treemap_rects: list[TreemapRect] = []
        self.hogs_view_mode = "tree"
        self.hogs_iid_to_node: dict[str, SpaceNode] = {}
        self.hogs_node_to_iid: dict[int, str] = {}
        self.hogs_more_nodes: dict[str, tuple[SpaceNode, int]] = {}
        self.hogs_populated: set[str] = set()
        self.hogs_cancel_event: threading.Event | None = None
        self.hogs_expand_job: str | None = None
        self.hogs_drives: list[tuple[str, Path, int, int]] = []
        self.hogs_scan_id = 0
        self.hogs_auto_expand = tk.BooleanVar(value=bool(self.app_settings.get("hogs_auto_expand", True)))
        self.hogs_queue: queue.Queue = queue.Queue()
        self.hogs_poll_job: str | None = None
        self.hogs_active_workers = 0
        self.update_config = load_update_config()
        self.last_update_result: UpdateCheckResult | None = None
        self._update_busy = False
        self._update_dialog = None
        self._build_ui()
        self.apply_theme()
        self._animate_crt()
        self._check_low_space_startup()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(3500, lambda: self._maybe_run_auto_update_check(is_startup=True))
        self._schedule_update_heartbeat()

    def _save_app_prefs(self):
        try:
            save_app_settings(
                {
                    "theme": self.current_theme.get(),
                    "audio_on": bool(self.audio_on.get()),
                    "scanlines_on": bool(self.scanlines_on.get()),
                    "dry_run": bool(self.dry_run.get()),
                    "use_recycle_bin": bool(self.use_recycle_bin.get()),
                    "hogs_auto_expand": bool(self.hogs_auto_expand.get()),
                    "hogs_dir": self.hogs_dir.get().strip() if hasattr(self, "hogs_dir") else str(Path.home()),
                    "dupes_dir": self.dupes_dir.get().strip() if hasattr(self, "dupes_dir") else str(Path.home() / "Downloads"),
                }
            )
        except Exception:
            pass

    def _on_close(self):
        self._save_app_prefs()
        self.destroy()

    def _check_low_space_startup(self):
        alerts = find_low_space_drives(self.hogs_drives, threshold_pct=10.0)
        if alerts:
            summary = ", ".join(f"{root} ({pct:.1f}% free)" for root, pct, _, _ in alerts[:3])
            self.status_var.set(f"!! LOW DISK SPACE ALERT: {summary}")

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

        self.recycle_chk = tk.Checkbutton(
            right_hdr, text="RECYCLE BIN", variable=self.use_recycle_bin, command=self._save_app_prefs, font=("Consolas", 9, "bold")
        )
        self.recycle_chk.pack(side="left", padx=(0, 10))

        self.dry_chk = tk.Checkbutton(
            right_hdr, text="DRY RUN", variable=self.dry_run, command=self._save_app_prefs, font=("Consolas", 9, "bold")
        )
        self.dry_chk.pack(side="left", padx=(0, 10))

        self.audio_chk = tk.Checkbutton(
            right_hdr, text="AUDIO", variable=self.audio_on, command=self._save_app_prefs, font=("Consolas", 9, "bold")
        )
        self.audio_chk.pack(side="left", padx=(0, 10))

        self.crt_chk = tk.Checkbutton(
            right_hdr,
            text="CRT",
            variable=self.scanlines_on,
            command=lambda: (self._draw_crt_banner(), self._save_app_prefs()),
            font=("Consolas", 9, "bold"),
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
        self.theme_menu.bind("<<ComboboxSelected>>", lambda e: (self.apply_theme(), self._save_app_prefs()))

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
        btn.danger = text in ("PURGE SELECTED", "DELETE SELECTED", "DELETE MARKED", "VERIFY & DELETE ROLLBACK")
        return btn

    def _pick_dir(self, entry):
        path = filedialog.askdirectory()
        if path:
            entry.delete(0, "end")
            entry.insert(0, path)

    def _start_bg_worker(self, fn):
        """Run *fn* in a daemon thread while keeping the main-thread UI queue poller active."""
        self.hogs_active_workers += 1
        self._ensure_hogs_poller()

        def runner():
            try:
                fn()
            finally:
                def done():
                    self.hogs_active_workers = max(0, self.hogs_active_workers - 1)
                self.hogs_queue.put(done)

        threading.Thread(target=runner, daemon=True).start()

    # ---------- Tab 1: CLEAN (Deep Cache Presets) ----------
    def _build_clean_tab(self):
        top = tk.Frame(self.tab_clean)
        top.pack(fill="x", padx=12, pady=8)
        tk.Label(top, text="DEEP CACHE & JUNK PRESETS", font=("Consolas", 11, "bold")).pack(side="left")
        self._make_btn(top, "PURGE SELECTED", self.purge_junk).pack(side="right", padx=4)
        self._make_btn(top, "SCAN PRESETS", self.scan_junk).pack(side="right", padx=4)

        presets = tk.Frame(self.tab_clean)
        presets.pack(fill="x", padx=12, pady=4)
        self.clean_vars: dict[str, tk.BooleanVar] = {}
        self.clean_chks: dict[str, tk.Checkbutton] = {}
        self.clean_base_labels: dict[str, str] = {}

        for idx, preset in enumerate(CLEAN_PRESETS):
            var = tk.BooleanVar(value=preset.default_on)
            self.clean_vars[preset.key] = var
            self.clean_base_labels[preset.key] = preset.label
            chk = tk.Checkbutton(presets, text=preset.label, variable=var, font=("Consolas", 9, "bold"), anchor="w")
            chk.grid(row=idx // 4, column=idx % 4, sticky="w", padx=8, pady=2)
            self.clean_chks[preset.key] = chk
        for col in range(4):
            presets.columnconfigure(col, weight=1)

        # Backwards-compatible aliases
        self.chk_temp = self.clean_vars["temp"]
        self.chk_recycle = self.clean_vars["recycle"]
        self.chk_winupd = self.clean_vars["winupd"]
        self.chk_shaders = self.clean_vars["shaders"]
        self.chk_dev = self.clean_vars["dev"]

        self.clean_log = tk.Text(self.tab_clean, font=("Consolas", 10), bd=2, relief="sunken")
        self.clean_log.pack(fill="both", expand=True, padx=12, pady=(4, 12))
        self.junk_files: list[Path] = []

    def scan_junk(self):
        selected = [p.key for p in CLEAN_PRESETS if self.clean_vars[p.key].get()]
        self.clean_log.delete("1.0", "end")
        self.junk_files.clear()
        for key, chk in self.clean_chks.items():
            chk.configure(text=self.clean_base_labels[key])
        if not selected:
            self.clean_log.insert("end", ">> SELECT AT LEAST ONE PRESET TO SCAN.\n")
            return
        self.clean_log.insert("end", ">> SCANNING SELECTED CACHE PRESETS...\n")
        self.status_var.set("SCANNING DEEP CACHE PRESETS...")

        def finish(results):
            total = 0
            for preset in CLEAN_PRESETS:
                if preset.key not in results:
                    continue
                res = results[preset.key]
                if preset.key == "recycle":
                    self.clean_log.insert("end", ">> QUEUED: Windows Recycle Bin\n")
                    self.clean_chks[preset.key].configure(text=f"{preset.label} (queued)")
                    continue
                self.junk_files.extend(res.items)
                total += res.total_bytes
                sz_lbl = format_bytes(res.total_bytes).strip()
                self.clean_chks[preset.key].configure(text=f"{preset.label} ({sz_lbl})")
                self.clean_log.insert(
                    "end",
                    f">> {preset.label.upper()}: {len(res.items):,} items // {sz_lbl} ({len(res.folders_checked)} folder(s))\n",
                )
            self.clean_log.insert("end", f"\nTOTAL RECLAIMABLE: {len(self.junk_files):,} ITEMS // EST. {format_bytes(total).strip()}\n")
            self.status_var.set(f"CLEAN SCAN COMPLETE: {len(self.junk_files):,} ITEMS ({format_bytes(total).strip()})")
            self.beep(1040, 40)

        def worker():
            res = scan_clean_presets(selected)
            self.hogs_queue.put(lambda r=res: finish(r))

        self._start_bg_worker(worker)

    def purge_junk(self):
        if self.dry_run.get():
            self.clean_log.insert("end", f"\n[DRY RUN] WOULD PURGE {len(self.junk_files)} ITEMS"
                                         f"{' + RECYCLE BIN' if self.chk_recycle.get() else ''}.\n")
            self.status_var.set("DRY RUN: NO FILES DELETED")
            return
        items = list(self.junk_files)
        empty_recycle = bool(self.chk_recycle.get())
        self.status_var.set("PURGING SELECTED CACHES...")

        def finish(removed, failed_count, emptied_bin):
            self.junk_files.clear()
            if emptied_bin:
                self.clean_log.insert("end", ">> EMPTIED RECYCLE BIN.\n")
            self.clean_log.insert("end", f"\n>> PURGED {removed:,} ITEMS" + (f" ({failed_count:,} locked/skipped)" if failed_count else "") + ".\n")
            self.status_var.set(f"PURGE COMPLETE: {removed:,} ITEMS REMOVED")
            self.beep(1100, 60)

        def worker():
            rep = delete_paths(items, dry_run=False, use_recycle_bin=False)
            emptied = False
            if empty_recycle and sys.platform == "win32":
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"],
                    capture_output=True,
                )
                emptied = True
            self.hogs_queue.put(lambda r=len(rep.deleted), f=len(rep.failed), e=emptied: finish(r, f, e))

        self._start_bg_worker(worker)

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
                    self.warp_records.append({"source": str(src), "target": str(target), "backup": str(backup)})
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
                self.hogs_queue.put(lambda e=exc: messagebox.showerror("Move stopped", str(e)))
                return
            self.hogs_queue.put(lambda b=backup: finish(b))

        self._start_bg_worker(worker)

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
    HOGS_CHILD_BATCH = 250
    HOGS_MORE_BATCH = 500

    HOGS_MIN_SIZE_OPTIONS = (
        ("Any size", 0),
        ("10 MB+", 10 * 1024 * 1024),
        ("100 MB+", 100 * 1024 * 1024),
        ("500 MB+", 500 * 1024 * 1024),
        ("1 GB+", 1024 * 1024 * 1024),
    )
    HOGS_AGE_OPTIONS = (
        ("Any age", 0),
        ("30+ days old", 30),
        ("90+ days old", 90),
        ("180+ days old", 180),
        ("1+ year old", 365),
    )

    def _build_hogs_tab(self):
        drive_bar = tk.Frame(self.tab_hogs)
        drive_bar.pack(fill="x", padx=12, pady=(8, 3))
        tk.Label(drive_bar, text="DRIVE:", font=("Consolas", 10, "bold")).pack(side="left", padx=(0, 6))
        self.hogs_drive_var = tk.StringVar()
        self.hogs_drive_combo = ttk.Combobox(
            drive_bar, textvariable=self.hogs_drive_var, state="readonly", width=34, font=("Consolas", 9, "bold")
        )
        self.hogs_drive_combo.pack(side="left", padx=(0, 6))
        self._make_btn(drive_bar, "SCAN WHOLE DRIVE", self.scan_whole_drive).pack(side="left", padx=4)
        self.hogs_expand_chk = tk.Checkbutton(
            drive_bar,
            text="Expand all folders",
            variable=self.hogs_auto_expand,
            command=self._save_app_prefs,
            font=("Consolas", 9, "bold"),
        )
        self.hogs_expand_chk.pack(side="left", padx=(8, 4))
        self.hogs_stop_btn = self._make_btn(drive_bar, "STOP", self.stop_hogs_operation)
        self.hogs_stop_btn.configure(state="disabled")
        self.hogs_stop_btn.pack(side="right", padx=4)

        path_bar = tk.Frame(self.tab_hogs)
        path_bar.pack(fill="x", padx=12, pady=3)
        tk.Label(path_bar, text="FOLDER:", font=("Consolas", 10, "bold")).pack(side="left", padx=(0, 6))
        self.hogs_dir = tk.Entry(path_bar, width=44, font=("Consolas", 10))
        self.hogs_dir.insert(0, self.app_settings.get("hogs_dir") or str(Path.home()))
        self.hogs_dir.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._make_btn(path_bar, "BROWSE", lambda: self._pick_dir(self.hogs_dir)).pack(side="left", padx=3)
        self._make_btn(path_bar, "SCAN FOLDER", self.scan_hogs).pack(side="left", padx=3)
        self._make_btn(path_bar, "SAVE SNAPSHOT", self.save_hogs_snapshot).pack(side="right", padx=3)
        self._make_btn(path_bar, "COMPARE SNAPSHOT", self.compare_hogs_snapshot).pack(side="right", padx=3)
        self._make_btn(path_bar, "EXPORT LOG", self.export_hogs_report).pack(side="right", padx=3)

        filter_bar = tk.Frame(self.tab_hogs)
        filter_bar.pack(fill="x", padx=12, pady=3)
        tk.Label(filter_bar, text="FILTER:", font=("Consolas", 9, "bold")).pack(side="left", padx=(0, 4))
        self.hogs_search_var = tk.StringVar()
        self.hogs_search_entry = tk.Entry(filter_bar, textvariable=self.hogs_search_var, width=22, font=("Consolas", 9))
        self.hogs_search_entry.pack(side="left", padx=(0, 6))
        self.hogs_search_entry.bind("<Return>", lambda e: self.apply_hogs_filters())

        self.hogs_min_size_var = tk.StringVar(value=self.HOGS_MIN_SIZE_OPTIONS[0][0])
        self.hogs_min_size_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.hogs_min_size_var,
            values=[lbl for lbl, _ in self.HOGS_MIN_SIZE_OPTIONS],
            state="readonly",
            width=11,
            font=("Consolas", 9),
        )
        self.hogs_min_size_combo.pack(side="left", padx=3)
        self.hogs_min_size_combo.bind("<<ComboboxSelected>>", lambda e: self.apply_hogs_filters())

        self.hogs_age_var = tk.StringVar(value=self.HOGS_AGE_OPTIONS[0][0])
        self.hogs_age_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.hogs_age_var,
            values=[lbl for lbl, _ in self.HOGS_AGE_OPTIONS],
            state="readonly",
            width=14,
            font=("Consolas", 9),
        )
        self.hogs_age_combo.pack(side="left", padx=3)
        self.hogs_age_combo.bind("<<ComboboxSelected>>", lambda e: self.apply_hogs_filters())

        self._make_btn(filter_bar, "APPLY", self.apply_hogs_filters).pack(side="left", padx=3)
        self._make_btn(filter_bar, "CLEAR", self.clear_hogs_filters).pack(side="left", padx=3)

        self._make_btn(filter_bar, "TREEMAP", lambda: self.set_hogs_view("treemap")).pack(side="right", padx=3)
        self._make_btn(filter_bar, "TOP 100 FILES", lambda: self.set_hogs_view("top_files")).pack(side="right", padx=3)
        self._make_btn(filter_bar, "TREE", lambda: self.set_hogs_view("tree")).pack(side="right", padx=3)

        act_bar = tk.Frame(self.tab_hogs)
        act_bar.pack(fill="x", padx=12, pady=(2, 5))
        self._make_btn(act_bar, "EXPAND ALL", self.expand_all_hogs).pack(side="left", padx=(0, 3))
        self._make_btn(act_bar, "COLLAPSE ALL", self.collapse_all_hogs).pack(side="left", padx=3)
        self._make_btn(act_bar, "RESCAN FOLDER", self.rescan_selected_hogs).pack(side="left", padx=3)
        self._make_btn(act_bar, "WARP FOLDER", self.warp_selected_hogs_folder).pack(side="left", padx=3)
        self._make_btn(act_bar, "OPEN EXPLORER", self.open_selected_hogs_in_explorer).pack(side="left", padx=3)
        self._make_btn(act_bar, "DELETE SELECTED", self.delete_selected_hogs).pack(side="right", padx=3)

        self.hogs_body = tk.Frame(self.tab_hogs)
        self.hogs_body.pack(fill="both", expand=True, padx=12)

        self.hogs_tree_wrap = tk.Frame(self.hogs_body)
        self.hogs_tree_wrap.pack(fill="both", expand=True)

        self.hogs_tree = ttk.Treeview(
            self.hogs_tree_wrap,
            columns=("size", "share", "items", "type"),
            selectmode="extended",
            style="Hogs.Treeview",
        )
        self.hogs_tree.heading("#0", text="FOLDER / FILE TREE", anchor="w")
        self.hogs_tree.heading("size", text="SIZE", anchor="e")
        self.hogs_tree.heading("share", text="SHARE OF SCAN", anchor="w")
        self.hogs_tree.heading("items", text="ITEMS", anchor="e")
        self.hogs_tree.heading("type", text="TYPE", anchor="w")

        self.hogs_tree.column("#0", width=410, minwidth=220, stretch=True, anchor="w")
        self.hogs_tree.column("size", width=110, minwidth=85, stretch=False, anchor="e")
        self.hogs_tree.column("share", width=165, minwidth=125, stretch=False, anchor="w")
        self.hogs_tree.column("items", width=105, minwidth=80, stretch=False, anchor="e")
        self.hogs_tree.column("type", width=105, minwidth=75, stretch=False, anchor="w")

        yscroll = ttk.Scrollbar(self.hogs_tree_wrap, orient="vertical", command=self.hogs_tree.yview, style="Hogs.Vertical.TScrollbar")
        xscroll = ttk.Scrollbar(self.hogs_tree_wrap, orient="horizontal", command=self.hogs_tree.xview, style="Hogs.Horizontal.TScrollbar")
        self.hogs_tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        self.hogs_tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        self.hogs_tree_wrap.rowconfigure(0, weight=1)
        self.hogs_tree_wrap.columnconfigure(0, weight=1)

        # Retro Treemap view (shown when hogs_view_mode == "treemap")
        self.hogs_treemap_wrap = tk.Frame(self.hogs_body)
        tm_bar = tk.Frame(self.hogs_treemap_wrap)
        tm_bar.pack(fill="x", pady=(0, 4))
        self.hogs_treemap_path_var = tk.StringVar(value="Treemap: Run a scan first.")
        tk.Label(tm_bar, textvariable=self.hogs_treemap_path_var, anchor="w", font=("Consolas", 9, "bold")).pack(
            side="left", fill="x", expand=True
        )
        self._make_btn(tm_bar, "UP ONE LEVEL", self.treemap_up).pack(side="right", padx=3)
        self._make_btn(tm_bar, "SHOW IN TREE", self.treemap_show_in_tree).pack(side="right", padx=3)

        self.hogs_treemap_canvas = tk.Canvas(self.hogs_treemap_wrap, highlightthickness=2, bd=0, cursor="hand2")
        self.hogs_treemap_canvas.pack(fill="both", expand=True)
        self.hogs_treemap_canvas.bind("<Configure>", lambda e: self._draw_hogs_treemap())
        self.hogs_treemap_canvas.bind("<Motion>", self._on_treemap_hover)
        self.hogs_treemap_canvas.bind("<Button-1>", self._on_treemap_click)

        self.hogs_tree.bind("<<TreeviewOpen>>", self._on_hogs_open)
        self.hogs_tree.bind("<<TreeviewSelect>>", self._on_hogs_select)
        self.hogs_tree.bind("<Double-1>", self._on_hogs_double_click)
        self.hogs_tree.bind("<Delete>", lambda e: self.delete_selected_hogs())
        self.hogs_tree.bind("<Button-3>", self._on_hogs_right_click)

        self.hogs_menu = tk.Menu(self, tearoff=0)
        self.hogs_menu.add_command(label="Expand Subtree", command=self.expand_selected_subtree)
        self.hogs_menu.add_command(label="Collapse Subtree", command=self.collapse_selected_subtree)
        self.hogs_menu.add_separator()
        self.hogs_menu.add_command(label="Warp to Another Drive...", command=self.warp_selected_hogs_folder)
        self.hogs_menu.add_command(label="Rescan This Folder", command=self.rescan_selected_hogs)
        self.hogs_menu.add_command(label="Open in Explorer", command=self.open_selected_hogs_in_explorer)
        self.hogs_menu.add_separator()
        self.hogs_menu.add_command(label="Delete Selected", command=self.delete_selected_hogs)

        info_bar = tk.Frame(self.tab_hogs)
        info_bar.pack(fill="x", padx=12, pady=(5, 8))
        self.hogs_summary_var = tk.StringVar(
            value="Select a drive or folder and click SCAN WHOLE DRIVE or SCAN FOLDER to analyze the folder tree."
        )
        self.hogs_detail_var = tk.StringVar(
            value="Tip: Filter by glob (*.mp4), min size, or age; switch to TOP 100 FILES or TREEMAP; right-click to Warp or Delete."
        )
        self.hogs_summary_lbl = tk.Label(info_bar, textvariable=self.hogs_summary_var, anchor="w", font=("Consolas", 9, "bold"))
        self.hogs_summary_lbl.pack(fill="x")
        self.hogs_detail_lbl = tk.Label(info_bar, textvariable=self.hogs_detail_var, anchor="w", font=("Consolas", 9))
        self.hogs_detail_lbl.pack(fill="x", pady=(2, 0))

        self._refresh_hogs_drives()

    def _refresh_hogs_drives(self):
        prev_label = self.hogs_drive_var.get()
        self.hogs_drives = list_available_drives()
        labels = [label for label, _, _, _ in self.hogs_drives]
        self.hogs_drive_combo["values"] = labels
        if labels:
            prev_root = prev_label.split()[0] if prev_label else ""
            match = next((lbl for lbl in labels if lbl.startswith(prev_root)), labels[0]) if prev_root else labels[0]
            self.hogs_drive_var.set(match)

    def _selected_drive_root(self) -> Path | None:
        idx = self.hogs_drive_combo.current()
        if 0 <= idx < len(self.hogs_drives):
            return self.hogs_drives[idx][1]
        if self.hogs_drives:
            return self.hogs_drives[0][1]
        return None

    def _format_share_cell(self, size_bytes: int, total_bytes: int) -> str:
        pct = (size_bytes / total_bytes * 100.0) if total_bytes > 0 else 0.0
        filled = max(0, min(10, int(round(pct / 10.0))))
        if size_bytes > 0 and filled == 0:
            filled = 1
        bar = "█" * filled + "░" * (10 - filled)
        return f"{bar} {pct:5.1f}%"

    def _format_node_row(self, node: SpaceNode) -> tuple[str, tuple[str, str, str, str]]:
        total = self.hogs_root.size_bytes if self.hogs_root is not None else node.size_bytes
        if node.is_link:
            prefix = "[LINK] "
            kind = "Link/Junction"
            items = "—"
        elif node.is_dir:
            prefix = "[DIR] "
            kind = "Folder"
            total_items = node.file_count + node.dir_count
            items = f"{total_items:,}"
        else:
            prefix = "      "
            ext = node.path.suffix.lower()
            kind = f"File ({ext})" if ext else "File"
            items = "1"
        text = f"{prefix}{node.name}"
        values = (
            format_bytes(node.size_bytes).strip(),
            self._format_share_cell(node.size_bytes, total),
            items,
            kind,
        )
        return text, values

    def _clear_hogs_tree(self):
        self._cancel_hogs_expand()
        for iid in self.hogs_tree.get_children(""):
            self.hogs_tree.delete(iid)
        self.hogs_iid_to_node.clear()
        self.hogs_node_to_iid.clear()
        self.hogs_more_nodes.clear()
        self.hogs_populated.clear()

    def _insert_hogs_node(self, parent_iid: str, node: SpaceNode, index: int | str = "end") -> str:
        text, values = self._format_node_row(node)
        iid = self.hogs_tree.insert(parent_iid, index, text=text, values=values, open=False)
        self.hogs_iid_to_node[iid] = node
        self.hogs_node_to_iid[id(node)] = iid
        if node.is_dir and node.children:
            self.hogs_tree.insert(iid, "end", text="Loading...")
        return iid

    def _populate_hogs_children(self, parent_iid: str, node: SpaceNode, start: int = 0, limit: int | None = None):
        if start == 0:
            if parent_iid in self.hogs_populated:
                return
            for child_iid in self.hogs_tree.get_children(parent_iid):
                self._forget_hogs_subtree(child_iid)
                self.hogs_tree.delete(child_iid)
            self.hogs_populated.add(parent_iid)

        batch = limit if limit is not None else self.HOGS_CHILD_BATCH
        end = min(len(node.children), start + batch)
        for child in node.children[start:end]:
            self._insert_hogs_node(parent_iid, child)

        remaining = len(node.children) - end
        if remaining > 0:
            more_iid = self.hogs_tree.insert(
                parent_iid,
                "end",
                text=f"[+ Show {min(remaining, self.HOGS_MORE_BATCH):,} more of {remaining:,} remaining items...]",
                values=("", "", f"{remaining:,}", "More"),
            )
            self.hogs_more_nodes[more_iid] = (node, end)

    def _forget_hogs_subtree(self, iid: str):
        for child_iid in self.hogs_tree.get_children(iid):
            self._forget_hogs_subtree(child_iid)
        node = self.hogs_iid_to_node.pop(iid, None)
        if node is not None:
            self.hogs_node_to_iid.pop(id(node), None)
        self.hogs_more_nodes.pop(iid, None)
        self.hogs_populated.discard(iid)

    def _on_hogs_open(self, _event=None):
        iid = self.hogs_tree.focus()
        if not iid or iid in self.hogs_populated:
            return
        node = self.hogs_iid_to_node.get(iid)
        if node is not None and node.is_dir:
            self._populate_hogs_children(iid, node)

    def _load_more_hogs_row(self, more_iid: str):
        info = self.hogs_more_nodes.pop(more_iid, None)
        if info is None:
            return
        parent_node, offset = info
        parent_iid = self.hogs_tree.parent(more_iid)
        self.hogs_tree.delete(more_iid)
        self._populate_hogs_children(parent_iid, parent_node, start=offset, limit=self.HOGS_MORE_BATCH)

    def _on_hogs_double_click(self, _event=None):
        iid = self.hogs_tree.focus()
        if iid in self.hogs_more_nodes:
            self._load_more_hogs_row(iid)
            return "break"

    def _on_hogs_select(self, _event=None):
        sel = self.hogs_tree.selection()
        if len(sel) == 1 and sel[0] in self.hogs_more_nodes:
            self._load_more_hogs_row(sel[0])
            return
        nodes = [self.hogs_iid_to_node[i] for i in sel if i in self.hogs_iid_to_node]
        if not nodes:
            self.hogs_detail_var.set("No item selected.")
            return
        root_total = self.hogs_root.size_bytes if self.hogs_root is not None else 0
        if len(nodes) == 1:
            n = nodes[0]
            pct_root = (n.size_bytes / root_total * 100.0) if root_total > 0 else 0.0
            if n.is_dir:
                extra = f" | {n.dir_count:,} folders, {n.file_count:,} files"
                if n.error_count:
                    extra += f" ({n.error_count:,} skipped)"
            elif n.is_link:
                extra = " | Symbolic link / junction (target not traversed)"
            else:
                extra = ""
            self.hogs_detail_var.set(
                f"SELECTED: {n.path}  —  {format_bytes(n.size_bytes).strip()} ({pct_root:.1f}% of scan){extra}"
            )
        else:
            unique_paths = set(deduplicate_nested_paths([n.path for n in nodes]))
            top_nodes = [n for n in nodes if n.path in unique_paths]
            total_sel = sum(n.size_bytes for n in top_nodes)
            pct_root = (total_sel / root_total * 100.0) if root_total > 0 else 0.0
            self.hogs_detail_var.set(
                f"SELECTED: {len(top_nodes)} item(s)  —  {format_bytes(total_sel).strip()} ({pct_root:.1f}% of scan)"
            )

    def _on_hogs_right_click(self, event):
        iid = self.hogs_tree.identify_row(event.y)
        if not iid or iid in self.hogs_more_nodes:
            return
        if iid not in self.hogs_tree.selection():
            self.hogs_tree.selection_set(iid)
            self.hogs_tree.focus(iid)
        try:
            self.hogs_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.hogs_menu.grab_release()

    def scan_whole_drive(self):
        drive = self._selected_drive_root()
        if drive is None or not drive.exists():
            messagebox.showerror("DRIVE ERROR", "No valid drive selected.")
            return
        self.hogs_dir.delete(0, "end")
        self.hogs_dir.insert(0, str(drive))
        self._start_hogs_scan(drive, expand_all=self.hogs_auto_expand.get())

    def scan_hogs(self):
        raw = self.hogs_dir.get().strip()
        if not raw:
            return
        root = Path(raw)
        if not root.exists():
            messagebox.showerror("SCAN ERROR", f"Folder or drive not found:\n{root}")
            return
        self._start_hogs_scan(root, expand_all=self.hogs_auto_expand.get())

    def stop_hogs_operation(self):
        if self.hogs_cancel_event is not None:
            self.hogs_cancel_event.set()
            self.status_var.set("STOPPING SPACE HOGS SCAN...")
        if self.hogs_expand_job is not None:
            self._cancel_hogs_expand()
            self.status_var.set("FOLDER EXPANSION STOPPED")
            self.hogs_stop_btn.configure(state="disabled")

    def _ensure_hogs_poller(self):
        if self.hogs_poll_job is not None:
            return

        def drain():
            self.hogs_poll_job = None
            keep_polling = self.hogs_cancel_event is not None or self.hogs_active_workers > 0
            try:
                while True:
                    callback = self.hogs_queue.get_nowait()
                    callback()
            except queue.Empty:
                pass
            if keep_polling or self.hogs_active_workers > 0 or not self.hogs_queue.empty():
                self.hogs_poll_job = self.after(25, drain)

        self.hogs_poll_job = self.after(25, drain)

    def _start_hogs_scan(self, root: Path, expand_all: bool = False):
        if self.hogs_cancel_event is not None:
            self.hogs_cancel_event.set()
        self._clear_hogs_tree()
        self.hogs_root = None
        self.hogs_display_root = None
        self.hogs_treemap_node = None
        self._save_app_prefs()

        self.hogs_scan_id += 1
        scan_id = self.hogs_scan_id
        cancel_event = threading.Event()
        self.hogs_cancel_event = cancel_event
        self.hogs_stop_btn.configure(state="normal")
        self.hogs_summary_var.set(f"Scanning {root} ...")
        self.hogs_detail_var.set("Traversing directories (symlinks & NTFS junctions are not followed)...")
        self.status_var.set(f"SCANNING {root}...")
        self._ensure_hogs_poller()

        def on_progress(dirs: int, files: int, total_bytes: int, current: str):
            def update():
                if scan_id != self.hogs_scan_id:
                    return
                short = current if len(current) <= 72 else "..." + current[-69:]
                self.hogs_summary_var.set(
                    f"SCANNING {root}  |  {dirs:,} folders  |  {files:,} files  |  {format_bytes(total_bytes).strip()}"
                )
                self.hogs_detail_var.set(f"Current: {short}")
                self.status_var.set(f"SCANNING: {dirs:,} folders, {files:,} files ({format_bytes(total_bytes).strip()})")

            self.hogs_queue.put(update)

        def finish(result, err):
            if scan_id != self.hogs_scan_id:
                return
            self.hogs_cancel_event = None
            if err is not None:
                self.hogs_stop_btn.configure(state="disabled")
                self.hogs_summary_var.set(f"Scan failed: {err}")
                self.status_var.set("SPACE HOGS SCAN FAILED")
                messagebox.showerror("SCAN ERROR", str(err))
                return

            self.hogs_root = result.root
            self.hogs_treemap_node = result.root
            self._update_hogs_summary(result.elapsed_sec, result.cancelled)
            self._refresh_hogs_drives()
            self._render_hogs_view(auto_expand=expand_all and result.root.is_dir and not result.cancelled)
            self.beep(1100, 60)

        def worker():
            try:
                res = scan_tree(root, cancel_event=cancel_event, progress_cb=on_progress)
                self.hogs_queue.put(lambda r=res: finish(r, None))
            except Exception as exc:
                self.hogs_queue.put(lambda e=exc: finish(None, e))

        threading.Thread(target=worker, daemon=True).start()

    def _update_hogs_summary(self, elapsed_sec: float | None = None, cancelled: bool = False):
        if self.hogs_root is None:
            self.hogs_summary_var.set("No active scan.")
            return
        r = self.hogs_root
        prefix = "PARTIAL SCAN (STOPPED)" if cancelled else "SCAN COMPLETE"
        timing = f" in {elapsed_sec:.1f}s" if elapsed_sec is not None else ""
        skipped = f"  |  {r.error_count:,} skipped" if r.error_count else ""
        self.hogs_summary_var.set(
            f"{prefix}{timing}: {r.path}  —  {format_bytes(r.size_bytes).strip()}  |  "
            f"{r.dir_count:,} folders  |  {r.file_count:,} files{skipped}"
        )
        self.status_var.set(f"{prefix}: {r.path} ({format_bytes(r.size_bytes).strip()})")

    def _cancel_hogs_expand(self):
        if self.hogs_expand_job is not None:
            try:
                self.after_cancel(self.hogs_expand_job)
            except Exception:
                pass
            self.hogs_expand_job = None

    def _expand_tree_from(self, start_iids: list[str]):
        self._cancel_hogs_expand()
        queue_iids = list(start_iids)
        expanded_count = 0
        self.hogs_stop_btn.configure(state="normal")

        def step():
            nonlocal expanded_count
            self.hogs_expand_job = None
            batch = 40
            while queue_iids and batch > 0:
                iid = queue_iids.pop(0)
                if not self.hogs_tree.exists(iid):
                    continue
                node = self.hogs_iid_to_node.get(iid)
                if node is None or not node.is_dir:
                    continue
                if iid not in self.hogs_populated:
                    self._populate_hogs_children(iid, node)
                self.hogs_tree.item(iid, open=True)
                expanded_count += 1
                batch -= 1
                for child_iid in self.hogs_tree.get_children(iid):
                    child_node = self.hogs_iid_to_node.get(child_iid)
                    if child_node is not None and child_node.is_dir and child_node.children:
                        queue_iids.append(child_iid)

            if queue_iids:
                self.status_var.set(f"EXPANDING FOLDERS: {expanded_count:,} open ({len(queue_iids):,} queued)...")
                self.hogs_expand_job = self.after(5, step)
            else:
                self.hogs_stop_btn.configure(state="disabled")
                self.status_var.set(f"EXPANDED {expanded_count:,} FOLDER(S)")
                self.beep(1040, 40)

        self.hogs_expand_job = self.after(1, step)

    def expand_all_hogs(self):
        roots = list(self.hogs_tree.get_children(""))
        if not roots:
            return
        self._expand_tree_from(roots)

    def expand_selected_subtree(self):
        sel = [i for i in self.hogs_tree.selection() if i in self.hogs_iid_to_node]
        if sel:
            self._expand_tree_from(sel)

    def collapse_all_hogs(self):
        self._cancel_hogs_expand()
        self.hogs_stop_btn.configure(state="disabled")

        def collapse(iid: str, keep_open: bool = False):
            for child in self.hogs_tree.get_children(iid):
                collapse(child, False)
            self.hogs_tree.item(iid, open=keep_open)

        for root_iid in self.hogs_tree.get_children(""):
            collapse(root_iid, keep_open=True)
        self.status_var.set("COLLAPSED FOLDER TREE")

    def collapse_selected_subtree(self):
        self._cancel_hogs_expand()

        def collapse(iid: str):
            for child in self.hogs_tree.get_children(iid):
                collapse(child)
            self.hogs_tree.item(iid, open=False)

        for iid in self.hogs_tree.selection():
            if self.hogs_tree.exists(iid):
                collapse(iid)

    def _refresh_hogs_ancestors_and_shares(self, start_node: SpaceNode | None):
        """Refresh Treeview display values for all visible nodes after sizes change."""
        cur = start_node
        while cur is not None:
            iid = self.hogs_node_to_iid.get(id(cur))
            if iid and self.hogs_tree.exists(iid):
                text, values = self._format_node_row(cur)
                self.hogs_tree.item(iid, text=text, values=values)
                # Keep displayed children sorted by updated size descending.
                if iid in self.hogs_populated:
                    pos = 0
                    for child in cur.children:
                        child_iid = self.hogs_node_to_iid.get(id(child))
                        if child_iid and self.hogs_tree.exists(child_iid):
                            self.hogs_tree.move(child_iid, iid, pos)
                            pos += 1
            cur = cur.parent

        # Update % share column for every currently rendered node since root total changed.
        total = self.hogs_root.size_bytes if self.hogs_root is not None else 0
        for iid, node in list(self.hogs_iid_to_node.items()):
            if self.hogs_tree.exists(iid):
                self.hogs_tree.set(iid, "share", self._format_share_cell(node.size_bytes, total))

    def rescan_selected_hogs(self):
        if self.hogs_root is None:
            return
        sel = [i for i in self.hogs_tree.selection() if i in self.hogs_iid_to_node]
        target_node = self.hogs_iid_to_node[sel[0]] if sel else self.hogs_root
        if not target_node.is_dir and target_node.parent is not None:
            target_node = target_node.parent
        if target_node is self.hogs_root:
            self._start_hogs_scan(self.hogs_root.path, expand_all=False)
            return

        target_path = target_node.path
        target_iid = self.hogs_node_to_iid.get(id(target_node))
        scan_id = self.hogs_scan_id
        self.status_var.set(f"RESCANNING {target_path}...")

        def finish(res, err):
            if scan_id != self.hogs_scan_id or self.hogs_root is None:
                return
            if err is not None:
                messagebox.showerror("RESCAN ERROR", str(err))
                return
            parent = target_node.parent
            was_open = bool(target_iid and self.hogs_tree.exists(target_iid) and self.hogs_tree.item(target_iid, "open"))
            self.hogs_root.replace_node(target_node, res.root)
            if target_iid and self.hogs_tree.exists(target_iid):
                parent_iid = self.hogs_tree.parent(target_iid)
                idx = self.hogs_tree.index(target_iid)
                self._forget_hogs_subtree(target_iid)
                self.hogs_tree.delete(target_iid)
                new_iid = self._insert_hogs_node(parent_iid, res.root, index=idx)
                if was_open and res.root.is_dir:
                    self._populate_hogs_children(new_iid, res.root)
                    self.hogs_tree.item(new_iid, open=True)
                self.hogs_tree.selection_set(new_iid)
                self.hogs_tree.focus(new_iid)
            self._refresh_hogs_ancestors_and_shares(parent)
            self._update_hogs_summary(res.elapsed_sec, False)
            self._on_hogs_select()
            self.beep(1100, 60)

        done_flag = threading.Event()
        self.hogs_cancel_event = done_flag
        self._ensure_hogs_poller()

        def worker():
            try:
                res = scan_tree(target_path)
                self.hogs_queue.put(lambda r=res: (setattr(self, "hogs_cancel_event", None), finish(r, None)))
            except Exception as exc:
                self.hogs_queue.put(lambda e=exc: (setattr(self, "hogs_cancel_event", None), finish(None, e)))

        threading.Thread(target=worker, daemon=True).start()

    def open_selected_hogs_in_explorer(self):
        sel = [i for i in self.hogs_tree.selection() if i in self.hogs_iid_to_node]
        if not sel:
            return
        target = self.hogs_iid_to_node[sel[0]].path
        if not target.exists():
            messagebox.showwarning("NOT FOUND", f"Path no longer exists:\n{target}")
            return
        try:
            if sys.platform == "win32":
                if target.is_dir():
                    os.startfile(str(target))
                else:
                    subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
        except Exception as exc:
            messagebox.showerror("OPEN ERROR", str(exc))

    def _current_hogs_filter_params(self) -> tuple[str, int, int]:
        query = self.hogs_search_var.get().strip() if hasattr(self, "hogs_search_var") else ""
        size_lbl = self.hogs_min_size_var.get() if hasattr(self, "hogs_min_size_var") else self.HOGS_MIN_SIZE_OPTIONS[0][0]
        age_lbl = self.hogs_age_var.get() if hasattr(self, "hogs_age_var") else self.HOGS_AGE_OPTIONS[0][0]
        min_bytes = dict(self.HOGS_MIN_SIZE_OPTIONS).get(size_lbl, 0)
        min_age_days = dict(self.HOGS_AGE_OPTIONS).get(age_lbl, 0)
        return query, min_bytes, min_age_days

    def apply_hogs_filters(self):
        if self.hogs_root is None:
            return
        self._render_hogs_view(auto_expand=False)

    def clear_hogs_filters(self):
        self.hogs_search_var.set("")
        self.hogs_min_size_var.set(self.HOGS_MIN_SIZE_OPTIONS[0][0])
        self.hogs_age_var.set(self.HOGS_AGE_OPTIONS[0][0])
        if self.hogs_root is not None:
            self._render_hogs_view(auto_expand=False)

    def set_hogs_view(self, mode: str):
        self.hogs_view_mode = mode
        if mode == "treemap":
            self.hogs_tree_wrap.pack_forget()
            self.hogs_treemap_wrap.pack(fill="both", expand=True)
            if self.hogs_treemap_node is None and self.hogs_root is not None:
                self.hogs_treemap_node = self.hogs_root
            self._draw_hogs_treemap()
        else:
            self.hogs_treemap_wrap.pack_forget()
            self.hogs_tree_wrap.pack(fill="both", expand=True)
            if self.hogs_root is not None:
                self._render_hogs_view(auto_expand=False)

    def _render_hogs_view(self, auto_expand: bool = False):
        if self.hogs_root is None:
            self._clear_hogs_tree()
            self._draw_hogs_treemap()
            return
        query, min_bytes, min_age_days = self._current_hogs_filter_params()
        has_filter = bool(query or min_bytes > 0 or min_age_days > 0)

        if self.hogs_view_mode == "treemap":
            self.hogs_display_root = filter_tree(self.hogs_root, query, min_bytes, min_age_days) if has_filter else self.hogs_root
            if self.hogs_treemap_node is None or (self.hogs_display_root and self.hogs_display_root.find_by_path(self.hogs_treemap_node.path) is None):
                self.hogs_treemap_node = self.hogs_display_root
            self._draw_hogs_treemap()
            self.hogs_stop_btn.configure(state="disabled")
            return

        self._clear_hogs_tree()
        if self.hogs_view_mode == "top_files":
            self.hogs_tree.heading("#0", text="TOP 100 LARGEST FILES", anchor="w")
            files = top_largest_files(self.hogs_root, limit=100, query=query, min_bytes=min_bytes, min_age_days=min_age_days)
            total = self.hogs_root.size_bytes
            for fnode in files:
                ext = fnode.path.suffix.lower()
                kind = f"File ({ext})" if ext else "File"
                mod_str = datetime.fromtimestamp(fnode.mtime).strftime("%Y-%m-%d") if fnode.mtime > 0 else "—"
                iid = self.hogs_tree.insert(
                    "",
                    "end",
                    text=str(fnode.path),
                    values=(format_bytes(fnode.size_bytes).strip(), self._format_share_cell(fnode.size_bytes, total), mod_str, kind),
                )
                self.hogs_iid_to_node[iid] = fnode
                self.hogs_node_to_iid[id(fnode)] = iid
            self.hogs_detail_var.set(f"TOP LARGEST FILES: Showing {len(files)} file(s)" + (" (filtered)" if has_filter else ""))
            self.hogs_stop_btn.configure(state="disabled")
            return

        self.hogs_tree.heading("#0", text="FOLDER / FILE TREE", anchor="w")
        display_root = filter_tree(self.hogs_root, query, min_bytes, min_age_days) if has_filter else self.hogs_root
        self.hogs_display_root = display_root
        if display_root is None:
            self.hogs_detail_var.set("No files or folders match the current filter.")
            self.hogs_stop_btn.configure(state="disabled")
            return

        root_iid = self._insert_hogs_node("", display_root)
        if display_root.is_dir:
            self._populate_hogs_children(root_iid, display_root)
            self.hogs_tree.item(root_iid, open=True)
        self.hogs_tree.selection_set(root_iid)
        self.hogs_tree.focus(root_iid)
        self._on_hogs_select()
        if (auto_expand or has_filter) and display_root.is_dir:
            self._expand_tree_from([root_iid])
        else:
            self.hogs_stop_btn.configure(state="disabled")

    def warp_selected_hogs_folder(self):
        target_node = None
        if self.hogs_view_mode == "treemap" and self.hogs_treemap_node is not None:
            target_node = self.hogs_treemap_node
        else:
            sel = [i for i in self.hogs_tree.selection() if i in self.hogs_iid_to_node]
            if sel:
                target_node = self.hogs_iid_to_node[sel[0]]
        if target_node is None:
            messagebox.showinfo("WARP FOLDER", "Select a folder in Space Hogs first.")
            return
        folder = target_node.path if target_node.is_dir else target_node.path.parent
        if is_drive_root(folder):
            messagebox.showerror("WARP FOLDER", "Select a subfolder rather than a drive root.")
            return
        self.warp_src.delete(0, "end")
        self.warp_src.insert(0, str(folder))
        self.nb.select(self.tab_warp)
        self.warp_dst.focus_set()
        self.status_var.set(f"WARP SOURCE PRE-FILLED: {folder}")

    def _draw_hogs_treemap(self):
        c = self.hogs_treemap_canvas
        c.delete("all")
        self.hogs_treemap_rects = []
        t = THEMES[self.current_theme.get()]
        retro = t.get("retro", False)
        c.configure(bg=t["panel"], highlightbackground=t["border"])
        node = self.hogs_treemap_node or self.hogs_display_root or self.hogs_root
        if node is None:
            self.hogs_treemap_path_var.set("Treemap: Run a Space Hogs scan first.")
            return
        self.hogs_treemap_path_var.set(f"TREEMAP: {node.path}  ({format_bytes(node.size_bytes).strip()})")
        w = max(c.winfo_width(), 200)
        h = max(c.winfo_height(), 160)
        children = node.children if node.is_dir and node.children else [node]
        rects = compute_treemap_rects(children, 4, 4, w - 8, h - 8, max_items=45)
        self.hogs_treemap_rects = rects

        palette = t["accents"] if retro else [t["dim"], t["sweep"], t["panel"], t["scan"]]
        text_fg = t["fg"]
        outline_col = t["border"] if retro else t["fg"]
        font_main = ("Jost", 9, "bold") if retro else ("Consolas", 9, "bold")
        font_sub = ("Courier Prime", 8) if retro else ("Consolas", 8)

        for rect in rects:
            fill = palette[rect.color_index % len(palette)]
            x1, y1, x2, y2 = rect.x + 1, rect.y + 1, rect.x + rect.w - 1, rect.y + rect.h - 1
            if x2 <= x1 or y2 <= y1:
                continue
            c.create_rectangle(x1, y1, x2, y2, fill=fill, outline=outline_col, width=1.5 if retro else 1)
            bw, bh = x2 - x1, y2 - y1
            if bw >= 58 and bh >= 24:
                max_chars = max(4, int((bw - 10) / 7))
                label = rect.node.name if len(rect.node.name) <= max_chars else rect.node.name[: max_chars - 1] + "…"
                if rect.node.is_dir:
                    label = "[D] " + label if not retro else label
                c.create_text(x1 + 6, y1 + 6, anchor="nw", text=label, fill=text_fg, font=font_main)
                if bh >= 40:
                    c.create_text(
                        x1 + 6,
                        y1 + 22,
                        anchor="nw",
                        text=format_bytes(rect.node.size_bytes).strip(),
                        fill=text_fg,
                        font=font_sub,
                    )

    def _treemap_hit(self, x: float, y: float) -> TreemapRect | None:
        for rect in self.hogs_treemap_rects:
            if rect.x <= x <= rect.x + rect.w and rect.y <= y <= rect.y + rect.h:
                return rect
        return None

    def _on_treemap_hover(self, event):
        hit = self._treemap_hit(event.x, event.y)
        if hit is None:
            return
        total = self.hogs_root.size_bytes if self.hogs_root else hit.node.size_bytes
        pct = (hit.node.size_bytes / total * 100.0) if total > 0 else 0.0
        kind = "Folder (click to drill in)" if hit.node.is_dir else "File (click to reveal in Tree)"
        self.hogs_detail_var.set(
            f"TREEMAP: {hit.node.path}  —  {format_bytes(hit.node.size_bytes).strip()} ({pct:.1f}%) | {kind}"
        )

    def _on_treemap_click(self, event):
        hit = self._treemap_hit(event.x, event.y)
        if hit is None:
            return
        if hit.node.is_dir and hit.node.children:
            self.hogs_treemap_node = hit.node
            self._draw_hogs_treemap()
        else:
            self._focus_path_in_hogs_tree(hit.node.path)

    def treemap_up(self):
        if self.hogs_treemap_node is not None and self.hogs_treemap_node.parent is not None:
            self.hogs_treemap_node = self.hogs_treemap_node.parent
            self._draw_hogs_treemap()

    def treemap_show_in_tree(self):
        target = self.hogs_treemap_node.path if self.hogs_treemap_node is not None else None
        self.set_hogs_view("tree")
        if target is not None:
            self._focus_path_in_hogs_tree(target)

    def _focus_path_in_hogs_tree(self, target_path: Path):
        if self.hogs_root is None:
            return
        if self.hogs_view_mode != "tree":
            self.set_hogs_view("tree")
        display_root = self.hogs_display_root or self.hogs_root
        target_node = display_root.find_by_path(target_path)
        if target_node is None:
            self.clear_hogs_filters()
            target_node = self.hogs_root.find_by_path(target_path)
        if target_node is None:
            return
        chain: list[SpaceNode] = []
        cur: SpaceNode | None = target_node
        while cur is not None:
            chain.append(cur)
            cur = cur.parent
        chain.reverse()
        for ancestor in chain[:-1]:
            aid = self.hogs_node_to_iid.get(id(ancestor))
            if aid and self.hogs_tree.exists(aid):
                if aid not in self.hogs_populated:
                    self._populate_hogs_children(aid, ancestor, start=0, limit=len(ancestor.children))
                self.hogs_tree.item(aid, open=True)
        tid = self.hogs_node_to_iid.get(id(target_node))
        if tid and self.hogs_tree.exists(tid):
            self.hogs_tree.selection_set(tid)
            self.hogs_tree.focus(tid)
            self.hogs_tree.see(tid)
            self._on_hogs_select()

    def save_hogs_snapshot(self):
        if self.hogs_root is None:
            messagebox.showinfo("SAVE SNAPSHOT", "Run a Space Hogs scan first.")
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            initialfile=f"DiskSprite_Snapshot_{ts}.json",
            filetypes=[("DiskSprite Snapshot (*.json)", "*.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            save_snapshot(self.hogs_root, Path(path))
            self.status_var.set(f"SNAPSHOT SAVED: {path}")
            self.beep(1040, 40)
        except Exception as exc:
            messagebox.showerror("SNAPSHOT ERROR", str(exc))

    def compare_hogs_snapshot(self):
        if self.hogs_root is None:
            messagebox.showinfo("COMPARE SNAPSHOT", "Run a Space Hogs scan first, then compare against an earlier snapshot.")
            return
        path = filedialog.askopenfilename(
            filetypes=[("DiskSprite Snapshot (*.json)", "*.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            old_snap = load_snapshot(Path(path))
            diffs = diff_snapshots(old_snap, self.hogs_root, limit=150)
        except Exception as exc:
            messagebox.showerror("COMPARE ERROR", str(exc))
            return

        t = THEMES[self.current_theme.get()]
        win = tk.Toplevel(self)
        win.title("DiskSprite — Drive Growth Diff")
        win.geometry("820x500")
        win.configure(bg=t["bg"])
        created = old_snap.get("created_at", "earlier")
        hdr = tk.Label(
            win,
            text=f"GROWTH SINCE {created}  (vs. {self.hogs_root.path}) — {len(diffs)} changed folder(s)",
            bg=t["bg"],
            fg=t["fg"],
            font=("Consolas", 10, "bold"),
            anchor="w",
        )
        hdr.pack(fill="x", padx=12, pady=(10, 6))

        tv = ttk.Treeview(win, columns=("delta", "old", "new"), style="Hogs.Treeview")
        tv.heading("#0", text="FOLDER PATH", anchor="w")
        tv.heading("delta", text="CHANGE", anchor="e")
        tv.heading("old", text="BEFORE", anchor="e")
        tv.heading("new", text="NOW", anchor="e")
        tv.column("#0", width=460, stretch=True)
        tv.column("delta", width=115, anchor="e", stretch=False)
        tv.column("old", width=105, anchor="e", stretch=False)
        tv.column("new", width=105, anchor="e", stretch=False)
        tv.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        iid_to_path: dict[str, Path] = {}
        for entry in diffs:
            sign = "+" if entry.delta_bytes > 0 else ""
            iid = tv.insert(
                "",
                "end",
                text=entry.path,
                values=(
                    f"{sign}{format_bytes(entry.delta_bytes).strip()}",
                    format_bytes(entry.old_bytes).strip(),
                    format_bytes(entry.new_bytes).strip(),
                ),
            )
            iid_to_path[iid] = Path(entry.path)

        def jump():
            sel = tv.selection()
            if sel and sel[0] in iid_to_path:
                self._focus_path_in_hogs_tree(iid_to_path[sel[0]])
                win.destroy()

        tv.bind("<Double-1>", lambda e: jump())
        btn_row = tk.Frame(win, bg=t["bg"])
        btn_row.pack(fill="x", padx=12, pady=(0, 10))
        tk.Button(btn_row, text="JUMP TO FOLDER IN TREE", command=jump, bg=t["dim"], fg=t["fg"], padx=10, pady=4).pack(side="left")
        tk.Button(btn_row, text="CLOSE", command=win.destroy, bg=t["panel"], fg=t["fg"], padx=10, pady=4).pack(side="right")

    def delete_selected_hogs(self):
        sel = [i for i in self.hogs_tree.selection() if i in self.hogs_iid_to_node]
        if not sel:
            return
        selected_nodes = [self.hogs_iid_to_node[i] for i in sel]
        unique_paths = deduplicate_nested_paths([n.path for n in selected_nodes])
        path_to_node = {n.path: n for n in selected_nodes}
        targets = [path_to_node[p] for p in unique_paths if p in path_to_node]

        for node in targets:
            if is_drive_root(node.path):
                messagebox.showerror("PROTECTED DRIVE ROOT", f"Refusing to delete drive root:\n{node.path}")
                return

        total_bytes = sum(n.size_bytes for n in targets)
        total_dirs = sum((1 + n.dir_count) for n in targets if n.is_dir)
        total_files = sum(n.file_count for n in targets)
        recycle = bool(self.use_recycle_bin.get()) and sys.platform == "win32"

        if self.dry_run.get():
            verb = "MOVE TO RECYCLE BIN" if recycle else "DELETE"
            msg = (
                f"[DRY RUN] WOULD {verb} {len(targets)} item(s) "
                f"({total_dirs:,} folders, {total_files:,} files, {format_bytes(total_bytes).strip()})"
            )
            self.status_var.set(msg)
            self.hogs_detail_var.set(msg)
            return

        preview_lines = [f"• {n.path} ({format_bytes(n.size_bytes).strip()})" for n in targets[:6]]
        if len(targets) > 6:
            preview_lines.append(f"... and {len(targets) - 6} more item(s)")
        critical_hits = [n.path for n in targets if is_critical_system_path(n.path)]
        warning = (
            "\n\nWARNING: Selection includes a critical system directory! Deleting it may break your OS."
            if critical_hits
            else ""
        )
        action_title = "CONFIRM MOVE TO RECYCLE BIN" if recycle else "CONFIRM PERMANENT DELETE"
        action_verb = "Move" if recycle else "Permanently delete"
        action_suffix = " to the Recycle Bin?" if recycle else "?"
        prompt = (
            f"{action_verb} {len(targets)} selected item(s){action_suffix}\n"
            f"Folders: {total_dirs:,}  |  Files: {total_files:,}  |  Size: {format_bytes(total_bytes).strip()}\n\n"
            + "\n".join(preview_lines)
            + warning
        )
        if not messagebox.askyesno(action_title, prompt, icon="warning"):
            return

        self.status_var.set(f"{'RECYCLING' if recycle else 'DELETING'} {len(targets)} ITEM(S)...")
        scan_id = self.hogs_scan_id
        use_filtered = self.hogs_display_root is not None and self.hogs_display_root is not self.hogs_root

        def finish(report):
            if scan_id != self.hogs_scan_id:
                return
            freed = 0
            affected_parents: list[SpaceNode] = []
            deleted_set = set(report.deleted)
            for node in targets:
                if node.path not in deleted_set:
                    continue
                freed += node.size_bytes
                iid = self.hogs_node_to_iid.get(id(node))
                real_node = self.hogs_root.find_by_path(node.path) if self.hogs_root is not None else None
                if real_node is self.hogs_root:
                    self._clear_hogs_tree()
                    self.hogs_root = None
                    self.hogs_display_root = None
                    self.hogs_treemap_node = None
                else:
                    if real_node is not None and self.hogs_root is not None:
                        if real_node is node and real_node.parent is not None:
                            affected_parents.append(real_node.parent)
                        self.hogs_root.remove_node(real_node)
                    if use_filtered and node is not real_node and node.parent is not None and self.hogs_display_root is not None:
                        affected_parents.append(node.parent)
                        self.hogs_display_root.remove_node(node)
                    if iid and self.hogs_tree.exists(iid):
                        self._forget_hogs_subtree(iid)
                        self.hogs_tree.delete(iid)

            for parent in affected_parents:
                for more_iid, (m_node, m_offset) in list(self.hogs_more_nodes.items()):
                    if m_node is parent and self.hogs_tree.exists(more_iid):
                        new_offset = max(0, m_offset - 1)
                        remaining = len(parent.children) - new_offset
                        if remaining <= 0:
                            self.hogs_more_nodes.pop(more_iid, None)
                            self.hogs_tree.delete(more_iid)
                        else:
                            self.hogs_more_nodes[more_iid] = (parent, new_offset)
                            self.hogs_tree.item(
                                more_iid,
                                text=f"[+ Show {min(remaining, self.HOGS_MORE_BATCH):,} more of {remaining:,} remaining items...]",
                                values=("", "", f"{remaining:,}", "More"),
                            )
            seen_parents = set()
            for parent in affected_parents:
                if id(parent) not in seen_parents:
                    seen_parents.add(id(parent))
                    self._refresh_hogs_ancestors_and_shares(parent)
            if self.hogs_view_mode == "treemap":
                self._draw_hogs_treemap()
            self._update_hogs_summary()
            self._on_hogs_select()
            self._refresh_hogs_drives()
            self.beep(1100, 60)

            verb_done = "RECYCLED" if report.recycled else "DELETED"
            summary = f"{verb_done} {len(report.deleted)} ITEM(S) — FREED {format_bytes(freed).strip()}"
            if report.failed:
                summary += f" ({len(report.failed)} failed)"
                err_lines = "\n".join(f"• {p}: {e}" for p, e in report.failed[:8])
                messagebox.showwarning("PARTIAL DELETE", f"Some items could not be removed:\n\n{err_lines}")
            self.status_var.set(summary)
            self.hogs_detail_var.set(summary)

        def worker():
            report = delete_paths([n.path for n in targets], dry_run=False, use_recycle_bin=recycle)
            self.hogs_queue.put(lambda rep=report: finish(rep))

        self._start_bg_worker(worker)

    def export_hogs_report(self):
        if self.hogs_root is None:
            messagebox.showinfo("EXPORT LOG", "Run a Space Hogs scan first.")
            return
        self._export_text(format_tree_report(self.hogs_root, max_depth=6), "SpaceHogs")

    # ---------- Tab 5: UNWARP & ROLLBACK RECOVERY ----------
    def _build_unwarp_tab(self):
        self.recovery_banner = tk.Frame(self.tab_unwarp)
        self.recovery_var = tk.StringVar(value="")
        self.recovery_lbl = tk.Label(self.recovery_banner, textvariable=self.recovery_var, anchor="w", font=("Consolas", 9, "bold"))
        self.recovery_lbl.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._make_btn(self.recovery_banner, "INSPECT RECOVERY", self.inspect_pending_recovery).pack(side="right", padx=3)
        self._make_btn(self.recovery_banner, "ARCHIVE RESOLVED JOURNAL", self.archive_pending_recovery).pack(side="right", padx=3)

        top = tk.Frame(self.tab_unwarp)
        top.pack(fill="x", padx=12, pady=10)
        tk.Label(top, text="ACTIVE WARPED JUNCTIONS & ROLLBACK BACKUPS", font=("Consolas", 10, "bold")).pack(side="left")
        self._make_btn(top, "EXPORT LOG", lambda: self._export_text("\n".join(self.unwarp_list.get(0, "end")), "Unwarp")).pack(side="right", padx=3)
        self._make_btn(top, "REFRESH", self.refresh_unwarp_list).pack(side="right", padx=3)
        self._make_btn(top, "VERIFY & DELETE ROLLBACK", self.delete_selected_rollback).pack(side="right", padx=3)
        self._make_btn(top, "UNWARP SELECTED", self.run_unwarp).pack(side="right", padx=3)

        self.unwarp_list = tk.Listbox(self.tab_unwarp, font=("Consolas", 10), bd=2, relief="sunken")
        self.unwarp_list.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.warp_statuses = []
        self.refresh_unwarp_list()

    def refresh_unwarp_list(self):
        journal = WARP_DB.with_suffix(".pending.json")
        pending = load_pending_journal(journal)
        if pending is not None:
            self.recovery_var.set(
                f"!! INTERRUPTED MOVE DETECTED ({journal.name}): {pending.get('source')} -> {pending.get('target')}"
            )
            if not self.recovery_banner.winfo_ismapped():
                self.recovery_banner.pack(fill="x", padx=12, pady=(8, 0), before=self.unwarp_list.master.winfo_children()[1])
        elif self.recovery_banner.winfo_ismapped():
            self.recovery_banner.pack_forget()

        self.unwarp_list.delete(0, "end")
        self.warp_statuses = inspect_warp_records(self.warp_records)
        for st in self.warp_statuses:
            bak_info = (
                f"  |  ROLLBACK BACKUP: {st.backup.name} ({format_bytes(st.backup_bytes).strip()})"
                if st.backup_exists and st.backup is not None
                else ("  |  Backup cleaned" if st.backup else "")
            )
            health = "" if st.target_exists else "  [!! TARGET MISSING]"
            self.unwarp_list.insert("end", f"{st.source}  <==>  {st.target}{bak_info}{health}")

    def inspect_pending_recovery(self):
        journal = WARP_DB.with_suffix(".pending.json")
        pending = load_pending_journal(journal)
        if pending is None:
            messagebox.showinfo("RECOVERY", "No pending interrupted move journal found.")
            return
        details = (
            f"Pending journal: {journal.resolve()}\n\n"
            f"Source:   {pending.get('source', 'N/A')}\n"
            f"Target:   {pending.get('target', 'N/A')}\n"
            f"Rollback: {pending.get('backup', 'N/A')}\n\n"
            "Guidance:\n"
            "1. Preserve all copies until you verify your files.\n"
            "2. If source is missing during a forward move, rename the rollback folder back to source.\n"
            "3. Once reconciled, click ARCHIVE RESOLVED JOURNAL to re-enable Warp moves."
        )
        messagebox.showinfo("WARP RECOVERY ASSISTANT", details)

    def archive_pending_recovery(self):
        journal = WARP_DB.with_suffix(".pending.json")
        if not journal.exists():
            return
        if not messagebox.askyesno(
            "ARCHIVE PENDING JOURNAL",
            f"Confirm you have verified and reconciled your folders before archiving:\n{journal.resolve()}",
        ):
            return
        try:
            archived = archive_pending_journal(journal)
            self.status_var.set(f"ARCHIVED RECOVERY JOURNAL: {archived.name}")
            self.refresh_unwarp_list()
        except Exception as exc:
            messagebox.showerror("ARCHIVE ERROR", str(exc))

    def delete_selected_rollback(self):
        sel = self.unwarp_list.curselection()
        if not sel:
            messagebox.showinfo("ROLLBACK CLEANUP", "Select a warped junction entry first.")
            return
        idx = sel[0]
        if idx >= len(self.warp_statuses):
            return
        st = self.warp_statuses[idx]
        if not st.backup_exists or st.backup is None:
            messagebox.showinfo("NO ROLLBACK COPY", "No retained rollback backup folder exists for this entry.")
            return
        if not st.target_exists:
            messagebox.showerror(
                "TARGET NOT VERIFIED",
                f"Refusing to remove rollback backup because target folder was not found:\n{st.target}",
            )
            return
        if self.dry_run.get():
            self.status_var.set(f"[DRY RUN] WOULD REMOVE ROLLBACK COPY: {st.backup} ({format_bytes(st.backup_bytes).strip()})")
            return
        recycle = bool(self.use_recycle_bin.get()) and sys.platform == "win32"
        verb = "Move rollback copy to Recycle Bin" if recycle else "Permanently delete rollback copy"
        if not messagebox.askyesno(
            "VERIFY & DELETE ROLLBACK",
            f"Target verified at:\n{st.target}\n\n{verb}?\n{st.backup}\nSize: {format_bytes(st.backup_bytes).strip()}",
            icon="warning",
        ):
            return

        def finish(rep):
            if rep.deleted:
                st.record.pop("backup", None)
                self._save_warp_db()
                self.refresh_unwarp_list()
                self.status_var.set(f"ROLLBACK REMOVED — FREED {format_bytes(st.backup_bytes).strip()}")
                self.beep(1100, 60)
            else:
                err = rep.failed[0][1] if rep.failed else "Unknown error"
                messagebox.showerror("ROLLBACK DELETE FAILED", err)

        def worker():
            rep = delete_paths([st.backup], dry_run=False, use_recycle_bin=recycle)
            self.hogs_queue.put(lambda r=rep: finish(r))

        self._start_bg_worker(worker)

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

    # ---------- Tab 6: GROUPED DUPLICATE FILE HUNTER ----------
    def _build_dupes_tab(self):
        top = tk.Frame(self.tab_dupes)
        top.pack(fill="x", padx=12, pady=(10, 4))
        self.dupes_dir = tk.Entry(top, width=44, font=("Consolas", 10))
        self.dupes_dir.insert(0, self.app_settings.get("dupes_dir") or str(Path.home() / "Downloads"))
        self.dupes_dir.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._make_btn(top, "BROWSE", lambda: self._pick_dir(self.dupes_dir)).pack(side="left", padx=3)
        self._make_btn(top, "SCAN DUPES", self.scan_dupes).pack(side="left", padx=3)
        self.dupes_stop_btn = self._make_btn(top, "STOP", self.stop_dupes_scan)
        self.dupes_stop_btn.configure(state="disabled")
        self.dupes_stop_btn.pack(side="left", padx=3)

        smart_bar = tk.Frame(self.tab_dupes)
        smart_bar.pack(fill="x", padx=12, pady=(0, 6))
        tk.Label(smart_bar, text="SMART SELECT:", font=("Consolas", 9, "bold")).pack(side="left", padx=(0, 4))
        self._make_btn(smart_bar, "KEEP NEWEST", lambda: self.apply_dupe_strategy("keep_newest")).pack(side="left", padx=3)
        self._make_btn(smart_bar, "KEEP OLDEST", lambda: self.apply_dupe_strategy("keep_oldest")).pack(side="left", padx=3)
        self._make_btn(smart_bar, "KEEP SHORTEST", lambda: self.apply_dupe_strategy("keep_shortest_path")).pack(side="left", padx=3)
        self._make_btn(smart_bar, "CLEAR MARKS", self.clear_dupe_marks).pack(side="left", padx=3)
        self._make_btn(smart_bar, "DELETE MARKED", self.delete_selected_dupes).pack(side="right", padx=3)

        wrap = tk.Frame(self.tab_dupes)
        wrap.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        self.dupes_tree = ttk.Treeview(wrap, columns=("status", "size", "modified"), selectmode="extended", style="Hogs.Treeview")
        self.dupes_tree.heading("#0", text="DUPLICATE GROUP / FILE PATH (Double-click or Space to toggle mark)", anchor="w")
        self.dupes_tree.heading("status", text="ACTION", anchor="center")
        self.dupes_tree.heading("size", text="SIZE", anchor="e")
        self.dupes_tree.heading("modified", text="MODIFIED", anchor="w")
        self.dupes_tree.column("#0", width=560, stretch=True)
        self.dupes_tree.column("status", width=95, anchor="center", stretch=False)
        self.dupes_tree.column("size", width=105, anchor="e", stretch=False)
        self.dupes_tree.column("modified", width=135, anchor="w", stretch=False)

        dy = ttk.Scrollbar(wrap, orient="vertical", command=self.dupes_tree.yview, style="Hogs.Vertical.TScrollbar")
        dx = ttk.Scrollbar(wrap, orient="horizontal", command=self.dupes_tree.xview, style="Hogs.Horizontal.TScrollbar")
        self.dupes_tree.configure(yscrollcommand=dy.set, xscrollcommand=dx.set)
        self.dupes_tree.grid(row=0, column=0, sticky="nsew")
        dy.grid(row=0, column=1, sticky="ns")
        dx.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)

        self.dupes_tree.bind("<Double-1>", lambda e: self.toggle_selected_dupe_marks())
        self.dupes_tree.bind("<space>", lambda e: self.toggle_selected_dupe_marks())

        self.dupes_summary_var = tk.StringVar(value="Scan a folder to find exact SHA-256 duplicate file groups.")
        tk.Label(self.tab_dupes, textvariable=self.dupes_summary_var, anchor="w", font=("Consolas", 9, "bold")).pack(
            fill="x", padx=12, pady=(2, 8)
        )

    def stop_dupes_scan(self):
        if self.dupe_cancel_event is not None:
            self.dupe_cancel_event.set()
            self.status_var.set("STOPPING DUPLICATE SCAN...")

    def _render_dupes_tree(self):
        for iid in self.dupes_tree.get_children(""):
            self.dupes_tree.delete(iid)
        self.dupe_iid_to_path.clear()

        total_reclaimable = sum(g.reclaimable_bytes for g in self.dupe_groups)
        marked_bytes = 0
        for idx, grp in enumerate(self.dupe_groups, start=1):
            gid = self.dupes_tree.insert(
                "",
                "end",
                text=f"Group #{idx}  —  {len(grp.files)} identical copies  ({format_bytes(grp.reclaimable_bytes).strip()} reclaimable)",
                values=(f"{len(grp.files)} files", format_bytes(grp.size_bytes).strip(), grp.sha256[:12]),
                open=True,
            )
            for df in grp.files:
                marked = df.path in self.dupe_marked_paths
                if marked:
                    marked_bytes += df.size_bytes
                mod_str = datetime.fromtimestamp(df.mtime).strftime("%Y-%m-%d %H:%M") if df.mtime > 0 else "—"
                cid = self.dupes_tree.insert(
                    gid,
                    "end",
                    text=str(df.path),
                    values=("[DELETE]" if marked else "[KEEP]", format_bytes(df.size_bytes).strip(), mod_str),
                )
                self.dupe_iid_to_path[cid] = df.path

        self.dupes_summary_var.set(
            f"GROUPS: {len(self.dupe_groups):,}  |  RECLAIMABLE: {format_bytes(total_reclaimable).strip()}  |  "
            f"MARKED FOR REMOVAL: {len(self.dupe_marked_paths):,} file(s) ({format_bytes(marked_bytes).strip()})"
        )

    def scan_dupes(self):
        root = Path(self.dupes_dir.get().strip())
        if not root.exists():
            messagebox.showerror("DUPLICATE SCAN", f"Folder not found:\n{root}")
            return
        self._save_app_prefs()
        if self.dupe_cancel_event is not None:
            self.dupe_cancel_event.set()
        cancel_ev = threading.Event()
        self.dupe_cancel_event = cancel_ev
        self.dupes_stop_btn.configure(state="normal")
        self.dupe_groups = []
        self.dupe_marked_paths.clear()
        self._render_dupes_tree()
        self.status_var.set(f"SCANNING DUPLICATES IN {root}...")

        def finish(groups, cancelled):
            self.dupe_cancel_event = None
            self.dupes_stop_btn.configure(state="disabled")
            self.dupe_groups = groups
            self.dupe_marked_paths = select_duplicates_by_strategy(groups, "keep_newest")
            self._render_dupes_tree()
            total_copies = sum(len(g.files) - 1 for g in groups)
            prefix = "DUPLICATE SCAN STOPPED" if cancelled else "DUPLICATE SCAN COMPLETE"
            self.status_var.set(f"{prefix}: {len(groups):,} GROUP(S), {total_copies:,} EXTRA COPIES")
            self.beep(1100, 60)

        def worker():
            groups = find_duplicate_groups(
                root,
                cancel_event=cancel_ev,
                progress_cb=lambda msg: self.hogs_queue.put(lambda m=msg: self.status_var.set(m)),
            )
            self.hogs_queue.put(lambda g=groups, c=cancel_ev.is_set(): finish(g, c))

        self._start_bg_worker(worker)

    def apply_dupe_strategy(self, strategy: str):
        if not self.dupe_groups:
            return
        self.dupe_marked_paths = select_duplicates_by_strategy(self.dupe_groups, strategy)
        self._render_dupes_tree()
        self.status_var.set(f"APPLIED DUPLICATE STRATEGY: {strategy.upper()} ({len(self.dupe_marked_paths)} marked)")

    def clear_dupe_marks(self):
        self.dupe_marked_paths.clear()
        self._render_dupes_tree()

    def toggle_selected_dupe_marks(self):
        for iid in self.dupes_tree.selection():
            p = self.dupe_iid_to_path.get(iid)
            if p is None:
                continue
            if p in self.dupe_marked_paths:
                self.dupe_marked_paths.remove(p)
            else:
                self.dupe_marked_paths.add(p)
        self._render_dupes_tree()

    def delete_selected_dupes(self):
        targets = sorted(self.dupe_marked_paths, key=lambda p: str(p))
        if not targets:
            # Allow deleting directly highlighted file rows if nothing explicitly marked
            targets = [self.dupe_iid_to_path[i] for i in self.dupes_tree.selection() if i in self.dupe_iid_to_path]
        if not targets:
            return
        recycle = bool(self.use_recycle_bin.get()) and sys.platform == "win32"
        if self.dry_run.get():
            verb = "RECYCLE" if recycle else "DELETE"
            self.status_var.set(f"[DRY RUN] WOULD {verb} {len(targets)} DUPLICATE FILE(S)")
            return
        verb_prompt = "Move" if recycle else "Permanently delete"
        suffix = " to the Recycle Bin?" if recycle else "?"
        if not messagebox.askyesno("CONFIRM DUPLICATE REMOVAL", f"{verb_prompt} {len(targets)} marked duplicate file(s){suffix}"):
            return

        def finish(rep):
            deleted_set = set(rep.deleted)
            self.dupe_marked_paths -= deleted_set
            updated_groups: list[DuplicateGroup] = []
            for grp in self.dupe_groups:
                rem = [f for f in grp.files if f.path not in deleted_set]
                if len(rem) > 1:
                    updated_groups.append(DuplicateGroup(grp.size_bytes, grp.sha256, rem))
            self.dupe_groups = updated_groups
            self._render_dupes_tree()
            verb_done = "RECYCLED" if rep.recycled else "DELETED"
            self.status_var.set(f"{verb_done} {len(rep.deleted)} DUPLICATE FILE(S)")
            self.beep(1100, 60)

        def worker():
            rep = delete_paths(targets, dry_run=False, use_recycle_bin=recycle)
            self.hogs_queue.put(lambda r=rep: finish(r))

        self._start_bg_worker(worker)

    # ---------- Tab 7: DRIVE HEALTH (CND BARS & LOW-SPACE ALERTS) ----------
    def _build_health_tab(self):
        top = tk.Frame(self.tab_health)
        top.pack(fill="x", padx=12, pady=10)
        tk.Label(top, text="PHYSICAL DRIVE CONDITION (S.M.A.R.T. / CND & LOW-SPACE ALERTS)", font=("Consolas", 11, "bold")).pack(side="left")
        self._make_btn(top, "REFRESH CND", self.scan_health).pack(side="right", padx=4)

        self.health_log = tk.Text(self.tab_health, font=("Consolas", 10), bd=2, relief="sunken")
        self.health_log.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.after(400, self.scan_health)

    def scan_health(self):
        self.health_log.delete("1.0", "end")
        drives = list_available_drives()
        low_alerts = find_low_space_drives(drives, threshold_pct=10.0)
        if low_alerts:
            self.health_log.insert("end", "!! LOW DISK SPACE ALERTS (< 10% FREE):\n")
            for root, free_pct, free_b, total_b in low_alerts:
                self.health_log.insert(
                    "end",
                    f"   ! {root}  —  {free_pct:.1f}% FREE ({format_bytes(free_b).strip()} / {format_bytes(total_b).strip()})\n",
                )
            self.health_log.insert("end", f"{'=' * 66}\n\n")
        else:
            self.health_log.insert("end", ">> LOGICAL DRIVE SPACE: All drives above 10% free threshold.\n\n")

        self.health_log.insert("end", ">> QUERYING WINDOWS STORAGE RELIABILITY COUNTERS...\n\n")

        def finish(lines_out):
            self.health_log.insert("end", lines_out)

        def worker():
            if sys.platform != "win32":
                self.hogs_queue.put(lambda: finish("   (Windows PowerShell S.M.A.R.T. counters are available on Windows 11.)\n"))
                return
            ps = (
                "Get-PhysicalDisk | ForEach-Object { "
                "$c = $_ | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; "
                "[PSCustomObject]@{ Name=$_.FriendlyName; Health=$_.HealthStatus; Media=$_.MediaType; "
                "SizeGB=[math]::Round($_.Size/1GB,1); Temp=$c.Temperature; Wear=$c.Wear } "
                "} | ConvertTo-Json"
            )
            try:
                res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
                data = json.loads(res.stdout) if res.stdout.strip() else []
                if isinstance(data, dict):
                    data = [data]
                chunks = []
                for d in data:
                    wear = d.get("Wear")
                    cnd = max(0, 100 - int(wear)) if isinstance(wear, (int, float)) else (100 if d.get("Health") == "Healthy" else 40)
                    bars = max(1, min(20, cnd // 5))
                    gauge = "█" * bars + "░" * (20 - bars)
                    temp_val = d.get("Temp")
                    temp = f"{temp_val}°C" if temp_val is not None else "N/A"
                    alerts = []
                    if d.get("Health") and d.get("Health") != "Healthy":
                        alerts.append(f"HEALTH={d.get('Health')}")
                    if isinstance(temp_val, (int, float)) and temp_val >= 55:
                        alerts.append(f"HIGH TEMP ({temp_val}°C)")
                    if cnd <= 50:
                        alerts.append(f"LOW CND ({cnd}%)")
                    alert_line = f"!! ALERT: {', '.join(alerts)}\n" if alerts else ""
                    chunks.append(
                        f"DRIVE : {d.get('Name')} ({d.get('Media')}, {d.get('SizeGB')} GB)\n"
                        f"STATUS: {d.get('Health')}   |   TEMP: {temp}\n"
                        f"CND   : [{gauge}] {cnd}%\n"
                        f"{alert_line}{'-' * 66}\n"
                    )
                out = "".join(chunks) if chunks else "No physical disk data returned.\n"
            except Exception as exc:
                out = f"!! UNABLE TO PARSE DRIVE DATA: {exc}\n"
            self.hogs_queue.put(lambda text=out: finish(text))

        self._start_bg_worker(worker)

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
        self.hogs_drive_combo.configure(font=("Courier Prime", 10) if retro else ("Consolas", 9, "bold"))
        self.hogs_min_size_combo.configure(font=("Courier Prime", 9) if retro else ("Consolas", 9))
        self.hogs_age_combo.configure(font=("Courier Prime", 9) if retro else ("Consolas", 9))
        for combo in (self.theme_menu, self.hogs_drive_combo, self.hogs_min_size_combo, self.hogs_age_combo):
            popdown = self.tk.call("ttk::combobox::PopdownWindow", combo)
            self.tk.call(f"{popdown}.f.l", "configure", "-background", t["panel"], "-foreground", t["fg"],
                         "-selectbackground", t["dim"], "-selectforeground", t["accent"])

        hogs_accent = t["accents"][3] if retro else t["dim"]
        self.style.configure(
            "Hogs.Treeview",
            background=t["panel"],
            fieldbackground=t["panel"],
            foreground=t["fg"],
            bordercolor=t["dim"] if retro else t["border"],
            lightcolor=t["panel"],
            darkcolor=t["panel"],
            rowheight=26 if retro else 22,
            font=("Courier Prime", 10) if retro else ("Consolas", 9),
        )
        self.style.map(
            "Hogs.Treeview",
            background=[("selected", hogs_accent if retro else t["dim"])],
            foreground=[("selected", t["fg"] if retro else t["accent"])],
        )
        self.style.configure(
            "Hogs.Treeview.Heading",
            background=hogs_accent if retro else t["panel"],
            foreground=t["fg"],
            bordercolor=t["border"],
            relief="flat" if retro else "raised",
            font=("Jost", 10, "bold") if retro else ("Consolas", 9, "bold"),
        )
        self.style.map(
            "Hogs.Treeview.Heading",
            background=[("active", t["dim"])],
            foreground=[("active", t["accent"])],
        )
        for orient in ("Vertical", "Horizontal"):
            self.style.configure(
                f"Hogs.{orient}.TScrollbar",
                background=t["dim"],
                troughcolor=t["bg"],
                bordercolor=t["bg"],
                arrowcolor=t["fg"],
            )
        self.hogs_menu.configure(
            bg=t["panel"],
            fg=t["fg"],
            activebackground=hogs_accent if retro else t["dim"],
            activeforeground=t["fg"] if retro else t["accent"],
            font=("Jost", 10) if retro else ("Consolas", 9),
        )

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
        for w in (self.recycle_chk, self.dry_chk, self.audio_chk, self.crt_chk):
            w.master.configure(bg=t["panel"])
            w.configure(bg=t["panel"], highlightbackground=t["panel"])
        self.crt_chk.configure(text="MOTION" if retro else "CRT")
        self.admin_widget.configure(bg=t["panel"], fg=t["warn"] if not is_admin() else t["fg"])
        self.recovery_lbl.configure(fg=t["warn"])
        self.status_bar.configure(relief="flat" if retro else "sunken", bg=t["dim"] if retro else t["bg"])
        self._refresh_update_button()
        self._retheme_update_dialog()
        self._paint_tabs()
        self._draw_crt_banner()
        self._draw_hogs_treemap()


if __name__ == "__main__":
    load_fonts()
    app = DiskSpriteApp()
    app.mainloop()