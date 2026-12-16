"""Public page accessibility, lab metrics and simulated Telegram sign-in."""

import json
from pathlib import Path
import subprocess

from playwright.sync_api import Page, expect

WEB = "http://127.0.0.1:3000"
ROUTES = ("/", "/equipment", "/equipment/xray", "/assistant", "/sign-in")


def audit(page: Page, source: str) -> list:
    page.evaluate("""async () => {
        await document.fonts.ready;
        window.scrollTo({top: 0, behavior: 'instant'});
        await Promise.allSettled(document.getAnimations().filter(a =>
            a instanceof CSSTransition).map(a => a.finished));
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }""")
    if not page.evaluate("Boolean(window.axe)"):
        page.add_script_tag(content=source)
    return page.evaluate("""async () => {
        const results = await axe.run(document, {runOnly: {type: 'tag',
            values: ['wcag2a','wcag2aa','wcag21a','wcag21aa']}});
        return results.violations.map(v => ({
            rule: v.id, nodes: v.nodes.map(n => [n.target, n.failureSummary])
        }));
    }""")


def check_session(page: Page, source: str) -> list:
    identity = {"user_id": 42, "first_name": "مهدی", "expires_at": 4102444800}
    signed_in = False
    bodies = []

    def respond(route):
        nonlocal signed_in
        path = route.request.url.split("/api/v1/")[1].split("?")[0]
        if path == "auth/me":
            return route.fulfill(status=200 if signed_in else 401, json=identity if signed_in else {})
        if path == "auth/telegram/link/start":
            return route.fulfill(json={"request_id": "x" * 42, "deep_link": "#mock", "expires_at": 4102444800})
        if path == "auth/telegram/link/status":
            return route.fulfill(json={"status": "linked"})
        if path == "auth/telegram/link/complete":
            signed_in = True
            return route.fulfill(json=identity)
        if path == "auth/logout":
            signed_in = False
            return route.fulfill(json={"ok": True})
        if path == "ai/quota":
            return route.fulfill(json={"daily_limit": 5, "remaining": 5 - len(bodies)})
        if path == "ai/ask":
            bodies.append(route.request.post_data_json)
            return route.fulfill(json={"answer": "پاسخ نمونه"})
        return route.continue_()

    page.route("**/api/v1/**", respond)
    page.add_init_script("""Object.defineProperty(navigator,'clipboard',{value:{
        writeText: async value => { window.copiedText = value; }
    }})""")
    page.goto(WEB + "/equipment/xray")
    page.locator(".detail-title a").click()
    expect(page.locator(".header-account a")).to_have_attribute("href", "/sign-in?equipment_id=xray")
    page.locator(".auth-required a").click()
    page.get_by_role("button", name="ساخت لینک اتصال").click()
    expect(page).to_have_url(WEB + "/assistant?equipment_id=xray", timeout=15000)
    expect(page.locator(".equipment-context bdi")).to_have_text("xray")
    field = page.locator("#assistant-input")
    for question in ("اول", "دوم"):
        field.fill(question)
        page.locator(".chat-composer button").click()
        expect(page.locator(".from-user")).to_have_count(1)
        if question == "اول":
            page.get_by_role("button", name="کپی پاسخ").click()
            expect(page.get_by_text("کپی شد", exact=True)).to_be_visible()
            assert page.evaluate("window.copiedText") == "پاسخ نمونه"
            issues = audit(page, source)
            page.get_by_role("button", name="گفتگوی جدید").click()
            expect(field).to_be_focused()
            expect(page.locator(".from-user")).to_have_count(0)
            expect(page).to_have_url(WEB + "/assistant")
    assert bodies == [
        {"equipment_id": "xray", "messages": [{"role": "user", "content": "اول"}]},
        {"messages": [{"role": "user", "content": "دوم"}]},
    ]
    page.locator(".account-trigger").click()
    page.get_by_role("button", name="خروج از حساب").click()
    expect(page.locator(".auth-required")).to_be_visible()
    assert not signed_in
    return issues


def acceptance(page: Page, output: Path, mode: str = "dev") -> None:
    libs = json.loads(subprocess.check_output(
        ["node", "scripts/browser-libs.mjs"], cwd=Path(__file__).resolve().parents[1] / "web",
    ))
    results = {}
    page.add_init_script(libs["vitals"] + """
    window.lab = {};
    for (const name of ['LCP','CLS','INP']) {
      webVitals['on'+name](m => { window.lab[name] = m.value; }, {reportAllChanges:true});
    }""")
    titles = set()
    for path in ROUTES:
        response = page.goto(WEB + path, wait_until="load")
        assert response and response.ok and "<title>" in response.text(), path
        expect(page.locator(".header-account a")).to_be_visible(timeout=15000)
        expect(page.locator("main h1")).to_have_count(1)
        expect(page.locator("html")).to_have_attribute("lang", "fa")
        assert page.title() and page.title() not in titles, path
        titles.add(page.title())
        assert page.locator('meta[name=description]').first.get_attribute("content"), path
        page.keyboard.press("Tab")
        expect(page.locator(".skip-link")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#main-content")).to_be_focused()
        if path == "/equipment":
            expect(page.locator(".equipment-card h3").first).to_be_visible()
        light = audit(page, libs["axe"])
        toggle = page.locator(".theme-toggle")
        toggle.click()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        if path == "/equipment":
            page.wait_for_function("""() => [...document.querySelectorAll('.equipment-card h3')]
                .every(h => getComputedStyle(h).color === getComputedStyle(document.body).color)""")
        dark = audit(page, libs["axe"])
        toggle.click()
        results[path] = {"light": light, "dark": dark, "lab": page.evaluate("window.lab")}
    results["signed_in"] = {"light": check_session(page, libs["axe"])}
    (output / "acceptance.json").write_text(json.dumps({"mode": mode, "pages": results}, indent=2))
    failures = [(p, k, v) for p, r in results.items() for k, v in r.items() if k != "lab" and v]
    print(f"acceptance: pages={len(results)} axe_failures={len(failures)} mode={mode}")
    assert not failures, failures
