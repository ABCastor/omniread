from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from omniread import _stealth_worker, ladder, stealth
from omniread.fetch import FetchedPage, detect_block_page
from omniread.types import RenderError

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://example.test/article"
REAL_AVAILABLE = stealth.available


def page(name="normal_article.html", status=200):
    html = (FIXTURES / name).read_text()
    return FetchedPage(
        html, status, URL, {},
        detect_block_page(html, http_status=status, final_url=URL),
    )


def challenge():
    return page("stealth_cloudflare_challenge.html", 403)


def enable(monkeypatch, fetched=None):
    monkeypatch.setattr(stealth, "available", lambda: True)
    fetcher = Mock(spec=stealth.fetch_stealth, return_value=fetched or page())
    monkeypatch.setattr(stealth, "fetch_stealth", fetcher)
    return fetcher


def test_challenge_tiers_one_and_two_then_verified_stealth(monkeypatch):
    calls = []
    monkeypatch.setattr(ladder, "fetch_static", lambda url: calls.append(1) or challenge())
    fetcher = enable(monkeypatch)
    fetcher.side_effect = lambda url: calls.append(3) or page()
    result = ladder.read(
        URL, clock=lambda: "2026-11-16T00:00:00Z",
        render=lambda url: calls.append(2) or challenge(),
    )
    assert calls == [1, 2, 3]
    fetcher.assert_called_once_with(URL)
    assert result.provenance.tier == 3
    assert result.provenance.engine == "scrapling-stealth+trafilatura"
    assert result.completeness.status == "complete"
    assert "Reliable" in result.content


@pytest.mark.parametrize("fixture,status,tier", [
    ("normal_article.html", "complete", 2),
    ("truncated_article.html", "incomplete", 3),
    ("stealth_cloudflare_challenge.html", "unknown", 1),
    ("authwall_page.html", "unknown", 3),
])
def test_stealth_does_not_bypass_verdict_or_auth_scrub(monkeypatch, fixture, status, tier):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: challenge())
    recovered = page(fixture)
    enable(monkeypatch, recovered)
    # If tier 2 succeeds, tier 3 must not run at all.
    render = (lambda url: recovered) if tier == 2 else (lambda url: challenge())
    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=render)
    assert result.completeness.status == status
    assert result.provenance.tier == tier
    if fixture == "authwall_page.html":
        assert result.content == ""
        assert result.structured_data == {}


@pytest.mark.parametrize("fixture", [
    "normal_article.html", "truncated_article.html", "paginated_thread.html",
    "authwall_page.html",
])
def test_non_challenges_never_use_stealth(monkeypatch, fixture):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: page(fixture))
    fetcher = enable(monkeypatch)
    ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: page(fixture))
    fetcher.assert_not_called()


@pytest.mark.parametrize("html,status", [
    ("<html><title>Forbidden</title><body>Not allowed</body></html>", 403),
    ("<html><title>Access denied</title><body>Denied</body></html>", 403),
    ("<html><body>Consent: accept all or manage preferences</body></html>", 200),
])
def test_http_denial_and_consent_are_not_challenge_recovery(monkeypatch, html, status):
    fetched = FetchedPage(html, status, URL, {}, detect_block_page(html, http_status=status))
    monkeypatch.setattr(ladder, "fetch_static", lambda url: fetched)
    fetcher = enable(monkeypatch)
    ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: fetched)
    fetcher.assert_not_called()


def test_new_challenge_from_tier_two_uses_stealth(monkeypatch):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: page("js_spa_shell.html"))
    fetcher = enable(monkeypatch)
    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: challenge())
    fetcher.assert_called_once()
    assert result.provenance.tier == 3


def test_tier_two_error_does_not_erase_challenge_retry(monkeypatch):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: challenge())
    fetcher = enable(monkeypatch)

    def failed(url):
        raise RenderError("no ordinary renderer")

    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=failed)
    fetcher.assert_called_once()
    assert result.provenance.tier == 3


def test_missing_extra_preserves_original_block(monkeypatch):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: challenge())
    monkeypatch.setattr(stealth, "fetch_stealth", Mock(side_effect=AssertionError("must not run")))
    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: challenge())
    assert result.provenance.tier == 1
    assert result.completeness.status == "unknown"


