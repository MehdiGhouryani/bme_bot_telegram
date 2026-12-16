# StudentsBME — برنامه مادر توسعه

دامنه: تکمیل وب آموزشی و دستیار AI، کاتالوگ فروشگاه تلگرام، مدیریت پویای سرویس‌های AI و پنل کامل مدیریت وب. این سند تنها مرجع اجرایی است؛ README فقط معرفی و اجرا. گزارش روزانه، changelog موقت و فایل MD موازی ایجاد نشود؛ تاریخچه در Git و CI باقی می‌ماند.



## نقطه شروع عامل AI — وضعیت جاری

| مورد | مقدار |
|---|---|
| مبنای اجرایی آزموده‌شده | `976351b` — پذیرش P1-04 |
| آخرین CI کامل سبز | [run 49882466711](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49882466711) — موفق |
| تست‌ها | ۱۳۸۷ موفق، ۸ هشدار؛ Browser Baseline: ۳۶ تصویر، ۳۶ ردیف، صفر pageerror، صفر overflow |
| آخرین ممیزی امنیت/Dead Code | [run 49882466604](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49882466604) — موفق |
| فاز فعال | فاز یک — تکمیل وب‌اپ عمومی |
| تسک بعدی | `P1-05` — پذیرش نهایی وب‌اپ، شروع نشده |

**قاعده شروع:** ابتدا `AGENTS.md` و `README.md` را بخوان. سپس فقط این بخش، بخش «۳. معماری» و تسک فعال در فاز جاری را بخوان. کل برنامه، آرشیو فاز صفر، PRهای قدیمی و تمام سورس را یک‌جا بارگذاری نکن. برای هر کار فقط فایل‌ها، symbolها و تست‌های مرتبط را پیدا کن.

**ترتیب بعدی:** P1-04 پذیرفته شد. پس از تطبیق HEAD و CI فقط P1-05 را اجرا کن. پیش از ورود به فاز دو، توضیحات مالک پروژه درباره فروشگاه را دریافت کن.

## ۱. مبنا و محدودیت‌ها

