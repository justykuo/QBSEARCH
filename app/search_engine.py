"""Concurrent subprocess search manager for qBittorrent nova3 plugins."""

from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from typing import Any, Callable, Optional

import requests

from app.config import ENGINES_DIR, build_worker_cmd
from app.magnet import normalize_magnet_link, torrent_bytes_to_magnet, torrent_file_to_magnet
from app.models import (
    AppConfig,
    EngineRunStatus,
    TorrentResult,
    extract_infohash,
    parse_pretty_printer_line,
)


def _subprocess_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


class SearchManager:
    """Runs multiple nova3 search plugins concurrently in isolated subprocesses."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active_procs: set[subprocess.Popen[bytes]] = set()
        self._search_thread: Optional[threading.Thread] = None
        self._run_id: int = 0

    def is_running(self) -> bool:
        t = self._search_thread
        return t is not None and t.is_alive()

    def stop(self) -> None:
        self._cancel_event.set()
        with self._lock:
            procs = list(self._active_procs)
        for proc in procs:
            try:
                if proc.poll() is None:
                    proc.terminate()
            except OSError:
                pass
        # Give processes a moment then force-kill stragglers
        def _force_kill() -> None:
            time.sleep(0.4)
            for proc in procs:
                try:
                    if proc.poll() is None:
                        proc.kill()
                except OSError:
                    pass

        threading.Thread(target=_force_kill, daemon=True).start()

    def _build_env(self, config: AppConfig) -> dict[str, str]:
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["QBT_SEARCH_TIMEOUT"] = str(max(5, int(config.timeout_sec)))
        env["QBT_ENGINES_DIR"] = str(ENGINES_DIR)
        proxy = (config.proxy_url or "").strip()
        if proxy:
            lower = proxy.lower()
            if lower.startswith("socks"):
                env["qbt_socks_proxy"] = proxy
            else:
                env["HTTP_PROXY"] = proxy
                env["HTTPS_PROXY"] = proxy
                env["http_proxy"] = proxy
                env["https_proxy"] = proxy
        return env

    def _run_single_engine(
        self,
        run_id: int,
        module_name: str,
        display_name: str,
        category: str,
        quoted_query: str,
        config: AppConfig,
        on_result: Callable[[TorrentResult], None],
        on_engine_status: Callable[[EngineRunStatus], None],
    ) -> None:
        if self._cancel_event.is_set() or run_id != self._run_id:
            return

        start_ts = time.monotonic()
        on_engine_status(
            EngineRunStatus(
                module_name=module_name,
                display_name=display_name,
                state="running",
                result_count=0,
                elapsed_sec=0.0,
                message="搜尋中...",
            )
        )

        cmd = build_worker_cmd(
            "search",
            module_name,
            category,
            quoted_query,
        )
        hard_timeout = max(8, int(config.timeout_sec) + 8)
        timed_out = threading.Event()
        proc: Optional[subprocess.Popen[bytes]] = None
        watchdog: Optional[threading.Timer] = None
        count = 0

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self._build_env(config),
                **_subprocess_kwargs(),
            )
            with self._lock:
                self._active_procs.add(proc)

            if self._cancel_event.is_set() or run_id != self._run_id:
                proc.terminate()
                return

            def _on_timeout() -> None:
                timed_out.set()
                try:
                    if proc and proc.poll() is None:
                        proc.kill()
                except OSError:
                    pass

            watchdog = threading.Timer(hard_timeout, _on_timeout)
            watchdog.daemon = True
            watchdog.start()

            assert proc.stdout is not None
            for raw_line in iter(proc.stdout.readline, b""):
                if self._cancel_event.is_set() or run_id != self._run_id:
                    break
                line = raw_line.decode("utf-8", errors="replace")
                result = parse_pretty_printer_line(line, display_name, module_name=module_name)
                if result is not None:
                    count += 1
                    on_result(result)

            stderr_bytes = proc.stderr.read() if proc.stderr is not None else b""
            stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
            rc = proc.wait(timeout=2)
            elapsed = time.monotonic() - start_ts

            if self._cancel_event.is_set() or run_id != self._run_id:
                on_engine_status(
                    EngineRunStatus(
                        module_name=module_name,
                        display_name=display_name,
                        state="skipped",
                        result_count=count,
                        elapsed_sec=elapsed,
                        message="已停止",
                    )
                )
                return

            if timed_out.is_set():
                on_engine_status(
                    EngineRunStatus(
                        module_name=module_name,
                        display_name=display_name,
                        state="timeout",
                        result_count=count,
                        elapsed_sec=elapsed,
                        message=f"逾時 ({hard_timeout}s)",
                    )
                )
            elif rc != 0:
                short_err = (stderr_text.splitlines()[-1] if stderr_text else f"Exit {rc}")[:160]
                on_engine_status(
                    EngineRunStatus(
                        module_name=module_name,
                        display_name=display_name,
                        state="error",
                        result_count=count,
                        elapsed_sec=elapsed,
                        message=short_err,
                    )
                )
            else:
                on_engine_status(
                    EngineRunStatus(
                        module_name=module_name,
                        display_name=display_name,
                        state="done",
                        result_count=count,
                        elapsed_sec=elapsed,
                        message=f"完成 ({count} 筆，{elapsed:.1f}s)",
                    )
                )
        except Exception as exc:
            elapsed = time.monotonic() - start_ts
            on_engine_status(
                EngineRunStatus(
                    module_name=module_name,
                    display_name=display_name,
                    state="error",
                    result_count=count,
                    elapsed_sec=elapsed,
                    message=f"{type(exc).__name__}: {exc}",
                )
            )
        finally:
            if watchdog is not None:
                watchdog.cancel()
            if proc is not None:
                with self._lock:
                    self._active_procs.discard(proc)
                for pipe in (proc.stdout, proc.stderr):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except OSError:
                            pass

    def start_search(
        self,
        query: str,
        category: str,
        engines: list[tuple[str, str]],  # [(module_name, display_name)]
        config: AppConfig,
        on_result: Callable[[TorrentResult], None],
        on_engine_status: Callable[[EngineRunStatus], None],
        on_done: Callable[[bool], None],
    ) -> None:
        """Start an asynchronous multi-engine search."""
        self.stop()
        with self._lock:
            self._run_id += 1
            run_id = self._run_id
            self._cancel_event.clear()

        quoted_query = urllib.parse.quote(query.strip())

        def _orchestrate() -> None:
            try:
                max_workers = max(1, min(len(engines), config.max_workers))
                with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futures = [
                        pool.submit(
                            self._run_single_engine,
                            run_id,
                            mod,
                            disp,
                            category,
                            quoted_query,
                            config,
                            on_result,
                            on_engine_status,
                        )
                        for mod, disp in engines
                    ]
                    concurrent.futures.wait(futures)
            finally:
                if run_id == self._run_id:
                    on_done(self._cancel_event.is_set())

        t = threading.Thread(target=_orchestrate, daemon=True)
        self._search_thread = t
        t.start()

    def download_torrent_link(
        self,
        module_name: str,
        link: str,
        config: AppConfig,
    ) -> tuple[bool, str]:
        """Resolve or download a non-magnet link using nova3/worker.py download."""
        if link.lower().startswith("magnet:"):
            return True, link

        try:
            proc = subprocess.run(
                build_worker_cmd("download", module_name, link),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(10, int(config.timeout_sec) + 5),
                env=self._build_env(config),
                **_subprocess_kwargs(),
            )
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            if proc.returncode == 0 and lines:
                last_line = lines[-1]
                if last_line.lower().startswith("magnet:"):
                    return True, last_line
                if " " in last_line:
                    left, right = last_line.rsplit(" ", 1)
                    if right.lower().startswith(("http://", "https://")):
                        return True, left.strip()
                return True, last_line
            err = (proc.stderr or "").strip() or f"Exit {proc.returncode}"
            return False, err
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    def resolve_magnet_link(
        self,
        module_name: str,
        result: TorrentResult,
        config: AppConfig,
    ) -> tuple[bool, str, str]:
        """Resolve a TorrentResult into a Magnet URI.

        Returns ``(ok, magnet_or_error, source_kind)`` where ``source_kind`` is
        one of ``"cached"``, ``"direct"``, ``"plugin"``, ``"torrent"``, ``"error"``.
        """
        if result.magnet_link.lower().startswith("magnet:"):
            return True, result.magnet_link, "cached"

        if result.link.lower().startswith("magnet:"):
            magnet = normalize_magnet_link(result.link, fallback_name=result.name)
            result.magnet_link = magnet
            if not result.infohash:
                result.infohash = extract_infohash(magnet)
            return True, magnet, "direct"

        ok, target = self.download_torrent_link(module_name, result.link, config)
        last_err = target if not ok else ""

        if ok:
            if target.lower().startswith("magnet:"):
                magnet = normalize_magnet_link(target, fallback_name=result.name)
                result.magnet_link = magnet
                if not result.infohash:
                    result.infohash = extract_infohash(magnet)
                return True, magnet, "plugin"

            if os.path.isfile(target):
                try:
                    magnet = torrent_file_to_magnet(target, fallback_name=result.name)
                    result.magnet_link = magnet
                    if not result.infohash:
                        result.infohash = extract_infohash(magnet)
                    return True, magnet, "torrent"
                except Exception as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
                finally:
                    try:
                        os.remove(target)
                    except OSError:
                        pass

        # Fallback: fetch direct .torrent URL via requests if worker failed
        if result.link.lower().startswith(("http://", "https://")):
            try:
                proxies = None
                if config.proxy_url:
                    proxies = {"http": config.proxy_url, "https": config.proxy_url}
                resp = requests.get(
                    result.link,
                    timeout=max(5, int(config.timeout_sec)),
                    proxies=proxies,
                    headers={"User-Agent": "Mozilla/5.0"},
                )
                resp.raise_for_status()
                magnet = torrent_bytes_to_magnet(resp.content, fallback_name=result.name)
                result.magnet_link = magnet
                if not result.infohash:
                    result.infohash = extract_infohash(magnet)
                return True, magnet, "torrent"
            except Exception as exc:
                if not last_err:
                    last_err = f"{type(exc).__name__}: {exc}"

        return False, last_err or "無法解析或轉換為磁力連結", "error"

    def resolve_magnet_links_batch(
        self,
        items: list[tuple[str, TorrentResult]],
        config: AppConfig,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> list[dict[str, Any]]:
        """Resolve multiple (module_name, TorrentResult) items concurrently preserving order."""
        total = len(items)
        if total == 0:
            return []

        ordered: list[Optional[dict[str, Any]]] = [None] * total
        completed = 0
        lock = threading.Lock()

        def _worker(idx: int, mod: str, res: TorrentResult) -> None:
            nonlocal completed
            ok, value, source = self.resolve_magnet_link(mod, res, config)
            ordered[idx] = {
                "result": res,
                "ok": ok,
                "magnet": value if ok else "",
                "source": source,
                "error": "" if ok else value,
            }
            if progress_cb is not None:
                with lock:
                    completed += 1
                    progress_cb(completed, total, res.name)

        max_workers = min(8, max(1, total))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(_worker, idx, mod, res)
                for idx, (mod, res) in enumerate(items)
            ]
            concurrent.futures.wait(futures)

        return [entry for entry in ordered if entry is not None]
