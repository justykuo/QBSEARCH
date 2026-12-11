"""Windows Desktop GUI for TorrentSearch powered by qBittorrent nova3 plugins."""

from __future__ import annotations

import csv
import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk
from typing import Any, Optional

from app.config import (
    ASSETS_DIR,
    list_installed_modules,
    load_config,
    load_plugins_meta,
    save_config,
    set_plugin_enabled,
)
from app.models import (
    CATEGORIES,
    CATEGORY_KEYS,
    AppConfig,
    EngineRunStatus,
    TorrentResult,
    WikiPluginInfo,
    deduplicate_results,
)
from app.search_engine import SearchManager
from app.wiki_sync import (
    install_single_plugin,
    remove_plugin,
    run_health_check_all,
    sync_official_plugins,
    sync_working_public_plugins,
)


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class TorrentSearchApp:
    def __init__(self, root: tk.Tk, auto_sync: bool = True) -> None:
        self.root = root
        self.root.title("TorrentSearch - qBittorrent 插件整合搜尋器")
        self.root.geometry("1280x780")
        self.root.minsize(980, 620)
        icon_path = ASSETS_DIR / "app.ico"
        if icon_path.is_file():
            try:
                self.root.iconbitmap(str(icon_path))
            except Exception:
                pass

        self.config: AppConfig = load_config()
        self.meta: dict[str, Any] = load_plugins_meta()
        self.search_manager = SearchManager()

        self.event_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.raw_results: list[TorrentResult] = []
        self.displayed_results: list[TorrentResult] = []
        self.tree_item_to_result: dict[str, TorrentResult] = {}

        # Sidebar engine state
        self.engine_vars: dict[str, tk.BooleanVar] = {}
        self.engine_badges: dict[str, ttk.Label] = {}
        self.engine_rows: dict[str, ttk.Frame] = {}
        self.engine_display_names: dict[str, str] = {}
        self.engine_healthy: dict[str, bool] = {}

        # Search state
        self.is_searching = False
        self.is_syncing = False
        self.is_generating_magnets = False
        self.total_engines_in_run = 0
        self.completed_engines_in_run = 0
        self.sort_column = "seeds"
        self.sort_reverse = True
        self._refresh_pending = False

        # Wiki catalog cache for Plugin Manager
        self.wiki_catalog: list[WikiPluginInfo] = []

        self._setup_styles()
        self._build_ui()
        self._reload_engines_sidebar()
        self._reload_plugin_manager_table()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(60, self._poll_events)

        if auto_sync and self.config.auto_sync_on_first_run and not list_installed_modules():
            self._log("偵測到尚未安裝任何插件，開始自動下載 Wiki 上所有正常公開插件...")
            self.root.after(200, self.start_wiki_sync)

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        default_font = ("Microsoft JhengHei UI", 10)
        bold_font = ("Microsoft JhengHei UI", 10, "bold")
        header_font = ("Microsoft JhengHei UI", 10, "bold")

        self.root.configure(bg="#F1F5F9")
        style.configure(".", font=default_font, background="#F1F5F9", foreground="#0F172A")
        style.configure("TFrame", background="#F1F5F9")
        style.configure("Card.TFrame", background="#FFFFFF", relief="flat")
        style.configure("TLabel", background="#F1F5F9", foreground="#0F172A")
        style.configure("Card.TLabel", background="#FFFFFF", foreground="#0F172A")
        style.configure("Muted.TLabel", background="#FFFFFF", foreground="#64748B", font=("Microsoft JhengHei UI", 9))
        style.configure("TCheckbutton", background="#FFFFFF", foreground="#0F172A")
        style.configure("TNotebook", background="#F1F5F9", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(14, 7), font=bold_font)
        style.configure("Accent.TButton", background="#2563EB", foreground="#FFFFFF", font=bold_font, padding=(12, 6))
        style.map(
            "Accent.TButton",
            background=[("active", "#1D4ED8"), ("disabled", "#94A3B8")],
            foreground=[("disabled", "#F8FAFC")],
        )
        style.configure("Stop.TButton", background="#DC2626", foreground="#FFFFFF", font=bold_font, padding=(12, 6))
        style.map("Stop.TButton", background=[("active", "#B91C1C")])
        style.configure("TButton", padding=(10, 5))
        style.configure("Treeview", font=default_font, rowheight=26, background="#FFFFFF", fieldbackground="#FFFFFF")
        style.configure("Treeview.Heading", font=header_font, background="#E2E8F0", foreground="#0F172A", padding=(6, 5))
        style.map("Treeview", background=[("selected", "#DBEAFE")], foreground=[("selected", "#1E3A8A")])

    def _build_ui(self) -> None:
        # Top Search Toolbar
        top = ttk.Frame(self.root, padding=(12, 10, 12, 6))
        top.pack(fill=tk.X)

        ttk.Label(top, text="關鍵字:", font=("Microsoft JhengHei UI", 10, "bold")).pack(side=tk.LEFT, padx=(0, 6))
        self.query_var = tk.StringVar()
        self.query_entry = ttk.Entry(top, textvariable=self.query_var, width=42, font=("Microsoft JhengHei UI", 11))
        self.query_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.query_entry.bind("<Return>", lambda _e: self.on_search_or_stop())
        self.query_entry.focus_set()

        ttk.Label(top, text="類別:").pack(side=tk.LEFT, padx=(0, 4))
        self.cat_var = tk.StringVar(value=CATEGORIES[0][1])
        self.cat_combo = ttk.Combobox(
            top,
            textvariable=self.cat_var,
            values=[label for _, label in CATEGORIES],
            state="readonly",
            width=18,
        )
        self.cat_combo.pack(side=tk.LEFT, padx=(0, 8))

        self.search_btn = ttk.Button(top, text="搜尋", style="Accent.TButton", command=self.on_search_or_stop)
        self.search_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.sync_btn = ttk.Button(top, text="同步 Wiki 插件", command=self.start_wiki_sync)
        self.sync_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.settings_btn = ttk.Button(top, text="設定", command=self.open_settings_dialog)
        self.settings_btn.pack(side=tk.LEFT)

        # Main PanedWindow
        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 6))

        # Left Sidebar: Engines
        sidebar = ttk.Frame(paned, style="Card.TFrame", padding=8)
        paned.add(sidebar, weight=1)

        sb_header = ttk.Frame(sidebar, style="Card.TFrame")
        sb_header.pack(fill=tk.X, pady=(0, 6))
        self.engine_count_label = ttk.Label(sb_header, text="搜尋引擎 (0)", style="Card.TLabel", font=("Microsoft JhengHei UI", 10, "bold"))
        self.engine_count_label.pack(side=tk.LEFT)

        sb_btns = ttk.Frame(sidebar, style="Card.TFrame")
        sb_btns.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(sb_btns, text="全選", width=6, command=self._select_all_engines).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(sb_btns, text="全不選", width=7, command=self._deselect_all_engines).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(sb_btns, text="僅健康", width=7, command=self._select_healthy_engines).pack(side=tk.LEFT)

        self.engine_filter_var = tk.StringVar()
        self.engine_filter_var.trace_add("write", lambda *_: self._filter_sidebar_engines())
        ef_entry = ttk.Entry(sidebar, textvariable=self.engine_filter_var)
        ef_entry.pack(fill=tk.X, pady=(0, 6))
        ef_entry.insert(0, "")

        # Scrollable canvas for checkboxes
        list_wrap = ttk.Frame(sidebar, style="Card.TFrame")
        list_wrap.pack(fill=tk.BOTH, expand=True)

        self.engine_canvas = tk.Canvas(list_wrap, bg="#FFFFFF", highlightthickness=0, bd=0, width=240)
        sb_scroll = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.engine_canvas.yview)
        self.engine_inner = ttk.Frame(self.engine_canvas, style="Card.TFrame")
        self.engine_inner.bind(
            "<Configure>",
            lambda _e: self.engine_canvas.configure(scrollregion=self.engine_canvas.bbox("all")),
        )
        self._canvas_win_id = self.engine_canvas.create_window((0, 0), window=self.engine_inner, anchor="nw")
        self.engine_canvas.bind(
            "<Configure>",
            lambda e: self.engine_canvas.itemconfigure(self._canvas_win_id, width=e.width),
        )
        self.engine_canvas.configure(yscrollcommand=sb_scroll.set)
        self.engine_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.engine_canvas.bind("<Enter>", lambda _e: self._bind_mousewheel(self.engine_canvas))
        self.engine_canvas.bind("<Leave>", lambda _e: self._unbind_mousewheel(self.engine_canvas))

        # Right Notebook
        right_wrap = ttk.Frame(paned)
        paned.add(right_wrap, weight=5)

        self.notebook = ttk.Notebook(right_wrap)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self._build_results_tab()
        self._build_plugins_tab()
        self._build_logs_tab()

        # Bottom Status Bar
        bottom = ttk.Frame(self.root, padding=(12, 4, 12, 8))
        bottom.pack(fill=tk.X)
        self.status_var = tk.StringVar(value="就緒")
        ttk.Label(bottom, textvariable=self.status_var).pack(side=tk.LEFT)
        self.progress = ttk.Progressbar(bottom, mode="determinate", length=240)
        self.progress.pack(side=tk.RIGHT)

    def _bind_mousewheel(self, widget: tk.Canvas) -> None:
        widget.bind_all("<MouseWheel>", lambda e: widget.yview_scroll(int(-1 * (e.delta / 120)), "units"))

    def _unbind_mousewheel(self, _widget: tk.Canvas) -> None:
        self.root.unbind_all("<MouseWheel>")

    def _build_results_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        self.notebook.add(tab, text="搜尋結果")

        # Filter bar
        fbar = ttk.Frame(tab, style="Card.TFrame")
        fbar.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(fbar, text="結果過濾:", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.filter_text_var = tk.StringVar()
        self.filter_text_var.trace_add("write", lambda *_: self._schedule_results_refresh())
        ttk.Entry(fbar, textvariable=self.filter_text_var, width=26).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Label(fbar, text="最少做種:", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.min_seeds_var = tk.IntVar(value=0)
        self.min_seeds_var.trace_add("write", lambda *_: self._schedule_results_refresh())
        ttk.Spinbox(fbar, from_=0, to=99999, textvariable=self.min_seeds_var, width=6).pack(side=tk.LEFT, padx=(0, 10))

        self.dedup_var = tk.BooleanVar(value=self.config.deduplicate)
        ttk.Checkbutton(
            fbar,
            text="去除重複 (依 InfoHash)",
            variable=self.dedup_var,
            command=self._on_toggle_dedup,
        ).pack(side=tk.LEFT, padx=(0, 10))

        self.result_summary_var = tk.StringVar(value="共 0 筆結果")
        ttk.Label(fbar, textvariable=self.result_summary_var, style="Muted.TLabel").pack(side=tk.RIGHT)

        # Treeview
        tree_frame = ttk.Frame(tab, style="Card.TFrame")
        tree_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("name", "size", "seeds", "leech", "pub_date", "engine")
        self.results_tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="extended")
        headings = [
            ("name", "名稱", 460, tk.W),
            ("size", "大小", 95, tk.E),
            ("seeds", "做種", 70, tk.E),
            ("leech", "下載中", 70, tk.E),
            ("pub_date", "發布日期", 125, tk.CENTER),
            ("engine", "來源引擎", 120, tk.W),
        ]
        for col, title, width, anchor in headings:
            self.results_tree.heading(col, text=title, command=lambda c=col: self._sort_by_column(c))
            self.results_tree.column(col, width=width, anchor=anchor, stretch=(col == "name"))

        self.results_tree.tag_configure("odd", background="#F8FAFC")
        self.results_tree.tag_configure("even", background="#FFFFFF")

        yscroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.results_tree.yview)
        xscroll = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.results_tree.xview)
        self.results_tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        self.results_tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        self.results_tree.bind("<Double-1>", lambda _e: self._open_selected_torrent())
        self.results_tree.bind("<Control-a>", lambda _e: self._select_all_results())
        self.results_tree.bind("<Control-A>", lambda _e: self._select_all_results())
        self.results_tree.bind("<<TreeviewSelect>>", lambda _e: self._update_selection_count())

        # Context menu
        self.ctx_menu = tk.Menu(self.root, tearoff=0)
        self.ctx_menu.add_command(label="產生磁力連結 (支援多選)", command=self._generate_magnet_links)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="開啟磁力 / 下載種子", command=self._open_selected_torrent)
        self.ctx_menu.add_command(label="複製下載連結", command=self._copy_selected_link)
        self.ctx_menu.add_command(label="複製名稱", command=self._copy_selected_name)
        self.ctx_menu.add_command(label="開啟詳情網頁", command=self._open_selected_desc)
        self.results_tree.bind("<Button-3>", self._show_context_menu)

        # Bottom action buttons
        abar = ttk.Frame(tab, style="Card.TFrame")
        abar.pack(fill=tk.X, pady=(6, 0))
        self.gen_magnet_btn = ttk.Button(
            abar,
            text="產生磁力連結",
            style="Accent.TButton",
            command=self._generate_magnet_links,
        )
        self.gen_magnet_btn.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(abar, text="開啟磁力 / 下載種子", command=self._open_selected_torrent).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(abar, text="複製連結", command=self._copy_selected_link).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(abar, text="開啟詳情頁", command=self._open_selected_desc).pack(side=tk.LEFT, padx=(0, 6))
        self.selection_count_var = tk.StringVar(value="已選取 0 筆 (可 Ctrl/Shift 多選，Ctrl+A 全選)")
        ttk.Label(abar, textvariable=self.selection_count_var, style="Muted.TLabel").pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(abar, text="匯出 CSV", command=self._export_csv).pack(side=tk.RIGHT)

    def _build_plugins_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        self.notebook.add(tab, text="插件管理 (Wiki)")

        pbar = ttk.Frame(tab, style="Card.TFrame")
        pbar.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(pbar, text="自動下載所有正常公開插件 (Wiki ✔)", style="Accent.TButton", command=self.start_wiki_sync).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(pbar, text="安裝官方插件", command=self.start_official_sync).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(pbar, text="安裝/更新選取項目", command=self._install_selected_wiki_plugin).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(pbar, text="移除選取插件", command=self._remove_selected_plugin).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(pbar, text="本機健康檢查", command=self.start_health_check).pack(side=tk.LEFT)

        tree_frame = ttk.Frame(tab, style="Card.TFrame")
        tree_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("display", "module", "author", "version", "updated", "wiki_status", "local_status")
        self.plugins_tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="browse")
        p_headings = [
            ("display", "插件名稱", 220, tk.W),
            ("module", "模組名稱", 140, tk.W),
            ("author", "作者", 130, tk.W),
            ("version", "版本", 75, tk.CENTER),
            ("updated", "更新日期", 95, tk.CENTER),
            ("wiki_status", "Wiki 狀態", 85, tk.CENTER),
            ("local_status", "本機狀態", 220, tk.W),
        ]
        for col, title, width, anchor in p_headings:
            self.plugins_tree.heading(col, text=title)
            self.plugins_tree.column(col, width=width, anchor=anchor, stretch=(col in {"display", "local_status"}))

        yscroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.plugins_tree.yview)
        self.plugins_tree.configure(yscrollcommand=yscroll.set)
        self.plugins_tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

    def _build_logs_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        self.notebook.add(tab, text="執行日誌")

        top = ttk.Frame(tab, style="Card.TFrame")
        top.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(top, text="清除日誌", command=self._clear_logs).pack(side=tk.RIGHT)

        text_wrap = ttk.Frame(tab, style="Card.TFrame")
        text_wrap.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(
            text_wrap,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("Consolas", 9),
            bg="#0F172A",
            fg="#E2E8F0",
            relief=tk.FLAT,
            padx=8,
            pady=8,
        )
        yscroll = ttk.Scrollbar(text_wrap, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=yscroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        yscroll.pack(side=tk.RIGHT, fill=tk.Y)

    # ------------------------------------------------------------------ #
    # Sidebar & Plugin Manager Population
    # ------------------------------------------------------------------ #

    def _reload_engines_sidebar(self) -> None:
        self.meta = load_plugins_meta()
        installed = self.meta.get("installed", {})
        modules = list_installed_modules()

        for child in self.engine_inner.winfo_children():
            child.destroy()
        self.engine_vars.clear()
        self.engine_badges.clear()
        self.engine_rows.clear()
        self.engine_display_names.clear()
        self.engine_healthy.clear()

        for mod in modules:
            info = installed.get(mod, {})
            disp = str(info.get("display_name") or mod)
            healthy = bool(info.get("healthy", True))
            enabled = bool(info.get("enabled", healthy))
            self.engine_display_names[mod] = disp
            self.engine_healthy[mod] = healthy

            row = ttk.Frame(self.engine_inner, style="Card.TFrame", padding=(2, 2))
            row.pack(fill=tk.X)

            var = tk.BooleanVar(value=enabled)
            cb = ttk.Checkbutton(
                row,
                text=disp if healthy else f"{disp} (異常)",
                variable=var,
                command=lambda m=mod, v=var: set_plugin_enabled(m, v.get()),
            )
            cb.pack(side=tk.LEFT, fill=tk.X, expand=True)

            badge_text = "" if healthy else "✗"
            badge = ttk.Label(row, text=badge_text, style="Muted.TLabel")
            badge.pack(side=tk.RIGHT, padx=(4, 2))

            self.engine_vars[mod] = var
            self.engine_badges[mod] = badge
            self.engine_rows[mod] = row

        self.engine_count_label.configure(text=f"搜尋引擎 ({len(modules)})")
        self._filter_sidebar_engines()

    def _filter_sidebar_engines(self) -> None:
        needle = self.engine_filter_var.get().strip().lower()
        for mod, row in self.engine_rows.items():
            disp = self.engine_display_names.get(mod, mod).lower()
            visible = not needle or (needle in mod.lower()) or (needle in disp)
            if visible:
                row.pack(fill=tk.X)
            else:
                row.pack_forget()

    def _select_all_engines(self) -> None:
        for mod, var in self.engine_vars.items():
            var.set(True)
            set_plugin_enabled(mod, True)

    def _deselect_all_engines(self) -> None:
        for mod, var in self.engine_vars.items():
            var.set(False)
            set_plugin_enabled(mod, False)

    def _select_healthy_engines(self) -> None:
        for mod, var in self.engine_vars.items():
            val = self.engine_healthy.get(mod, True)
            var.set(val)
            set_plugin_enabled(mod, val)

    def _reload_plugin_manager_table(self) -> None:
        self.meta = load_plugins_meta()
        installed = self.meta.get("installed", {})
        raw_catalog = self.meta.get("wiki_catalog", [])
        self.wiki_catalog = [WikiPluginInfo.from_dict(x) for x in raw_catalog]

        for item in self.plugins_tree.get_children():
            self.plugins_tree.delete(item)

        seen_modules: set[str] = set()
        for idx, p in enumerate(self.wiki_catalog):
            seen_modules.add(p.module_name)
            inst = installed.get(p.module_name)
            if inst is None:
                local_st = "未安裝"
            elif inst.get("healthy"):
                local_st = "已安裝 (正常)"
            else:
                local_st = f"異常: {inst.get('health_error', '')[:60]}"

            wiki_badge = {
                "ok": "✔ 正常",
                "warn": "❗ 注意",
                "broken": "✖ 損壞",
            }.get(p.status, "未知")

            self.plugins_tree.insert(
                "",
                tk.END,
                iid=f"wiki_{idx}",
                values=(
                    p.display_name,
                    p.module_name,
                    p.author,
                    p.version,
                    p.last_update_iso or p.last_update_raw,
                    wiki_badge,
                    local_st,
                ),
            )

        # Also list official / local plugins not in wiki_catalog
        for mod in list_installed_modules():
            if mod in seen_modules:
                continue
            inst = installed.get(mod, {})
            local_st = "已安裝 (正常)" if inst.get("healthy", True) else f"異常: {inst.get('health_error', '')[:60]}"
            self.plugins_tree.insert(
                "",
                tk.END,
                iid=f"local_{mod}",
                values=(
                    inst.get("display_name", mod),
                    mod,
                    inst.get("author", "-"),
                    inst.get("version", "-"),
                    inst.get("updated_at", "")[:10],
                    inst.get("source", "local"),
                    local_st,
                ),
            )

    # ------------------------------------------------------------------ #
    # Search Execution & Results
    # ------------------------------------------------------------------ #

    def _selected_category_key(self) -> str:
        label = self.cat_var.get()
        for key, lbl in CATEGORIES:
            if lbl == label:
                return key
        return "all"

    def on_search_or_stop(self) -> None:
        if self.is_searching:
            self.search_manager.stop()
            self.status_var.set("正在停止搜尋...")
            return

        query = self.query_var.get().strip()
        if not query:
            messagebox.showinfo("提示", "請輸入要搜尋的關鍵字。")
            return

        selected_engines = [
            (mod, self.engine_display_names.get(mod, mod))
            for mod, var in self.engine_vars.items()
            if var.get()
        ]
        if not selected_engines:
            messagebox.showinfo("提示", "請至少勾選一個搜尋引擎插件（或先同步 Wiki 插件）。")
            return

        self.raw_results.clear()
        self.displayed_results.clear()
        self.tree_item_to_result.clear()
        for item in self.results_tree.get_children():
            self.results_tree.delete(item)
        self.result_summary_var.set("共 0 筆結果")

        for mod in self.engine_vars:
            if mod in self.engine_badges:
                healthy = self.engine_healthy.get(mod, True)
                self.engine_badges[mod].configure(text="" if healthy else "✗")

        self.is_searching = True
        self.total_engines_in_run = len(selected_engines)
        self.completed_engines_in_run = 0
        self.progress.configure(maximum=max(self.total_engines_in_run, 1), value=0)
        self.search_btn.configure(text="停止", style="Stop.TButton")
        self.status_var.set(f"搜尋「{query}」中 (0/{self.total_engines_in_run})...")
        self._log(f"開始搜尋: query='{query}', category='{self._selected_category_key()}', engines={len(selected_engines)}")
        self.notebook.select(0)

        self.search_manager.start_search(
            query=query,
            category=self._selected_category_key(),
            engines=selected_engines,
            config=self.config,
            on_result=lambda r: self.event_queue.put(("result", r)),
            on_engine_status=lambda st: self.event_queue.put(("engine_status", st)),
            on_done=lambda cancelled: self.event_queue.put(("search_done", cancelled)),
        )

    def _on_toggle_dedup(self) -> None:
        self.config.deduplicate = self.dedup_var.get()
        save_config(self.config)
        self._schedule_results_refresh()

    def _schedule_results_refresh(self) -> None:
        if not self._refresh_pending:
            self._refresh_pending = True
            self.root.after(120, self._refresh_results_view)

    def _sort_by_column(self, col: str) -> None:
        if self.sort_column == col:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = col
            self.sort_reverse = col in {"size", "seeds", "leech", "pub_date"}
        self._refresh_results_view()

    def _refresh_results_view(self) -> None:
        self._refresh_pending = False
        items = list(self.raw_results)

        if self.dedup_var.get():
            items = deduplicate_results(items)

        needle = self.filter_text_var.get().strip().lower()
        if needle:
            items = [r for r in items if needle in r.name.lower() or needle in r.engine_name.lower()]

        try:
            min_seeds = int(self.min_seeds_var.get())
        except (ValueError, tk.TclError):
            min_seeds = 0
        if min_seeds > 0:
            items = [r for r in items if r.seeds >= min_seeds]

        key_funcs = {
            "name": lambda r: r.name.lower(),
            "size": lambda r: r.size_bytes,
            "seeds": lambda r: r.seeds,
            "leech": lambda r: r.leech,
            "pub_date": lambda r: r.pub_date,
            "engine": lambda r: r.engine_name.lower(),
        }
        items.sort(key=key_funcs.get(self.sort_column, key_funcs["seeds"]), reverse=self.sort_reverse)

        self.displayed_results = items
        self.tree_item_to_result.clear()
        for child in self.results_tree.get_children():
            self.results_tree.delete(child)

        for idx, r in enumerate(items):
            tag = "odd" if idx % 2 else "even"
            seeds_str = str(r.seeds) if r.seeds >= 0 else "-"
            leech_str = str(r.leech) if r.leech >= 0 else "-"
            iid = self.results_tree.insert(
                "",
                tk.END,
                values=(r.name, r.size_display, seeds_str, leech_str, r.pub_date_display, r.engine_name),
                tags=(tag,),
            )
            self.tree_item_to_result[iid] = r

        self.result_summary_var.set(f"顯示 {len(items)} 筆 (原始 {len(self.raw_results)} 筆)")
        self._update_selection_count()

    # ------------------------------------------------------------------ #
    # Result Actions
    # ------------------------------------------------------------------ #

    def _get_selected_results(self) -> list[TorrentResult]:
        return [
            self.tree_item_to_result[iid]
            for iid in self.results_tree.selection()
            if iid in self.tree_item_to_result
        ]

    def _select_all_results(self) -> str:
        children = self.results_tree.get_children()
        if children:
            self.results_tree.selection_set(children)
            self._update_selection_count()
        return "break"

    def _update_selection_count(self) -> None:
        count = len(self.results_tree.selection())
        self.selection_count_var.set(f"已選取 {count} 筆 (可 Ctrl/Shift 多選，Ctrl+A 全選)")

    def _resolve_module_name(self, r: TorrentResult) -> str:
        if r.module_name:
            return r.module_name
        for mod, disp in self.engine_display_names.items():
            if disp == r.engine_name:
                return mod
        return r.engine_name

    def _generate_magnet_links(self) -> None:
        if self.is_generating_magnets:
            return
        selected = self._get_selected_results()
        if not selected:
            messagebox.showinfo("提示", "請先選取一筆或多筆種子結果（按住 Ctrl 或 Shift 可多選）。")
            return

        self.is_generating_magnets = True
        self.gen_magnet_btn.configure(state=tk.DISABLED)
        total = len(selected)
        self.progress.configure(maximum=max(total, 1), value=0)
        self.status_var.set(f"正在產生磁力連結 (0/{total})...")
        items = [(self._resolve_module_name(r), r) for r in selected]

        def _worker() -> None:
            try:
                batch = self.search_manager.resolve_magnet_links_batch(
                    items,
                    self.config,
                    progress_cb=lambda done, tot, name: self.event_queue.put(
                        ("magnet_progress", (done, tot, name))
                    ),
                )
                self.event_queue.put(("magnet_batch_done", batch))
            except Exception as exc:
                self.event_queue.put(("magnet_batch_error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _show_magnet_dialog(self, batch: list[dict[str, Any]]) -> tk.Toplevel:
        magnets = [entry["magnet"] for entry in batch if entry["ok"] and entry["magnet"]]
        failures = [entry for entry in batch if not entry["ok"]]
        converted_cnt = sum(1 for entry in batch if entry["ok"] and entry["source"] == "torrent")
        direct_cnt = len(magnets) - converted_cnt

        dlg = tk.Toplevel(self.root)
        dlg.title("磁力連結產生結果")
        dlg.geometry("760x480")
        dlg.minsize(560, 360)
        dlg.transient(self.root)

        container = ttk.Frame(dlg, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        summary_text = (
            f"共選取 {len(batch)} 筆 | 成功產生 {len(magnets)} 條磁力連結"
            f"（直接/快取 {direct_cnt} 筆、由 .torrent 轉換 {converted_cnt} 筆）"
            f" | 失敗 {len(failures)} 筆"
        )
        ttk.Label(container, text=summary_text, font=("Microsoft JhengHei UI", 10, "bold")).pack(
            anchor=tk.W, pady=(0, 6)
        )

        text_frame = ttk.Frame(container)
        text_frame.pack(fill=tk.BOTH, expand=True)

        magnet_text = tk.Text(
            text_frame,
            wrap=tk.NONE,
            font=("Consolas", 9),
            bg="#FFFFFF",
            fg="#0F172A",
            relief=tk.SOLID,
            borderwidth=1,
            padx=8,
            pady=6,
        )
        yscroll = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=magnet_text.yview)
        xscroll = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=magnet_text.xview)
        magnet_text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        magnet_text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)

        all_magnets_str = "\n".join(magnets)
        magnet_text.insert("1.0", all_magnets_str)
        magnet_text.configure(state=tk.DISABLED)

        if failures:
            ttk.Label(
                container,
                text="未能產生磁力連結的項目：",
                foreground="#B91C1C",
                font=("Microsoft JhengHei UI", 9, "bold"),
            ).pack(anchor=tk.W, pady=(8, 2))
            err_box = tk.Text(
                container,
                height=min(5, len(failures) + 1),
                wrap=tk.WORD,
                font=("Microsoft JhengHei UI", 9),
                bg="#FEF2F2",
                fg="#7F1D1D",
                relief=tk.SOLID,
                borderwidth=1,
                padx=6,
                pady=4,
            )
            err_lines = [f"• {e['result'].name}: {e['error']}" for e in failures]
            err_box.insert("1.0", "\n".join(err_lines))
            err_box.configure(state=tk.DISABLED)
            err_box.pack(fill=tk.X, pady=(0, 4))

        dlg_status_var = tk.StringVar(value="")
        ttk.Label(container, textvariable=dlg_status_var, foreground="#2563EB").pack(anchor=tk.W, pady=(4, 4))

        btns = ttk.Frame(container)
        btns.pack(fill=tk.X)

        def _copy_all() -> None:
            if not magnets:
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(all_magnets_str)
            dlg_status_var.set(f"已複製 {len(magnets)} 條磁力連結至剪貼簿")
            self.status_var.set(f"已複製 {len(magnets)} 條磁力連結至剪貼簿")

        def _export_txt() -> None:
            if not magnets:
                return
            path = filedialog.asksaveasfilename(
                parent=dlg,
                title="匯出磁力連結 (.txt)",
                defaultextension=".txt",
                filetypes=[("文字檔", "*.txt"), ("所有檔案", "*.*")],
            )
            if not path:
                return
            with open(path, "w", encoding="utf-8") as f:
                f.write(all_magnets_str + "\n")
            dlg_status_var.set(f"已匯出至 {path}")

        def _open_all() -> None:
            if not magnets:
                return
            if len(magnets) > 5 and not messagebox.askyesno(
                "確認批次開啟",
                f"即將開啟 {len(magnets)} 條磁力連結至預設 BT 軟體，確定要繼續嗎？",
                parent=dlg,
            ):
                return
            opened = 0
            for m in magnets:
                try:
                    os.startfile(m)  # type: ignore[attr-defined]
                    opened += 1
                except Exception as exc:
                    messagebox.showerror("開啟失敗", f"無法開啟磁力連結:\n{exc}", parent=dlg)
                    break
            dlg_status_var.set(f"已送出 {opened}/{len(magnets)} 條磁力連結至 BT 軟體")

        copy_btn = ttk.Button(btns, text="複製全部磁力連結", style="Accent.TButton", command=_copy_all)
        copy_btn.pack(side=tk.LEFT, padx=(0, 6))
        export_btn = ttk.Button(btns, text="匯出為 .txt", command=_export_txt)
        export_btn.pack(side=tk.LEFT, padx=(0, 6))
        open_btn = ttk.Button(btns, text="全部開啟 (BT 軟體)", command=_open_all)
        open_btn.pack(side=tk.LEFT, padx=(0, 6))
        if not magnets:
            copy_btn.configure(state=tk.DISABLED)
            export_btn.configure(state=tk.DISABLED)
            open_btn.configure(state=tk.DISABLED)
        ttk.Button(btns, text="關閉", command=dlg.destroy).pack(side=tk.RIGHT)

        return dlg

    def _open_selected_torrent(self) -> None:
        selected = self._get_selected_results()
        if not selected:
            return
        r = selected[0]
        if r.link.startswith("magnet:"):
            try:
                os.startfile(r.link)  # type: ignore[attr-defined]
            except Exception as exc:
                messagebox.showerror("開啟失敗", f"無法開啟磁力連結:\n{exc}")
            return

        module_name = self._resolve_module_name(r)

        self.status_var.set(f"正在透過 {r.engine_name} 下載種子...")

        def _dl() -> None:
            ok, target = self.search_manager.download_torrent_link(module_name, r.link, self.config)
            self.event_queue.put(("download_done", (ok, target, r.name)))

        threading.Thread(target=_dl, daemon=True).start()

    def _copy_selected_link(self) -> None:
        selected = self._get_selected_results()
        if not selected:
            return
        text = "\n".join(r.link for r in selected)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set(f"已複製 {len(selected)} 筆下載連結")

    def _copy_selected_name(self) -> None:
        selected = self._get_selected_results()
        if not selected:
            return
        text = "\n".join(r.name for r in selected)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set(f"已複製 {len(selected)} 筆名稱")

    def _open_selected_desc(self) -> None:
        selected = self._get_selected_results()
        if not selected:
            return
        url = selected[0].desc_link or selected[0].engine_url
        if url.startswith("http"):
            webbrowser.open(url)

    def _show_context_menu(self, event: tk.Event) -> None:
        row_id = self.results_tree.identify_row(event.y)
        if row_id:
            if row_id not in self.results_tree.selection():
                self.results_tree.selection_set(row_id)
            self.ctx_menu.tk_popup(event.x_root, event.y_root)

    def _export_csv(self) -> None:
        if not self.displayed_results:
            messagebox.showinfo("提示", "目前沒有可匯出的搜尋結果。")
            return
        path = filedialog.asksaveasfilename(
            title="匯出搜尋結果為 CSV",
            defaultextension=".csv",
            filetypes=[("CSV 檔案", "*.csv"), ("所有檔案", "*.*")],
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["名稱", "大小(Bytes)", "大小", "做種", "下載中", "發布日期", "來源引擎", "連結", "詳情頁"])
            for r in self.displayed_results:
                writer.writerow([
                    r.name, r.size_bytes, r.size_display, r.seeds, r.leech,
                    r.pub_date_display, r.engine_name, r.link, r.desc_link,
                ])
        self.status_var.set(f"已匯出 {len(self.displayed_results)} 筆結果至 {path}")

    # ------------------------------------------------------------------ #
    # Wiki Sync & Plugin Management
    # ------------------------------------------------------------------ #

    def _set_sync_busy(self, busy: bool) -> None:
        self.is_syncing = busy
        state = tk.DISABLED if busy else tk.NORMAL
        self.sync_btn.configure(state=state)

    def start_wiki_sync(self) -> None:
        if self.is_syncing:
            return
        self._set_sync_busy(True)
        self.progress.configure(maximum=100, value=0)
        self.status_var.set("正在同步 Wiki 公開插件...")
        self._log("開始同步 GitHub Wiki (Unofficial-search-plugins) 正常公開插件...")

        def _worker() -> None:
            try:
                summary = sync_working_public_plugins(
                    progress_cb=lambda msg, cur, tot: self.event_queue.put(("sync_progress", (msg, cur, tot))),
                    include_official=False,
                    timeout=self.config.timeout_sec,
                )
                self.event_queue.put(("sync_done", summary))
            except Exception as exc:
                self.event_queue.put(("sync_error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=_worker, daemon=True).start()

    def start_official_sync(self) -> None:
        if self.is_syncing:
            return
        self._set_sync_busy(True)
        self.status_var.set("正在安裝官方搜尋插件...")
        self._log("開始安裝 qBittorrent 官方搜尋插件...")

        def _worker() -> None:
            try:
                summary = sync_official_plugins(
                    progress_cb=lambda msg, cur, tot: self.event_queue.put(("sync_progress", (msg, cur, tot))),
                    timeout=self.config.timeout_sec,
                )
                self.event_queue.put(("official_done", summary))
            except Exception as exc:
                self.event_queue.put(("sync_error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=_worker, daemon=True).start()

    def start_health_check(self) -> None:
        if self.is_syncing:
            return
        self._set_sync_busy(True)
        self.status_var.set("正在進行本機插件健康檢查...")

        def _worker() -> None:
            try:
                res = run_health_check_all(
                    progress_cb=lambda msg, cur, tot: self.event_queue.put(("sync_progress", (msg, cur, tot))),
                )
                self.event_queue.put(("health_done", res))
            except Exception as exc:
                self.event_queue.put(("sync_error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _install_selected_wiki_plugin(self) -> None:
        sel = self.plugins_tree.selection()
        if not sel or not sel[0].startswith("wiki_"):
            messagebox.showinfo("提示", "請先在插件管理清單中選取一個 Wiki 插件。")
            return
        idx = int(sel[0].split("_", 1)[1])
        plugin = self.wiki_catalog[idx]
        self.status_var.set(f"正在安裝 {plugin.display_name}...")

        def _worker() -> None:
            ok, info, err = install_single_plugin(plugin, timeout=self.config.timeout_sec)
            self.event_queue.put(("single_install_done", (plugin, ok, err)))

        threading.Thread(target=_worker, daemon=True).start()

    def _remove_selected_plugin(self) -> None:
        sel = self.plugins_tree.selection()
        if not sel:
            return
        vals = self.plugins_tree.item(sel[0], "values")
        if not vals or len(vals) < 2:
            return
        mod = vals[1]
        if messagebox.askyesno("確認移除", f"確定要移除插件 '{mod}' 嗎？"):
            remove_plugin(mod)
            self._reload_engines_sidebar()
            self._reload_plugin_manager_table()
            self._log(f"已移除插件: {mod}")

    # ------------------------------------------------------------------ #
    # Settings Dialog & Event Queue Polling
    # ------------------------------------------------------------------ #

    def open_settings_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("設定")
        dlg.geometry("420x230")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        frame = ttk.Frame(dlg, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text="單一插件逾時 (秒):").grid(row=0, column=0, sticky=tk.W, pady=6)
        timeout_var = tk.IntVar(value=self.config.timeout_sec)
        ttk.Spinbox(frame, from_=5, to=120, textvariable=timeout_var, width=10).grid(row=0, column=1, sticky=tk.W, pady=6)

        ttk.Label(frame, text="最大並發插件數:").grid(row=1, column=0, sticky=tk.W, pady=6)
        workers_var = tk.IntVar(value=self.config.max_workers)
        ttk.Spinbox(frame, from_=1, to=32, textvariable=workers_var, width=10).grid(row=1, column=1, sticky=tk.W, pady=6)

        ttk.Label(frame, text="代理伺服器 (選填):").grid(row=2, column=0, sticky=tk.W, pady=6)
        proxy_var = tk.StringVar(value=self.config.proxy_url)
        ttk.Entry(frame, textvariable=proxy_var, width=28).grid(row=2, column=1, sticky=tk.EW, pady=6)

        ttk.Label(
            frame,
            text="範例: socks5h://127.0.0.1:1080 或 http://127.0.0.1:7890",
            foreground="#64748B",
            font=("Microsoft JhengHei UI", 8),
        ).grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))

        def _save() -> None:
            self.config.timeout_sec = max(5, int(timeout_var.get()))
            self.config.max_workers = max(1, min(32, int(workers_var.get())))
            self.config.proxy_url = proxy_var.get().strip()
            save_config(self.config)
            self._log(f"已更新設定: timeout={self.config.timeout_sec}s, workers={self.config.max_workers}, proxy='{self.config.proxy_url}'")
            dlg.destroy()

        btns = ttk.Frame(frame)
        btns.grid(row=4, column=0, columnspan=2, sticky=tk.E, pady=(6, 0))
        ttk.Button(btns, text="儲存", style="Accent.TButton", command=_save).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="取消", command=dlg.destroy).pack(side=tk.LEFT)
        frame.columnconfigure(1, weight=1)

    def _log(self, msg: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _clear_logs(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _poll_events(self) -> None:
        processed = 0
        while processed < 200:
            try:
                kind, payload = self.event_queue.get_nowait()
            except queue.Empty:
                break
            processed += 1

            if kind == "result":
                self.raw_results.append(payload)
                self._schedule_results_refresh()

            elif kind == "engine_status":
                st: EngineRunStatus = payload
                badge = self.engine_badges.get(st.module_name)
                if badge is not None:
                    if st.state == "running":
                        badge.configure(text="...")
                    elif st.state == "done":
                        badge.configure(text=f"({st.result_count})")
                    elif st.state == "timeout":
                        badge.configure(text="⏱")
                    elif st.state == "error":
                        badge.configure(text="✗")
                if st.state in {"done", "timeout", "error", "skipped"}:
                    self.completed_engines_in_run += 1
                    self.progress.configure(value=self.completed_engines_in_run)
                    self.status_var.set(
                        f"搜尋中 ({self.completed_engines_in_run}/{self.total_engines_in_run}) - 已取得 {len(self.raw_results)} 筆"
                    )
                    if st.state != "done" or st.result_count > 0:
                        self._log(f"[{st.module_name}] {st.state}: {st.message}")

            elif kind == "search_done":
                cancelled: bool = payload
                self.is_searching = False
                self.search_btn.configure(text="搜尋", style="Accent.TButton")
                self._refresh_results_view()
                label = "搜尋已停止" if cancelled else "搜尋完成"
                self.status_var.set(f"{label}，共 {len(self.raw_results)} 筆原始結果")
                self._log(f"{label}。")

            elif kind == "sync_progress":
                msg, cur, tot = payload
                self.progress.configure(maximum=max(tot, 1), value=cur)
                self.status_var.set(msg)

            elif kind == "sync_done":
                self._set_sync_busy(False)
                self._reload_engines_sidebar()
                self._reload_plugin_manager_table()
                s = payload
                msg = (
                    f"Wiki 同步完成：正常公開插件 {s['total_ok_unique']} 個，"
                    f"成功下載 {s['downloaded']} 個，相容健康 {s['healthy']} 個，"
                    f"異常停用 {len(s['unhealthy'])} 個，下載失敗 {len(s['failed_downloads'])} 個。"
                )
                self.status_var.set(msg)
                self._log(msg)
                for mod, err in s["unhealthy"]:
                    self._log(f"  [停用/相容異常] {mod}: {err}")
                for mod, err in s["failed_downloads"]:
                    self._log(f"  [下載失敗] {mod}: {err}")

            elif kind == "official_done":
                self._set_sync_busy(False)
                self._reload_engines_sidebar()
                self._reload_plugin_manager_table()
                s = payload
                msg = f"官方插件安裝完成：下載 {s['downloaded']}/{s['total']}，健康 {s['healthy']}。"
                self.status_var.set(msg)
                self._log(msg)

            elif kind == "health_done":
                self._set_sync_busy(False)
                self._reload_engines_sidebar()
                self._reload_plugin_manager_table()
                s = payload
                msg = f"健康檢查完成：{s['healthy']}/{s['total']} 個插件正常。"
                self.status_var.set(msg)
                self._log(msg)
                for mod, err in s["unhealthy"]:
                    self._log(f"  [健康檢查異常] {mod}: {err}")

            elif kind == "sync_error":
                self._set_sync_busy(False)
                self.status_var.set(f"同步失敗: {payload}")
                self._log(f"同步錯誤: {payload}")
                messagebox.showerror("同步失敗", str(payload))

            elif kind == "single_install_done":
                plugin, ok, err = payload
                self._reload_engines_sidebar()
                self._reload_plugin_manager_table()
                if ok:
                    self.status_var.set(f"已安裝 {plugin.display_name}")
                    self._log(f"已安裝 {plugin.module_name} ({plugin.display_name})")
                else:
                    self.status_var.set(f"安裝 {plugin.display_name} 時發生異常")
                    self._log(f"安裝異常 {plugin.module_name}: {err}")
                    messagebox.showwarning("插件異常", f"{plugin.display_name} 安裝後健康檢查失敗:\n{err}")

            elif kind == "download_done":
                ok, target, title = payload
                if ok:
                    self.status_var.set(f"已下載種子: {title[:40]}")
                    try:
                        os.startfile(target)  # type: ignore[attr-defined]
                    except Exception:
                        messagebox.showinfo("已下載", f"種子已儲存至:\n{target}")
                else:
                    self.status_var.set("下載種子失敗")
                    messagebox.showerror("下載失敗", f"無法下載種子:\n{target}")

            elif kind == "magnet_progress":
                done, tot, name = payload
                self.progress.configure(maximum=max(tot, 1), value=done)
                self.status_var.set(f"正在產生磁力連結 ({done}/{tot}): {name[:36]}")

            elif kind == "magnet_batch_done":
                self.is_generating_magnets = False
                self.gen_magnet_btn.configure(state=tk.NORMAL)
                batch: list[dict[str, Any]] = payload
                ok_cnt = sum(1 for e in batch if e["ok"])
                fail_cnt = len(batch) - ok_cnt
                self.status_var.set(f"磁力連結產生完成：成功 {ok_cnt} 筆，失敗 {fail_cnt} 筆")
                self._log(f"批次產生磁力連結完成：選取 {len(batch)} 筆，成功 {ok_cnt} 筆，失敗 {fail_cnt} 筆")
                for e in batch:
                    if not e["ok"]:
                        self._log(f"  [磁力轉換失敗] {e['result'].name}: {e['error']}")
                self._show_magnet_dialog(batch)

            elif kind == "magnet_batch_error":
                self.is_generating_magnets = False
                self.gen_magnet_btn.configure(state=tk.NORMAL)
                self.status_var.set("產生磁力連結失敗")
                self._log(f"產生磁力連結發生錯誤: {payload}")
                messagebox.showerror("產生失敗", str(payload))

        self.root.after(60, self._poll_events)

    def _on_close(self) -> None:
        self.search_manager.stop()
        self.root.destroy()


def run_app() -> None:
    _enable_windows_dpi_awareness()
    root = tk.Tk()
    TorrentSearchApp(root, auto_sync=True)
    root.mainloop()
