# AGENTS.md — قرارداد اجرای عامل AI

این فایل قوانین اجراست؛ وضعیت و ترتیب کار فقط در `docs/MVP_IMPLEMENTATION_PLAN_FA.md` نگه‌داری می‌شود.

## شروع کم‌هزینه و اجباری
1. بخوان: `README.md` و همین فایل.
2. از برنامه مادر فقط «نقطه شروع عامل AI»، «۳. معماری» و بخش فاز فعال را بخوان؛ کل سند را یک‌جا نخوان.
3. پیش از هر تغییر بررسی کن: `git status --short`، شاخه، `git log -1 --oneline` و CI متناظر با HEAD. وضعیت ثبت‌شده را بدون تطبیق با HEAD معتبر فرض نکن.
4. فقط فایل‌ها، symbolها و تست‌های مرتبط با تسک جاری را جست‌وجو کن. آرشیوها و PRهای قدیمی را فقط وقتی تسک صریحاً به آن‌ها مربوط است باز کن.

## اجرای تسک
- واحد کار هر نوبت یک بسته بزرگ با خروجی قابل استفاده و معیار پذیرش در برنامه مادر است. از اولین بسته ناتمام فاز فعال شروع کن. تمام اجزای لازم از داده و منطق تا رابط، تست، رفع نقص و CI را در همان نوبت دنبال کن. برای هر زیرکار یا commit توقف نکن. اگر بخشی مسدود شد، بقیه همان بسته را پیش ببر و مانع را دقیق ثبت کن.
- قبل از کدنویسی: رفتار موجود، فراخواننده‌ها، تست‌ها، قراردادها و معیار پذیرش را مشخص کن.
- کمترین تغییر لازم را انجام بده؛ قابلیت سالم را بازنویسی نکن و refactor نامرتبط انجام نده.
- پس از تغییر: تست هدفمند، lint/typecheck مربوط، بررسی diff و سپس CI کامل.
- فقط با شواهد واقعی checkbox را تکمیل کن. نتیجه‌ی تست mock را تست زنده یا production معرفی نکن.
- پس از پایان، فقط بسته بعدی را در برنامه مادر مشخص کن؛ چند فاز را در یک نوبت شروع نکن.

## معماری و سازگاری
- `src/studentsbme/` هسته مستقل از Telegram، FastAPI و UI است.
- `src/bme_bot/` و `src/bme_web/` adapter هستند؛ منطق مشترک و SQL در use-case/repository بماند.
- policy ادمین، ban، quota، session، cancellation و قراردادهای bot/web مشترک و سازگار بمانند.
- callbackهای موجود، شناسه تجهیزات، داده تعمیرات، backup و APIهای عمومی را بدون migration/test نشکن.

## امنیت و داده
- `medical_device.db` snapshot مرجع Git است، نه دیتابیس زنده VPS؛ آن را با Production جایگزین نکن.
- `users.db` runtime است و نباید commit شود؛ دو دیتابیس را ادغام نکن.
- migration افزایشی، idempotent و همراه backup، تست نصب تازه/ارتقا و rollback باشد.
- Secret را در Git، خروجی، گزارش یا log چاپ نکن. اگر credential واقعی پیدا شد، فقط نوع و محل را ثبت کن؛ مقدار را افشا نکن و برای revoke/rotation به مالک ارجاع بده.
- عملیات ادمین باید server-side authorization و audit داشته باشد؛ provider URL در برابر SSRF، redirect و DNS rebinding محافظت شود.
- محتوای پزشکی را حدس نزن؛ ادعای علمی/ایمنی نیازمند منبع معتبر است.

## سیاست Git و CI
- تغییرات کوچک مستقیماً روی `main`؛ branch/PR جدید نساز، force-push نکن و branch/PR قدیمی را بدون اثبات انتقال کامل تغییرات حذف یا merge نکن.
- پیش از تغییر تجهیزات، workflow `.github/workflows/tests.yml` و ابزارهای audit/apply را بررسی کن. پیشوندهای `content:`، `taxonomy:`، `catalog:`، `db:` و `ci:` ممکن است job بازنویسی دیتابیس را فعال کنند؛ برای مستندات از `docs:` استفاده کن.
- پیش از commit، diff را از نظر فایل ناخواسته، Secret، migration و دیتابیس بازبینی کن. commit کوچک و توصیفی باشد.

## تحویل
گزارش فشرده: تغییرات، تست و CI، ریسک/مانع، گام بعدی. کامنت‌ها کوتاه؛ logها تشخیصی و بدون داده حساس. ادعای آمادگی Production فقط با شواهد staging، backup/restore و smoke واقعی مجاز است.

## Audit tooling
- `.github/workflows/ai-readiness-audit.yml` runs Gitleaks against the full reachable Git history and runs Vulture/Knip as candidate-only dead-code checks. Review the sanitized secret summary and dead-code artifacts; never print secret values.
- Static dead-code findings are candidates, not deletion instructions. Preserve dynamically registered handlers, routes, plugin entry points and framework conventions until references are proven absent.
- `web/knip.json` ignores only `server-only`: Next.js handles this environment marker internally and documents installing it as optional. Do not generalize this exception to other dependencies.

