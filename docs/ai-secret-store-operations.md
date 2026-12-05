# راهنمای عملیاتی AI Secret Store

## دامنه

این بخش، زیرساخت رمزگذاری و نگه‌داری امن API Keyهای Provider را فراهم می‌کند. هنوز فرم HTTPS یا مسیر ورود Secret به پنل تلگرام متصل نشده است؛ Secret نباید در پیام، فرمان، callback یا لاگ تلگرام دریافت شود. تا زمان تکمیل ورودی امن، فراخوانی نوشتن Secret فقط از کد داخلی/ابزار کنترل‌شده مجاز است.

وابستگی رمزنگاری از قبل در فایل requirements نصب و pin شده است: cryptography. این بخش نسخهٔ LiteLLM را تغییر نمی‌دهد.

## متغیرهای محیطی

- AI_CREDENTIALS_ACTIVE_KEY_VERSION: نسخه‌ای که رمزگذاری‌های جدید با آن انجام می‌شوند؛ نمونه: v1.
- AI_CREDENTIALS_MASTER_KEY_V1: کلید ۳۲ بایتی، پس از Base64 encoding.
- نسخه‌های قدیمی‌تر باید تا پایان چرخش و تأیید بازیابی Backup در Environment باقی بمانند.

برای تولید کلید ۳۲ بایتی تصادفی روی محیط امن:

~~~sh
python -c 'import base64,secrets; print(base64.b64encode(secrets.token_bytes(32)).decode("ascii"))'
~~~

خروجی فرمان را در Secret Manager یا Environment محافظت‌شدهٔ سرور قرار دهید. مقدار واقعی کلید را در Git، SQLite، backup دیتابیس، issue، پیام تلگرام یا لاگ قرار ندهید. فایل .env در سرور باید فقط در اختیار کاربر سیستم‌عامل اجرای بات باشد و مجوز دسترسی محدود داشته باشد. کلید Master باید جدا از users.db و جدا از Backup دیتابیس نگه‌داری و Backup امن مستقلی داشته باشد.

در نمونهٔ تنظیمات مخزن، فقط نام متغیرها به‌صورت comment دیده می‌شود؛ هیچ کلید پیش‌فرضی وجود ندارد.

## رفتار امنیتی

- AES-256-GCM با کلید ۳۲‌بایتی و Nonce تصادفی ۱۲‌بایتی استفاده می‌شود.
- AAD شامل شناسه Provider و نسخهٔ قالب است؛ انتقال ciphertext از یک Provider به Provider دیگر قابل‌قبول نیست.
- HMAC fingerprint برای تطبیق امن metadata و نمایش اثرانگشت استفاده می‌شود؛ خود API Key یا چهار رقم انتهایی آن برگردانده نمی‌شود.
- Repository عمومی Provider فقط fingerprint را برمی‌گرداند؛ ciphertext، nonce و key version در خروجی عمومی قرار ندارند.
- در نبود کلید، نسخهٔ نامعتبر، خرابی ciphertext یا شکست احراز اصالت، عملیات fail-closed است.
- فعال‌سازی Provider و Model، decrypt معتبر را بررسی می‌کند؛ صرف وجود BLOB در دیتابیس برای فعال‌سازی کافی نیست.
- جایگزینی Secret با یک UPDATE اتمیک انجام می‌شود؛ شکست پیش از Commit credential قبلی را حفظ می‌کند.
- رشته‌های Python immutable هستند؛ پاک‌سازی قطعی Secret از حافظه تضمین‌پذیر نیست. کد طول عمر مقدار را کوتاه نگه می‌دارد و آن را log نمی‌کند.

## چرخش Master Key

چرخش باید ابتدا روی کپی دیتابیس و در پنجرهٔ نگه‌داری آزمایش شود. این عملیات از یک تراکنش SQLite با BEGIN IMMEDIATE استفاده می‌کند و اگر هر Secret قدیمی قابل رمزگشایی/احراز اصالت نباشد، کل تراکنش rollback می‌شود.

