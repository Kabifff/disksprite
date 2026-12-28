import ctypes
from folder_move import transfer
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import winsound
except ImportError:
    winsound = None

WARP_DB = Path("warped_folders.json")

THEMES = {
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
        self.title("DISKSPRITE // ROBCO STORAGE CONSOLE v1.1.0")
        self.geometry("1040x740")
        self.minsize(900, 620)

        ico = resource_path("disksprite.ico")
        if ico.exists():
            try:
                self.iconbitmap(default=str(ico))
            except Exception:
                pass

        self.current_theme = tk.StringVar(value="PIP-GREEN (FO3/4)")
        self.scanlines_on = tk.BooleanVar(value=True)
        self.dry_run = tk.BooleanVar(value=False)
        self.audio_on = tk.BooleanVar(value=True)
        self.sweep_y = 0

        self.style = ttk.Style(self)
        self.style.theme_use("clam")

        self.warp_records = self._load_warp_db()
        self.dupe_paths = []
        self._build_ui()
        self.apply_theme()
        self._animate_crt()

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

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=6)

        self.tab_clean = tk.Frame(self.nb)
        self.tab_warp = tk.Frame(self.nb)
        self.tab_opt = tk.Frame(self.nb)
        self.tab_hogs = tk.Frame(self.nb)
        self.tab_unwarp = tk.Frame(self.nb)
        self.tab_dupes = tk.Frame(self.nb)
        self.tab_health = tk.Frame(self.nb)

        self.nb.add(self.tab_clean, text=" [1] CLEAN ")
        self.nb.add(self.tab_warp, text=" [2] WARP ")
        self.nb.add(self.tab_opt, text=" [3] OPTIMIZE ")
        self.nb.add(self.tab_hogs, text=" [4] SPACE HOGS ")
        self.nb.add(self.tab_unwarp, text=" [5] UNWARP ")
        self.nb.add(self.tab_dupes, text=" [6] DUPLICATES ")
        self.nb.add(self.tab_health, text=" [7] DRIVE CND ")

        self._build_clean_tab()
        self._build_warp_tab()
        self._build_optimize_tab()
        self._build_hogs_tab()
        self._build_unwarp_tab()
        self._build_dupes_tab()
        self._build_health_tab()

        self.status_var = tk.StringVar(value="READY // DISKSPRITE v1.1.0 ONLINE")
        self.status_bar = tk.Label(
            self, textvariable=self.status_var, anchor="w", font=("Consolas", 10), bd=2, relief="sunken", padx=10, pady=5
        )
        self.status_bar.pack(fill="x", padx=10, pady=(2, 10))

    def _draw_crt_banner(self):
        t = THEMES[self.current_theme.get()]
        c = self.crt_canvas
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
            text=">> DISKSPRITE v1.1.0 // ROBCO INDUSTRIES UNIFIED STORAGE CONSOLE",
            fill=t["accent"], font=("Consolas", 13, "bold"),
        )
        c.create_text(
            16, 42, anchor="w",
            text="OS: WINDOWS 11   |   MODULES: CLEAN • WARP • TRIM • HOGS • DUPES • CND   |   GPL-3.0",
            fill=t["fg"], font=("Consolas", 9),
        )

    def _animate_crt(self):
        if self.scanlines_on.get():
            self.sweep_y = (self.sweep_y + 2) % 58
            self._draw_crt_banner()
        self.after(90, self._animate_crt)

    def _make_btn(self, parent, text, command):
        def wrapped():
            self.beep(880, 28)
            command()
        return tk.Button(
            parent, text=f"[ {text} ]", command=wrapped, font=("Consolas", 9, "bold"),
            relief="ridge", bd=2, padx=8, pady=4, cursor="hand2",
        )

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

    # ---------- Theme Engine ----------
    def apply_theme(self):
        t = THEMES[self.current_theme.get()]
        self.configure(bg=t["bg"])
        self.style.configure("TNotebook", background=t["bg"], borderwidth=0)
        self.style.configure("TNotebook.Tab", background=t["panel"], foreground=t["fg"], font=("Consolas", 9, "bold"), padding=[8, 4])
        self.style.map("TNotebook.Tab", background=[("selected", t["dim"])], foreground=[("selected", t["accent"])])

        def recolor(widget):
            cls = widget.winfo_class()
            if cls in ("Frame", "Tk"):
                widget.configure(bg=t["bg"])
            elif cls == "Label":
                widget.configure(bg=t["bg"], fg=t["fg"])
            elif cls == "Checkbutton":
                widget.configure(bg=t["bg"], fg=t["fg"], activebackground=t["panel"], activeforeground=t["accent"], selectcolor=t["panel"])
            elif cls == "Button":
                widget.configure(bg=t["panel"], fg=t["fg"], activeforeground=t["bg"], activebackground=t["fg"], highlightbackground=t["border"])
            elif cls in ("Text", "Entry", "Listbox"):
                widget.configure(bg=t["panel"], fg=t["fg"], insertbackground=t["fg"], selectbackground=t["dim"], selectforeground=t["accent"])
            for child in widget.winfo_children():
                recolor(child)

        recolor(self)
        self.header.configure(bg=t["panel"])
        for w in (self.dry_chk, self.audio_chk, self.crt_chk):
            w.configure(bg=t["panel"])
        self.admin_widget.configure(bg=t["panel"], fg=t["warn"] if not is_admin() else t["fg"])
        self._draw_crt_banner()


if __name__ == "__main__":
    app = DiskSpriteApp()
    app.mainloop()