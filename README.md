# StudentsBME

اکوسیستم آموزشی مهندسی پزشکی: ربات تلگرام، کتابخانه تجهیزات پزشکی و وب‌اپ فارسی.

## ساختار

- `src/bme_bot/`: ربات تلگرام و adapterهای آن
- `src/studentsbme/`: منطق و زیرساخت مشترک
- `src/bme_web/`: API وب (FastAPI)
- `web/`: رابط Next.js / TypeScript
- `data/` و `content/rewrites/`: محتوای آموزشی
- `tests/` و `tools/`: تست، ممیزی و ابزارهای عملیاتی
- [برنامه مادر توسعه](docs/MVP_IMPLEMENTATION_PLAN_FA.md): دامنه، تصمیم‌های فنی و معیارهای تحویل
- [دستورالعمل عامل‌های AI](AGENTS.md): قواعد معماری، ایمنی داده، ترتیب اجرا و اعتبارسنجی

## اجرای محلی

Python 3.13، Node.js 22+ و FFmpeg مورد نیازند.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

تنظیمات واقعی ربات و سرویس‌ها را فقط در محیط محلی قرار دهید.

```sh
PYTHONPATH=src python -m bme_bot.app
```

API و رابط وب را در ترمینال‌های جداگانه اجرا کنید:

```sh
PYTHONPATH=src uvicorn bme_web.app:app --host 127.0.0.1 --port 8000
```

```sh
cd web
npm ci
npm run dev
```

وب: `http://localhost:3000`. برای API داخلی، `API_ORIGIN` قابل تنظیم است.

### ورود تلگرام

پس از ایجاد جدول users توسط ربات، از دیتابیس کاربران بکاپ بگیرید و با توقف سرویس‌ها migration را اجرا کنید:

```sh
PYTHONPATH=src python -m bme_web.migrate
```

`WEB_TELEGRAM_BOT_USERNAME` را تنظیم کنید. کوکی Secure در production الزامی است؛ فقط برای HTTP محلی می‌توان `WEB_COOKIE_SECURE=false` تعیین کرد. تنظیمات استقرار و محدودیت درخواست در برنامه مادر آمده‌اند.

### پنل مدیریت و فروشگاه آزمایشی

بعد از ورود با حساب ادمین تلگرام، از منوی حساب به `/admin` بروید. فروشگاه در `/admin/shop` زیرمجموعه پنل است. برای آزمایش از کپی مجزای دیتابیس کاربران استفاده کنید. مسیرهای `WEB_USERS_DB_PATH` و `USERS_DB_PATH` باید به همان کپی اشاره کنند. پس از آماده‌سازی کاربران و نشست‌ها، با توقف نویسندگان اجرا کنید.

```sh
PYTHONPATH=src python -m bme_web.shop_migrate
```

برای ربات آزمایشی، `SHOP_TESTERS` فهرست شناسه‌های تلگرام با جداکننده ویرگول است و پیش‌فرض خالی دارد. در پیش‌نویس طرح را فعال و ظرفیت را مثبت کنید. `SHOP_TEST_TOMAN` نرخ نمونه صحیح و `SHOP_TEST_AT` زمان ثبت آن بر حسب ثانیه یونیکس است. برای تغییر نرخ، هر دو را هنگام راه‌اندازی مجدد ربات آزمایشی تنظیم کنید. نرخ پس از ۶۰۰ ثانیه منقضی می‌شود. `SHOP_SUPPORT` نام کاربری اختیاری بدون @ است. در گفتگوی خصوصی از /start وارد شوید. ارسال کد کامل TEST-… سفارش خودتان را بازیابی می‌کند. هیچ پرداخت واقعی انجام نمی‌شود.

در سفارش آزمایشی، مشتری می‌تواند یک درخواست پشتیبانی باز ثبت کند. مدیر در `/admin/shop/orders` صف درخواست‌ها، جزئیات سفارش و وضعیت اعلان‌های آزمایشی را می‌بیند و با نشست تازه درخواست را می‌بندد. صف اعلان هنوز به ارسال‌کننده یا پردازشگر خودکار متصل نیست؛ وضعیت `review` به بررسی دستی نیاز دارد. وضعیت پذیرش و کارهای باقی‌مانده در برنامه مادر ثبت شده است.

## اعتبارسنجی

```sh
pip install -r requirements-dev.txt
ruff check src
PYTHONPATH=src python tools/check_equipment_db.py medical_device.db
PYTHONPATH=src python -m pytest -q tests
cd web
npm ci
npm run lint
npm run typecheck
npm run build
```

## داده و ایمنی

- `medical_device.db`: دیتابیس مرجع تجهیزات، نسخه‌بندی‌شده؛ نسخه عملیاتی روی سرور ممکن است تغییر کرده باشد.
- `users.db`: داده عملیاتی، سهمیه و نشست‌ها؛ خارج از Git.
- فایل‌های زنده را overwrite یا با هم ادغام نکنید. بکاپ سازگار با WAL فقط با SQLite Backup API.
- فایل‌های `.env`، کلیدها، لاگ‌ها و بکاپ‌ها نباید commit شوند.
- در production، API و وب از یک origin، پشت HTTPS و reverse proxy با rate limit اجرا شوند؛ نمونه‌ها در `deploy/nginx/` هستند. تست و migration ابتدا روی محیط جداگانه انجام شوند.