1. از users.db با روش سازگار با SQLite/WAL بکاپ بگیرید؛ صرفاً کپی‌کردن فایل .db حین نوشتن کافی نیست.
2. کپی دیتابیس را در مسیر جدا قرار دهید و با متغیر USERS_DB_PATH به همان کپی اشاره کنید.
3. کلید قدیمی (مثلاً AI_CREDENTIALS_MASTER_KEY_V1) را نگه دارید؛ کلید جدید را با نسخهٔ تازه اضافه کنید و AI_CREDENTIALS_ACTIVE_KEY_VERSION را به v2 تغییر دهید.
4. روی کپی دیتابیس، حالت dry-run را اجرا کنید. این فرمان تمام Secretها را باز می‌کند و صحت GCM و fingerprint را بررسی می‌کند، اما هیچ ردیفی را تغییر نمی‌دهد:

~~~sh
PYTHONPATH=src python tools/rotate_ai_provider_credentials.py
~~~

5. پس از تأیید dry-run و Backup، روی کپی دیتابیس اعمال را اجرا کنید:

~~~sh
PYTHONPATH=src python tools/rotate_ai_provider_credentials.py --apply
~~~

6. مقدار secret_key_version و تعداد ردیف‌ها را بررسی کنید، سرویس را با کلید جدید آزمایش کنید و Restore Drill از Backup را انجام دهید.
7. کلید قدیمی را تا پایان تأیید Restore و دورهٔ بازگشت نگه دارید. حذف زودهنگام کلید قدیمی می‌تواند credentialهای باقی‌مانده در Backup را غیرقابل‌بازیابی کند.

اجرای این ابزار روی دیتابیس زنده یا VPS از طرف این تغییر انجام نمی‌شود. پیش از هر اجرای واقعی باید مسیر فایل، Environment، Backup و برنامهٔ بازگشت به‌صورت عملی تأیید شوند.

## محدوده‌های عمداً اجرا‌نشده

- فرم HTTPS، نشست یک‌بارمصرف و محافظت CSRF هنوز پیاده‌سازی نشده است.
- هیچ API Key از Environment فعلی به دیتابیس منتقل نمی‌شود.
- Runtime Router هنوز Secret را به LiteLLM تزریق نمی‌کند.
- OCR و STT در این فاز مصرف‌کنندهٔ Secret Store نیستند.


## فرم HTTPS یک‌بارمصرف دریافت کلید Provider

نسخهٔ فعلی، endpoint امن و سرویس ساخت نشست را فراهم می‌کند؛ اتصال دکمهٔ «افزودن/جایگزینی کلید» به UI مدیریت Provider در مرحلهٔ پنل API انجام می‌شود. هیچ فرمان یا پیام تلگرام نباید متن API Key را دریافت کند. نقطهٔ ورود داخلی برای ایجاد لینک، تابع `create_secret_intake_session(provider_id, created_by=telegram_user_id)` در `services/ai_secret_intake.py` است. این تابع فقط برای `is_main_admin()` نشست می‌سازد و token خام را فقط یک‌بار برمی‌گرداند. تابع `build_secret_intake_url(public_url, token)` از ماژول `ai_secret_intake_web` لینک نهایی را می‌سازد.

### تنظیمات و فعال‌سازی

این قابلیت به‌صورت پیش‌فرض خاموش است. ابتدا یک hostname اختصاصی HTTPS در reverse proxy تنظیم کنید و دو مسیر زیر را بدون تغییر URI به سرویس loopback هدایت کنید:

- `GET /ai-secret/setup`
- `POST /ai-secret/submit`

سپس فقط این متغیرها را در Environment سرویس قرار دهید:

- `AI_SECRET_INTAKE_ENABLED=true`
- `AI_SECRET_INTAKE_PUBLIC_URL=https://secrets.example.com` — فقط origin روی HTTPS استاندارد (پورت 443)، بدون path یا query.
- `AI_SECRET_INTAKE_PORT=8765` — پورت محلی؛ سرویس روی `127.0.0.1` گوش می‌دهد.

