import ctypes
import json
import os
import shutil
import stat
import string
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk


# ---------------- RETRO-FUTURISTIC PALETTE ----------------
BG_DARK = "#0B0E1A"       # Deep space background
BG_PANEL = "#14192D"      # Console panel surface
BG_INPUT = "#0E1222"      # Terminal / entry well
FG_TEXT = "#E6ECFF"       # Crisp ice-white text
FG_MUTED = "#8A95B8"      # Secondary label text

NEON_CYAN = "#00F0FF"     # Primary accent
NEON_PINK = "#FF2A85"     # Action / highlight accent
NEON_AMBER = "#FFB800"    # Warning / retro gold
NEON_MINT = "#00FF9D"     # Success / healthy drive
BORDER_GLOW = "#2B355C"   # Subtle panel border

FONT_UI = ("Consolas", 10)
FONT_BOLD = ("Consolas", 10, "bold")
FONT_TITLE = ("Consolas", 16, "bold")
FONT_MONO = ("Consolas", 9)

WARP_DB_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "DiskSprite")
WARP_DB_PATH = os.path.join(WARP_DB_DIR, "warped_folders.json")


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False


def elevate_if_needed():
    if not is_admin():
        params = f'"{os.path.abspath(__file__)}"'
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, None, 1
        )
        sys.exit(0)


def format_size(num_bytes):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num_bytes < 1024:
            return f"{num_bytes:.2f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.2f} PB"


def get_available_drives():
    drives = []
    for letter in string.ascii_uppercase:
        path = f"{letter}:\\"
        if os.path.exists(path):
            drives.append(path)
    return drives


