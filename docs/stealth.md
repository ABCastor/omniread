# Optional stealth tier

## Setup

```sh
python -m pip install '.[stealth]'   # from this repository
# For an installed release: python -m pip install 'omniread[stealth]'
PLAYWRIGHT_SKIP_BROWSER_GC=1 python -m patchright install chromium
# Linux only if required, may request administrator privileges:
python -m patchright install-deps chromium
```

No engine or browser is downloaded during a read. The ordinary Node/Playwright tier 2 has its own setup in the README. Tier 3 can still attempt recovery if that renderer is unavailable, provided tier 1 supplied bot-challenge evidence.

Upstream's [installation documentation](https://scrapling.readthedocs.io/en/latest/#installation) recommends `scrapling install`. In the tested environment, that installed Playwright's Chromium revision, while Patchright required a different revision. The explicit Patchright command above supplies the browser actually used by the stealth engine. `PLAYWRIGHT_SKIP_BROWSER_GC=1` keeps the installer from removing other revisions used by other projects. Re-run the download after a Patchright upgrade.

API checked against [Scrapling 0.5.1](https://github.com/D4Vinci/Scrapling/tree/v0.5.1), its installed source and [current stealth documentation](https://scrapling.readthedocs.io/en/latest/fetching/stealthy/). The integration uses the documented `StealthySession` context manager, the engine behind `StealthyFetcher.fetch`, with `solve_cloudflare=True`. It takes the returned `Response.body` rendered HTML bytes, HTTP status and final URL. It does not use Scrapling's text extraction or adopt its success as a completeness verdict.

## Dispatch and verdict contract

1. Static HTTP fetch and existing extraction/verification.
2. Existing ordinary renderer when the ladder calls for it.
3. Optional stealth session only if an unresolved bot challenge remains.
4. Existing stored-profile/Gaddi authentication retry, if eligible.

Bot challenges are identified from the existing block detector's challenge evidence or the CDN challenge header. A bare HTTP 403, content gap, consent wall, pagination or login/paywall does not activate tier 3. A successful tier 2 stops escalation. Explicit authenticated reads go directly to the existing authenticated path, not through an anonymous stealth browser.

The stealth HTML passes through the same Trafilatura extraction, block detection, completeness verifier, outline and token budgeting. Provenance identifies successful selected captures as tier 3, `scrapling-stealth+trafilatura`. A repeated challenge or a failed/limited stealth attempt leaves the earlier evidence available for fallback. In particular, a cleared challenge can still return `incomplete` or `unknown`; it is never promoted to `complete` just because the browser loaded it.

## Resource ownership and limits

- One temporary, anonymous Chromium profile and one session/page per attempt. No system Chrome channel, CDP connection, user cookies, account credentials, proxy or paid solver is configured.
- Navigation/operation timeout: 30 seconds. Whole-worker wall-clock deadline: 70 seconds, then bounded process cleanup (normally at most about one additional second). Scrapling's challenge-solving waits can exceed individual navigation timeouts, so a separate parent watchdog is necessary.
- Default memory ceiling: 2,048 MiB summed resident memory (RSS) for the Python worker, browser driver, Chromium and descendants. psutil samples every 100 ms and terminates the process tree when the ceiling is crossed. This is not an OS allocation limit: short overshoot is possible, shared pages can be counted more than once, and simultaneous reads have separate ceilings.
- Captures above 8 MiB UTF-8 HTML, or 16 MiB serialized metadata, fail rather than being silently truncated. Such a failure cannot manufacture a complete verdict.
- The session context manager closes the browser on ordinary success/errors. The supervisor tracks detached descendants as well as the worker, terminates survivors in `finally`, escalates to kill, reaps the worker and removes the temporary profile. Unit tests exercise detached child cleanup on success, malformed output, worker errors, timeout and memory failure without launching a browser.
- A killed parent process or machine crash is outside Python's `finally` guarantee. The watchdog is per attempt, not a machine-wide memory reservation.

The extra adds Scrapling and psutil only when installed; the normal reader never imports their engines on an ordinary page. It brings additional browser/fetcher dependencies and downloads, not an always-running service. Scrapling may upgrade shared Python fetching/parsing dependencies to satisfy its own minimum versions. License obligations are in [dependencies](dependencies.md).

## Reproduce the live benchmark

Use public URLs you are authorized to access:

```sh
python bench/stealth.py --urls-file urls.txt
python bench/stealth.py --json --urls-file urls.txt > results.json
python bench/stealth.py --without-stealth --urls-file urls.txt
```

Or pass URL arguments directly. A URL file has one URL per line, with blank lines and `#` comments ignored. The script uses the anonymous generic ladder, never Gaddi or a saved login. It records every attempted tier plus the selected tier, verdict, content length and elapsed time. A selected tier is not necessarily a successful read: repeated blocks deliberately retain the earlier tier's evidence. JSON includes attempt failures and errors.

### agent-1 observation, 2026-11-16

Linux datacenter connection, Python 3.13.18, Scrapling 0.5.1, psutil 7.2.2, Patchright 1.64.4, Python Playwright 1.65.2, Node Playwright 1.65.1. Both ordinary and stealth Chromium downloads were installed. The ordinary renderer was configured through `OMNIREAD_PLAYWRIGHT_ROOT`.

Command:

```sh
OMNIREAD_PLAYWRIGHT_ROOT=<node-playwright-directory> python bench/stealth.py --json \
  https://www.scrapingcourse.com/antibot-challenge \
  https://nopecha.com/demo/cloudflare \
  https://www.g2.com/products/github/reviews \
  https://stackoverflow.com/questions/tagged/python
```

| Public URL | Tier 1 / tier 2 | Tier 3 outcome | Selected tier | Verdict | Content chars | Total seconds |
|---|---|---|---|---|---:|---:|
| https://www.scrapingcourse.com/antibot-challenge | Block / block | 70-second deadline | 1, original evidence | unknown | 0 | 119.88 |
| https://nopecha.com/demo/cloudflare | Block / block | 70-second deadline | 1, original evidence | unknown | 0 | 133.72 |
| https://www.g2.com/products/github/reviews | Block / block | Still blocked | 1, original evidence | unknown | 43 | 16.79 |
| https://stackoverflow.com/questions/tagged/python | Block / block | Content recovered | 3 | incomplete, later pages missing | 8,111 | 15.06 |

The 43 characters on G2 are block-page text, not a successful article read. Total times include earlier tiers, not just stealth. One of four challenge-protected URLs yielded real content through stealth; none produced a complete verdict. A separate direct stealth smoke read of `https://example.com` returned HTTP 200, a 1,989-character HTML capture and no block signal, validating browser setup and response conversion.

**These datacenter results do not predict the owner's home connection.** Cloudflare decisions depend on IP reputation, browser fingerprint and timing. The decisive benchmark remains a repeat on the owner's Mac, with both browser tiers installed. This evidence supports adding an honest recovery attempt, not a guarantee of Turnstile bypass or a broad success-rate claim.

### Home-connection observation (macOS), 2026-11-23

macOS on a residential connection, Python 3.13.5, Scrapling 0.5.1, Patchright's Chromium. Same four URLs, `python bench/stealth.py --urls-file urls.txt`.

| Public URL | Tier 1 / tier 2 | Tier 3 outcome | Selected tier | Verdict | Content chars | Total seconds |
|---|---|---|---|---|---:|---:|
| https://www.scrapingcourse.com/antibot-challenge | Block / block | Passed the challenge ("You bypassed the Antibot challenge!") | 3 | unknown (page too small to certify) | 72 | 72.51 |
| https://nopecha.com/demo/cloudflare | Block / block | Retrieval failed | 1, original evidence | unknown | 0 | 123.71 |
| https://www.g2.com/products/github/reviews | Block / block | Still blocked | 1, original evidence | unknown | 43 | 12.40 |
| https://stackoverflow.com/questions/tagged/python | Block / block | Recovered the first page | 3 | incomplete (later pages missing) | 8,101 | 11.15 |

From a home connection the tier recovers two of the four challenge pages, against one from a datacenter. It does not defeat every challenge, so the authenticated browser fallback stays.

### Automated verification

Baseline before changes: 324 passed. The text-mode regression was observed failing before the CLI fix. Final verification: 356 passed with the stealth extra; 351 passed and five psutil-dependent lifecycle tests skipped in a separate environment without Scrapling, Patchright or psutil. Both runs used `python -m pytest -q`. The implementation adds offline fixture/verdict/dispatch tests, real subprocess lifecycle tests (no browser or network), and text-mode budget/full tests. The existing optional PySocks warning appears in both environments.

`ruff check --select E9,F63,F7,F82 omniread tests scripts bench` and `git diff --check` passed. `python -m build` produced the source archive and wheel; inspection confirmed both stealth modules are present and Scrapling/psutil requirements are conditional on the `stealth` extra. The benchmark script is included in the source archive. No worker/browser processes or temporary profiles remained after verification.

Next acceptance check: repeat the four-URL benchmark on the owner's Mac with both browser tiers installed. That is the remaining environment-specific evidence gap; no universal Cloudflare bypass claim is made.
