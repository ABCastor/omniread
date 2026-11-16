"""Short-lived Scrapling worker. Never imported by the ordinary reader."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .stealth import MAX_ENVELOPE_BYTES, MAX_HTML_BYTES


def capture(url: str, profile: str) -> dict:
    # API checked against Scrapling 0.5.1 docs and installed source. The session
    # is the engine behind StealthyFetcher.fetch; explicit ownership also closes
    # it if converting the response fails.
    from scrapling.fetchers import StealthySession

    with StealthySession(
        headless=True, real_chrome=False, user_data_dir=profile,
        max_pages=1, timeout=30_000, retries=1,
        solve_cloudflare=True, google_search=False,
    ) as session:
        response = session.fetch(url)
        # body is the original rendered HTML bytes, not reserialized selector HTML.
        body = response.body
        if len(body) > MAX_HTML_BYTES:
            raise ValueError("Stealth HTML exceeds the capture limit")
        return {
            "html": body.decode(response.encoding),
            "status": response.status,
            "final_url": response.url,
        }


def main() -> None:
    url, output, profile = sys.argv[1:]
    payload = json.dumps(capture(url, profile), ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_ENVELOPE_BYTES:
        raise ValueError("Stealth envelope exceeds the capture limit")
    Path(output).write_bytes(payload)


if __name__ == "__main__":
    main()
