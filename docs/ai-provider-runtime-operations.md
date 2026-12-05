# راهنمای Runtime Router برای AI Providerها

## دامنه

Runtime Router، مسیرهای Chat، Vision و Audio را به AI Providerها متصل می‌کند:

- general: پرسش معمولی کاربر و پرسش مدیریتی
- quiz: ساخت کوییز
- jozve: ساختاردهی متن استخراج‌شده از صوت
- vision: OCR و استخراج متن از تصویر
- audio: تبدیل فایل صوتی به متن (STT)

برچسب مصرف/گزارش (usage_label) از Route جداست. مقدارهای ask و admin هر دو به general می‌روند، اما در گزارش مصرف به‌صورت جدا ثبت می‌شوند.

OCR/Vision از Route مستقل vision و STT از Route مستقل audio در Registry استفاده می‌کنند. هر دو زنجیره هنوز fallbackهای Environment-based خود را حفظ می‌کنند.

## چرخهٔ یک درخواست

1. در ابتدای درخواست، تنظیمات Route و Modelهای فعال بر اساس capability همان Route خوانده می‌شوند؛ general/quiz/jozve از Chat، vision از Vision و audio از Audio input/Transcription استفاده می‌کند. در مرحلهٔ پیش‌بررسی handler فقط metadata رجیستری خوانده می‌شود و DNS یا Secret رمزگشایی نمی‌شود؛ مقصد شبکه فقط یک‌بار در Snapshot همان درخواست بررسی می‌شود.
2. از این داده‌ها یک Snapshot محلی و تغییرناپذیر ساخته می‌شود. Snapshot فقط شناسه‌ها و metadata عمومی Provider/Model را دارد؛ API Key در آن نگه‌داری نمی‌شود.
3. مدل‌های Registry به‌ترتیب priority امتحان می‌شوند. برای هر مدل، Secret Store همان لحظه Credential مربوط به Provider را رمزگشایی می‌کند.
4. شناسهٔ مدل و Credential فقط در همان فراخوانی LiteLLM استفاده می‌شوند؛ هیچ مقدار سراسری مثل litellm.api_key یا mutable global برای کلید Provider تغییر نمی‌کند.
5. اگر مدل شکست بخورد، مدل بعدی Route امتحان می‌شود. در صورت فعال بودن Legacy fallback، زنجیرهٔ قدیمی Environment پس از تمام گزینه‌های Registry اجرا می‌شود.
6. درخواست‌های جدید Snapshot تازه می‌خوانند؛ درخواست در حال اجرا با Snapshot خودش ادامه می‌دهد و وسط کار با تغییر پنل عوض نمی‌شود.

نام مدل در گزارش مصرف برای مسیر Registry به شکل پایدار registry:<provider_id>:<model_id> ثبت می‌شود تا دو حساب مستقل با شناسهٔ external یکسان با هم ادغام نشوند.

## قرارداد Provider و LiteLLM

نسخهٔ LiteLLM در requirements.txt روی 1.94.1 pin شده است. ارتقای آن باید تغییر مستقل با تست سازگاری باشد.

برای protocol نوع openai_compatible، شناسهٔ مدل با prefix ثابت openai/ ساخته می‌شود و api_base همان Base URL تنظیم‌شده است. مسیر endpoint به‌صورت دستی به api_base اضافه نمی‌شود. برای protocol نوع litellm، prefix فقط از allowlist کد می‌آید؛ هیچ ماژول یا adapter دلخواه از دیتابیس بارگذاری نمی‌شود.

api_key و api_base به همان فراخوانی LiteLLM داده می‌شوند: Chat با `acompletion`، OCR/Vision با `acompletion` و STT با `atranscription`. تست‌های integration دو Credential متفاوت را به endpoint محلی LiteLLM 1.94.1 می‌فرستند و Header Authorization را بررسی می‌کنند.

## اعتبارسنجی API Base و SSRF

پیش از استفاده، API Base سفارشی باید HTTPS باشد، username/password، query و fragment نداشته باشد و hostname آن local نباشد. IP literal فقط در صورت global/public بودن پذیرفته می‌شود. برای hostname نیز DNS resolve می‌شود و وجود حتی یک پاسخ non-global باعث رد مقصد می‌شود. Resolve timeout محدود دارد.

این بررسی در زمان ساخت Snapshot انجام می‌شود، اما به‌تنهایی در برابر DNS rebinding بین مرحلهٔ resolve و اتصال LiteLLM تضمین کامل نمی‌دهد؛ redirect یا رفتار شبکه‌ای لایهٔ پایین نیز باید در مرز استقرار کنترل شود. برای استقرار Production، reverse proxy/egress gateway یا firewall باید اتصال خروجی را به مقصدهای عمومی HTTPS محدود کند و redirect به مقصد تأییدنشده را نپذیرد. تا پیش از نصب این کنترل شبکه‌ای، Providerهای سفارشی را روی محیط حساس فعال نکنید.