def is_reparse_point_path(path):
    """Return True if path is a Windows symlink or NTFS junction."""
    try:
        st = os.lstat(path)
        return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def is_reparse_point(entry):
    """Detect Windows symlinks and NTFS junctions from a DirEntry."""
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def load_warp_db():
    if not os.path.isfile(WARP_DB_PATH):
        return []
    try:
        with open(WARP_DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def save_warp_db(entries):
    os.makedirs(WARP_DB_DIR, exist_ok=True)
    with open(WARP_DB_PATH, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2)


class DiskSpriteApp:
    def __init__(self, root):
        self.root = root
        self.root.title("DiskSprite // Retro-Futuristic Drive Console")
        self.root.geometry("900x670")
        self.root.minsize(780, 560)
        self.root.configure(bg=BG_DARK)

        self.found_files = []
        self.used_pct = 0.0

        self.setup_styles()
        self.build_ui()
        self.refresh_drives()
        self.refresh_warp_list()

    def setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        style.configure(".", background=BG_DARK, foreground=FG_TEXT, font=FONT_UI)
        style.configure("TFrame", background=BG_DARK)
        style.configure("Panel.TFrame", background=BG_PANEL)
        style.configure("TLabel", background=BG_DARK, foreground=FG_TEXT, font=FONT_UI)
        style.configure("Panel.TLabel", background=BG_PANEL, foreground=FG_TEXT, font=FONT_UI)
        style.configure("Muted.TLabel", background=BG_PANEL, foreground=FG_MUTED, font=FONT_MONO)

        for name, color in (("Cyan", NEON_CYAN), ("Pink", NEON_PINK), ("Mint", NEON_MINT)):
            style.configure(
                f"{name}.TButton",
                background=BG_PANEL,
                foreground=color,
                bordercolor=color,
                lightcolor=color,
                darkcolor=color,
                borderwidth=1,
                padding=(12, 6),
                font=FONT_BOLD,
            )
            style.map(
                f"{name}.TButton",
                background=[("active", color), ("disabled", "#1A1F33")],
                foreground=[("active", BG_DARK), ("disabled", "#4A5270")],
            )

        style.configure(
            "TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_PANEL,
            foreground=NEON_CYAN,
            arrowcolor=NEON_CYAN,
            bordercolor=NEON_CYAN,
            lightcolor=BG_PANEL,
            darkcolor=BG_PANEL,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            foreground=[("readonly", NEON_CYAN)],
            selectbackground=[("readonly", BG_INPUT)],
            selectforeground=[("readonly", NEON_CYAN)],
        )

        style.configure(
            "TEntry",
            fieldbackground=BG_INPUT,
            foreground=NEON_MINT,
            insertcolor=NEON_CYAN,
            bordercolor=BORDER_GLOW,
        )

        style.configure("TNotebook", background=BG_DARK, borderwidth=0, tabmargins=(0, 4, 0, 0))
        style.configure(
            "TNotebook.Tab",
            background=BG_PANEL,
            foreground=FG_MUTED,
            padding=(12, 8),
            font=FONT_BOLD,
            borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#1E2642"), ("active", "#1A213B")],
            foreground=[("selected", NEON_CYAN), ("active", FG_TEXT)],
        )

        style.configure(
            "Treeview",
            background=BG_INPUT,
            fieldbackground=BG_INPUT,
            foreground=FG_TEXT,
            bordercolor=BORDER_GLOW,
            rowheight=24,
            font=FONT_MONO,
        )
        style.configure(
            "Treeview.Heading",
            background="#1D2440",
            foreground=NEON_AMBER,
            font=FONT_BOLD,
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", "#2A1B4E")],
            foreground=[("selected", NEON_CYAN)],
        )

        style.configure(
            "Vertical.TScrollbar",
            background=BG_PANEL,
            troughcolor=BG_INPUT,
            bordercolor=BG_DARK,
            arrowcolor=NEON_CYAN,
        )

    def build_ui(self):
        # -------- RETRO-FUTURISTIC HEADER BANNER --------
        header = tk.Canvas(self.root, height=68, bg=BG_DARK, highlightthickness=0)
        header.pack(fill="x", padx=12, pady=(10, 4))

        header.create_rectangle(0, 8, 12, 56, fill=NEON_PINK, outline="")
        header.create_rectangle(18, 8, 24, 56, fill=NEON_AMBER, outline="")
        header.create_rectangle(30, 8, 34, 56, fill=NEON_CYAN, outline="")

        header.create_text(48, 22, anchor="w", text="DISKSPRITE", fill=NEON_CYAN, font=FONT_TITLE)
        header.create_text(
            48, 46, anchor="w",
            text="RETRO-DRIVE CONSOLE // CLEANUP • WARP • OPTIMIZE • SPACE HOGS • UNWARP",
            fill=NEON_AMBER, font=("Consolas", 9, "bold")
        )
        header.create_text(
            870, 32, anchor="e", text="[ ADMIN LINK: ACTIVE ]",
            fill=NEON_MINT, font=("Consolas", 9, "bold")
        )

        # -------- DRIVE SELECTOR & SEGMENTED METER --------
        drive_panel = ttk.Frame(self.root, style="Panel.TFrame", padding=10)
        drive_panel.pack(fill="x", padx=12, pady=(0, 10))

        row = ttk.Frame(drive_panel, style="Panel.TFrame")
        row.pack(fill="x")

        ttk.Label(row, text="TARGET DRIVE:", style="Panel.TLabel", font=FONT_BOLD, foreground=NEON_AMBER).pack(side="left")
        self.drive_var = tk.StringVar()
        self.drive_combo = ttk.Combobox(
            row, textvariable=self.drive_var, state="readonly", width=8, font=FONT_BOLD
        )
        self.drive_combo.pack(side="left", padx=8)
        self.drive_combo.bind("<<ComboboxSelected>>", lambda e: self.update_drive_info())

        ttk.Button(row, text="↻ REFRESH", style="Cyan.TButton", command=self.refresh_drives).pack(side="left")

        self.space_label = ttk.Label(row, text="", style="Panel.TLabel", font=FONT_BOLD, foreground=NEON_MINT)
        self.space_label.pack(side="right")

        self.meter_canvas = tk.Canvas(
            drive_panel, height=18, bg=BG_INPUT, highlightthickness=1, highlightbackground=BORDER_GLOW
        )
        self.meter_canvas.pack(fill="x", pady=(10, 0))
        self.meter_canvas.bind("<Configure>", lambda e: self.draw_capacity_meter())

        # -------- TABS --------
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        self.build_cleanup_tab()
        self.build_move_tab()
        self.build_optimize_tab()
        self.build_space_hogs_tab()
        self.build_unwarp_tab()

    def draw_capacity_meter(self):
        c = self.meter_canvas
        c.delete("all")
        w = c.winfo_width()
        h = c.winfo_height()
        if w < 10:
            return

        segments = 40
        gap = 3
        seg_w = (w - (segments + 1) * gap) / segments
        filled = int(round((self.used_pct / 100.0) * segments))

        for i in range(segments):
            x0 = gap + i * (seg_w + gap)
            x1 = x0 + seg_w
            if i < filled:
                if i < segments * 0.6:
                    color = NEON_MINT
                elif i < segments * 0.85:
                    color = NEON_AMBER
                else:
                    color = NEON_PINK
            else:
                color = "#1B223A"
            c.create_rectangle(x0, 3, x1, h - 3, fill=color, outline="")

    # ---------------- TAB 1: SCAN & CLEAN ----------------
    def build_cleanup_tab(self):
        tab = ttk.Frame(self.notebook, style="Panel.TFrame", padding=12)
        self.notebook.add(tab, text=" 01 // CLEAN ")

        ctrl = ttk.Frame(tab, style="Panel.TFrame")
        ctrl.pack(fill="x", pady=(0, 10))

        self.scan_btn = ttk.Button(ctrl, text="▶ SCAN DRIVE", style="Cyan.TButton", command=self.start_scan)
        self.scan_btn.pack(side="left")

        self.delete_btn = ttk.Button(
            ctrl, text="✖ PURGE SELECTED", style="Pink.TButton", command=self.delete_selected, state="disabled"
        )
        self.delete_btn.pack(side="left", padx=8)

        self.select_all_btn = ttk.Button(
            ctrl, text="☑ SELECT ALL", style="Mint.TButton", command=self.select_all_files, state="disabled"
        )
        self.select_all_btn.pack(side="left")

        self.scan_status = ttk.Label(ctrl, text="STANDBY", style="Panel.TLabel", foreground=NEON_AMBER, font=FONT_BOLD)
        self.scan_status.pack(side="right")

        tree_frame = ttk.Frame(tab, style="Panel.TFrame")
        tree_frame.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(tree_frame, columns=("path", "size"), show="headings", selectmode="extended")
        self.tree.heading("path", text="FILE PATH")
        self.tree.heading("size", text="SIZE")
        self.tree.column("path", width=680)
        self.tree.column("size", width=110, anchor="e")

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    # ---------------- TAB 2: MOVE PROGRAMS ----------------
    def build_move_tab(self):
        self.move_tab = ttk.Frame(self.notebook, style="Panel.TFrame", padding=12)
        self.notebook.add(self.move_tab, text=" 02 // WARP ")

        info = (
            "Relocates a program folder (or heavy subfolder) to another drive and drops an NTFS "
            "Directory Junction (mklink /J) at the original path so Windows and shortcuts never break.\n"
            "Close the target program completely before warping it."
        )
        ttk.Label(self.move_tab, text=info, style="Muted.TLabel", wraplength=820, justify="left").pack(anchor="w", pady=(0, 12))

        form = ttk.Frame(self.move_tab, style="Panel.TFrame")
        form.pack(fill="x")

        ttk.Label(form, text="SOURCE FOLDER:", style="Panel.TLabel", foreground=NEON_CYAN, font=FONT_BOLD).grid(row=0, column=0, sticky="w", pady=6)
        self.src_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.src_var, width=70).grid(row=0, column=1, padx=8)
        ttk.Button(form, text="BROWSE", style="Cyan.TButton", command=self.browse_src).grid(row=0, column=2)

        ttk.Label(form, text="DESTINATION PARENT:", style="Panel.TLabel", foreground=NEON_CYAN, font=FONT_BOLD).grid(row=1, column=0, sticky="w", pady=6)
        self.dst_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.dst_var, width=70).grid(row=1, column=1, padx=8)
        ttk.Button(form, text="BROWSE", style="Cyan.TButton", command=self.browse_dst).grid(row=1, column=2)

        self.move_btn = ttk.Button(
            self.move_tab, text="⚡ WARP FOLDER & CREATE JUNCTION", style="Pink.TButton", command=self.start_move
        )
        self.move_btn.pack(anchor="w", pady=12)

        self.move_log = scrolledtext.ScrolledText(
            self.move_tab, height=13, state="disabled", font=FONT_MONO,
            bg=BG_INPUT, fg=NEON_MINT, insertbackground=NEON_CYAN,
            relief="flat", highlightthickness=1, highlightbackground=BORDER_GLOW
        )
        self.move_log.pack(fill="both", expand=True)

    # ---------------- TAB 3: OPTIMIZE DRIVE ----------------
    def build_optimize_tab(self):
        tab = ttk.Frame(self.notebook, style="Panel.TFrame", padding=12)
        self.notebook.add(tab, text=" 03 // OPTIMIZE ")

        info = (
            "Engages Windows' native drive optimizer (defrag.exe /O) on the selected drive.\n"
            "Automatically performs TRIM on SSDs and Defragmentation on HDDs."
        )
        ttk.Label(tab, text=info, style="Muted.TLabel", wraplength=820, justify="left").pack(anchor="w", pady=(0, 12))

        self.opt_btn = ttk.Button(
            tab, text="✦ OPTIMIZE SELECTED DRIVE", style="Mint.TButton", command=self.start_optimize
        )
        self.opt_btn.pack(anchor="w", pady=(0, 12))

        self.opt_log = scrolledtext.ScrolledText(
            tab, height=16, state="disabled", font=FONT_MONO,
            bg=BG_INPUT, fg=NEON_CYAN, insertbackground=NEON_CYAN,
            relief="flat", highlightthickness=1, highlightbackground=BORDER_GLOW
        )
        self.opt_log.pack(fill="both", expand=True)

    # ---------------- TAB 4: SPACE HOGS ----------------
    def build_space_hogs_tab(self):
        tab = ttk.Frame(self.notebook, style="Panel.TFrame", padding=12)
        self.notebook.add(tab, text=" 04 // SPACE HOGS ")

        ctrl = ttk.Frame(tab, style="Panel.TFrame")
        ctrl.pack(fill="x", pady=(0, 10))

        self.hog_scan_btn = ttk.Button(
            ctrl, text="▶ SCAN FOLDERS", style="Cyan.TButton", command=self.start_hog_scan
        )
        self.hog_scan_btn.pack(side="left")

        self.hog_open_btn = ttk.Button(
            ctrl, text="📂 OPEN IN EXPLORER", style="Mint.TButton", command=self.open_selected_hog, state="disabled"
        )
        self.hog_open_btn.pack(side="left", padx=8)

        self.hog_warp_btn = ttk.Button(
            ctrl, text="⚡ SEND TO WARP TAB", style="Pink.TButton", command=self.send_hog_to_warp, state="disabled"
        )
        self.hog_warp_btn.pack(side="left")

        self.hog_status = ttk.Label(ctrl, text="STANDBY", style="Panel.TLabel", foreground=NEON_AMBER, font=FONT_BOLD)
        self.hog_status.pack(side="right")

        tree_frame = ttk.Frame(tab, style="Panel.TFrame")
        tree_frame.pack(fill="both", expand=True)

        self.hog_tree = ttk.Treeview(
            tree_frame, columns=("folder", "size", "pct"), show="headings", selectmode="browse"
        )
        self.hog_tree.heading("folder", text="FOLDER PATH")
        self.hog_tree.heading("size", text="TOTAL SIZE")
        self.hog_tree.heading("pct", text="% OF DRIVE")
        self.hog_tree.column("folder", width=590)
        self.hog_tree.column("size", width=110, anchor="e")
        self.hog_tree.column("pct", width=95, anchor="e")

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.hog_tree.yview)
        self.hog_tree.configure(yscrollcommand=scrollbar.set)

        self.hog_tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    # ---------------- TAB 5: UNWARP / JUNCTIONS ----------------
    def build_unwarp_tab(self):
        tab = ttk.Frame(self.notebook, style="Panel.TFrame", padding=12)
        self.notebook.add(tab, text=" 05 // UNWARP ")

        ctrl = ttk.Frame(tab, style="Panel.TFrame")
        ctrl.pack(fill="x", pady=(0, 10))

        self.unwarp_btn = ttk.Button(
            ctrl, text="↩ UNWARP (MOVE BACK)", style="Pink.TButton", command=self.start_unwarp
        )
        self.unwarp_btn.pack(side="left")

        self.scan_junc_btn = ttk.Button(
            ctrl, text="🔍 SCAN DRIVE FOR JUNCTIONS", style="Cyan.TButton", command=self.start_junction_scan
        )
        self.scan_junc_btn.pack(side="left", padx=8)

        ttk.Button(
            ctrl, text="↻ REFRESH LIST", style="Mint.TButton", command=self.refresh_warp_list
        ).pack(side="left")

        self.unwarp_status = ttk.Label(ctrl, text="READY", style="Panel.TLabel", foreground=NEON_AMBER, font=FONT_BOLD)
        self.unwarp_status.pack(side="right")

        tree_frame = ttk.Frame(tab, style="Panel.TFrame")
        tree_frame.pack(fill="both", expand=True, pady=(0, 10))

        self.warp_tree = ttk.Treeview(
            tree_frame, columns=("src", "dst", "status"), show="headings", selectmode="browse"
        )
        self.warp_tree.heading("src", text="ORIGINAL PATH (JUNCTION)")
        self.warp_tree.heading("dst", text="CURRENT LOCATION (TARGET)")
        self.warp_tree.heading("status", text="STATUS")
        self.warp_tree.column("src", width=340)
        self.warp_tree.column("dst", width=340)
        self.warp_tree.column("status", width=115, anchor="center")

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.warp_tree.yview)
        self.warp_tree.configure(yscrollcommand=scrollbar.set)

        self.warp_tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.unwarp_log = scrolledtext.ScrolledText(
            tab, height=7, state="disabled", font=FONT_MONO,
            bg=BG_INPUT, fg=NEON_MINT, insertbackground=NEON_CYAN,
            relief="flat", highlightthickness=1, highlightbackground=BORDER_GLOW
        )
        self.unwarp_log.pack(fill="x")

    # ---------------- DRIVE HELPERS ----------------
    def refresh_drives(self):
        drives = get_available_drives()
        self.drive_combo["values"] = drives
        if drives and self.drive_var.get() not in drives:
            self.drive_var.set(drives[0])
        self.update_drive_info()

    def update_drive_info(self):
        drive = self.drive_var.get()
        if not drive:
            return
        try:
            usage = shutil.disk_usage(drive)
            self.used_pct = (usage.used / usage.total) * 100
            self.draw_capacity_meter()
            self.space_label.config(
                text=f"FREE: {format_size(usage.free)} / TOTAL: {format_size(usage.total)} ({self.used_pct:.1f}% USED)"
            )
        except Exception as e:
            self.space_label.config(text=f"ERROR: {e}")

    # ---------------- SCAN & CLEAN LOGIC ----------------
    def start_scan(self):
        drive = self.drive_var.get()
        if not drive:
            return
        self.tree.delete(*self.tree.get_children())
        self.found_files.clear()
        self.scan_btn.config(state="disabled")
        self.delete_btn.config(state="disabled")
        self.select_all_btn.config(state="disabled")
        self.scan_status.config(text="SCANNING...")

        threading.Thread(target=self._scan_worker, args=(drive,), daemon=True).start()

    def _scan_worker(self, drive):
        targets = []
        junk_exts = {".tmp", ".temp", ".log", ".bak", ".old"}

        sys_drive = os.environ.get("SystemDrive", "C:") + "\\"
        temp_dirs = []
        if drive.upper() == sys_drive.upper():
            temp_dirs = [
                os.environ.get("TEMP", ""),
                os.path.join(sys_drive, "Windows", "Temp"),
                os.path.join(sys_drive, "Windows", "SoftwareDistribution", "Download"),
            ]

        seen = set()

        for tdir in temp_dirs:
            if not tdir or not os.path.isdir(tdir):
                continue
            for root_dir, _, files in os.walk(tdir):
                for name in files:
                    fpath = os.path.join(root_dir, name)
                    if fpath in seen:
                        continue
                    try:
                        size = os.path.getsize(fpath)
                        targets.append((fpath, size))
                        seen.add(fpath)
                    except OSError:
                        pass

        skip_dirs = {"Windows", "Program Files", "Program Files (x86)", "$Recycle.Bin", "System Volume Information"}
        for root_dir, dirs, files in os.walk(drive):
            if root_dir == drive:
                dirs[:] = [d for d in dirs if d not in skip_dirs]
            for name in files:
                ext = os.path.splitext(name)[1].lower()
                if ext in junk_exts:
                    fpath = os.path.join(root_dir, name)
                    if fpath in seen:
                        continue
                    try:
                        size = os.path.getsize(fpath)
                        if size > 0:
                            targets.append((fpath, size))
                            seen.add(fpath)
                    except OSError:
                        pass

        targets.sort(key=lambda x: x[1], reverse=True)
        self.root.after(0, lambda: self._populate_scan_results(targets))

    def _populate_scan_results(self, targets):
        self.found_files = targets
        total_size = sum(size for _, size in targets)
        for path, size in targets[:2000]:
            self.tree.insert("", "end", values=(path, format_size(size)))

        self.scan_btn.config(state="normal")
        if targets:
            self.delete_btn.config(state="normal")
            self.select_all_btn.config(state="normal")
        self.scan_status.config(
            text=f"{len(targets)} FILES // {format_size(total_size)} RECLAIMABLE"
        )

    def select_all_files(self):
        self.tree.selection_set(self.tree.get_children())

    def delete_selected(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected", "Select one or more files to purge.")
            return

        if not messagebox.askyesno(
            "Confirm Purge",
            f"Permanently delete {len(selected)} selected file(s)?",
        ):
            return

        deleted = 0
        failed = 0
        for item in selected:
            path = self.tree.item(item, "values")[0]
            try:
                os.remove(path)
                self.tree.delete(item)
                deleted += 1
            except OSError:
                failed += 1

        self.update_drive_info()
        messagebox.showinfo(
            "Purge Complete",
            f"Deleted: {deleted} file(s)\nSkipped (in use or locked): {failed} file(s)",
        )

    # ---------------- MOVE PROGRAM LOGIC ----------------
    def browse_src(self):
        path = filedialog.askdirectory(title="Select Program or Subfolder to Warp")
        if path:
            self.src_var.set(os.path.normpath(path))

    def browse_dst(self):
        path = filedialog.askdirectory(title="Select Destination Parent Folder on Another Drive")
        if path:
            self.dst_var.set(os.path.normpath(path))

    def append_log(self, widget, text):
        widget.config(state="normal")
        widget.insert("end", text + "\n")
        widget.see("end")
        widget.config(state="disabled")

    def start_move(self):
        src = self.src_var.get().strip()
        dst_parent = self.dst_var.get().strip()

        if not src or not dst_parent or not os.path.isdir(src) or not os.path.isdir(dst_parent):
            messagebox.showerror("Invalid Paths", "Please select valid existing source and destination folders.")
            return

        if is_reparse_point_path(src):
            messagebox.showerror("Already a Junction", "The selected source folder is already a junction/link.")
            return

        folder_name = os.path.basename(src.rstrip("\\"))
        dst = os.path.join(dst_parent, folder_name)

        if os.path.exists(dst):
            messagebox.showerror("Destination Exists", f"Target already exists:\n{dst}")
            return

        if not messagebox.askyesno(
            "Confirm Warp",
            f"Move:\n{src}\n\nTo:\n{dst}\n\nAnd create an NTFS junction at the original path?",
        ):
            return

        self.move_btn.config(state="disabled")
        self.append_log(self.move_log, f">> WARP INITIATED: {src} -> {dst}")
        threading.Thread(target=self._move_worker, args=(src, dst), daemon=True).start()

    def _move_worker(self, src, dst):
        try:
            cmd = ["robocopy", src, dst, "/E", "/MOVE", "/COPYALL", "/R:1", "/W:1", "/NP", "/NFL", "/NDL"]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.root.after(0, lambda: self.append_log(self.move_log, proc.stdout.strip()))

            if proc.returncode >= 8:
                raise RuntimeError(f"Robocopy failed (code {proc.returncode}). Close any running files and retry.")

            if os.path.exists(src):
                shutil.rmtree(src)

            mklink_cmd = f'mklink /J "{src}" "{dst}"'
            link_proc = subprocess.run(["cmd", "/c", mklink_cmd], capture_output=True, text=True)
            if link_proc.returncode != 0:
                raise RuntimeError(f"Junction failed: {link_proc.stderr or link_proc.stdout}")

            # Record in persistent warp database
            db = load_warp_db()
            db = [e for e in db if os.path.normcase(e["src"]) != os.path.normcase(src)]
            db.append({"src": os.path.normpath(src), "dst": os.path.normpath(dst)})
            save_warp_db(db)

            self.root.after(0, lambda: self.append_log(self.move_log, link_proc.stdout.strip()))
            self.root.after(0, lambda: self.append_log(self.move_log, ">> SUCCESS: Program warped and linked.\n"))
            self.root.after(0, self.update_drive_info)
            self.root.after(0, self.refresh_warp_list)
        except Exception as e:
            self.root.after(0, lambda err=e: self.append_log(self.move_log, f">> ERROR: {err}\n"))
        finally:
            self.root.after(0, lambda: self.move_btn.config(state="normal"))

    # ---------------- OPTIMIZE DRIVE LOGIC ----------------
    def start_optimize(self):
        drive = self.drive_var.get().rstrip("\\")
        if not drive:
            return
        self.opt_btn.config(state="disabled")
        self.append_log(self.opt_log, f">> ENGAGING OPTIMIZER: defrag {drive} /O /U /V")
        threading.Thread(target=self._optimize_worker, args=(drive,), daemon=True).start()

    def _optimize_worker(self, drive):
        try:
            proc = subprocess.Popen(
                ["defrag", drive, "/O", "/U", "/V"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            for line in proc.stdout:
                cleaned = line.strip()
                if cleaned:
                    self.root.after(0, lambda l=cleaned: self.append_log(self.opt_log, l))
            proc.wait()
            self.root.after(0, lambda: self.append_log(self.opt_log, f">> COMPLETE (Exit Code: {proc.returncode})\n"))
        except Exception as e:
            self.root.after(0, lambda err=e: self.append_log(self.opt_log, f">> ERROR: {err}\n"))
        finally:
            self.root.after(0, lambda: self.opt_btn.config(state="normal"))

    # ---------------- SPACE HOGS LOGIC ----------------
    def start_hog_scan(self):
        drive = self.drive_var.get()
        if not drive:
            return
        self.hog_tree.delete(*self.hog_tree.get_children())
        self.hog_scan_btn.config(state="disabled")
        self.hog_open_btn.config(state="disabled")
        self.hog_warp_btn.config(state="disabled")
        self.hog_status.config(text="SCANNING FOLDERS...")

        threading.Thread(target=self._hog_scan_worker, args=(drive,), daemon=True).start()

    def _hog_scan_worker(self, drive):
        folder_sizes = []
        skip_root = {"$Recycle.Bin", "System Volume Information"}

        def scan_dir(path, depth):
            total = 0
            try:
                with os.scandir(path) as it:
                    for entry in it:
                        if depth == 0 and entry.name in skip_root:
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if is_reparse_point(entry):
                                    continue
                                total += scan_dir(entry.path, depth + 1)
                            elif entry.is_file(follow_symlinks=False):
                                total += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
            except OSError:
                pass

            if 1 <= depth <= 3 and total >= 50 * 1024 * 1024:
                folder_sizes.append((path, total))
            return total

        try:
            drive_total = shutil.disk_usage(drive).total
        except OSError:
            drive_total = 1

        scan_dir(drive, 0)
        folder_sizes.sort(key=lambda x: x[1], reverse=True)
        top_hogs = folder_sizes[:150]

        self.root.after(0, lambda: self._populate_hog_results(top_hogs, drive_total))

    def _populate_hog_results(self, top_hogs, drive_total):
        for path, size in top_hogs:
            pct = (size / drive_total) * 100
            self.hog_tree.insert("", "end", values=(path, format_size(size), f"{pct:.1f}%"))

        self.hog_scan_btn.config(state="normal")
        if top_hogs:
            self.hog_open_btn.config(state="normal")
            self.hog_warp_btn.config(state="normal")
            self.hog_status.config(text=f"SHOWING TOP {len(top_hogs)} FOLDERS (>50 MB)")
        else:
            self.hog_status.config(text="NO FOLDERS OVER 50 MB FOUND")

    def open_selected_hog(self):
        selected = self.hog_tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected", "Select a folder to open in Explorer.")
            return
        folder = self.hog_tree.item(selected[0], "values")[0]
        if os.path.isdir(folder):
            os.startfile(folder)

    def send_hog_to_warp(self):
        selected = self.hog_tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected", "Select a folder to send to the Warp tab.")
            return
        folder = self.hog_tree.item(selected[0], "values")[0]
        self.src_var.set(os.path.normpath(folder))
        self.notebook.select(self.move_tab)

    # ---------------- UNWARP / JUNCTION MANAGER LOGIC ----------------
    def refresh_warp_list(self):
        self.warp_tree.delete(*self.warp_tree.get_children())
        db = load_warp_db()
        for entry in db:
            src = entry.get("src", "")
            dst = entry.get("dst", "")
            src_is_link = is_reparse_point_path(src)
            dst_exists = os.path.isdir(dst)

            if src_is_link and dst_exists:
                status = "ACTIVE"
            elif not dst_exists:
                status = "TARGET MISSING"
            else:
                status = "LINK REMOVED"

            self.warp_tree.insert("", "end", values=(src, dst, status))

        self.unwarp_status.config(text=f"{len(db)} TRACKED WARP(S)")

    def start_junction_scan(self):
        drive = self.drive_var.get()
        if not drive:
            return
        self.scan_junc_btn.config(state="disabled")
        self.unwarp_status.config(text=f"SCANNING {drive} FOR JUNCTIONS...")
        threading.Thread(target=self._junction_scan_worker, args=(drive,), daemon=True).start()

    def _junction_scan_worker(self, drive):
        # Skip built-in Windows compatibility junctions
        skip_names = {
            "Windows", "$Recycle.Bin", "System Volume Information",
            "Documents and Settings", "Application Data", "Local Settings",
            "My Documents", "NetHood", "PrintHood", "Recent", "SendTo",
            "Start Menu", "Templates", "Cookies", "Default User", "All Users"
        }
        found = []

        def walk_junc(path, depth):
            if depth > 3:
                return
            try:
                with os.scandir(path) as it:
                    for entry in it:
                        if entry.name in skip_names:
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if is_reparse_point(entry):
                                    target = os.path.realpath(entry.path)
                                    if os.path.normcase(target) != os.path.normcase(entry.path):
                                        found.append((os.path.normpath(entry.path), os.path.normpath(target)))
                                else:
                                    walk_junc(entry.path, depth + 1)
                        except OSError:
                            pass
            except OSError:
                pass

        walk_junc(drive, 0)

        # Merge newly discovered junctions into the tracked DB
        db = load_warp_db()
        existing = {os.path.normcase(e["src"]) for e in db}
        added = 0
        for src, dst in found:
            if os.path.normcase(src) not in existing:
                db.append({"src": src, "dst": dst})
                existing.add(os.path.normcase(src))
                added += 1

        if added:
            save_warp_db(db)

        self.root.after(0, lambda: self._finish_junction_scan(added))

    def _finish_junction_scan(self, added):
        self.scan_junc_btn.config(state="normal")
        self.refresh_warp_list()
        self.append_log(self.unwarp_log, f">> SCAN COMPLETE: Added {added} discovered junction(s).")

    def start_unwarp(self):
        selected = self.warp_tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected", "Select a warped folder from the list to move back.")
            return

        src, dst, status = self.warp_tree.item(selected[0], "values")
        if status != "ACTIVE":
            messagebox.showerror(
                "Cannot Unwarp",
                f"Entry status is '{status}'. Both the junction and target folder must exist to unwarp safely.",
            )
            return

        if not messagebox.askyesno(
            "Confirm Unwarp",
            f"Remove junction at:\n{src}\n\nAnd move all files back from:\n{dst}?",
        ):
            return

        self.unwarp_btn.config(state="disabled")
        self.append_log(self.unwarp_log, f">> UNWARP INITIATED: {dst} -> {src}")
        threading.Thread(target=self._unwarp_worker, args=(src, dst), daemon=True).start()

    def _unwarp_worker(self, src, dst):
        try:
            # 1. Remove ONLY the junction link (rmdir on a junction never deletes target files)
            rm_proc = subprocess.run(["cmd", "/c", f'rmdir "{src}"'], capture_output=True, text=True)
            if rm_proc.returncode != 0:
                raise RuntimeError(f"Could not remove junction: {rm_proc.stderr or rm_proc.stdout}")

            # 2. Move files back to original location
            cmd = ["robocopy", dst, src, "/E", "/MOVE", "/COPYALL", "/R:1", "/W:1", "/NP", "/NFL", "/NDL"]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.root.after(0, lambda: self.append_log(self.unwarp_log, proc.stdout.strip()))

            if proc.returncode >= 8:
                # Rollback: recreate junction if robocopy failed
                subprocess.run(["cmd", "/c", f'mklink /J "{src}" "{dst}"'], capture_output=True, text=True)
                raise RuntimeError(
                    f"Robocopy failed (code {proc.returncode}). Close any open files and retry. Junction restored."
                )

            # 3. Clean up empty target folder
            if os.path.exists(dst):
                shutil.rmtree(dst)

            # 4. Remove from warp database
            db = [e for e in load_warp_db() if os.path.normcase(e["src"]) != os.path.normcase(src)]
            save_warp_db(db)

            self.root.after(0, lambda: self.append_log(self.unwarp_log, ">> SUCCESS: Folder restored to original drive.\n"))
            self.root.after(0, self.update_drive_info)
            self.root.after(0, self.refresh_warp_list)
        except Exception as e:
            self.root.after(0, lambda err=e: self.append_log(self.unwarp_log, f">> ERROR: {err}\n"))
        finally:
            self.root.after(0, lambda: self.unwarp_btn.config(state="normal"))


if __name__ == "__main__":
    elevate_if_needed()
    root = tk.Tk()
    app = DiskSpriteApp(root)
    root.mainloop()
