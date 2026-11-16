"""Optional Tier-3 stealth retrieval, isolated and supervised per request."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .fetch import FetchedPage, _validate_http_url, detect_block_page
from .types import RenderError

TIMEOUT_SECONDS = 70
MEMORY_MIB = 2048
MAX_HTML_BYTES = 8 * 1024 * 1024
MAX_ENVELOPE_BYTES = 2 * MAX_HTML_BYTES


def available() -> bool:
    """Do not import any optional engine in the calling process."""
    return all(
        importlib.util.find_spec(name) is not None
        for name in ("scrapling", "patchright", "psutil")
    )


def fetch_stealth(
    url: str, *, timeout_seconds: float = TIMEOUT_SECONDS, memory_mib: int = MEMORY_MIB,
) -> FetchedPage:
    """Run one isolated browser with a wall-clock and sampled tree-RSS ceiling.

    Scrapling closes its context normally. The parent tracks descendants (including
    Chromium's detached process group), terminates survivors on EVERY exit path,
    and owns the temporary browser profile. RSS is sampled every 100 ms, not an OS
    allocation limit, so brief overshoot is possible. No cookies/profile are reused.
    """
    _validate_http_url(url)
    if timeout_seconds <= 0 or memory_mib <= 0:
        raise ValueError("Stealth time and memory limits must be positive")
    if not available():
        raise RenderError("Tier-3 requires omniread[stealth] and its browser setup")
    import psutil

    started = time.monotonic()
    with TemporaryDirectory(prefix="omniread-stealth-") as directory:
        output = Path(directory) / "response.json"
        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "omniread._stealth_worker", url,
                 str(output), str(Path(directory) / "profile")],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            raise RenderError("Tier-3 could not start the stealth worker") from exc
        tracked = set()
        try:
            root = psutil.Process(proc.pid)
            tracked.add(root)
            while True:
                # Keep Process objects, whose signal methods guard against PID reuse.
                # Retain detached descendants even if they are later reparented.
                for process in tuple(tracked):
                    try:
                        tracked.update(process.children(recursive=True))
                    except psutil.NoSuchProcess:
                        pass
                rss = 0
                for process in tracked:
                    try:
                        rss += process.memory_info().rss
                    except psutil.NoSuchProcess:
                        pass
                if rss > memory_mib * 1024 * 1024:
                    raise RenderError("Tier-3 exceeded its browser-tree memory ceiling")
                if time.monotonic() - started >= timeout_seconds:
                    raise RenderError("Tier-3 exceeded its wall-clock deadline")
                if output.exists() and output.stat().st_size > MAX_ENVELOPE_BYTES:
                    raise RenderError("Tier-3 response exceeded its capture limit")
                try:
                    proc.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    pass
            if proc.returncode != 0:
                raise RenderError(
                    "Tier-3 stealth worker failed; check the optional browser setup"
                )
            if output.stat().st_size > MAX_ENVELOPE_BYTES:
                raise RenderError("Tier-3 response exceeded its capture limit")
            payload = json.loads(output.read_text(encoding="utf-8"))
            raw_html = payload["html"]
            status = payload["status"]
            final_url = payload["final_url"]
            if (not isinstance(raw_html, str) or not raw_html.strip()
                    or len(raw_html.encode("utf-8")) > MAX_HTML_BYTES
                    or type(status) is not int or not 100 <= status <= 599
                    or not isinstance(final_url, str)):
                raise ValueError("Invalid stealth capture")
            _validate_http_url(final_url)
        except (OSError, ValueError, KeyError, TypeError, psutil.Error) as exc:
            raise RenderError("Tier-3 returned invalid capture metadata or could not be supervised") from exc
        finally:
            # Refresh once before stopping the worker, while parentage is intact.
            for process in tuple(tracked):
                try:
                    tracked.update(process.children(recursive=True))
                except psutil.NoSuchProcess:
                    pass
            for process in tracked:
                try:
                    process.terminate()
                except psutil.NoSuchProcess:
                    pass
            _, alive = psutil.wait_procs(tracked, timeout=0.5)
            for process in alive:
                try:
                    process.kill()
                except psutil.NoSuchProcess:
                    pass
            psutil.wait_procs(alive, timeout=0.5)
            # Popen owns reaping its direct child, including failed psutil setup.
            if proc.poll() is None:
                proc.kill()
            proc.wait()
    return FetchedPage(
        raw_html=raw_html, http_status=status, final_url=final_url,
        headers={
            "content-type": "text/html", "x-omniread-rendered": "true",
            "x-omniread-render-ms": str(int((time.monotonic() - started) * 1000)),
        },
        block_signal=detect_block_page(raw_html, http_status=status, final_url=final_url),
        source_urls=tuple(dict.fromkeys((url, final_url))),
    )