نمونهٔ حداقلی Nginx (TLS و گواهی در server block همین hostname مدیریت می‌شوند):

~~~nginx
location = /ai-secret/setup {
    access_log off;
    client_max_body_size 12k;
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Authorization $http_authorization;
    proxy_set_header Connection "";
}

location = /ai-secret/submit {
    access_log off;
    client_max_body_size 12k;
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Authorization $http_authorization;
    proxy_set_header Connection "";
}
~~~

برای این دو مسیر access log را غیرفعال کنید؛ body درخواست، header احراز هویت و مقدارهای فرم نباید log شوند. سرویس query string را نیز رد می‌کند. سرویس از `X-Forwarded-For` برای تصمیم امنیتی استفاده نمی‌کند؛ proxy باید `Host` و `X-Forwarded-Proto` را خودش overwrite کند. قبل از فعال‌سازی، مطمئن شوید hostname فقط از HTTPS در دسترس است و مسیرهای بالا به مقصد دیگری route نمی‌شوند. خود سرویس access log را غیرفعال می‌کند و فقط روی loopback bind می‌شود؛ آن را مستقیماً به اینترنت expose نکنید.

### چرخه و مرزهای امنیتی

1. درخواست ساخت لینک فقط از main admin پذیرفته می‌شود؛ لینک برای یک Provider مشخص و ۱۰ دقیقه معتبر است.
2. token تصادفی ۲۵۶‌بیتی فقط در fragment URL قرار می‌گیرد (`#token`)، نه path یا query. مرورگر fragment را در GET ارسال نمی‌کند؛ JavaScript آن را فوراً از نوار آدرس/history حذف و سپس در `Authorization: Bearer` می‌فرستد.
3. دیتابیس فقط SHA-256 token hash را نگه می‌دارد. صدور لینک تازه برای همان Provider لینک pending قبلی را باطل می‌کند.
4. بررسی اعتبار token، رمزگذاری AES-GCM، جایگزینی credential، مصرف token و ثبت audit در یک `BEGIN IMMEDIATE` transaction انجام می‌شود. دو submission هم‌زمان نمی‌توانند یک token را دوبار مصرف کنند.
5. API Key فقط در body درخواست HTTPS به backend می‌رسد؛ وارد query، URL، cookie، Telegram، log یا جدول plaintext نمی‌شود. پس از Commit، صفحه مقدار ورودی را پاک می‌کند.
6. Origin باید دقیقاً با origin تنظیم‌شده برابر باشد؛ CORS باز نمی‌شود. محدودیت اندازهٔ body، CSP، no-store، no-referrer، منع iframe و MIME sniffing فعال است.
7. نشست نامعتبر، منقضی، مصرف‌شده یا لغوشده پاسخ یکسان می‌گیرد تا وضعیت token افشا نشود. خطاهای داخلی فقط با نوع exception ثبت می‌شوند، نه متن exception یا ورودی درخواست.

### نکات استقرار

- تا قبل از نصب و تست reverse proxy واقعی، قابلیت را خاموش بگذارید؛ تنظیم HTTPS در اپلیکیشن جایگزین TLS واقعی نیست.
- پس از تغییر DNS، گواهی، proxy یا port، ابتدا با یک Provider آزمایشی و یک API Key قابل‌لغو آزمایش کنید.
- لینک را فقط در گفت‌وگوی خصوصی با main admin به اشتراک بگذارید؛ هرکس bearer link را داشته باشد می‌تواند آن را یک‌بار مصرف کند.
- در صورت نامشخص‌بودن نتیجهٔ submission (مثلاً قطع ارتباط پس از ارسال)، وضعیت را در پنل بررسی و در صورت نیاز لینک جدید صادر کنید؛ لینک قبلی پس از Commit قابل استفاده نیست.
- این PR هنوز دکمهٔ UI تلگرام برای ایجاد و ارسال لینک را اضافه نمی‌کند؛ آن بخش همراه صفحهٔ CRUD Provider/Model متصل خواهد شد.
