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

Model جدید غیرفعال ساخته می‌شود. پیش‌فرض قابلیت‌ها: Chat روشن، Vision خاموش، Audio input خاموش، سقف خروجی بدون override. از صفحهٔ جزئیات می‌توان قابلیت‌ها، نام نمایشی و حداکثر توکن خروجی را تغییر داد.

فعال‌سازی Model تنها وقتی پذیرفته می‌شود که Provider فعال باشد و Credential آن با کلید master جاری احراز اصالت شود.

## مدیریت Route

Routeهای seedشدهٔ فعلی:

- general — پرسش عمومی
- quiz — کوییز
- jozve — جزوه‌ساز

برای هر Route، پنل امکان تغییر وضعیت ذخیره‌شدهٔ Route، Legacy fallback، timeout و فهرست Modelهای Chat-compatible را می‌دهد. Modelها را می‌توان اضافه/حذف کرد، در همان Route فعال/غیرفعال کرد و با دکمه‌های بالا/پایین اولویتشان را تغییر داد. بازچینی اولویت با یک تراکنش اتمیک در SQLite ذخیره می‌شود.

## مرز این مرحله

این PR لایهٔ مدیریت و ذخیرهٔ تنظیمات را فراهم می‌کند؛ هنوز Runtime Router به این Registry متصل نشده است. بنابراین تغییر Enabled/Route/Priority در این مرحله به‌تنهایی زنجیرهٔ درخواست‌های فعلی AI را تغییر نمی‌دهد.

همچنین در این مرحله هنوز موارد زیر پیاده نشده‌اند:

- ارسال درخواست آزمایشی به Provider و ثبت نتیجهٔ اتصال از داخل پنل
- تزریق امن Credential به درخواست LiteLLM در Runtime
- اعمال اولویت Routeها روی ترافیک واقعی
- مهاجرت ترافیک OCR و STT
- اعتبارسنجی DNS/SSRF در زمان اتصال شبکه‌ای

این موارد باید در مرحلهٔ Runtime Router و اتصال تست Provider پیاده و جداگانه تست شوند.
