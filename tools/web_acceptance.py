"""Public page accessibility, lab metrics and simulated Telegram sign-in."""

import json
import os
from pathlib import Path
import subprocess

from playwright.sync_api import Page, expect

WEB = f"http://127.0.0.1:{os.getenv('WEB_PORT', '3000')}"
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
        if path == "bookmarks":
            return route.fulfill(json={"account": 42, "items": []})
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
            expect(page).to_have_title("دستیار هوشمند مهندسی پزشکی | StudentsBME")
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

def admin_acceptance(page: Page, output: Path) -> None:
    from urllib.parse import urlparse

    from playwright.sync_api import expect

    libs = json.loads(
        subprocess.check_output(
            ["node", "scripts/browser-libs.mjs"],
            cwd=Path(__file__).resolve().parents[1] / "web",
        )
    )
    code = "TEST-0123456789abcdef"
    ticket_open = [True]
    needs_review = [True]
    registry = {"revision": 0, "providers": [], "models": []}
    greeting = dict(text="سلام", default_text="سلام", enabled=True, editable=True, revision="v1")
    equipment_text = ["متن قدیمی"]
    broadcast_jobs = []
    maintenance = dict(enabled=False, version=0, uploads=True, sections=[
        dict(key="calibration", label="کالیبراسیون", custom=False, revision=0, version=1, items=[])
    ])
    photo_url = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR4nGP8z4AdMOEQH6QSAM1BAQ/oQeJvAAAAAElFTkSuQmCC"
    photo = {"revision": "none", "image": None}
    events = [
        {
            "event_id": 1,
            "actor": 42,
            "action": "order_created",
            "created": 1786900000,
            "payload": {"mode": "simulation"},
            "idempotency_key": "customer-accept",
        }
    ]

    def item():
        actions = (
            ["record_test_payment", "cancel"]
            if len(events) == 1
            else ["verify_test_payment", "reject_test_payment", "cancel"]
        )
        status = "ثبت آزمایشی" if len(events) == 1 else "پرداخت ساختگی ثبت‌شده"
        return {
            "code": code,
            "buyer_id": 42,
            "plan": "GP01",
            "created": 1786900000,
            "quote_expires": 1786900600,
            "accepted": 1786900010,
            "snapshot": {
                "title": "GPT Plus · آزمون",
                "toman": 1246791,
                "rial": 12467910,
                "price": "4.20",
                "rate": 296855,
                "observed": 1786900000,
                "source": "sandbox",
            },
            "status": status,
            "available_actions": actions,
            "events": list(events),
        }

    def respond(route):
        path = urlparse(route.request.url).path.removeprefix("/api/v1/")
        method = route.request.method
        if path == "bookmarks":
            return route.fulfill(json={"account": 42, "items": []})
        if path == "auth/me":
            return route.fulfill(
                json={"user_id": 42, "first_name": "مدیر", "expires_at": 4102444800}
            )
        if path == "admin/broadcasts":
            if method == "GET":
                return route.fulfill(json=dict(enabled=True, jobs=broadcast_jobs))
            payload = route.request.post_data_json
            if payload["action"] == "preview":
                broadcast_jobs.append(dict(id=payload["job"], revision=0, total=2,
                                           state="draft", created=1786900000, counts={}))
                return route.fulfill(json=dict(job=payload["job"], total=2,
                                               caption=payload["caption"], image=None))
            job = broadcast_jobs[0]
            assert payload["job"] == job["id"] and payload["revision"] == job["revision"]
            assert payload["count"] == 2
            job["state"] = {"pause":"paused", "resume":"running", "confirm":"running",
                            "cancel":"cancelled"}[payload["action"]]
            job["revision"] += 1
            return route.fulfill(json={"ok": True})
        if path == "admin/operations":
            return route.fulfill(json=dict(
                sample=50, errors=0, p95=123, free_mib=3072, cpu=34, memory=55, bot=True,
                users_wal_kib=5, equipment_wal_kib=9,
                restore=dict(age=300, users=True, equipment=True),
            ))
        if path == "admin/overview":
            from urllib.parse import parse_qs

            days = int(parse_qs(urlparse(route.request.url).query)["days"][0])
            return route.fulfill(json=dict(users=42, banned=0, days=days, usage=[dict(feature="ai", count=days)]))
        if path == "admin/settings/greeting":
            return route.fulfill(json=greeting)
        if path == "admin/management" and method == "POST":
            body = route.request.post_data_json
            assert body == dict(action="welcome_text", revision="v1", text="سلام {name}")
            greeting.update(text=body["text"], revision="v2")
            return route.fulfill(json={"ok": True})
        if path == "admin/access":
            return route.fulfill(json={"owner": True})
        if path == "equipment/categories":
            return route.fulfill(json={"items": [{"id":"imaging_devices","label":"تصویربرداری"}]})
        if path == "admin/equipment/maintenance/media":
            return route.fulfill(json=dict(status="pending" if method=="POST" else "ready", kind="photo"))
        if path == "admin/equipment/maintenance":
            if method == "GET":
                return route.fulfill(json=maintenance)
            data = route.request.post_data_json
            section = maintenance["sections"][0]
            assert data["key"] == "calibration" and data["expected"] == section["revision"]
            if data["action"] == "media":
                assert len(data["upload"]) == 32
                section["items"].append(dict(id=2, kind="photo", text=data["text"]))
            else:
                assert data["action"] == "add"
                section["items"].append(dict(id=1, kind="text", text=data["text"]))
            section["revision"] += 1
            return route.fulfill(json={"applied": True, "audit": "pending"})
        if path == "admin/equipment/photo":
            if method == "GET":
                return route.fulfill(json=photo)
            assert route.request.headers["content-type"] == "image/png"
            assert "expected=none" in route.request.url
            normalized = {"revision":"e"*64, "image":photo_url}
            if "operation_id=" in route.request.url:
                assert "preview_hash=" + "e"*64 in route.request.url
                photo.update(normalized)
                return route.fulfill(json={"applied":True})
            return route.fulfill(json=normalized)
        if path == "equipment":
            return route.fulfill(json={"items":[{"id":"xray","label":"دستگاه نمونه"}],"total":1,"page":1})
        if path == "equipment/xray":
            return route.fulfill(json={"device_id":"xray","label":"دستگاه نمونه","fields":{"structure":equipment_text[0]}})
        if path == "admin/equipment/text" and method == "POST":
            payload = route.request.post_data_json
            assert payload["expected"] == equipment_text[0]
            equipment_text[0] = payload["text"]
            return route.fulfill(json={"applied": True,"audit":"pending"})
        if path == "admin/registry":
            if method == "POST":
                data = route.request.post_data_json
                assert data["revision"] == registry["revision"]
                if data["action"] == "provider":
                    registry["providers"].append({"id": "a"*32, "name": data["name"], "kind": data["kind"],
                                                  "active": False, "candidate": False})
                else:
                    assert data["action"] == "model" and data["priority"] == 1
                    registry["models"].append({**data, "id": "b"*32})
                registry["revision"] += 1
            return route.fulfill(json=registry)
        if path == "admin/shop/reviews":
            items = [{"outbox_id": 1, "attempts": 1, "code": code, "recorded": 1786900000}] if needs_review[0] else []
            return route.fulfill(json={"items": items})
        if path == "admin/shop/reviews/1/1/confirm" and method == "POST":
            needs_review[0] = False
            return route.fulfill(json={"state": "done"})
        if path == "admin/shop/tickets":
            items = [{"ticket_id": 1, "code": code, "buyer": 42, "created": 1786900000}] if ticket_open[0] else []
            return route.fulfill(json={"items": items, "has_more": False})
        if path == "admin/shop/tickets/1/close" and method == "POST":
            ticket_open[0] = False
            return route.fulfill(json={"closed": True})
        if path == "admin/shop/orders/report":
            return route.fulfill(
                json={
                    "orders": 1,
                    "open": 1,
                    "delivered": 0,
                    "refunds": 0,
                    "test_paid_toman": 0,
                    "test_refunded_toman": 0,
                    "currency": "تومان شبیه‌سازی‌شده",
                    "warning": "گزارش فقط آزمایشی است.",
                }
            )
        if path == "admin/shop/orders" and method == "GET":
            return route.fulfill(
                json={"items": [item()], "total": 1, "page": 0, "page_size": 25, "has_more": False}
            )
        if path == f"admin/shop/orders/{code}" and method == "GET":
            return route.fulfill(json=item())
        if path == f"admin/shop/orders/{code}/support" and method == "GET":
            ticket = {"ticket_id": 1, "state": "open" if ticket_open[0] else "closed", "buyer": 42,
                      "created": 1786900000, "updated": 1786900000, "updated_by": 42}
            return route.fulfill(json={"tickets": [ticket], "outbox": []})
        if path == f"admin/shop/orders/{code}/actions" and method == "POST":
            body = route.request.post_data_json
            events.append(
                {
                    "event_id": len(events) + 1,
                    "actor": 42,
                    "action": "test_payment_recorded",
                    "created": 1786900020,
                    "payload": {
                        "method_label": "کارت شبیه‌سازی‌شده",
                        "reference": "TEST-RECEIPT-1234",
                        "amount_toman": 1246791,
                        "currency": "IRR_SIMULATED",
                        "note": body["note"],
                        "mode": "simulation",
                    },
                    "idempotency_key": body["idempotency_key"],
                }
            )
            return route.fulfill(json=item())
        return route.fulfill(status=404, json={"detail": "mock endpoint missing"})

    page.route("**/api/v1/**", respond)
    page.add_init_script("window.confirm=()=>true;")
    page.set_viewport_size({"width": 360, "height": 844})
    page.goto(WEB, wait_until="domcontentloaded")
    account = page.get_by_role("button", name="حساب کاربری: مدیر")
    expect(account).to_be_visible(timeout=15000)
    account.click()
    page.get_by_role("link", name="پنل مدیریت").click()
    expect(page.get_by_role("heading", name="پنل مدیریت")).to_be_visible()
    page.get_by_role("link", name="میز سفارش‌ها").click()
    expect(page.get_by_role("heading", name="میز سفارش‌ها")).to_be_visible()
    page.get_by_role("button", name="تأیید رسید آزمایشی").click()
    expect(page.get_by_text("اعلانی برای بررسی نیست.")).to_be_visible()
    page.get_by_role("region", name="صف پشتیبانی").get_by_role("button", name=code).click()
    expect(page.get_by_text("ثبت آزمایشی", exact=True).first).to_be_visible()
    page.get_by_role("button", name="بستن درخواست").click()
    expect(page.get_by_text("درخواست بازی وجود ندارد.")).to_be_visible()
    page.get_by_label("روش پرداخت ساختگی").select_option("test_card")
    page.get_by_label("یادداشت عملیات آزمایشی").fill("رسید ساختگی برای مرورگر")
    page.get_by_role("button", name="ثبت پرداخت ساختگی").click()
    expect(page.get_by_text("پرداخت ساختگی ثبت‌شده", exact=True).first).to_be_visible()
    expect(page.get_by_text("کارت شبیه‌سازی‌شده · TEST-RECEIPT-1234")).to_be_visible()
    overflow = page.evaluate("""() => {
      const width = document.documentElement.clientWidth;
      const offenders = [...document.querySelectorAll('body *')].map(element => {
        const rect = element.getBoundingClientRect();
        return {tag: element.tagName, className: String(element.className).slice(0, 60),
          text: element.innerText?.trim().slice(0, 60) || '', left: Math.round(rect.left),
          right: Math.round(rect.right), overflowX: getComputedStyle(element).overflowX};
      }).filter(item => item.left < 0 || item.right > width)
        .sort((a, b) => b.right - a.right).slice(0, 12);
      return {width, scrollWidth: document.documentElement.scrollWidth, offenders};
    }""")
    page.screenshot(path=str(output / "admin-orders-360.png"), full_page=True)
    print(f"shop admin mobile layout: {json.dumps(overflow, ensure_ascii=False)}")
    assert overflow["scrollWidth"] <= overflow["width"], overflow
    failures = audit(page, libs["axe"])
    assert not failures, failures
    print("shop admin browser: order search, mock payment review, audit and 360px layout passed")

    page.goto(WEB+"/admin")
    meter = page.locator('meter[aria-label="دستیار هوشمند"]')
    expect(meter).to_have_attribute("value", "7", timeout=15000)
    page.get_by_role("button", name="۳۰ روز", exact=True).click()
    expect(meter).to_have_attribute("value", "30")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("link", name="تنظیمات خوشامدگویی").click()
    editor = page.get_by_label("متن پیام")
    expect(editor).to_have_value("سلام")
    editor.fill("سلام {name}")
    expect(page.get_by_text("سلام علی", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="غیرفعال کردن")).to_be_disabled()
    page.get_by_role("button", name="ذخیره پیام").click()
    expect(page.get_by_text("ثبت شد. آخرین تنظیمات ربات نمایش داده می‌شود.")).to_be_visible()
    assert greeting["revision"] == "v2"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(WEB+"/admin")
    page.get_by_role("link", name="مدیریت مدل‌های هوش مصنوعی").click()
    expect(page.get_by_role("heading",name="مدیریت مدل‌های هوش مصنوعی")).to_be_visible(timeout=15000)
    page.get_by_label("نام نمایشی").fill("سرویس آزمایشی")
    page.get_by_role("button", name="افزودن سرویس‌دهنده").click()
    page.get_by_label("شناسه مدل").fill("demo-model")
    page.get_by_role("button", name="ثبت مدل", exact=True).click()
    expect(page.get_by_text("demo-model", exact=True)).to_be_visible()
    for capability in ("vision", "audio"):
        page.get_by_label("شناسه مدل").fill("demo-"+capability)
        page.get_by_role("combobox", name="مسیر").select_option(capability)
        page.get_by_role("button", name="ثبت مدل", exact=True).click()
        expect(page.get_by_text("demo-"+capability, exact=True)).to_be_visible()
    assert page.locator("input[type=password]").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    failures = audit(page, libs["axe"])
    assert not failures, failures
    print("registry: draft provider and model, HTTP restriction, axe and mobile passed")

    page.goto(WEB+"/admin")
    page.get_by_role("link", name="مدیریت تجهیزات").click()
    page.get_by_role("button", name="دستگاه نمونه").click()
    page.get_by_role("textbox", name="متن").fill("متن تازه")
    page.get_by_role("button", name="ثبت تغییر").click()
    expect(page.get_by_text("تغییر ثبت شد. ثبت گزارش توسط ربات تکمیل می‌شود.")).to_be_visible()
    assert equipment_text[0] == "متن تازه"
    import base64

    upload = page.get_by_label("انتخاب تصویر جدید")
    expect(upload).to_be_enabled()
    upload.set_input_files(dict(name="photo.png", mimeType="image/png",
                                buffer=base64.b64decode(photo_url.split(",")[1])))
    expect(page.get_by_alt_text("تصویر آماده ثبت")).to_be_visible()
    assert photo["revision"] == "none"
    page.get_by_role("button", name="ثبت تصویر", exact=True).click()
    expect(page.get_by_alt_text("تصویر فعلی")).to_be_visible()
    assert photo["revision"] == "e"*64
    page.get_by_role("button", name="نمایش تعمیرات").click()
    page.get_by_role("textbox", name="متن جدید یا توضیح رسانه", exact=True).fill("نمونه آزمایشی تعمیرات")
    page.get_by_role("button", name="افزودن متن", exact=True).click()
    # The textarea also contains the submitted text before the refresh ends.
    # Wait for the committed item and the new revision's enabled file picker.
    editor = page.get_by_role("region", name="تعمیرات و نگهداری")
    expect(editor.locator("ol li p")).to_have_text("نمونه آزمایشی تعمیرات")
    media_input = editor.get_by_label("عکس JPEG یا PNG")
    expect(media_input).to_be_enabled()
    media_input.set_input_files(dict(
        name="test.png", mimeType="image/png", buffer=base64.b64decode(photo_url.split(",")[1])))
    expect(editor.get_by_alt_text("پیش‌نمایش رسانه تعمیرات")).to_be_visible()
    editor.get_by_role("button", name="ارسال خصوصی به حساب خودم").click()
    page.get_by_role("button", name="ثبت رسانه و توضیح در تعمیرات").click()
    expect(page.get_by_role("button", name="ویرایش متن یا توضیح")).to_have_count(2)
    page.screenshot(path=str(output / "admin-equipment-360.png"), full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    failures = audit(page, libs["axe"])
    assert not failures, failures
    print("equipment: edit and mobile accessibility passed")
    page.goto(WEB + "/admin")
    page.get_by_role("link", name="ارسال همگانی").click()
    page.get_by_label("متن یا توضیح تصویر").fill("پیام نمونه")
    page.get_by_role("button", name="ساخت پیش‌نمایش").click()
    expect(page.get_by_role("heading", name="پیش‌نمایش برای ۲ مخاطب")).to_be_visible()
    assert broadcast_jobs[0]["state"] == "draft"
    for button in ("تأیید و شروع ارسال", "توقف موقت", "ادامه ارسال", "لغو"):
        page.get_by_role("button", name=button, exact=True).click()
    expect(page.get_by_role("heading", name="لغوشده · ۲ مخاطب")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not audit(page, libs["axe"])
    print("broadcast preview and simulated queue control passed")
