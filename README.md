# StudentsBME

اکوسیستم آموزشی مهندسی پزشکی شامل ربات تلگرام فعلی و وب‌اپی که در همین مخزن توسعه داده خواهد شد.

## وضعیت پروژه

- **Telegram bot:** کد و قابلیت‌های فعلی در src/bme_bot/ حفظ می‌شوند.
- **Shared core:** کاتالوگ و breadcrumb دسته‌ها، JSON loader، repository خواندنی تجهیزات، use-case فهرست/جزئیات و use-case مشترک AI با رزرو سهمیه در `src/studentsbme/` پیاده‌سازی شده‌اند.
- **Web application:** هنوز API و رابط کاربری وب ساخته نشده‌اند؛ توسعه‌ی لایه‌ی مشترک در جریان است.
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
- pytest و GitHub Actions

## اجرا

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env

مقادیر لازم مانند Token و ADMIN_CHAT_ID را در .env تنظیم کنید. سپس:

    PYTHONPATH=src python -m bme_bot.app

## تست

    pip install -r requirements-dev.txt
    PYTHONPATH=src python -m pytest -q tests

تست‌ها را در محیط توسعه یا روی کپی مستقل اجرا کنید، نه در پوشه‌ای که دیتابیس عملیاتی VPS در آن قرار دارد.

## داده و ایمنی

- medical_device.db دیتابیس مرجع محتوای تجهیزات است و عمداً در Git نسخه‌بندی می‌شود.
- users.db دیتابیس runtime کاربران و سهمیه‌هاست و نباید وارد Git شود.
- این دو دیتابیس را با هم ادغام یا با یکدیگر جایگزین نکنید.
- هنگام اجرای ربات، فایل دیتابیس زنده را با نسخه مخزن overwrite نکنید.
- برای بکاپ از دیتابیس فعال، از SQLite Backup API استفاده کنید.
- کلیدها و توکن‌ها فقط در متغیرهای محیطی نگه‌داری شوند؛ فایل .env را commit نکنید.

## ساختار

- src/bme_bot/: برنامه و adapterهای ربات تلگرام
- src/studentsbme/: domain، application و infrastructure مشترک، مستقل از Telegram و FastAPI
- data/: منوها و محتوای JSON
- content/rewrites/: منابع محتوای تجهیزات
- tests/: تست‌های خودکار
- tools/: ابزارهای ممیزی، بررسی و بکاپ دیتابیس
- docs/: برنامه مادر MVP

برای ترتیب توسعه وب‌اپ، مرزبندی معماری و معیارهای پذیرش، سند برنامه MVP را مطالعه کنید.