- مبنای اجرایی تأییدشده: `a9d1859`. پس از آن فقط مستندات، workflow ممیزی، فیلتر اجرای CI و تنظیم Knip تغییر کرده‌اند؛ رفتار محصول و داده تجهیزات دست‌نخورده‌اند. آخرین CI کامل روی این تغییرات، run `49863831155` روی SHA `5f9d4a8`، موفق است: ۱۳۷۳ تست، ۸ warning، lint/typecheck/build موفق، Browser Baseline با ۲۴ تصویر و صفر overflow. آخرین ممیزی Secret/Dead Code، run `49863919320` روی SHA `f0dd0fb`، موفق است: صفر یافته Secret، صفر نامزد Vulture و صفر نامزد Knip. اجرای sync دیتابیس در این تغییر مستنداتی انجام نشده؛ آخرین sync موفق run `49663687014` روی SHA `0daf885` است. فایل مرجع `medical_device.db` با blob SHA `58b93a61c1ac88b8719d0390793c9549c30e814b` است؛ `data/equipment_taxonomy.json` نسخه `1.0.0` و approved است، صف بازبینی محتوایی صفر و چهار مورد بازبینی تصویر باقی است.
- ساختار موجود: Python 3.13، PTB 21.4، FastAPI، Next.js/TypeScript، SQLite/WAL، LiteLLM 1.94.1. حفظ پشته؛ تغییر فناوری فقط با دلیل و تست.
- وب فعلی: کاتالوگ و جزئیات تجهیزات SSR، FAQ/سنسورها/قطعات، ورود deep-link تلگرام، دستیار AI و بکاپ ادمین؛ Playwright browser-baseline برای مسیرهای عمومی در CI وجود دارد، اما E2E کامل مسیرهای احراز هویت/AI واقعی و پنل جامع مدیریت هنوز موجود نیست.
- ربات فعلی: آموزش، تجهیزات، تعمیرات، AI، OCR، STT، آزمون، جزوه، کاربران، مدیریت ادمین، سهمیه، آمار، سلامت، ارسال همگانی، تنظیم خوشامدگویی، بکاپ و audit.
- ۱۱ PR باز (#20–30)؛ #19 و #31 بسته‌اند. #20/#21 و #25–30 در وضعیت dirty و غیرقابل ادغام مستقیم‌اند؛ #22 طرح مستند، #23/#24 از نظر GitHub clean اما draft و مبتنی بر base قدیمی‌اند. PRها منبع استخراج انتخابی‌اند، نه چیزی برای merge کورکورانه.
- هدف وب عمومی فعلاً آموزش تجهیزات و چت AI است؛ انتقال ابزارهای کاربری OCR/STT/Quiz/Jozve به وب خارج از دامنه فعلی است؛ مدیریت همه آن‌ها در پنل وب داخل دامنه است. FAQ و سنسورها/قطعات موجود حذف نشوند؛ در آموزش به‌صورت ثانویه حفظ شوند.
- ربات و وب از هسته مشترک استفاده کنند؛ هیچ قابلیت سالم، داده، callback قدیمی، قرارداد سهمیه یا سطح دسترسی موجود از بین نرود.
- هیچ deployment یا تغییر دیتابیس واقعی/secret بدون backup، تأیید محیط و برنامه بازگشت. پیاده‌سازی و تست روی داده موقت؛ نه VPS زنده.

## ۲. پژوهش و تصمیم فنی

| مرجع | نتیجه قابل اعمال |
|---|---|
| [iFixit Biomedical Library](https://www.ifixit.com/biomed) و [MedlinePlus](https://medlineplus.gov/healthtopics.html) | مرور دسته‌بندی، جست‌وجو، صفحه دستگاه با ساختار ثابت، منابع و بازبینی محتوای آموزشی؛ نه کپی متن/دارایی |
| [European Commission — EMDN](https://health.ec.europa.eu/medical-devices-topics-interest/european-medical-device-nomenclature-emdn_en) و [MDCG 2021-12 Rev.2](https://health.ec.europa.eu/document/download/d90b3f63-1d62-43e6-bf5f-fb32ea7c47a2_en?filename=mdcg_2021-12_en.pdf) | EMDN یک nomenclature تک‌سلسله‌مراتبی با ۷ سطح است: Category، Group و Type که Type می‌تواند تا پنج سطح جزئی‌تر شود. برای تطبیق باید دقیق‌ترین اصطلاح انتهایی موجود انتخاب و نسخه سالانه جاری ثبت شود؛ taxonomy آموزشی ما جایگزین EMDN نیست. |
| [GMDN Agency](https://www.gmdnagency.org/) و [GMDN white paper](https://www.gmdnagency.org/wp-content/uploads/2024/08/GMDN-white-paper_Medical-Device-Nomenclature-GMDN-website-version.pdf) | هر Term نام، تعریف بالینی و کد عددی پنج‌رقمی دارد؛ طبقه‌بندی بالادستی GMDN چندسلسله‌مراتبی است و Termها mutually exclusive هستند. خود کد شناسه است، نه کد سلسله‌مراتبی. دسترسی/استفاده از Termها تابع شرایط مجوز است؛ هیچ کد یا تعریفی حدس یا بازنشر نمی‌شود. |
| [FDA Product Code Classification](https://www.fda.gov/medical-devices/classify-your-medical-device/product-code-classification-database) و [Classify Your Medical Device](https://www.fda.gov/medical-devices/overview-device-regulation/classify-your-medical-device) | Product Code طبقه عمومی نظارتی دستگاه در چارچوب مقررات FDA/CFR را مشخص می‌کند و پایگاه مرتب به‌روزرسانی می‌شود. برای cross-check نظارتی مفید است؛ معادل EMDN/GMDN یا taxonomy آموزشی نیست. |
| [WCAG 2.2](https://www.w3.org/TR/WCAG22/) | AA، focus، contrast، دسترسی صفحه‌کلید، اندازه هدف لمسی، reduced motion و RTL |
| [GOV.UK Design System](https://design-system.service.gov.uk/components/) | فرم‌های ساده، جدول قابل اسکن، خطای نزدیک فیلد و خلاصه خطا، تأیید تغییر حساس |
| [Playwright](https://playwright.dev/docs/emulation) و [accessibility](https://playwright.dev/docs/accessibility-testing) | آزمون مرورگر موبایل و دسکتاپ، مسیرهای واقعی و axe همراه بررسی دستی |
| [Telegram deep links](https://core.telegram.org/api/links) و [Bot API](https://core.telegram.org/bots/api) | پیش‌نویس پیام به مقصد با username عمومی، inline keyboard، ویرایش همان پیام، entities برای حفظ قالب |
| [LiteLLM routing](https://docs.litellm.ai/docs/routing)، [providers](https://docs.litellm.ai/docs/providers)، [fallback](https://docs.litellm.ai/docs/proxy/reliability) | تنظیم deployment، مدل و مسیر مستقل، fallback و API base؛ سازگاری با نسخه pin‌شده باید با contract test اثبات شود |
| [OWASP authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)، [secrets](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)، [SSRF](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)، [CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) | مجوز هر درخواست، چرخش امن کلید، کنترل مقصد واقعی شبکه، CSRF و جلسات |
| [SQLite WAL](https://www.sqlite.org/wal.html) و [backup](https://www.sqlite.org/backup.html) | خواندن هم‌زمان با نویسنده، تراکنش کوتاه، بکاپ سازگار؛ WAL محدودیت تک‌نویسنده را حذف نمی‌کند |
| [OpenAI Terms](https://openai.com/policies/terms-of-use/)، [Account Sharing](https://help.openai.com/en/articles/10471989-openai-account-sharing-policy)، [Telegram Stars](https://core.telegram.org/bots/payments-stars) | انتشار پیشنهاد تجاری تنها با احراز مجوز فروش/عرضه، شرایط گارانتی و انطباق روش پرداخت؛ حساب مشترک، انتقال دسترسی نامجاز یا دور زدن پرداخت مجاز نیست |

این پژوهش مبنای تصمیم است، نه جایگزین آزمون روی کد/کلاینت واقعی. پیش از هر فاز منابع رسمی نسخه نصب‌شده، رفتار واقعی کد، گزینه‌های جایگزین و هزینه نگهداری بررسی شوند. از افزودن وابستگی یا سرویس بدون نیاز اجتناب شود.

## ۳. معماری و قراردادهای غیرقابل نقض

- `studentsbme`: domain/application/infrastructure بدون import از Telegram، FastAPI یا UI. `bme_bot` و `bme_web` adapterهای مستقل. route/handler فقط validation، authorization، orchestration رابط و ارائه پاسخ؛ SQL و منطق مشترک در repository/use-case.
- کاربران، quota، cooldown، runtime settings، فروشگاه، registry و session در users.db؛ محتوای تجهیزات و تعمیرات در medical_device.db. ادغام دیتابیس ممنوع. دیتابیس مرجع Git هرگز جایگزین فایل عملیاتی نشود.
- کاتالوگ: `information.name` شناسه داخلی دستگاه است و در callbackها و جدول‌های تعمیرات با `device_name` مصرف می‌شود؛ شناسه‌ها تا مهاجرت سازگار تغییر نکنند. هویت canonical دستگاه از مسیرهای دسته‌بندی مستقل باشد؛ چند مسیر نباید ردیف/محتوای تکراری بسازند. کدهای EMDN/GMDN mapping بیرونی‌اند، نه جایگزین taxonomy آموزشی.
- migration نسخه‌دار، افزایشی و idempotent؛ deploy-time با توقف سرویس‌ها و snapshot؛ مسیر نصب تازه و ارتقا از schema واقعی تست شود. bootstrap موجود ربات و migration وب هم‌زمان اجرا نشوند.
- حفظ callback قدیمی و محدودیت 64 بایت، UTF-16 entities، fallback ارسال Rich/Markdown/plain؛ عدم retry کور ارسال نامعلوم؛ cancellation و cleanup و عملیات مدیریت‌شده حفظ شوند.
- تعمیرات: ۴ زیربخش داخلی غیرقابل حذف، زیربخش سفارشی با ID پایدار، نام ۱–۶۴ واحد UTF-16، ترتیب پایدار، حذف زیربخش سفارشی فقط خالی؛ text/photo/video، شناسه پایدار، کپشن قدیمی در جایگزینی بدون متن حفظ شود. متن ذخیره‌شده 4096 واحد UTF-16، کپشن مستقیم 1024؛ متن بلند جدا ارسال شود. revision + ledger/outbox + تراکنش، audit و تأیید عملیات حساس؛ فایل‌های Telegram file_id فقط سمت سرور و media adapter، بدون افشای token.
- سیاست ادمین و کاربر banned در هر adapter مشترک؛ quota اتمیک bot/web و reservation/release حتی هنگام cancellation؛ خطا و telemetry بدون متن خصوصی/secret.
- احراز هویت وب فعلی حفظ شود: deep-link تصادفی یک‌بارمصرف، hash-only token/session، شناسه واقعی کاربر از Telegram، HttpOnly Secure SameSite cookie، logout/revoke، منع کاربر banned. auth با schema یا username ناقص fail closed؛ same-origin و rate limit. برای ادمین session کوتاه/step-up روی عملیات حساس.
- بکاپ هفتگی کاربران/تجهیزات و ماهانه تجهیزات حفظ شود؛ بکاپ فوری ادمین snapshot با integrity check و gzip verification، فایل خصوصی، بدون ارسال فایل به مرورگر یا تلگرام. restore drill ضروری.
- کامنت کوتاه و ضروری؛ log فشرده و تشخیصی با correlation id، category، duration و outcome؛ secret، URL حساس، body و متن گفتگو ممنوع. هشدار شبکه تجمیعی حفظ شود.

## ۴. فاز صفر — آماده‌سازی و مرتب‌سازی مخزن

**وضعیت: تکمیل شد.** جزئیات ۴۲ اقدام قبلی در [آرشیو ممیزی فاز صفر](archive/PHASE_ZERO_AUDIT.md) است؛ برای شروع هر تسک آن را نخوان.

### انجام‌شده
- [x] ساختار و قرارداد عامل AI تثبیت شد؛ README، `AGENTS.md` و برنامه مادر نقش مستقل و بدون تکرار دارند.
- [x] ممیزی ساختار مخزن، PRهای قدیمی، دیتابیس مرجع، taxonomy و CI انجام شد؛ تغییرات قدیمی بدون انتقال و تست merge نشدند.
- [x] Gitleaks `8.30.1` با `fetch-depth: 0` و `git --log-opts=--all` روی تاریخچه قابل‌دسترسی اجرا شد: **۰ یافته** در run `49863919320`، SHA `f0dd0fb`. خروجی فقط مسیر/قاعده را نشان می‌دهد و مقدار secret چاپ یا ذخیره نمی‌شود.
- [x] Vulture `2.14` روی `src` و `tools` با آستانه اطمینان ۹۰ اجرا شد: **۰ نامزد**.
- [x] Knip `5.85.0` روی وب اجرا شد: **۰ نامزد** پس از ثبت استثنای محدود `server-only`؛ این نشانگر اختیاری و داخلی Next.js است، نه کد مرده یا وابستگی جاافتاده.
- [x] Workflow پایدار ممیزی AI در `.github/workflows/ai-readiness-audit.yml` اضافه شد؛ گزارش Secret به‌صورت sanitized و نامزدهای Dead Code به‌صورت artifact نگه‌داری می‌شوند. هیچ حذف خودکاری انجام نمی‌شود.
- [x] `web/knip.json` فقط استثنای مستند `server-only` را اعمال می‌کند.

### موارد غیربلوکه‌کننده
- پاک‌سازی branchهای قدیمی تا زمان تطبیق معنایی و اثبات انتقال کامل تغییرات انجام نشود؛ حذف branch شرط تحویل AI نیست.
- تفکیک `maintenance_repository.py` refactor گسترده‌ی پیش‌نیاز نیست؛ فقط هنگام نیاز واقعی، مرحله‌ای و با حفظ API و تست قرارداد انجام شود.
- چهار اصلاح تصویر و تعیین تکلیف هشت شناسه legacy در backlog محتوای تجهیزات باقی‌اند؛ شناسه‌ها یا داده‌های فعلی بدون بازبینی حذف/ادغام نشوند.

### معیار پایان فاز صفر
اسکن کامل تاریخچه بدون Secret حل‌نشده، ممیزی استاتیک بدون نامزد تأییدشده برای حذف، و CI کامل سبز روی مبنای فعلی. این معیارها در run `49863919320` و run `49863831155` تأیید شدند. اسکن استاتیک ابزار کمکی است؛ حذف کد فقط با بررسی دستی referenceها، registration و تست regression مجاز است.

## ۵. فاز یک — تکمیل وب‌اپ عمومی

**تصمیم جدید کاربر:** طراحی mobile-first داخل Telegram، دو تم light/dark، فونت Vazirmatn، فقط کتابخانه تجهیزات و دستیار AI؛ محتوای آموزش تکمیلی داخل کتابخانه، مسیر /education به کتابخانه منتقل شود. لوگوی قرمز قلب/چرخ‌دنده از تصویر کاربر، بدون نوشته، با SVG برداری و حرکت ملایم CSS؛ Three.js و وابستگی WebGL حذف شدند، حرکت ۲ چرخه کوتاه و رعایت reduced-motion. لوگو فقط در مرکز خانه، عنوان «دسترسی آسان به دنیای مهندسی پزشکی»، حذف متن ورود زیر کارت‌ها. ورود خودکار Mini App با HMAC-SHA256، کنترل auth_date، منع replay در migration 2، حفظ ban و نشست HttpOnly؛ نام تأییدشده در بالای سمت راست. برای production، migration و Token سمت سرور، HTTPS و Mini App واقعی BotFather لازم است؛ تست واقعی Telegram و تصاویر CI لازم‌اند.

### صف اجرایی AI — ترتیب اجباری

**P1-01 — بازبینی بصری مبنای فعلی (پذیرفته شد)**
- ابتدا artifact `web-browser-baseline` از آخرین CI سبز را دریافت و تصاویر را همراه `layout.json` بررسی کن؛ اگر artifact برای HEAD جاری موجود نیست، `tools/check_web_browser.py` را با همان workflow اجرا کن.
- ماتریس موجود: Chromium در عرض‌های ۳۶۰، ۳۹۰، ۷۶۸ و ۱۴۴۰؛ WebKit در ۳۹۰ و ۱۴۴۰؛ مسیرهای خانه، کتابخانه، دستیار و ورود؛ تم‌های روشن/تاریک و هویت آزمایشی.
- ابتدا فقط شکاف‌های واقعی نسبت به تصمیم‌های همین فاز را فهرست کن: مسیر، viewport، theme، شاهد تصویری و رفتار مورد انتظار. تا پایان بازبینی baseline، refactor یا تغییر ظاهری گسترده انجام نده.
- معیار پذیرش: همه تصاویر و `layout.json` بازبینی شده باشند؛ خطای مرورگر و overflow حل‌نشده مشخص باشد؛ مشکلات بصری اولویت‌بندی شوند؛ هیچ credential یا سرویس زنده‌ای برای تست استفاده نشود.
**نتیجه بازبینی P1-01 روی `f0a6a8a`** — [شواهد تصویری](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49866848370/artifacts/17031392862)

- اجرای قبلی ۳۶ PNG داشت اما فقط ۲۴ ردیف ثبت می‌کرد. در WebKit تصویر کتابخانه تیره ۳۹۰ حین بارگذاری و ورود ۳۹۰ حین بررسی نشست ثبت شده بود. ابزار اکنون منتظر وضعیت مهمان و کارت واقعی می‌ماند، فایل و تم را ثبت می‌کند و با سرریز هر تصویر CI را ناموفق می‌کند.
- بازبینی مجدد ۳۶/۳۶ تصویر و ردیف یکتا (۳۱ تصویر عیناً یکسان و ۵ تصویر تغییرکرده بازبینی شد). ۲۴ حالت روشن پایه، ۸ تصویر خانه در دو تم و دو عرض ۳۹۰/۱۴۴۰، ۴ تصویر کتابخانه در دو تم در ۳۹۰. صفر سرریز افقی سند و صفر pageerror. بررسی حساب و منو با هویت ساختگی در ۳۹۰ هر دو موتور؛ API محلی، بدون ورود واقعی یا سرویس زنده.
- اولویت بالا، `/equipment`، WebKit، ۳۹۰×۸۴۴، تیره، `webkit-390-equipment-dark.png` — عنوان صفحه، عنوان نتایج و متن بخش تکمیلی پایین صفحه تقریباً محو هستند. انتظار می‌رود با فهرست بارگذاری‌شده مانند Chromium خوانا باشند.
- اولویت بالا، `/`، WebKit، ۱۴۴۰×۹۰۰، تیره، `webkit-1440-home-dark.png` — بخش «دسترسی آسان به» در تیتر محو است. انتظار می‌رود هر دو قسمت تیتر پس از تغییر تم خوانا بمانند.
- در هر دو تصویر رنگ غالب حروف تیره تیتر `#17212d` روی `#0e151e` است (تقریباً ۱٫۱۳ به ۱). پیش از اصلاح UI، ماندگاری پس از تغییر تم و بارگذاری مجدد بررسی شود؛ از تصویر ثابت نمی‌توان علت یا دوام را تعیین کرد. در تصاویر روشن دستیار و ورود شکاف قطعی دیگری دیده نشد. تم تیره این دو مسیر در ماتریس فعلی نیست.


**P1-02 — طراحی و کامپوننت‌ها:** فقط پس از تأیید P1-01؛ توکن‌ها، الگوهای تکراری، header/navigation و responsive را با کمترین تغییر اصلاح کن.

**پذیرفته شد — `eecb8c2`** · [CI](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49870781039) · [تصاویر](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49870781039/artifacts/17033478317)

- تعریف‌های تکراری رنگ و اندازه کنترل‌ها ادغام شدند. تیترهای خانه و کتابخانه و خلاصه منابع مستقیماً از توکن رنگ متن استفاده می‌کنند. فوکوس هنگام باز شدن منوی موبایل به اولین لینک می‌رود و با Escape برمی‌گردد. تغییر به عرض دسکتاپ وضعیت باز منوی موبایل را پاک می‌کند.
- مقایسه پیکسلی با P1-01 فقط دو تغییر در ۳۶ تصویر نشان داد. در WebKit تیره، خانه ۱۴۴۰ و کتابخانه ۳۹۰، کنتراست متن اصلی تیتر روی پس‌زمینه صفحه از ۱٫۱۳ به ۱۶٫۴ به ۱ رسید (#edf3f8 روی #0e151e). عنوان نتایج و خلاصه منابع نیز خوانا شدند. ۳۴ تصویر دیگر یکسان بودند.
- آزمون مرورگر در Chromium و WebKit شامل رنگ محاسبه‌شده پس از تغییر تم و بارگذاری مجدد تیره، حداقل ۴۴ پیکسل برای دکمه‌های منو و تم، Enter، Escape و تغییر عرض ۳۹۰→۷۶۸→۳۹۰ موفق بود. صفر سرریز و صفر pageerror. Ruff، lint، typecheck، build، ممیزی و ۱۳۷۳ تست Python با ۸ هشدار موفق بودند. بدون استقرار یا تغییر داده عملیاتی.

**P1-03 — کتابخانه و جزئیات:** جست‌وجوی جزئی/نرمال‌سازی فارسی، دسته‌بندی، pagination، تصویر، حالت‌های loading/empty/error و navigation داخلی را تکمیل و تست کن.

**پذیرفته شد — `e7d195d`** · [CI](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49878852535)

- جست‌وجوی جزئی نام، مسیر، نام‌های جایگزین و متن SQLite با قاعده مشترک برای ی/ک، ارقام، اعراب، فاصله و نیم‌فاصله. نام‌های انگلیسی نمایش‌داده‌شده به جست‌وجو افزوده شدند. شناسه‌ها و ترتیب منو حفظ شدند.
- عبارت جست‌وجو، دسته و صفحه در URL فهرست و مسیر برگشت از جزئیات حفظ می‌شوند. بازیابی از صفحه خارج محدوده و تلاش مجدد برای تصویر خراب اضافه شد.
- ۳۵ تست هدفمند موفق. بررسی فقط‌خواندنی snapshot شامل ۷۰ رکورد یکتا در ۴ صفحه و یافتن هر ۷۰ شناسه با نام انگلیسی بود. برای ۸ شناسه دارای تعریف نمایشی، رکورد مرجع وجود ندارد و از نتایج حذف می‌شوند (`PCR`، `maternal`، `hospital_beds`، `sterilizers`، `medical_trolleys`، `resuscitation`، `ambu_bags`، `cpr`). داده‌ای ساخته نشد.
- Chromium و WebKit در عرض ۳۹۰ با API محلی، جابه‌جایی صفحه، دسته، جست‌وجوی فارسی/انگلیسی، نتیجه خالی، بارگذاری، خطای ساختگی ۵۰۳ فهرست و تصویر، بازیابی، برگشت، reload و پاک کردن فیلترها را گذراندند. ۳۶ تصویر بدون overflow، صفر pageerror، ۱۳۸۳ تست موفق با ۸ هشدار، lint، typecheck، build و ممیزی موفق. بدون استقرار یا بازنویسی دیتابیس.

**P1-04 — احراز هویت و دستیار:** ورود/خروج/انقضا، سهمیه واقعی، history/context، stop/retry/cancel و قطع شبکه را با mock و contract test پوشش بده؛ تست واقعی تلگرام یا Provider فقط در محیط مجاز و با کلید آزمایشی.

**پذیرفته شد — `976351b`** · [CI](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49882466711)

- مسیر احراز‌شده `GET /api/v1/ai/quota` مانده روزانه را با احتساب رزروهای جاری و معافیت مدیر نشان می‌دهد. سیاست مشترک حفظ شد. لغو پیش از شروع پردازش رزرو را آزاد می‌کند و پس از شروع یک‌بار محاسبه می‌شود.
- تاریخچه در حافظه صفحه و محدود به جفت‌های کامل برای درخواست بعدی است. متن پیش‌نویس هنگام خطا یا توقف حفظ می‌شود. تلاش مجدد دستی است. خروج، انقضا و تغییر حساب گفتگوی قبلی را از رابط حذف می‌کنند.
- ۴۴ تست هدفمند موفق با SQLite موقت و ارائه‌دهنده ساختگی. Chromium و WebKit در ۳۹۰ با پاسخ ساختگی، سهمیه، زمینه تجهیز، تاریخچه، قطع شبکه، تلاش مجدد، توقف، پاسخ دیررس و ۴۰۱ را بررسی کردند. پس از شکست اولیه توقف، دکمه‌ها جدا و لغو فوری شد. CI نهایی شامل ۱۳۸۷ تست موفق و ۸ هشدار، ۳۶ تصویر بدون سرریز و pageerror، lint، typecheck، build و ممیزی موفق بود.
- تست زنده تلگرام، ارائه‌دهنده و عبور قطع ارتباط از پراکسی عملیاتی انجام نشد. استقرار و داده عملیاتی بدون تغییر ماندند.

**P1-05 — پذیرش نهایی:** Playwright، accessibility، keyboard/RTL، metadata، build و عملکرد را بررسی کن؛ سپس معیار پایان فاز را ببند.

هر تسک فقط وقتی شروع شود که تسک قبلی با شواهد و تست پذیرفته شده باشد.

### طراحی UX

ناوبری اصلی خلوت: خانه / کتابخانه / دستیار AI؛ نشان موقعیت صفحه با آیکون و لینک بازگشت به خانه در راست؛ در چپ، منو، تم و ورود یا نام تأییدشده با نماد کاربر و پنل خروج. بدون لوگوی تکراری، با تست RTL، Escape، وضعیت مهمان/حساب آزمایشی و مسیرهای اصلی. CI #49556778272 برای نسخه قبل سبز؛ CI #49558375130 برای نسخه نهایی هدر سبز؛ صفحه خانه از نظر پیاده‌سازی و CI تکمیل است، تست واقعی تلگرام باقی است. آموزش به‌عنوان مقصد واحد، با کتابخانه تجهیزات در اولویت و محتوای موجود در بخش ثانویه. حفظ URLهای فعلی و SEO؛ redirect فقط در صورت نیاز. پالت از برند موجود، تایپوگرافی فارسی، RTL، light/dark در صورت نیاز واقعی، بدون شلوغی. Hero سبک؛ لوگوی سه‌بعدی به دلیل نبود SVG و عدم نیاز عملکردی فعلاً الزامی نیست.

- خانه: پیام ارزش کوتاه، دو CTA اصلی، پیش‌نمایش محدود دسته‌ها؛ حذف CTA و تزئینات تکراری.
- آموزش: بازطراحی اولیه کتابخانه mobile-first؛ جست‌وجو پیش از دسته‌بندی، select دسته، کارت‌های تک‌ستونه موبایل، نام انگلیسی خوانا و ۷۸ نماد برداری مختص دستگاه با تطبیق شناسه کاتالوگ؛ جست‌وجوی نام دقیق انگلیسی و normalization ی/ک، حفظ شمارش، pagination، empty/retry/loading و لغو پاسخ قدیمی. CI و بررسی بصری جدید، URL قابل اشتراک و تکمیل جست‌وجوی نام‌های جزئی باقی است.
- جزئیات: تصویر، عنوان، دسته، خلاصه، بخش‌های داده موجود با ترتیب ثابت و navigation داخلی؛ عدم نمایش بخش خالی؛ دکمه سؤال از AI با context تجهیز، منابع علمی قابل بررسی و هشدار آموزشی/ایمنی.
- رسانه تعمیرات عمومی فقط در صورت دسترسی و adapter امن؛ نبود رسانه با خطای شفاف، نه لینک خام Telegram.
- چت: ورود فقط برای AI، نمایش سهمیه واقعی، composer ساده، پیام خوانا و امن، پاسخ streaming فقط با contract/cancellation سالم؛ stop، retry با جلوگیری از مصرف دوگانه، copy، گفتگو جدید، وضعیت session/خطا و حفظ سؤال ارسال‌نشده. اگر ذخیره تاریخچه اضافه شد، opt-in/حذف و retention مشخص؛ متن گفتگو به telemetry نرود.
- backend: تکمیل usage/me، API error schema، pagination، image MIME/ETag/cache، SSR بدون timeout نامحدود، محدودیت history فعلی ۲۰ پیام/۱۲هزار کاراکتر، context مبتنی بر رکورد، و quota مشترک.
- [ ] prototype و بازبینی طراحی روی موبایل/دسکتاپ (عرض‌های 360، 390، 768، 1440)؛ ابزار tools/check_web_browser.py و job مرورگر با Playwright 1.66.0 روی Chromium/WebKit اضافه شد. خروجی screenshot و layout.json در GitHub Actions، نه Git. CI #49550357191 موفق: ۳۰ تصویر و صفر overflow؛ تصاویر موبایل/دسکتاپ بررسی شدند، تزئینات و تکرار CTA در خانه زیاد و دستیار کم‌دسترسی بود. هشدار hydration مربوط به caret پنهان‌شده حین screenshot در dev مشاهده شد؛ caret=initial اعمال شد، بازآزمایی لازم است. نخستین بازطراحی: خانه با دو مسیر، آموزش با ورودی تجهیزات و nav فعال، timeout ۱۵ثانیه برای SSR و تست مسیرهای اصلی؛ dev server و API واقعی محلی، بدون حساب/کلید و بدون ادعای تست production یا AI زنده.
- [ ] بازآرایی design tokens/componentها و مسیرهای عمومی.
- [ ] آزمون جست‌وجو/جزئیات/تصویر و خطا؛ ورود/خروج/انقضا؛ چت/سهمیه/لغو/قطع شبکه.
- [ ] Playwright Chromium و یک موتور دیگر، mobile viewport، keyboard، axe، SSR metadata و build؛ بررسی دستی فارسی، dark/light در صورت فعال بودن، بدون overflow. هدف عملکرد: اندازه‌گیری LCP/INP/CLS در محیط نماینده، LCP≤2.5s، INP≤200ms، CLS≤0.1 در صدک ۷۵ در صورت وجود داده میدانی؛ قبل از آن معیار آزمایشگاهی جدا.
- معیار پایان: دو جریان اصلی آموزش و AI بدون خطای باز، build و E2E سبز؛ عدم کاهش قابلیت ربات. تغییرات طراحی فقط با شواهد تست، نه ظاهر فرضی.

## ۶. فاز دو — زیرساخت فروشگاه تلگرام

### مسیر موردنظر

منوی اصلی → فروشگاه → GPT Plus → فهرست محصولات → کارت خلاصه → جزئیات/بازگشت/درخواست خرید مجاز. پنج عنوان درخواستی (پیش‌نویس غیرفعال، نه ادعای عرضه یا ضمانت رسمی):

1. GPT Plus (1 Month) | گارانتی ورود
2. GPT Plus (1 Month) | گارانتی 5D
3. GPT Plus (1 Month) | گارانتی 5D + Codex
4. GPT Plus (1 Month) | گارانتی 30D
5. GPT Plus (1 Month) | گارانتی 30D + Codex

### قرارداد UI و داده

- Reply keyboard فقط ورودی فروشگاه؛ زیرمنوها InlineKeyboard. هر محصول ID کوتاه پایدار، یک ردیف مستقل، callback محدود 64 بایت. تغییر نام محصول callback قدیمی را نشکند.
- کارت خلاصه: سه دکمه «خرید محصول» (فقط پس از احراز انطباق عرضه)، «توضیحات کامل»، «بازگشت». جزئیات با edit همان پیام، حفظ دکمه اقدام و بازگشت به محصولات؛ دکمه وسط «بازگشت به توضیح خلاصه» اختیاری برای جلوگیری از تکرار دو دکمه بازگشت. برای پیام غیرقابل ویرایش fallback کنترل‌شده؛ query.answer.
- الگوی رسمی برای پیش‌نویس پیام: t.me/{support_username}?text={urlencoded_draft}، بدون profile و بدون share chooser. کاربر باید اجازه نوشتن در مقصد داشته باشد؛ ارسال خودکار نیست. support username عمومی و متن هر محصول قابل تنظیم؛ در نبود مقصد معتبر، اقدام نمایش داده نشود. آزمون واقعی Android/iOS/Desktop/Web. اگر مقصد Telegram Business باشد لینک رسمی business chat نیز بررسی شود.
- نمونه متن درخواستی برای بررسی محتوا: «سلام! [عنوان محصول] موجود است؟»؛ متن با placeholder مجاز و title ثابت از دیتابیس، URL encoding استاندارد، نه template اجرایی. در نسخه اولیه هیچ پرداخت یا ارسال اعتبارنامه خودکار.
- مدل پیشنهادی shop_categories، shop_products، shop_settings؛ id/slug، عنوان، ترتیب، enabled/draft، وضعیت موجودی، قیمت اختیاری، واحد، شرح کوتاه/کامل، متن استعلام، support username، revision، timestamps و audit. هیچ قیمت/شرایط واقعی بدون داده کاربر اختراع نشود.
- rich text: ذخیره متن + entities معتبر با offset/length UTF-16؛ استفاده از ابزارهای فعلی فقط اگر round-trip بدون افت قالب باشد. bold، italic، underline، code، link، quote، spoiler و custom emoji در حد پشتیبانی واقعی Bot API. متن کوتاه/کامل مستقل؛ سقف editMessageText 4096، رد متن بیش‌ازحد با پیام واضح (نه truncate). validate entities و URL، بدون HTML خام در وب.
- پنل تلگرام و وب: ساخت/ویرایش/حذف منطقی محصول و دسته، title، ترتیب، موجودی، فعال/غیرفعال، قیمت، متن استعلام، مقصد پشتیبانی، توضیح کوتاه/کامل با پیش‌نمایش و تأیید، undo/revision و audit. دسترسی main admin برای مقصد/انتشار؛ مجوز server-side برای همه mutationها.
- قابلیت در ابتدا feature flag خاموش. چون ChatGPT Plus عرضه شخص ثالث و اشتراک حساب تابع شرایط OpenAI است و فروش دیجیتال در ربات تابع Telegram Stars است، انتشار پنج محصول و فعال‌سازی مسیر خرید تا احراز اجازه عرضه، تعریف واقعی گارانتی/Codex و روش پرداخت منطبق مسدود است. لینک استعلام صرفاً برای پرسش غیرپرداختی؛ نباید وسیله دورزدن Stars یا انتقال حساب باشد. اگر مجوز روشن نیست، کاتالوگ عمومی برای محصولات مجاز/راهنمای خرید رسمی طراحی شود و این پنج مورد منتشر نشوند.
- [ ] schema/migration، shared shop use-case، seed draft، admin CRUD و audit.
- [ ] منوها و حفظ قالب، edit-in-place و navigation، تست لینک پیش‌نویس با مقصد آزمایشی.
- [ ] تست نقش، داده نامعتبر، stale callback، concurrent edit، text entities/emoji، disable و نبود مقصد، عدم ارسال پیام خودکار.
- [ ] دریافت username پشتیبانی، محتوای واقعی، تعریف دقیق گارانتی‌ها/موجودی/قیمت و تأیید انطباق قبل از انتشار.
- معیار پایان فنی: کاتالوگ مستقل قابل مدیریت و تست شده؛ انتشار تجاری معیار جدا و مشروط.

## ۷. فاز سه — مدیریت پویای API و مدل‌ها

### معماری

یک Registry مشترک در studentsbme؛ Bot و Web از همان snapshot versioned و service adapters استفاده کنند؛ از ایجاد دو موتور AI مجزا جلوگیری شود. provider ≠ credential ≠ model ≠ route. جدول‌های پیشنهادی ai_providers، ai_credentials، ai_models، ai_routes، ai_route_models، ai_provider_test_runs، revision/audit. طرح قبلی PR23–30 بازیابی و با schema فعلی تطبیق داده شود؛ اگر نام‌های موجود مناسب‌اند حفظ شوند.

- مسیرها: general/chat، quiz، jozve، vision/OCR، audio/STT. قابلیت و اولویت مستقل، timeout per model و chain، token cap، retry محدود، circuit breaker مستقل provider/model، health و cooldown.
- provider جدید بدون commit/restart: presetهای نسخه پشتیبانی‌شده LiteLLM یا endpoint سازگار OpenAI با HTTPS base و مدل صریح. پروتکل کاملاً جدید/SDK اختصاصی نیازمند adapter کد و تست است؛ پشتیبانی هر API دلخواه وعده داده نشود. Google Vision/Azure و STT اختصاصی موجود مرحله‌ای migrate شوند.
- فرم ادمین اصلی: name، protocol، base URL، secret، model id، قابلیت chat/vision/audio، timeout، output cap، route و priority؛ default disabled. تست اتصال کوچک و محدود هزینه با نمونه مصنوعی برای هر capability؛ پاسخ موفق واقعی و latency/category، نه صرفاً HTTP 200. نتیجه موقت و وابسته به revision تنظیمات/credential. مدل ناسازگار فعال نشود.
- تعویض کلید: ثبت candidate رمزگذاری‌شده → تست مستقل → تأیید فعال‌سازی اتمیک → invalidation snapshot در هر دو فرایند → بررسی سلامت → حذف credential قبلی از storage و revoke در provider (اگر API پشتیبانی ندارد، دستورالعمل دستی). کلید قبلی تا تست موفق جایگزین نشود؛ در خطای اتصال/429 خودکار حذف نشود؛ 401/403 موجب quarantine و هشدار، نه نابودی کلید. revoke سریع در رخداد compromise. rollback فقط به credential هنوز مجاز؛ کلید revoked قابل بازیابی نیست.
- secrets: AES-GCM با nonce تازه و AAD شناسه، master key خارج DB/Git، key version/rotation و بکاپ امن جداگانه. secret فقط write-only در فرم HTTPS، هرگز در پیام تلگرام/response/log/telemetry. پنل تلگرام لینک intake یک‌بارمصرف یا لینک پنل وب با step-up ارائه کند؛ main-admin، TTL، hash token، atomic consume، no-store، CSP، Origin و محدودیت اندازه. از PR24–25 استفاده با بازبینی.
- SSRF: URL canonical و HTTPS، منع credentials/query/fragment، loopback/private/link-local/metadata/IP غیرعمومی، IPv4/IPv6 و DNS rebinding؛ allowlist protocol و host در صورت امکان؛ کنترل اتصال واقعی با egress firewall/gateway و IP validation/pinning، عدم redirect به مقصد نامعتبر. تا زمان enforcement واقعی custom endpoint غیرفعال.
- migration: import تنظیمات legacy فقط با دستور کنترل‌شده، بدون log کلید، no overwrite، dry-run و backup؛ ابتدا legacy fallback حفظ شود. خاموش‌کردن صریح fallback پس از تأیید سلامت، بدون fallback پنهانی. تغییر admin در runtime بدون restart با revision polling/invalidation و snapshot اتمیک؛ درخواست جاری snapshot قدیمی را تا پایان نگه دارد.
- خطای provider: auth/permission، quota/rate-limit، transient، timeout، unsupported، invalid request/content؛ fallback فقط در خطای مجاز و قبل از ارائه خروجی streaming به کاربر؛ جلوگیری از تکرار عملیات billable نامعلوم. محتوای خطای خام provider منتشر نشود.
- [ ] PR20 نقش ادمین و PR21/26 هم‌پوشانی منوها بررسی؛ PR22 طراحی، PR23/24 data/crypto، PR25/26 UX، PR27/28 text router/test، PR29/30 vision/audio به ترتیب dependency بازیابی؛ هر diff با main مقایسه و تست شود، نه merge همه یکجا.
- [ ] Registry + migration + role policy، secret store و rotation.
- [ ] shared runtime text + connection test و admin controls، سپس OCR و STT با حفظ adapters اختصاصی. آزمون یک provider OpenAI-compatible جدید که قبلاً در کد نام ندارد.
- [ ] contract test با نسخه نصب‌شده LiteLLM، mock HTTP واقعی برای headers/payload و عدم leakage، invalid credential/timeout/429، priority، disabled model، key rotation، SSRF/DNS/redirect، rollback و multiprocess hot reload.
- [ ] آزمون live فقط با secret مجاز و بودجه محدود روی staging؛ بدون پرسش واقعی کاربران. deployment و activation مستقل.
- معیار پایان: main admin می‌تواند provider/model اضافه کند، تست کند، اولویت/فعال‌سازی و کلید را تغییر دهد؛ bot و web تغییر را بدون restart با سیاست یکسان مصرف کنند و شکست کنترل‌شده باشد.

## ۸. فاز چهار — پنل کامل ادمین وب

ناوبری جدا از وب عمومی، sidebar جمع‌شونده، RTL، جست‌وجو و جدول صفحه‌بندی‌شده، summary محدود، وضعیت‌های empty/loading/error، form inline errors، پیش‌نمایش و تأیید برای عملیات حساس. منو بر اساس role، اما backend مرجع مجوز. از UI مشابه ابزار مدیریت حرفه‌ای و نه صفحه پر از کارت و نمودار استفاده شود.

| ماژول | پوشش لازم (معادل تلگرام + امکانات جدید) |
|---|---|
| داشبورد | آمار واقعی کاربران/استفاده/شکست و سلامت، دوره زمانی، آخرین اقدامات |
| کاربران | جست‌وجو، پروفایل، مصرف و سهمیه، ban/unban، reset usage، audit |
| تجهیزات | دسته/جست‌وجو، ویرایش فیلدها و تصویر با پیش‌نمایش، revision و audit |
| تعمیرات | enable/disable، زیربخش داخلی/سفارشی، افزودن/ویرایش/حذف/پاک‌سازی، ترتیب، متن/عکس/ویدیو و کپشن، کنترل هم‌زمانی |
| سرویس‌ها | وضعیت AI/OCR/STT، تست اتصال، Provider/Model/Credential/Route و اولویت، خطا و هزینه/مصرف فقط در صورت داده معتبر |
| محدودیت‌ها | همه quota/cooldownهای AI/OCR/STT/Quiz/Jozve، validation واحدها، تغییر فوری و ثبت قبل/بعد بدون secret |
| ارسال همگانی | قابلیت فعلی عکس/کپشن، پیش‌نمایش، تأیید تعداد مخاطب، job با idempotency، progress/failure/cancel و rate limit؛ ارسال مستقیم در HTTP handler ممنوع |
| تنظیمات | خوشامدگویی فعال/غیرفعال، متن و پیش‌نمایش با قالب واقعی؛ تنظیمات مجاز موجود |
| فروشگاه | مدیریت کامل دسته/محصول/محتوا/وضعیت/مقصد با شرایط انتشار فاز دو |
| ادمین‌ها | نقش عادی/اصلی، افزودن/تغییر/حذف مجاز، حفاظت آخرین main admin، شناسه محیطی غیرقابل ویرایش |
| خطا و ممیزی | خطاهای اخیر/تجمیعی، فیلتر، زمان و correlation id، اطلاعات حساس ماسک/حذف |
| بکاپ و سلامت | اجرای بکاپ فوری، وضعیت بکاپ دوره‌ای، health، نتایج integrity و restore drill؛ دانلود DB زنده ممنوع |

- ابتدا matrix قابلیت‌های موجود در handlerها و routeهای وب + نقش و contract هر عملیات، سپس استخراج use-case واقعی؛ پس از هر ماژول parity test بین Telegram و HTTP.
- مسیر /admin و /api/v1/admin/...؛ تقسیم routerها بر اساس دامنه. تمام درخواست‌ها session + role + banned check، deny-by-default؛ هر mutation Origin/CSRF، revision یا idempotency، audit، محدودیت ورودی؛ خطای 401/403/409/429/503 مشخص. GET بدون side effect. عملیات حساس main-admin + تأیید مجدد هویت؛ حذف یا تنزل آخرین main admin ممنوع.
- برای broadcast و ارسال رسانه: durable job/outbox و worker ربات؛ تحویل at-least-once با مدیریت نتیجه نامعلوم، نه ادعای exactly-once Telegram. آپلود محدود MIME/حجم، نام فایل امن، کنترل دسترسی و بدون token Telegram در مرورگر.
- [ ] نقش‌ها و shell پنل، مسیرهای read-only و dashboard/users/health.
- [ ] mutation کاربران و محدودیت‌ها، تنظیمات و مدیریت ادمین با audit.
- [ ] تجهیزات و تعمیرات با shared repository/ledger، media adapter، تست simultaneous edit بین bot/web.
- [ ] سرویس‌ها و فروشگاه با use-caseهای فاز ۲/۳، secret UI write-only.
- [ ] ارسال همگانی و job status، خطاها و بکاپ؛ ماتریس کامل parity.
- [ ] E2E هر نقش، CSRF/IDOR/banned/revoke، دو مرورگر و mobile، undo/409، دوبار کلیک و failure injection.
- معیار پایان: همه قابلیت‌های فعلی مدیریتی ربات معادل عملی وب داشته باشند؛ هیچ دکمه نمایشی بدون backend، هیچ bypass نقش، و هیچ قابلیت قبلی حذف نشود.

## ۹. فاز پنج — اعتبارسنجی، استقرار و تحویل

- [ ] CI: ruff، pytest، database audit، read-only compare، frontend lint/typecheck/build، Playwright و گزارش عدم regression. ممیزی dependency و secret scan بدون چاپ secret؛ رفع ریسک‌ها بر اساس severity.
- [ ] تست load نماینده برای خواندن تجهیزات، quota مشترک، قفل SQLite، درخواست AI، media upload، و job؛ هدف عددی بر اساس ظرفیت واقعی VPS، نه تخمین بی‌پشتوانه.
- [ ] staging با داده sanitized، migration و restore drill؛ سرویس‌های مستقل bot/API/Next.js، HTTPS/reverse proxy same-origin، API_ORIGIN داخلی، rate limit برای auth/AI/admin/upload، request limit، timeout، egress policy و health monitoring. Uvicorn access log و proxy log نباید query/token را افشا کنند.
- [ ] backup و rollback با شناسه release و schema compatibility؛ production DB از Git overwrite نشود. log rotation، permissions، فایل‌های secret و مسیر بکاپ پایدار.
- [ ] مرور دستی همه مسیرها و کلاینت‌های Telegram، UI screenshot قبل/بعد، آزمون accessibility و content audit علمی. انتشار feature flag فروشگاه فقط با شرایط فاز دو؛ provider سفارشی فقط با SSRF enforcement.
- [ ] تأیید readiness واقعی، migration و smoke test، انتشار کنترل‌شده و بررسی خطا. هیچ گزارش آمادگی production قبل از شواهد staging/CI/restore و smoke واقعی.

### تعیین تکلیف PRهای قبلی (ممیزی ۱۵ دسامبر ۲۰۲۶)

۱۱ PR باز (#20–30) با main مقایسه شدند. همه بر پایه SHA قدیمی `00f9681` هستند. وضعیت mergeability فعلی: #20/#21 و #25–30 دارای conflict (`dirty`)؛ #22–24 از نظر GitHub clean، اما draft و بدون review رسمی‌اند. PR23–30 یک زنجیره خطی‌اند؛ اختلاف commit بین headها به‌ترتیب 2، 8، 3، 3، 1، 2 و 3 commit است. هر PR بعدی تغییرات قبلی را در خود دارد؛ PR30 را نباید یکجا روی main ادغام کرد.

| PR | تصمیم اجرایی |
|---|---|
| #19 | انجام شد: انتقال اصلاح‌شده به main در 3e7ca68؛ CI #49547715091: 1258 passed؛ PR بسته شد، بدون merge شاخه قدیمی |
| #20 | بازیابی نقش چند ادمین اصلی و حفاظت آخرین ادمین؛ سازگاری با policy مشترک و وب، در نخستین نیاز زیرساختی |
| #21 | بررسی هم‌پوشانی منوی سرویس‌ها با #26؛ انتقال فقط بخش منحصربه‌فرد |
| #22 | طرح فنی مرجع؛ نکات لازم در همین سند، بدون افزودن MD موازی |
| #23 | schema و repository رجیستری؛ ۶ commit مستقل، انتقال به shared core و migration |
| #24 | رمزگذاری و چرخش کلید؛ ۲ commit افزایشی |
| #25 | دریافت امن کلید؛ ۸ commit افزایشی؛ هماهنگی با auth و HTTPS وب |
| #26 | پنل provider/model؛ ۳ commit افزایشی؛ مجوز مشترک و منوی سرویس |
| #27 | router متنی؛ ۳ commit افزایشی؛ سازگاری با use-case مشترک bot/web |
| #28 | تست اتصال مدل؛ ۱ commit افزایشی |
| #29 | OCR/Vision؛ ۲ commit افزایشی |
| #30 | STT/Audio؛ ۳ commit افزایشی |

در PRهای #20–30 هیچ review رسمی یا inline review comment ثبت نشده است؛ بنابراین هیچ‌کدام تأیید کد محسوب نمی‌شوند. #22 فقط سند معماری 507 خطی است و محتوای لازم آن در برنامه مادر نگه‌داری می‌شود؛ MD موازی وارد main نمی‌شود. #23/#24 نامزد استخراج مرحله‌ای Registry و Secret Store هستند؛ #25–30 به‌دلیل conflict و انباشت تغییرات باید با ترتیب dependency بازبینی و روی main فعلی بازسازی شوند. #20/#21 نیز پس از حل تعارض و تطبیق policy ادمین/وب بررسی می‌شوند. PRها فعلاً باز بمانند؛ پس از انتقال کامل بخش لازم به main، تست و ثبت commit متناظر، PR مربوط به‌عنوان superseded/انتقال‌یافته بسته شود. حذف شاخه فقط پس از اثبات حفظ تغییرات لازم و عدم وابستگی سایر شاخه‌ها. تست موفق تاریخی PR جای تست روی main فعلی را نمی‌گیرد. این ممیزی ساختاری است، نه تأیید خط‌به‌خط یا امنیتی همه کدهای PR.

## ۱۰. شیوه اجرا

ترتیب: فاز صفر و تثبیت taxonomy → وب عمومی → زیرساخت فروشگاه → AI Registry → پنل کامل ادمین وب → staging/release. مبانی مشترک auth/roles/schema در اولین نیاز استخراج شوند؛ توسعه فروشگاه و registry به انتشار تجاری وابسته نیست. هر فاز شامل پژوهش تکمیلی و بررسی کد مرتبط، تغییر کوچک قابل بازگشت، تست هدفمند، CI کامل، بازبینی diff و رفع نقص است. فقط موارد اثبات‌شده تیک بخورند. تمام پیاده‌سازی و commitهای جدید مستقیماً روی main انجام شوند؛ شاخه کاری یا PR جدید نسازید. پیش از هر تغییر، head و CI مبنا را بررسی کنید. تغییرات PRهای قدیمی را با مقایسه سه‌طرفه و diff افزایشی، به‌صورت انتخابی با معماری فعلی تطبیق دهید؛ فایل فعلی را با نسخه قدیمی overwrite نکنید. تغییر پرریسک ابتدا روی کپی/محیط تست اعتبارسنجی شود، سپس commit کوچک اتمیک روی main، CI و در صورت شکست اصلاح یا revert؛ بدون force push. فایل گزارش جدید ایجاد نشود؛ خلاصه commit و وضعیت CI مرجع پیشرفت‌اند. اگر داده خارجی/مجوز/سرور موجود نیست، آن قسمت را مسدود ثبت کنید و بخش مستقل را ادامه دهید؛ هیچ نتیجه تست، قیمت، ضمانت یا قابلیت واقعی اختراع نشود.

### ورودی‌های لازم پیش از فعال‌سازی

username عمومی پشتیبانی، شرح کوتاه و کامل و شرایط حقیقی پنج پیشنهاد، مجوز عرضه و پرداخت منطبق؛ دسترسی staging/VPS و دامنه/TLS؛ کلیدهای آزمایشی provider تحت کنترل مالک. نبود این موارد مانع طراحی و تست mock نیست، اما مانع انتشار یا تست زنده است.
