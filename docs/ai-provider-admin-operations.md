# راهنمای پنل مدیریت AI Provider و Model

این پنل از مسیر زیر در دسترس ادمین اصلی است:

/admin → مدیریت سرویس‌ها → مدیریت API و مدل‌ها

تمام callbackها و پیام‌های متنی این فرم در سمت سرور دوباره با is_main_admin() کنترل می‌شوند. پنهان‌بودن دکمه به‌تنهایی مرز امنیتی محسوب نمی‌شود.

## مدیریت Provider

در فهرست Providerها، وضعیت اتصال و وجود Credential به‌صورت خلاصه نمایش داده می‌شود. هیچ API Key، fingerprint یا ciphertext در پیام تلگرام نمایش داده نمی‌شود.

برای افزودن Provider:

1. نام نمایشی را وارد کنید.
2. نوع Provider را انتخاب کنید.
3. Protocol را انتخاب کنید: openai_compatible یا litellm.
4. API Base را به‌صورت HTTPS وارد کنید؛ برای endpoint پیش‌فرض - بفرستید.

Provider جدید همیشه غیرفعال ساخته می‌شود. API Base در UI فقط HTTPS را می‌پذیرد و local/private IP literal، localhost، دامنه‌های پسونددار local/internal، query و fragment را رد می‌کند. این کنترل ورودی، جایگزین کنترل DNS و مقصد در زمان اجرای درخواست‌های شبکه‌ای نیست؛ در فاز Runtime Router باید SSRF protection و اعتبارسنجی resolve مقصد نیز پیاده شود.

در جزئیات Provider می‌توان نام و API Base را ویرایش کرد، Modelها را مدیریت کرد، Credential جدید ثبت کرد یا وضعیت Provider را تغییر داد. فعال‌سازی Provider فقط در صورت وجود Credential رمزگذاری‌شده و احراز اصالت موفق مجاز است.

## ثبت یا جایگزینی Credential

دکمهٔ «ثبت کلید API» فقط وقتی لینک صادر می‌کند که این Environmentها آماده باشند:

- AI_SECRET_INTAKE_ENABLED=true
- AI_SECRET_INTAKE_PUBLIC_URL=https://<hostname>
- کلید master فعال Secret Store در Environment موجود و معتبر باشد.

سرویس intake باید پشت reverse proxy واقعی با TLS باشد و فقط روی loopback اجرا شود. تا قبل از تنظیم، آزمون و تأیید reverse proxy، قابلیت را خاموش نگه دارید.

لینک فقط در گفت‌وگوی خصوصی ادمین اصلی ارسال می‌شود. لینک bearer و محرمانه است، ۱۰ دقیقه اعتبار دارد و یک‌بار مصرف است. API Key را در Telegram، log، query string یا فایل Repository وارد نکنید. برای جزئیات شبکه و نمونهٔ reverse proxy به docs/ai-secret-store-operations.md مراجعه کنید.

## مدیریت Model

Model به یک Provider مشخص متصل است و با دو ورودی ساخته می‌شود:

- شناسهٔ دقیق Model در سرویس Provider
- نام نمایشی در پنل

Model جدید غیرفعال ساخته می‌شود. پیش‌فرض قابلیت‌ها: Chat روشن، Vision خاموش، Audio input / Transcription خاموش، سقف خروجی بدون override. از صفحهٔ جزئیات می‌توان قابلیت‌ها، نام نمایشی و حداکثر توکن خروجی را تغییر داد.

فعال‌سازی Model تنها وقتی پذیرفته می‌شود که Provider فعال باشد و Credential آن با کلید master جاری احراز اصالت شود.

## مدیریت Route

Routeهای seedشدهٔ فعلی:

- general — پرسش عمومی
- quiz — کوییز
- jozve — جزوه‌ساز
- vision — OCR و استخراج متن از تصویر
- audio — تبدیل فایل صوتی به متن (STT)

برای Routeهای general/quiz/jozve فقط Modelهای Chat-compatible، Route مستقل vision فقط Modelهای دارای قابلیت Vision، و Route مستقل audio فقط Modelهای دارای قابلیت Audio input/Transcription را می‌پذیرد. وضعیت و ترتیب این Routeها مستقل از یکدیگر است. بازچینی اولویت با یک تراکنش اتمیک در SQLite ذخیره می‌شود.

## مرز این مرحله

پنل Provider/Model، Runtime Router را برای Routeهای متنی و Route مستقل vision در OCR/Vision پیکربندی می‌کند. ترتیب مدل‌ها و Legacy fallback برای هر Route جداگانه ذخیره می‌شوند.

موارد باقی‌مانده خارج از این مرحله:

- نصب و آزمون egress proxy/firewall و کنترل redirect در محیط Production؛ DNS validation در برنامه به‌تنهایی جلوی DNS rebinding را نمی‌گیرد.
- نصب و آزمون egress proxy/firewall و کنترل redirect در محیط Production؛ DNS validation در برنامه به‌تنهایی جلوی DNS rebinding را نمی‌گیرد.
- آماده‌سازی و آزمون reverse proxy واقعی TLS برای Secret Intake؛ تا آن زمان intake باید خاموش بماند.

OCR/Vision و STT/Audio هرکدام Route مستقل دارند. مدل‌های STT با LiteLLM `atranscription` یا endpoint سازگار با OpenAI Audio Transcriptions فراخوانی می‌شوند؛ مسیرهای Legacy نیز تا زمان تغییر صریح تنظیم fallback حفظ می‌شوند.


## آزمون کنترل‌شدهٔ اتصال Provider

در جزئیات هر Model دکمهٔ «تست اتصال» وجود دارد. اجرا دو مرحله دارد: ابتدا صفحهٔ تأیید نشان داده می‌شود و فقط پس از تأیید صریح ادمین اصلی، درخواست واقعی ارسال می‌شود.

- درخواست فقط شامل یک system prompt و پیام کاربری ثابت، خروجی حداکثر ۸ توکن و timeout ده‌ثانیه‌ای است؛ متن کاربر یا محتوای گفت‌وگو وارد آن نمی‌شود.
- آزمون، Provider و Model غیرفعال را نیز می‌تواند بررسی کند؛ هیچ وضعیت فعال‌سازی یا Route را تغییر نمی‌دهد.
- هر Provider به‌صورت اتمیک در SQLite رزرو می‌شود و برای ۶۰ ثانیه دوباره قابل آزمایش نیست؛ این کنترل میان چند پردازش نیز اعمال می‌شود.
- نتیجه فقط شامل نام‌های نمایشی snapshot، زمان، latency، موفقیت و یکی از دسته‌های خطای مجاز است. متن exception، پاسخ مدل، API Key و اطلاعات درخواست ذخیره نمی‌شوند.
- برای Modelهای Chat از پیام ثابت استفاده می‌شود؛ برای Modelهای Audio یک WAV کوتاه و بی‌صدا به endpoint transcription فرستاده می‌شود. هیچ محتوای کاربر به آزمون وارد نمی‌شود.
- این مسیر مستقیماً LiteLLM را صدا می‌زند و به quota/usage روزانهٔ کاربران متصل نیست؛ بااین‌حال ممکن است Provider هزینهٔ اندکی برای درخواست واقعی دریافت کند.
- تست DNS/HTTPS همان کنترل Runtime Router را اجرا می‌کند. این کنترل به‌تنهایی DNS rebinding/redirect را حل نمی‌کند؛ محدودیت egress در سطح شبکه همچنان برای Production لازم است.