هیچ URLای نباید API Key، username/password یا token در query داشته باشد. متن exceptionهای Registry/LiteLLM نیز ثبت نمی‌شود؛ فقط نوع خطا و شناسه‌های داخلی Provider/Model در لاگ می‌آیند.

## Timeout و fallback

- timeout هر مدل Chat/Vision حداقل AI_REQUEST_TIMEOUT_SECONDS و timeout همان Route است؛ برای Audio مقدار حداقل STT_REQUEST_TIMEOUT_SECONDS و timeout همان Route اعمال می‌شود.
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
- policy مدیریت Providerهای فاقد credential یا endpointهای فاقد adapter مناسب
- reverse proxy، DNS، egress gateway و firewall عملیاتی VPS

پنل Provider/Model، فعال‌سازی، اولویت و fallback را در Registry ذخیره می‌کند؛ Runtime Router تنظیمات general/quiz/jozve، vision و audio را مصرف می‌کند.


## OCR/Vision Registry Route

Route با کلید `vision` فقط Modelهای دارای capability برابر `supports_vision` را می‌پذیرد؛ داشتن قابلیت Chat الزامی نیست. ادمین اصلی این مدل‌ها را از پنل Routeها اضافه و اولویتشان را مستقل تنظیم می‌کند.

در زنجیرهٔ پیش‌فرض OCR، ترتیب Google Vision و Azure حفظ شده و سپس `registry_vision` قبل از Groq/Gemini قدیمی اجرا می‌شود. `OCR_PROVIDER_ORDER` همچنان ترتیب را کنترل می‌کند. خاموش‌کردن Legacy fallback در Route vision، فقط fallback مدل‌های environment-based قدیمی Groq/Gemini را متوقف می‌کند؛ Google Vision و Azure چون APIهای اختصاصی OCR هستند همچنان تابع ترتیب OCR باقی می‌مانند.

برای Registry models، Credential درست پیش از فراخوانی از Secret Store رمزگشایی می‌شود و فقط در همان درخواست LiteLLM با api_key/api_base استفاده می‌شود. خروجی توکن با سقف عمومی و سقف مدل محدود است و usage با برچسب مستقل `ocr_vision` ثبت می‌شود. OCR/Vision از Routeهای Chat یا STT جدا می‌ماند.


## STT/Audio Registry Route

Route با کلید `audio` فقط Modelهای دارای قابلیت `supports_audio_input` را می‌پذیرد. این قابلیت در پنل به‌عنوان Audio input / Transcription نمایش داده می‌شود؛ داشتن قابلیت Chat الزامی نیست.

در این نسخه، مسیر Registry با LiteLLM `atranscription` و `file=(filename, bytes, mime_type)` اجرا می‌شود؛ فایل اصلی و پسوند واقعی به endpoint می‌رسند، زبان درخواست فارسی (`fa`) است و پاسخ JSON متنی خوانده می‌شود. `api_key` و `api_base` فقط در همان فراخوانی قرار می‌گیرند. برای مدل‌های با protocol نوع `openai_compatible`، API Base باید endpoint سازگار با OpenAI Audio Transcriptions ارائه کند. در protocol نوع `litellm`، نسخهٔ pin‌شدهٔ LiteLLM فقط adapterهای transcription پشتیبانی‌شده در این پروژه (OpenAI، Deepgram و Mistral) را می‌پذیرد؛ providerهای دیگر به‌عنوان مدل Audio این Route پذیرفته نمی‌شوند.

ترتیب پیش‌فرض STT شامل `registry_audio` پس از ElevenLabs و پیش از fallbackهای Legacy است؛ `STT_PROVIDER_ORDER` ترتیب این زنجیره را کنترل می‌کند. خاموش‌کردن Legacy fallback در Route audio، فقط providerهای Environment-based قدیمی را متوقف می‌کند. مدل‌های Registry به‌ترتیب priority خودشان اجرا می‌شوند و Circuit Breaker هر مدل با `provider_id + model_id` مستقل است؛ breaker مشترک روی کل Route قرار نمی‌گیرد.

محدودیت ۲۰ مگابایت فایل، سقف ۲۰ دقیقه برای پیام صوتی، تبدیل OGG/WAV برای providerهای Legacy لازم، deadline کل زنجیره، quota بر پایهٔ audio-second، رزرو/تسویهٔ اتمیک و polling چندمرحله‌ای AssemblyAI حفظ می‌شوند. مسیر جزوه‌ساز همچنان نام واقعی فایل آپلودی را به STT می‌دهد و خروجی STT را جداگانه به Route متنی jozve می‌سپارد.
