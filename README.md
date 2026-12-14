# StudentsBME

اکوسیستم آموزشی مهندسی پزشکی شامل ربات تلگرام فعلی و وب‌اپی که در همین مخزن توسعه داده خواهد شد.

## وضعیت پروژه

- **Telegram bot:** کد و قابلیت‌های فعلی در src/bme_bot/ حفظ می‌شوند.
- **Shared core:** کاتالوگ، JSON loader، repository خواندنی تجهیزات، use-case تجهیزات و AI با مدیریت سهمیه، و policy مشترک ادمین در `src/studentsbme/` پیاده‌سازی شده‌اند.
- **Web API:** نسخه‌ی اولیه‌ی عمومی و فقط‌خواندنی با FastAPI برای تجهیزات، تصاویر و محتوای آموزشی پیاده‌سازی شده است.
- **Web UI:** نسخه اولیه Next.js/React/TypeScript با صفحه اصلی، کتابخانه و جزئیات تجهیزات، آموزش، ورود تلگرام و گفتگوی AI در `web/` ساخته شده است. فهرست اولیه تجهیزات، محتوای آموزش و جزئیات هر تجهیز در سمت سرور render می‌شوند.
- **Telegram sign-in:** جریان لینک یک‌بارمصرف، نشست HttpOnly و خروج پیاده‌سازی شده؛ فقط پس از migration دیتابیس و تنظیم نام کاربری ربات فعال می‌شود.
- **منبع برنامه‌ریزی:** [برنامه مادر MVP](docs/MVP_IMPLEMENTATION_PLAN_FA.md)

## قابلیت‌های فعلی ربات

- کتابخانه و معرفی تجهیزات پزشکی
- پرسش و پاسخ هوش مصنوعی
- OCR و تبدیل گفتار به متن
- آزمون‌ساز و تولید جزوه از صوت
- محتوای آموزشی و FAQ
- مدیریت تعمیرات و نگهداری تجهیزات
- پنل ادمین، سهمیه‌ها، گزارش خطا و بکاپ

## فناوری فعلی

- Python 3.13
- python-telegram-bot 21.4
- SQLite و aiosqlite
- FastAPI 0.168.0 و Uvicorn 0.56.0
- pytest و GitHub Actions

## اجرا

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env

مقادیر لازم مانند Token و ADMIN_CHAT_ID را در .env تنظیم کنید. سپس:

    PYTHONPATH=src python -m bme_bot.app

## اجرای API وب

    PYTHONPATH=src uvicorn bme_web.app:app --host 127.0.0.1 --port 8000

مسیرهای عمومی:

- `/api/v1/health/live` و `/api/v1/health/ready`
- `/api/v1/equipment/categories` و `/api/v1/equipment`
- `/api/v1/equipment/{device_id}` و `/api/v1/equipment/{device_id}/image`
- `/api/v1/education/faq` و `/api/v1/education/components`

مسیرهای ورود Telegram (پس از فعال‌شدن auth):

- `POST /api/v1/auth/telegram/link/start`
- `GET /api/v1/auth/telegram/link/status`
- `POST /api/v1/auth/telegram/link/complete`
- `GET /api/v1/auth/me` و `POST /api/v1/auth/logout`
- `POST /api/v1/ai/ask` — دستیار آموزشی، نیازمند نشست معتبر و provider فعال؛ با `equipment_id` اختیاری برای پاسخ مبتنی بر داده مرجع همان تجهیز
- `POST /api/v1/admin/backups/equipment` — بکاپ فوری دیتابیس تجهیزات، فقط برای ادمین

مسیرهای تجهیزات و آموزش فقط‌خواندنی‌اند؛ ورود و نشست فقط در `users.db` می‌نویسند و هرگز دیتابیس مرجع تجهیزات را تغییر نمی‌دهند. API و سایت باید روی یک origin از reverse proxy ارائه شوند؛ CORS عمداً باز نشده است. برای فعال‌سازی rate limit، نمونه‌های `deploy/nginx/http-limits.conf.example` (در context بخش `http`) و `deploy/nginx/api-locations.conf.example` (در context بخش `server`) را با دامنه و upstream واقعی تطبیق دهید. این فایل‌ها template هستند و تا زمان نصب در Nginx production، محدودیت لبه شبکه فعال محسوب نمی‌شود.

## مهاجرت schema وب

پس از backup گرفتن از `users.db` و با توقف bot/API، migrationهای مختص وب را یک‌بار اجرا کنید:

    PYTHONPATH=src python -m bme_web.migrate

این فرمان فقط جدول‌های `web_auth_requests` و `web_sessions` و جدول تاریخچه `web_schema_migrations` را مدیریت می‌کند؛ schema اصلی ربات همچنان توسط bootstrap فعلی ربات مدیریت می‌شود. در نصب تازه، ابتدا یک‌بار bot را اجرا کنید تا جدول `users` ساخته شود، سپس backup و migration را انجام دهید.

