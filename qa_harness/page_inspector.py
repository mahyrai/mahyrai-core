"""Read-only live page DOM & cookie/redirect inspector for Mahyra QA Phase 1."""
from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import socket
import sys
from typing import Any, Optional
from urllib.parse import urlparse

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".ts.net")


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return False


def validate_public_url(url: str) -> Optional[str]:
    """Return an error string if URL is invalid or points to local/private/Tailscale targets (SSRF guard)."""
    raw = (url or "").strip()
    if not raw:
        return "URL is required."
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return f"Only http/https URLs are allowed (got scheme '{parsed.scheme or 'none'}')."
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return "URL must include a hostname."
    if host == "localhost" or any(host.endswith(suf) for suf in _BLOCKED_HOST_SUFFIXES):
        return f"Blocked private/local host: {host}"
    try:
        # Direct IP literal check first
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            return f"Blocked private/reserved IP address: {host}"
        return None
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return f"Could not resolve hostname '{host}': {exc}"
    if not infos:
        return f"Could not resolve hostname '{host}'."
    for info in infos:
        addr = info[4][0]
        if _is_forbidden_ip(addr):
            return f"Blocked host '{host}' resolving to private/internal address."
    return None


def _visible_dialogs(page) -> list[dict[str, str]]:
    try:
        return page.evaluate(
            """() => Array.from(document.querySelectorAll("[role='dialog'], #ccc-module, #onetrust-banner-sdk, #CybotCookiebotDialog"))
                .filter(el => {
                    const s = window.getComputedStyle(el);
                    return s.display !== 'none' && s.visibility !== 'hidden' && el.getBoundingClientRect().width > 0;
                })
                .slice(0, 5)
                .map(el => ({
                    id: el.id || '',
                    aria_label: el.getAttribute('aria-label') || '',
                    text: (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 120)
                }))"""
        )
    except Exception:
        return []


def inspect_page_live(url: str, timeout_ms: int = 20000) -> dict[str, Any]:
    """Open public URL in headless Playwright, auto-dismiss cookie popups, and summarize real DOM."""
    err = validate_public_url(url)
    if err:
        return {"ok": False, "error": err}

    os.environ["MAHYRAI_EVIDENCE_VIDEO"] = "0"
    from playwright.sync_api import sync_playwright
    from tests.web_helpers import dismiss_web_obstacles, launch_web_browser

    with contextlib.redirect_stdout(sys.stderr), sync_playwright() as p:
        browser = launch_web_browser(p, headless=True, slow_mo=0)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("load", timeout=5000)
            except Exception:
                pass
            page.wait_for_timeout(1200)

            final_url = page.url
            # Re-validate final URL after redirects against SSRF
            redir_err = validate_public_url(final_url)
            if redir_err:
                return {"ok": False, "error": f"Redirect target blocked: {redir_err}"}

            obstacles_before = _visible_dialogs(page)
            dismissed = dismiss_web_obstacles(page)
            page.wait_for_timeout(500)
            if dismissed == 0:
                dismissed += dismiss_web_obstacles(page)
            obstacles_remaining = _visible_dialogs(page)

            dom = page.evaluate(
                """() => {
                    const isVis = el => {
                        const s = window.getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
                    };
                    const clean = s => String(s || '').replace(/\\s+/g, ' ').trim();
                    const headings = Array.from(document.querySelectorAll('h1, h2'))
                        .filter(isVis)
                        .map(el => clean(el.innerText).slice(0, 100))
                        .filter(Boolean)
                        .slice(0, 10);
                    const inputs = Array.from(document.querySelectorAll('input, textarea, select'))
                        .filter(el => el.type !== 'hidden' && isVis(el))
                        .slice(0, 25)
                        .map(el => ({
                            tag: el.tagName.toLowerCase(),
                            type: el.getAttribute('type') || '',
                            id: el.id || '',
                            name: el.getAttribute('name') || '',
                            placeholder: el.getAttribute('placeholder') || '',
                            aria_label: el.getAttribute('aria-label') || ''
                        }));
                    const buttons = Array.from(document.querySelectorAll("button, input[type='submit'], input[type='button'], [role='button']"))
                        .filter(isVis)
                        .map(el => ({
                            tag: el.tagName.toLowerCase(),
                            id: el.id || '',
                            text: clean(el.innerText || el.value || el.getAttribute('aria-label')).slice(0, 70)
                        }))
                        .filter(b => b.text || b.id)
                        .slice(0, 25);
                    const seenHref = new Set();
                    const links = [];
                    for (const el of document.querySelectorAll('a[href]')) {
                        if (!isVis(el)) continue;
                        const text = clean(el.innerText || el.getAttribute('aria-label')).slice(0, 60);
                        const href = el.getAttribute('href') || '';
                        if (!text || !href || href.startsWith('#') || href.startsWith('javascript:')) continue;
                        const key = text + '|' + href;
                        if (seenHref.has(key)) continue;
                        seenHref.add(key);
                        links.push({text, href: href.slice(0, 120)});
                        if (links.length >= 25) break;
                    }
                    return {headings, inputs, buttons, links};
                }"""
            )
            return {
                "ok": True,
                "requested_url": url,
                "final_url": final_url,
                "redirected": final_url.rstrip("/") != url.rstrip("/"),
                "status": resp.status if resp else None,
                "title": page.title(),
                "obstacles_before": obstacles_before,
                "dismissed_obstacles": dismissed,
                "obstacles_remaining": obstacles_remaining,
                **dom,
            }
        finally:
            try:
                ctx.close()
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "Usage: python -m qa_harness.page_inspector <url>"}))
        sys.exit(2)
    res = inspect_page_live(sys.argv[1])
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if not res.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
