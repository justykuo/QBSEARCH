"""Main entrypoint for TorrentSearch (GUI by default, plus --sync-only and --search CLI modes)."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
import threading

from app.config import list_installed_modules, load_config, load_plugins_meta
from app.models import CATEGORY_KEYS, TorrentResult, deduplicate_results
from app.search_engine import SearchManager
from app.wiki_sync import sync_working_public_plugins


def _cli_sync(include_official: bool, timeout: int) -> int:
    def _progress(msg: str, cur: int, tot: int) -> None:
        print(f"[{cur}/{tot}] {msg}", flush=True)

    summary = sync_working_public_plugins(
        progress_cb=_progress,
        include_official=include_official,
        timeout=timeout,
    )
    print("\n=== Wiki 公開插件同步摘要 ===")
    print(f"Wiki 公開列總數        : {summary['catalog_total']}")
    print(f"符合 ✔ (無 ✖/❗) 不重複: {summary['total_ok_unique']}")
    print(f"成功下載並驗證語法     : {summary['downloaded']}")
    print(f"Python 相容健康 (已啟用): {summary['healthy']}")
    print(f"Python 匯入異常 (已停用): {len(summary['unhealthy'])}")
    print(f"下載失敗               : {len(summary['failed_downloads'])}")
    print(f"略過非 ✔ 插件          : {len(summary['skipped_non_ok'])}")

    if summary["unhealthy"]:
        print("\n[相容性異常已停用清單]")
        for mod, err in summary["unhealthy"]:
            print(f"  - {mod}: {err}")

    if summary["failed_downloads"]:
        print("\n[下載失敗清單]")
        for mod, err in summary["failed_downloads"]:
            print(f"  - {mod}: {err}")

    if summary["official_summary"]:
        off = summary["official_summary"]
        print(f"\n官方插件: 下載 {off['downloaded']}/{off['total']}, 健康 {off['healthy']}")

    return 0 if summary["healthy"] > 0 else 1


def _cli_search(query: str, category: str, engines_arg: str, timeout: int, limit: int) -> int:
    cfg = load_config()
    cfg.timeout_sec = timeout
    meta = load_plugins_meta()
    installed = meta.get("installed", {})
    all_mods = list_installed_modules()

    if engines_arg:
        req = {e.strip().lower() for e in engines_arg.split(",") if e.strip()}
        selected = [
            (mod, installed.get(mod, {}).get("display_name", mod))
            for mod in all_mods
            if mod.lower() in req
        ]
    else:
        selected = [
            (mod, installed.get(mod, {}).get("display_name", mod))
            for mod in all_mods
            if installed.get(mod, {}).get("enabled", True)
        ]

    if not selected:
        print("找不到已啟用的插件，請先執行 --sync-only。", file=sys.stderr)
        return 1

    print(f"使用 {len(selected)} 個插件搜尋 '{query}' (類別: {category}, timeout: {timeout}s)...", flush=True)

    lock = threading.Lock()
    done_evt = threading.Event()
    results: list[TorrentResult] = []
    stats = {"done": 0, "error": 0, "timeout": 0}

    def _on_res(r: TorrentResult) -> None:
        with lock:
            results.append(r)

    def _on_status(st) -> None:
        with lock:
            if st.state == "done":
                stats["done"] += 1
            elif st.state == "error":
                stats["error"] += 1
            elif st.state == "timeout":
                stats["timeout"] += 1

    def _on_done(_cancelled: bool) -> None:
        done_evt.set()

    mgr = SearchManager()
    mgr.start_search(query, category, selected, cfg, _on_res, _on_status, _on_done)
    done_evt.wait()

    final_items = deduplicate_results(results) if cfg.deduplicate else list(results)
    final_items.sort(key=lambda r: r.seeds, reverse=True)

    print(
        f"\n完成：引擎正常 {stats['done']} / 逾時 {stats['timeout']} / 錯誤 {stats['error']}，"
        f"共 {len(results)} 筆原始結果（去重後 {len(final_items)} 筆）。\n"
    )
    for idx, item in enumerate(final_items[:limit], start=1):
        print(
            f"{idx:2d}. [{item.engine_name}] {item.name}\n"
            f"    大小: {item.size_display} | 做種: {item.seeds} | 下載: {item.leech} | 日期: {item.pub_date_display}\n"
            f"    連結: {item.link[:100]}{'...' if len(item.link) > 100 else ''}"
        )
    return 0


def main() -> int:
    multiprocessing.freeze_support()

    if len(sys.argv) >= 2 and sys.argv[1] == "--nova-worker":
        from nova3.worker import main as worker_main
        return worker_main(sys.argv[2:])

    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="TorrentSearch - qBittorrent 插件搜尋器")
    parser.add_argument("--sync-only", action="store_true", help="同步 Wiki 上所有正常公開插件後結束")
    parser.add_argument("--include-official", action="store_true", help="搭配 --sync-only 一併安裝官方插件")
    parser.add_argument("--search", type=str, default="", help="以命令列模式搜尋指定關鍵字")
    parser.add_argument("--cat", type=str, default="all", choices=CATEGORY_KEYS, help="搜尋類別")
    parser.add_argument("--engines", type=str, default="", help="指定引擎模組名稱（逗號分隔）")
    parser.add_argument("--timeout", type=int, default=20, help="單一引擎逾時秒數")
    parser.add_argument("--limit", type=int, default=25, help="CLI 顯示筆數上限")

    args = parser.parse_args()

    if args.sync_only:
        return _cli_sync(args.include_official, args.timeout)
    if args.search:
        return _cli_search(args.search, args.cat, args.engines, args.timeout, args.limit)

    from app.gui import run_app
    run_app()
    return 0


if __name__ == "__main__":
    sys.exit(main())