برای فعال‌شدن ورود، مقدار واقعی `WEB_TELEGRAM_BOT_USERNAME` را در محیط تنظیم کنید. کوکی در حالت production به‌صورت Secure، HttpOnly و SameSite=Lax است؛ برای توسعه محلی روی HTTP می‌توان `WEB_COOKIE_SECURE=false` تنظیم کرد. اگر migration یا نام کاربری ربات آماده نباشد، endpointهای auth با 503 غیرفعال می‌مانند و API عمومی همچنان کار می‌کند.

## تست

    pip install -r requirements-dev.txt
    PYTHONPATH=src python -m pytest -q tests

تست‌ها را در محیط توسعه یا روی کپی مستقل اجرا کنید، نه در پوشه‌ای که دیتابیس عملیاتی VPS در آن قرار دارد.

## داده و ایمنی

- medical_device.db دیتابیس مرجع محتوای تجهیزات است و عمداً در Git نسخه‌بندی می‌شود.
- users.db دیتابیس runtime کاربران و سهمیه‌هاست و نباید وارد Git شود.
- این دو دیتابیس را با هم ادغام یا با یکدیگر جایگزین نکنید.
- هنگام اجرای ربات، فایل دیتابیس زنده را با نسخه مخزن overwrite نکنید.
- برای بکاپ از دیتابیس فعال، از SQLite Backup API استفاده کنید؛ کپی خام فایل دیتابیس در حالت WAL معتبر نیست.
- بکاپ فوری تجهیزات از endpoint ادمین، به‌صورت snapshot سازگار، gzip تأییدشده و با مجوز خصوصی روی سرور ذخیره می‌شود؛ محتوای دیتابیس به مرورگر یا تلگرام ارسال نمی‌شود.
- بکاپ ماهانهٔ محلی تجهیزات به‌طور پیش‌فرض روز اول هر ماه ساعت ۰۴:۰۰ تهران توسط JobQueue ربات اجرا می‌شود؛ بنابراین برای اجرای زمان‌بندی، فرایند ربات باید فعال باشد. تنظیمات آن با `EQUIPMENT_MONTHLY_BACKUP_*` قابل تغییر است. بکاپ هفتگی فعلی نیز حفظ شده است.
- کلیدها و توکن‌ها فقط در متغیرهای محیطی نگه‌داری شوند؛ فایل .env را commit نکنید.
- API برای هر درخواست شناسه `X-Request-ID` تولید/اعتبارسنجی می‌کند؛ logها query string، متن گفتگو و tokenها را ثبت نمی‌کنند.
- دستیار وب از provider chain تنظیم‌شده با `AI_PRIMARY_MODEL`، `AI_FALLBACK_MODELS` و کلیدهای provider استفاده می‌کند. درخواست‌ها با رزرو سهمیه مشترک `users.db` و policy ادمین اجرا می‌شوند؛ متن پرسش و پاسخ در telemetry ذخیره نمی‌شود.

## ساختار

- src/bme_bot/: برنامه و adapterهای ربات تلگرام
- src/bme_web/: adapter مستقل FastAPI برای API عمومی
- src/studentsbme/: domain، application و infrastructure مشترک، مستقل از Telegram و FastAPI
- data/: منوها و محتوای JSON
- content/rewrites/: منابع محتوای تجهیزات
- tests/: تست‌های خودکار
- tools/: ابزارهای ممیزی، بررسی و بکاپ دیتابیس
- docs/: برنامه مادر MVP

برای ترتیب توسعه وب‌اپ، مرزبندی معماری و معیارهای پذیرش، سند برنامه MVP را مطالعه کنید.


## اجرای وب‌اپ

در یک ترمینال، API را از ریشه مخزن اجرا کن:

    PYTHONPATH=src uvicorn bme_web.app:app --host 127.0.0.1 --port 8000

در ترمینال دوم:

    cd web
    npm install
    npm run dev

سپس `http://localhost:3000` را باز کن. در حالت توسعه، Next.js درخواست‌های `/api/v1` را به `http://127.0.0.1:8000` می‌فرستد؛ برای تغییر مقصد، `API_ORIGIN` را در محیط فرایند Next تنظیم کن.

برای ساخت production:

    cd web
    npm run lint
    npm run typecheck
    npm run build
    npm start

در production، reverse proxy باید مسیر `/api/v1` را به FastAPI و سایر مسیرها را به Next.js بفرستد. مقدار `API_ORIGIN` در فرایند Next نیز باید به origin داخلی API اشاره کند تا صفحات server-rendered بتوانند داده را دریافت کنند. صفحات جزئیات تجهیزات metadata اختصاصی و canonical دارند؛ اطلاعات عمومی اولیه در HTML سمت سرور قرار می‌گیرند. کوکی نشست و endpointهای تغییردهنده باید روی همان origin مرورگر باقی بمانند.
