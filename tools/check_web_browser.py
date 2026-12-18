"""Capture public-page baselines against the real local API; no credentials."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import Page, expect, sync_playwright

from web_acceptance import acceptance, admin_acceptance

ROOT = Path(__file__).resolve().parents[1]
API = f"http://127.0.0.1:{os.getenv('WEB_API_PORT', '8000')}"
WEB = f"http://127.0.0.1:{os.getenv('WEB_PORT', '3000')}"
PAGES = ("/", "/equipment", "/assistant", "/sign-in")


def wait_ready(url: str, process: subprocess.Popen, timeout: int = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"service exited: {url}")
        try:
            with urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (URLError, OSError):
            time.sleep(1)
    raise RuntimeError(f"service not ready: {url}")


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def check_theme(page: Page, route: str, theme: str) -> None:
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    ink = "rgb(237, 243, 248)" if theme == "dark" else "rgb(23, 33, 45)"
    selectors = (".home-intro h1", ".home-path h2") if route == "/" else (
        ".equipment-page h1", ".results-heading h2", ".library-resources summary",
    )
    for selector in selectors:
        expect(page.locator(selector).first).to_have_css("color", ink)


def check_mobile_nav(page: Page) -> None:
    toggle = page.locator(".mobile-menu-toggle")
    nav = page.locator("#main-nav")
    for selector in (".mobile-menu-toggle", ".theme-toggle"):
        box = page.locator(selector).bounding_box()
        assert box and min(box["width"], box["height"]) >= 44, selector
    toggle.focus()
    page.keyboard.press("Enter")
    expect(nav.locator("a").first).to_be_focused()
    page.keyboard.press("Escape")
    expect(nav).to_be_hidden()
    expect(toggle).to_be_focused()
    toggle.click()
    expect(nav).to_be_visible()
    page.set_viewport_size({"width": 768, "height": 900})
    expect(toggle).to_be_hidden()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(nav).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(nav).to_be_hidden()


def check_assistant(page: Page) -> None:
    me = "**/api/v1/auth/me"
    quota = "**/api/v1/ai/quota"
    ask = "**/api/v1/ai/ask"
    identity = {"user_id": 42, "first_name": "مهدی", "expires_at": 4102444800}
    page.route(me, lambda route: route.fulfill(json=identity))
    page.route(quota, lambda route: route.fulfill(json={"daily_limit": 5, "remaining": 4}))
    attempts = []
    delayed = []

    def respond(route):
        attempts.append(route.request.post_data_json)
        if len(attempts) == 2:
            route.abort()
        elif len(attempts) == 4:
            delayed.append(route)
        elif len(attempts) == 5:
            route.fulfill(status=401, json={"detail": "expired"})
        else:
            route.fulfill(json={"answer": "پاسخ آزمایشی", "model": "fake"})

    page.route(ask, respond)
    page.goto(WEB + "/assistant?equipment_id=xray", wait_until="domcontentloaded")
    expect(page.locator(".chat-quota")).to_contain_text("۴ از ۵", timeout=15000)
    field = page.locator("#assistant-input")
    send = page.locator(".chat-composer button")
    field.fill("یک")
    send.click()
    expect(page.locator(".from-user")).to_have_count(1)
    assert attempts[0] == {"equipment_id": "xray", "messages": [{"role": "user", "content": "یک"}]}
    page.get_by_role("button", name="حذف زمینه تجهیز").click()
    field.fill("دو")
    send.click()
    expect(page.locator(".chat-error")).to_contain_text("ارتباط قطع شد")
    expect(field).to_have_value("دو")
    page.locator(".chat-error button").click()
    expect(page.locator(".from-user")).to_have_count(2)
    assert attempts[1] == attempts[2] == {"messages": [
        {"role": "user", "content": "یک"},
        {"role": "assistant", "content": "پاسخ آزمایشی"},
        {"role": "user", "content": "دو"},
    ]}
    field.fill("سه")
    with page.expect_request(ask):
        send.click()
    page.get_by_role("button", name="توقف", exact=True).click()
    expect(page.locator(".chat-error")).to_contain_text("متوقف شد")
    delayed[0].fulfill(json={"answer": "پاسخ دیررس", "model": "fake"})
    expect(field).to_be_enabled()
    expect(field).to_have_value("سه")
    assert len(attempts) == 4
    expect(page.locator(".from-user")).to_have_count(2)
    page.locator(".chat-error button").click()
    expect(page.locator(".auth-required")).to_contain_text("نشست شما پایان یافته")
    expect(page.locator(".chat-messages")).to_have_count(0)
    assert len(attempts) == 5 and attempts[3] == attempts[4]
    for pattern in (me, quota, ask):
        page.unroute(pattern)


def check_catalog(page: Page, output: Path, engine: str) -> None:
    page.goto(WEB + "/equipment", wait_until="domcontentloaded")
    expect(page.locator(".header-account a")).to_be_visible(timeout=15000)
    cards = page.locator(".equipment-card")
    expect(cards.first).to_have_attribute("href", "/equipment/xray")
    page.get_by_role("button", name="بعدی", exact=True).click()
    expect(page.locator(".pagination")).to_contain_text("صفحه ۲")
    expect(cards.first).to_have_attribute("href", re.compile(r".+\?page=2$"))
    page.get_by_role("button", name="قبلی", exact=True).click()
    expect(cards.first).to_have_attribute("href", "/equipment/xray")

    category = page.locator("#equipment-category")
    page.locator(".category-strip button").first.click()
    expect(category).to_have_value("imaging_devices")
    page.locator(".category-strip button").first.click()
    expect(category).to_have_value("")
    category.select_option("imaging_devices")
    expect(cards).to_have_count(7)
    search = page.get_by_role("searchbox", name="جست‌وجوی تجهیزات")
    search.fill("ct scann")
    expect(page.locator("#device-options a").first).to_have_attribute("href", re.compile("/equipment/ct_scan.*"))
    search.press("ArrowDown")
    expect(search).to_have_attribute("aria-activedescendant", "match-0")
    search.press("Escape")
    expect(page.locator("#device-options")).to_have_count(0)
    search.fill("سِي تي اسك")
    search.press("Enter")
    ct = page.locator('a.equipment-card[href^="/equipment/ct_scan?q="]')
    expect(ct).to_be_visible()
    search.fill("zzz-no-such-equipment")
    search.press("Enter")
    expect(page.get_by_text("موردی پیدا نشد", exact=True)).to_be_visible()

    pending = []
    page.route("**/api/v1/equipment?*", lambda route: pending.append(route), times=1)
    search.fill("ct scann")
    with page.expect_request("**/api/v1/equipment?*"):
        search.press("Enter")
    expect(page.locator(".skeleton-card").first).to_be_visible()
    assert pending
    pending[0].fulfill(status=503, json={"detail": "unavailable"})
    page.get_by_role("button", name="تلاش دوباره").click()
    expect(cards).to_have_count(1)
    expect(ct).to_be_visible()
    listing = page.url

    ct.click()
    expect(page.locator(".detail-title h1")).to_be_visible(timeout=20000)
    # The card and detail share one image URL. Finish the card navigation before
    # injecting the failure into a new document, outside the SPA image cache.
    page.wait_for_function("document.querySelector('.detail-image img')?.naturalWidth > 0")
    image_route = "**/api/v1/equipment/ct_scan/image"
    page.route(image_route, lambda r: r.fulfill(status=503))
    with page.expect_response(lambda r: r.url.endswith("/ct_scan/image") and r.status == 503):
        page.reload(wait_until="domcontentloaded")
    expect(page.locator(".detail-image-empty")).to_contain_text("بارگذاری تصویر ممکن نشد")
    page.unroute(image_route)
    page.locator(".detail-image-empty button").click()
    page.wait_for_function("document.querySelector('.detail-image img')?.naturalWidth > 0")
    page.locator("button.detail-image").click()
    viewer = page.locator(".image-viewer")
    expect(viewer).to_be_visible()
    viewer.get_by_role("button", name="بزرگ‌تر").click()
    expect(viewer.locator("img")).to_have_attribute("style", re.compile("150%"))
    viewer.get_by_role("button", name="بستن").click()
    expect(viewer).not_to_be_visible()
    expect(page.locator(".more-devices .equipment-card").first).to_be_visible()
    expect(page.locator('.more-devices a[href^="/equipment/ct_scan"]')).to_have_count(0)
    page.screenshot(path=str(output / f"{engine}-390-reading.png"), full_page=True)
    bookmark = page.locator(".library-bar .keep-device")
    expect(bookmark).to_have_attribute("aria-pressed", "false")
    bookmark.click()
    expect(bookmark).to_have_attribute("aria-pressed", "true")
    sections = page.locator("article.detail-field")
    if sections.count() > 1:
        shortcuts = page.get_by_role("navigation", name="دسترسی سریع به بخش‌های دستگاه").get_by_role("link")
        expect(shortcuts).to_have_count(sections.count())
        shortcuts.last.click()
        expect(sections.last).to_be_in_viewport()
    expect(page.locator('.detail-title a')).to_have_attribute("href", "/assistant?equipment_id=ct_scan")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator('.breadcrumbs a[href^="/equipment"]').click()
    expect(page).to_have_url(listing)
    expect(search).to_have_value("ct scann")
    expect(category).to_have_value("imaging_devices")
    expect(cards).to_have_count(1)
    page.reload(wait_until="domcontentloaded")
    expect(ct).to_be_visible()
    page.wait_for_function("document.querySelector('.device-photo img')?.naturalWidth > 0")
    sheet = page.locator(".library-sheet")
    for title in ("علاقه‌مندی‌ها", "اخیر"):
        page.locator(".library-bar").get_by_role("button", name=title, exact=True).click()
        expect(sheet.locator('a[href^="/equipment/ct_scan"]')).to_be_visible()
        if title == "علاقه‌مندی‌ها":
            sheet.locator(".keep-device").click()
        else:
            sheet.get_by_role("button", name="پاک کردن بازدیدها").click()
        expect(sheet.locator(".shelf-item")).to_have_count(0)
        sheet.get_by_role("button", name="بستن").click()
    page.locator(".filter-reset").click()
    expect(cards.first).to_have_attribute("href", "/equipment/xray")
    expect(category).to_have_value("")
    expect(search).to_have_value("")


def snapshot(page: Page, output: Path, engine: str, width: int, route: str, variant: str = "") -> dict:
    expect(page.locator('.header-account a[href="/sign-in"]')).to_be_visible(timeout=15000)
    root = page.locator("html")
    expect(root).to_have_attribute("data-theme", variant or re.compile("^(light|dark)$"))
    theme = root.get_attribute("data-theme")
    name = f"{engine}-{width}-{route.strip('/') or 'home'}"
    filename = f"{name}-{variant}.png" if variant else f"{name}.png"
    if route == "/equipment":
        expect(page.locator(".skeleton-card")).to_have_count(0)
        expect(page.locator(".equipment-card-id").first).to_have_text("X-ray", timeout=15000)
    if variant:
        check_theme(page, route, variant)
    page.evaluate("document.fonts.ready")
    page.screenshot(path=str(output / filename), full_page=True, animations="disabled", caret="initial")
    if route == "/equipment":
        assert page.locator(".equipment-card-id").first.is_visible(), filename
    overflow = page.evaluate("Math.max(0, document.documentElement.scrollWidth - innerWidth)")
    return {"engine": engine, "width": width, "route": route, "theme": theme,
            "file": filename, "overflow_px": overflow}


def capture(output: Path) -> None:
    records = []
    with sync_playwright() as playwright:
        for engine, widths in (
            ("chromium", (360, 390, 768, 1440)),
            ("webkit", (390, 1440)),
        ):
            browser = getattr(playwright, engine).launch()
            try:
                for width in widths:
                    page = browser.new_page(
                        viewport={"width": width, "height": 900 if width >= 768 else 844},
                        locale="fa-IR", reduced_motion="reduce", device_scale_factor=2,
                    )
                    page.route("**/api/v1/bookmarks", lambda route: route.fulfill(
                        json={"account": 42, "items": [{"id": "xray", "label": "رادیوگرافی"}]},
                    ))
                    errors = []
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    try:
                        for route in PAGES:
                            response = page.goto(WEB + route, wait_until="domcontentloaded")
                            assert response and response.ok, f"{engine} {width} {route}: navigation failed"
                            expect(page.locator("main h1")).to_be_visible(timeout=15000)
                            assert page.locator("html").get_attribute("dir") == "rtl"
                            if route == "/":
                                expect(page.locator("main h1")).to_have_text("دسترسی آسان به دنیای مهندسی پزشکی")
                                expect(page.locator('main img[src="/brand-symbol.svg"]')).to_have_count(1)
                                expect(page.locator('header img[src="/brand-symbol.svg"]')).to_have_count(0)
                                expect(page.locator(".home-access-note")).to_have_count(0)
                                expect(page.locator(".header-location")).to_have_text("خانه")
                                expect(page.get_by_role("link", name="ورود با تلگرام").first).to_be_visible()
                                expect(page.locator(".header-account")).to_be_visible()
                                expect(page.locator("footer a")).to_have_count(0)
                                assert page.locator(".brand-emblem img").evaluate(
                                    "(img) => getComputedStyle(img).animationName"
                                ) == "none"
                            if route == "/equipment":
                                expect(page.locator('main a[href^="/equipment/"]').first).to_be_visible(timeout=15000)
                                expect(page.locator("#equipment-category")).to_be_visible()
                                expect(page.locator('[data-device-icon="xray"]')).to_be_visible()
                                expect(page.locator('.equipment-card-id').first).to_have_text("X-ray")
                                expect(page.locator('[data-device-icon="fallback"]')).to_have_count(0)
                            if route == "/assistant":
                                expect(page.get_by_role("heading", name="برای استفاده از دستیار وارد شوید")).to_be_visible(timeout=15000)
                            records.append(snapshot(page, output, engine, width, route))
                        if engine == "chromium" and width == 390:
                            page.goto(WEB, wait_until="domcontentloaded")
                            page.locator('main a[href="/equipment"]').click()
                            expect(page).to_have_url(WEB + "/equipment")
                            expect(page.locator('main a[href^="/equipment/"]').first).to_be_visible()
                            page.goto(WEB, wait_until="domcontentloaded")
                            page.locator('main a[href="/assistant"]').click()
                            expect(page).to_have_url(WEB + "/assistant")
                        if width in (390, 1440):
                            page.goto(WEB, wait_until="domcontentloaded")
                            expect(page.locator("main h1")).to_be_visible()
                            expect(page.locator("html")).to_have_attribute("data-theme", re.compile("^(light|dark)$"))
                            for theme in ("light", "dark"):
                                if page.locator("html").get_attribute("data-theme") != theme:
                                    page.get_by_role("button", name="تغییر حالت نمایش").click()
                                expect(page.locator("html")).to_have_attribute("data-theme", theme)
                                records.append(snapshot(page, output, engine, width, "/", theme))
                                if theme == "dark":
                                    page.reload(wait_until="domcontentloaded")
                                    check_theme(page, "/", theme)
                                if width == 390:
                                    location = page.locator(".header-location").bounding_box()
                                    account = page.locator(".header-account").bounding_box()
                                    assert location and account and location["x"] > account["x"]
                            if width == 390:
                                for theme in ("dark", "light"):
                                    page.goto(WEB + "/equipment", wait_until="domcontentloaded")
                                    expect(page.locator(".equipment-card").first).to_be_visible()
                                    expect(page.locator("html")).to_have_attribute("data-theme", re.compile("^(light|dark)$"))
                                    if page.locator("html").get_attribute("data-theme") != theme:
                                        page.get_by_role("button", name="تغییر حالت نمایش").click()
                                    expect(page.locator("html")).to_have_attribute("data-theme", theme)
                                    records.append(snapshot(page, output, engine, width, "/equipment", theme))
                                    if theme == "dark":
                                        page.reload(wait_until="domcontentloaded")
                                        check_theme(page, "/equipment", theme)
                                check_mobile_nav(page)
                                check_catalog(page, output, engine)
                                check_assistant(page)
                        if engine == "chromium" and width == 390:
                            page.emulate_media(reduced_motion="no-preference")
                            page.goto(WEB, wait_until="domcontentloaded")
                            expect(page.locator(".brand-emblem img")).to_be_visible()
                            assert page.locator(".brand-emblem img").evaluate(
                                "(img) => getComputedStyle(img).animationName"
                            ) == "brand-float"
                            page.emulate_media(reduced_motion="reduce")
                            assert page.locator(".brand-emblem img").evaluate(
                                "(img) => getComputedStyle(img).animationName"
                            ) == "none"
                        if width == 390:
                            # Mock identity only; API signature/replay checks are covered by pytest.
                            page.route("**/api/v1/auth/me", lambda route: route.fulfill(
                                json={"user_id": 42, "first_name": "مهدی", "last_name": "آزمایشی",
                                      "username": "demo_user", "expires_at": 4102444800},
                            ))
                            page.goto(WEB, wait_until="domcontentloaded")
                            account = page.get_by_role("button", name="حساب کاربری: مهدی")
                            expect(account).to_be_visible()
                            expect(page.get_by_role("link", name="ورود با تلگرام")).to_have_count(0)
                            expect(page.locator("#account-panel")).to_be_hidden()
                            account.click()
                            expect(page.get_by_role("button", name="خروج از حساب")).to_be_visible()
                            page.keyboard.press("Escape")
                            expect(page.locator("#account-panel")).to_be_hidden()
                            expect(account).to_be_focused()
                            page.get_by_role("button", name="باز کردن منو").click()
                            expect(page.locator("#main-nav")).to_be_visible()
                            page.locator('#main-nav a[href="/equipment"]').click()
                            expect(page).to_have_url(WEB + "/equipment")
                            expect(page.locator(".header-location")).to_have_text("کتابخانه")
                            expect(page.locator("#main-nav")).to_be_hidden()
                            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                            expect(page.locator(".device-tile .keep-device").first).to_have_attribute(
                                "aria-pressed", "true"
                            )
                            page.unroute("**/api/v1/auth/me")
                        assert not errors, f"{engine} {width}: browser errors: {errors}"
                    finally:
                        page.close()
                if engine == "chromium":
                    audit_page = browser.new_page(
                        viewport={"width": 390, "height": 844}, locale="fa-IR", reduced_motion="reduce",
                    )
                    audit_errors = []
                    audit_page.on("pageerror", lambda exc: audit_errors.append(type(exc).__name__))
                    acceptance(audit_page, output)
                    assert not audit_errors, audit_errors
                    admin_page = browser.new_page(
                        viewport={"width": 390, "height": 844}, locale="fa-IR", reduced_motion="reduce",
                    )
                    admin_errors = []
                    admin_page.on("pageerror", lambda exc: admin_errors.append(type(exc).__name__))
                    admin_acceptance(admin_page, output)
                    assert not admin_errors, admin_errors
                    admin_page.close()
                    audit_page.close()
            finally:
                browser.close()
    (output / "layout.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    failures = [r["file"] for r in records if r["overflow_px"] > 0]
    print(f"browser baseline: {len(records)} screenshots; overflow cases={len(failures)}")
    assert not failures, failures


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "WEB_EQUIPMENT_DB_PATH": str(ROOT / "medical_device.db"),
        "WEB_USERS_DB_PATH": str(output / "unused-users.db"),
        "WEB_TELEGRAM_BOT_USERNAME": "",
        "GEMINI_API_KEY": "",
        "GROQ_API_KEY": "",
        "OPENROUTER_API_KEY": "",
        "API_ORIGIN": API,
        "NEXT_TELEMETRY_DISABLED": "1",
    }
    processes = []
    with (output / "api.log").open("w") as api_log, (output / "web.log").open("w") as web_log:
        try:
            api = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "bme_web.app:app", "--host", "127.0.0.1", "--port", "8000"],
                cwd=ROOT, env=env, stdout=api_log, stderr=subprocess.STDOUT,
            )
            processes.append(api)
            wait_ready(API + "/api/v1/health/ready", api)
            web = subprocess.Popen(
                ["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", "3000"],
                cwd=ROOT / "web", env=env, stdout=web_log, stderr=subprocess.STDOUT,
            )
            processes.append(web)
            wait_ready(WEB, web)
            capture(output)
        finally:
            for process in reversed(processes):
                stop(process)


if __name__ == "__main__":
    main()
