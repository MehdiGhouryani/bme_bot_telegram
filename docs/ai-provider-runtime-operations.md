# راهنمای Runtime Router برای AI Providerها

## دامنه

Runtime Router، مسیر درخواست‌های متنی سه Route رجیستری را به AI Providerها متصل می‌کند:

- general: پرسش معمولی کاربر و پرسش مدیریتی
- quiz: ساخت کوییز
- jozve: ساختاردهی متن استخراج‌شده از صوت

برچسب مصرف/گزارش (usage_label) از Route جداست. مقدارهای ask و admin هر دو به general می‌روند، اما در گزارش مصرف به‌صورت جدا ثبت می‌شوند.

OCR/Vision از Route مستقل vision در Registry استفاده می‌کند و هنوز Google Vision/Azure و مدل‌های Legacy environment-based را به‌عنوان fallback حفظ می‌کند. مسیر STT همچنان مسیر transcription مستقل خود را دارد.

## چرخهٔ یک درخواست

1. در ابتدای درخواست، تنظیمات Route و Modelهای فعال بر اساس capability همان Route خوانده می‌شوند؛ general/quiz/jozve از Chat و vision از Vision استفاده می‌کند. در مرحلهٔ پیش‌بررسی handler فقط metadata رجیستری خوانده می‌شود و DNS یا Secret رمزگشایی نمی‌شود؛ مقصد شبکه فقط یک‌بار در Snapshot همان درخواست بررسی می‌شود.
2. از این داده‌ها یک Snapshot محلی و تغییرناپذیر ساخته می‌شود. Snapshot فقط شناسه‌ها و metadata عمومی Provider/Model را دارد؛ API Key در آن نگه‌داری نمی‌شود.
3. مدل‌های Registry به‌ترتیب priority امتحان می‌شوند. برای هر مدل، Secret Store همان لحظه Credential مربوط به Provider را رمزگشایی می‌کند.
4. شناسهٔ مدل و Credential فقط در همان فراخوانی LiteLLM استفاده می‌شوند؛ هیچ مقدار سراسری مثل litellm.api_key یا mutable global برای کلید Provider تغییر نمی‌کند.
5. اگر مدل شکست بخورد، مدل بعدی Route امتحان می‌شود. در صورت فعال بودن Legacy fallback، زنجیرهٔ قدیمی Environment پس از تمام گزینه‌های Registry اجرا می‌شود.
6. درخواست‌های جدید Snapshot تازه می‌خوانند؛ درخواست در حال اجرا با Snapshot خودش ادامه می‌دهد و وسط کار با تغییر پنل عوض نمی‌شود.

نام مدل در گزارش مصرف برای مسیر Registry به شکل پایدار registry:<provider_id>:<model_id> ثبت می‌شود تا دو حساب مستقل با شناسهٔ external یکسان با هم ادغام نشوند.

## قرارداد Provider و LiteLLM

نسخهٔ LiteLLM در requirements.txt روی 1.94.1 pin شده است. ارتقای آن باید تغییر مستقل با تست سازگاری باشد.

برای protocol نوع openai_compatible، شناسهٔ مدل با prefix ثابت openai/ ساخته می‌شود و api_base همان Base URL تنظیم‌شده است. مسیر endpoint به‌صورت دستی به api_base اضافه نمی‌شود. برای protocol نوع litellm، prefix فقط از allowlist کد می‌آید؛ هیچ ماژول یا adapter دلخواه از دیتابیس بارگذاری نمی‌شود.

api_key و api_base به همان فراخوانی litellm.acompletion پاس داده می‌شوند. تست integration در tests/test_ai_runtime_router.py دو Credential متفاوت را به یک LiteLLM 1.94.1 محلی می‌فرستد و header Authorization را بررسی می‌کند.

## اعتبارسنجی API Base و SSRF

پیش از استفاده، API Base سفارشی باید HTTPS باشد، username/password، query و fragment نداشته باشد و hostname آن local نباشد. IP literal فقط در صورت global/public بودن پذیرفته می‌شود. برای hostname نیز DNS resolve می‌شود و وجود حتی یک پاسخ non-global باعث رد مقصد می‌شود. Resolve timeout محدود دارد.

این بررسی در زمان ساخت Snapshot انجام می‌شود، اما به‌تنهایی در برابر DNS rebinding بین مرحلهٔ resolve و اتصال LiteLLM تضمین کامل نمی‌دهد؛ redirect یا رفتار شبکه‌ای لایهٔ پایین نیز باید در مرز استقرار کنترل شود. برای استقرار Production، reverse proxy/egress gateway یا firewall باید اتصال خروجی را به مقصدهای عمومی HTTPS محدود کند و redirect به مقصد تأییدنشده را نپذیرد. تا پیش از نصب این کنترل شبکه‌ای، Providerهای سفارشی را روی محیط حساس فعال نکنید.