def test_failed_stealth_preserves_block_and_existing_auth_fallback(monkeypatch):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: challenge())
    fetcher = enable(monkeypatch)
    fetcher.side_effect = RenderError("bounded failure")
    calls = []

    def auth(url):
        calls.append("auth")
        assert fetcher.call_count == 1
        return page()

    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: challenge(),
                         browser_auth=True, auth_render=auth)
    assert calls == ["auth"]
    assert result.provenance.tier == 4
    assert result.completeness.status == "complete"


def test_stealth_clears_before_gaddi_retry(monkeypatch):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: challenge())
    enable(monkeypatch)
    auth = Mock(side_effect=AssertionError("stealth cleared the block"))
    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: challenge(),
                         browser_auth=True, auth_render=auth)
    assert result.provenance.tier == 3
    auth.assert_not_called()


def test_failed_stealth_without_auth_keeps_original_evidence(monkeypatch):
    original = challenge()
    monkeypatch.setattr(ladder, "fetch_static", lambda url: original)
    fetcher = enable(monkeypatch)
    fetcher.side_effect = RenderError("bounded failure")
    result = ladder.read(
        URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: original,
    )
    assert result.provenance.tier == 1
    assert result.completeness.status == "unknown"
    assert any("challenge" in signal.detail.lower() for signal in result.completeness.evidence)


def test_policy_denial_does_not_activate_stealth(monkeypatch):
    from dataclasses import replace

    denied = replace(challenge(), headers={"x-omniread-policy": "denied"})
    monkeypatch.setattr(ladder, "fetch_static", lambda url: challenge())
    fetcher = enable(monkeypatch)
    result = ladder.read(
        URL, clock=lambda: "2026-11-16T00:00:00Z", render=lambda url: denied,
    )
    fetcher.assert_not_called()
    assert result.completeness.status == "unknown"


def test_cdn_header_challenge_with_empty_extraction_tries_stealth(monkeypatch):
    from dataclasses import replace

    cdn = replace(page(), raw_html="<html><script>cdnChallenge()</script></html>",
                  headers={"x-amzn-waf-action": "challenge"},
                  block_signal=detect_block_page("<html></html>", http_status=200))
    monkeypatch.setattr(ladder, "fetch_static", lambda url: cdn)
    fetcher = enable(monkeypatch)

    def failed(url):
        raise RenderError("ordinary render failed")

    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", render=failed)
    fetcher.assert_called_once()
    assert result.provenance.tier == 3
    assert result.completeness.status == "complete"


def test_auth_required_bypasses_anonymous_stealth(monkeypatch, tmp_path):
    fetcher = enable(monkeypatch)
    result = ladder.read(URL, clock=lambda: "2026-11-16T00:00:00Z", auth_required=True,
                         auth_profile=tmp_path, auth_render=lambda url: page())
    assert result.provenance.tier == 4
    fetcher.assert_not_called()


def test_stealth_respects_core_and_full_budgets(monkeypatch):
    monkeypatch.setattr(ladder, "fetch_static", lambda url: challenge())
    enable(monkeypatch)
    kwargs = {"clock": lambda: "2026-11-16T00:00:00Z", "render": lambda url: challenge(), "budget": 1}
    core = ladder.read(URL, **kwargs)
    full = ladder.read(URL, full=True, **kwargs)
    assert core.coverage == "core"
    assert core.truncated
    assert core.cost_to_complete.required_tier == 3
    assert full.coverage == "full"
    assert not full.truncated
    assert len(full.content) > len(core.content)
    assert full.completeness == core.completeness


def test_optional_detection_does_not_import_engine(monkeypatch):
    # The autouse fixture replaces available; exercise its real implementation
    # with no engine imports and no optional dependency needed.
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert REAL_AVAILABLE() is False


def test_worker_passes_documented_options_and_closes_on_conversion_failure(monkeypatch):
    state = {}
    response = SimpleNamespace(body=b"<html>raw</html>", encoding="utf-8",
                               status=200, url=URL)

    class Session:
        def __init__(self, **kwargs):
            state.update(options=kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            state["closed"] = True

        def fetch(self, url):
            assert url == URL
            return response

    # No installed Scrapling is needed, and no browser or network is used.
    monkeypatch.setitem(sys.modules, "scrapling.fetchers",
                        SimpleNamespace(StealthySession=Session))
    payload = _stealth_worker.capture(URL, "/isolated/profile")
    assert payload["html"] == "<html>raw</html>"
    assert state["closed"]
    assert state["options"] == {
        "headless": True, "real_chrome": False, "user_data_dir": "/isolated/profile",
        "max_pages": 1, "timeout": 30_000, "retries": 1, "solve_cloudflare": True,
        "google_search": False,
    }
    state["closed"] = False
    response.body = b"\xff"
    with pytest.raises(UnicodeDecodeError):
        _stealth_worker.capture(URL, "/isolated/profile")
    assert state["closed"]
    state["closed"] = False
    response.body = b"x" * 10
    monkeypatch.setattr(_stealth_worker, "MAX_HTML_BYTES", 5)
    with pytest.raises(ValueError, match="capture limit"):
        _stealth_worker.capture(URL, "/isolated/profile")
    assert state["closed"]


@pytest.mark.parametrize("kind", ["success", "invalid", "failed", "timeout", "memory"])
def test_supervisor_real_subprocess_cleanup_without_browser(monkeypatch, tmp_path, kind):
    psutil = pytest.importorskip("psutil")
    monkeypatch.setattr(stealth, "available", lambda: True)
    original = subprocess.Popen
    observed = {}
    pidfile = tmp_path / "child.pid"
    payload = {"html": page().raw_html, "status": 200, "final_url": URL}
    if kind == "invalid":
        payload["status"] = "bad"
    # An intentionally detached, long-lived child exercises browser-tree cleanup.
    # Keep the worker alive for discovery before producing its capture or error.
    script = (
        "import json,subprocess,sys,time; from pathlib import Path; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'], "
        "start_new_session=True); "
        f"Path({str(pidfile)!r}).write_text(str(child.pid)); time.sleep(0.4); "
        + ("time.sleep(30)" if kind in {"timeout", "memory"} else
           "sys.exit(7)" if kind == "failed" else
           f"Path(sys.argv[1]).write_text({json.dumps(payload)!r})")
    )

    def popen(command, **kwargs):
        observed["profile"] = Path(command[-1])
        observed["proc"] = original(
            [sys.executable, "-c", script, command[-2]], **kwargs,
        )
        return observed["proc"]

    monkeypatch.setattr(stealth.subprocess, "Popen", popen)
    if kind == "memory":
        # Allow discovery of the detached child before reporting the high RSS.
        memory_info = psutil.Process.memory_info

        def memory(process):
            if pidfile.exists() and time.monotonic() - started > 0.3:
                return SimpleNamespace(rss=3 * 1024**3)
            return memory_info(process)

        monkeypatch.setattr(psutil.Process, "memory_info", memory)
    started = time.monotonic()
    if kind == "success":
        result = stealth.fetch_stealth(URL)
        assert result.raw_html == page().raw_html
        assert result.http_status == 200
        assert not result.block_signal.detected
    else:
        pattern = {"invalid": "invalid capture", "failed": "worker failed",
                   "timeout": "deadline", "memory": "memory ceiling"}[kind]
        with pytest.raises(RenderError, match=pattern):
            stealth.fetch_stealth(URL, timeout_seconds=0.7 if kind == "timeout" else 3)
    assert observed["proc"].poll() is not None
    assert not observed["profile"].parent.exists()
    child_pid = int(pidfile.read_text())
    # Linux may retain a reparented zombie until init reaps it. It is not running.
    assert (not psutil.pid_exists(child_pid)
            or psutil.Process(child_pid).status() == psutil.STATUS_ZOMBIE)


def test_policy_and_failed_optional_setup_are_typed(monkeypatch):
    with pytest.raises(RenderError, match="requires"):
        stealth.fetch_stealth(URL)
    monkeypatch.setattr(stealth, "available", lambda: True)
    with pytest.raises(ValueError, match="positive"):
        stealth.fetch_stealth(URL, timeout_seconds=0)