هیچ URLای نباید API Key، username/password یا token در query داشته باشد. متن exceptionهای Registry/LiteLLM نیز ثبت نمی‌شود؛ فقط نوع خطا و شناسه‌های داخلی Provider/Model در لاگ می‌آیند.

## Timeout و fallback

- timeout هر مدل، حداقل AI_REQUEST_TIMEOUT_SECONDS و timeout همان Route است.
- سقف کل زنجیره، حداقل AI_CHAIN_TIMEOUT_SECONDS و timeout همان Route است.
- max_output_tokens مدل، در صورت تعیین‌شدن، سقف خروجی درخواست را کمتر می‌کند و هرگز سقف عمومی config را افزایش نمی‌دهد.
- اگر Route وجود نداشته باشد یا خواندن Registry شکست بخورد، Runtime به‌صورت fail-safe فقط زنجیرهٔ قدیمی Environment را حفظ می‌کند.
- اگر Route صریحاً غیرفعال باشد، مدل‌های Registry آن Route اجرا نمی‌شوند.
- اگر include_legacy_fallback خاموش باشد، پس از شکست/نبود مدل‌های Registry به زنجیرهٔ Environment برنمی‌گردد.
- اگر fallback روشن باشد، ترتیب اجرای آن همیشه Registry priority سپس Legacy Environment است.

Circuit breaker هر مدل Registry با provider_id و model_id کلید می‌خورد تا دو Provider مستقل با یک نام مدل مشترک نشوند. Circuit breaker مدل‌های Legacy همان کلید قدیمی ai:<model> را حفظ می‌کند.

## چرخش و نگه‌داری کلید

Credential در users.db به‌صورت رمزگذاری‌شده نگه‌داری می‌شود. کلید master باید در Environment خارج از دیتابیس باشد و همراه backup رمزگذاری‌شدهٔ دیتابیس، نسخهٔ لازم master key نیز در یک محل امن و جداگانه نگه‌داری شود. ابزار rotation ابتدا dry-run است؛ کلید قدیمی را تا زمان تأیید backup و restore حذف نکنید.

Runtime هیچ API Key را به پنل تلگرام، log یا telemetry نمی‌فرستد. پیام ثبت کلید فقط از intake HTTPS یک‌بارمصرف استفاده می‌کند و باید تا زمان آماده‌بودن reverse proxy واقعی خاموش باشد.

## خارج از این مرحله

- اتصال آزمون واقعی Provider از UI و ثبت نتیجه در ai_provider_test_runs
- Circuit-breaker tuning، retry/backoff اختصاصی per provider و دسته‌بندی دقیق خطاها
- STT/Audio migration
- policy مدیریت Providerهای فاقد credential یا مدل‌های Vision/Audio
- reverse proxy، DNS، egress gateway و firewall عملیاتی VPS

پنل Provider/Model، فعال‌سازی، اولویت و fallback را در Registry ذخیره می‌کند؛ Runtime Router تنظیمات general/quiz/jozve و Route مستقل vision را مصرف می‌کند. STT همچنان مسیر مستقل خود را دارد.


## OCR/Vision Registry Route

Route با کلید `vision` فقط Modelهای دارای capability برابر `supports_vision` را می‌پذیرد؛ داشتن قابلیت Chat الزامی نیست. ادمین اصلی این مدل‌ها را از پنل Routeها اضافه و اولویتشان را مستقل تنظیم می‌کند.

در زنجیرهٔ پیش‌فرض OCR، ترتیب Google Vision و Azure حفظ شده و سپس `registry_vision` قبل از Groq/Gemini قدیمی اجرا می‌شود. `OCR_PROVIDER_ORDER` همچنان ترتیب را کنترل می‌کند. خاموش‌کردن Legacy fallback در Route vision، فقط fallback مدل‌های environment-based قدیمی Groq/Gemini را متوقف می‌کند؛ Google Vision و Azure چون APIهای اختصاصی OCR هستند همچنان تابع ترتیب OCR باقی می‌مانند.

برای Registry models، Credential درست پیش از فراخوانی از Secret Store رمزگشایی می‌شود و فقط در همان درخواست LiteLLM با api_key/api_base استفاده می‌شود. خروجی توکن با سقف عمومی و سقف مدل محدود است و usage با برچسب مستقل `ocr_vision` ثبت می‌شود. OCR/Vision از Routeهای Chat یا STT جدا می‌ماند.
