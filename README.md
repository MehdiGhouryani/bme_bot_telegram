# بات تلگرامی تجهیزات پزشکی (BME)

بات تلگرامی برای دانشجویان مهندسی پزشکی: معرفی و آموزش تجهیزات پزشکی، پرسش از هوش مصنوعی، تشخیص متن از عکس (OCR)، تبدیل ویس به متن، ساخت کوییز از جزوه، و پنل مدیریت برای ادمین‌ها.

## ساختار پروژه

```
bme_bot_telegram/
├── src/bme_bot/        کد برنامه (handlers، services، db، utils، keyboards)
├── tests/              تست‌ها (pytest)
├── data/               محتوای JSON: منوهای تجهیزات، پرامپت‌ها، FAQ
├── content/rewrites/   متن منبع ۷۸ دستگاه (ورودی ابزارهای tools/)
├── tools/              ابزارهای دیتابیس تجهیزات
├── assets/             تصاویر
├── .env.example        نمونه‌ی تنظیمات (به .env کپی شود)
└── requirements.txt
```

## نصب

1. Python 3.13 (روی این نسخه تست شده است).
2. ساخت محیط مجازی و نصب وابستگی‌ها:
   ```
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. ساخت فایل تنظیمات و پرکردن آن:
   ```
   cp .env.example .env
   ```
   `Token` (از @BotFather) و `ADMIN_CHAT_ID` الزامی‌اند. برای هوش مصنوعی کافی است کلید حداقل یکی از providerهای پیکربندی‌شده (Gemini، Groq یا OpenRouter) تنظیم شود؛ نبودن کلید Gemini مانع استفاده از fallbackهای دارای کلید نیست. کلیدهای OCR و STT اختیاری‌اند و لایه‌ای که کلید نداشته باشد رد می‌شود.
4. برای تبدیل ویس به متن روی سرور لینوکسی: `sudo apt install ffmpeg`
5. دیتابیس تجهیزات: فایل نسخه‌بندی‌شده‌ی `medical_device.db` همراه مخزن است و پس از `git clone` در ریشه‌ی پروژه قرار دارد. در صورت نیاز مسیرش را با `EQUIPMENT_DB_PATH` در `.env` مشخص کنید. فایل `users.db` خودکار ساخته می‌شود.

## اجرا

```
PYTHONPATH=src python -m bme_bot.app
```

## توسعه و تست

نصب ابزارهای توسعه و تست (جدا از وابستگی‌های Runtime):

```
pip install -r requirements-dev.txt
```

اجرای کل تست‌ها:

```
PYTHONPATH=src python -m pytest -q tests
```

**هشدار:** تست‌ها فایل‌های `users.db`، `medical_device.db`، پوشه‌ی `logs/` و `quiz_archive.jsonl` را در ریشه‌ی پروژه می‌سازند یا باز می‌کنند. روی سروری که داده‌ی واقعی دارد، تست را در ریشه‌ی پروژه اجرا نکنید؛ از یک کپی جدا استفاده کنید.

## دیتابیس تجهیزات (`medical_device.db`)

جدول `information`: هر دستگاه یک ردیف دارد. ستون‌های متنی شامل معرفی، انواع، ساختار، عملکرد، مزایا و معایب، ایمنی و تکنولوژی‌های مشابه هستند. ستون `photo` تصویر معرفی دستگاه را نگه می‌دارد (BLOB یا شناسه‌ی `file_id` تلگرام). ادمین از دکمه‌های جداگانه‌ی «ویرایش متن معرفی» و «افزودن/تغییر تصویر» استفاده می‌کند؛ تغییر تصویر متن معرفی را دست‌نخورده می‌گذارد و شناسه‌ی فایل تلگرام در همان ستون ذخیره می‌شود.

ابزارها (از ریشه‌ی پروژه اجرا شوند):

- بررسی تطابق دیتابیس با قرارداد کد. کد خروج ۱ یعنی خطا وجود دارد:
  ```
  PYTHONPATH=src python tools/check_equipment_db.py medical_device.db
  ```
- اعمال متن‌های `content/rewrites/` روی یک کپی:
  ```
  python tools/apply_rewrites.py medical_device.db medical_device_new.db content/rewrites
  ```
- افزودن ردیف‌های جدید (فقط برای نام‌هایی که در دیتابیس نیستند):
  ```
  python tools/add_rows.py medical_device.db medical_device_new.db <پوشه‌ی فایل‌های rewrite>
  ```
- `tools/send_rich_samples.py`: ابزار دستی برای مقایسه‌ی نمایش راست‌چین در تلگرام. این ابزار پیام واقعی به چت ادمین اول می‌فرستد.

**نکته:** `medical_device.db` عمداً در Git نگهداری می‌شود و نسخه‌ی موجود در مخزن، نسخه‌ی مرجعِ قابل‌بازیابی است. ادمین‌ها می‌توانند متن‌ها را از داخل بات ویرایش کنند (دکمه‌ی ✏️)؛ این تغییرات ابتدا فقط در فایل دیتابیس روی VPS ذخیره می‌شوند و خودکار به GitHub نمی‌روند. برای ثبت آن‌ها در مخزن، ابتدا از دیتابیس زنده با SQLite Backup API یک snapshot سازگار بگیرید، صحت آن را بررسی کنید و سپس نسخه‌ی snapshot را به‌عنوان تغییر جدید commit/push کنید. هنگام اجرای ربات، فایل زنده را هم‌زمان با Git جابه‌جا یا با نسخه‌ی مخزن جایگزین نکنید.

## استقرار روی VPS

1. کد را از GitHub بگیرید:
   ```
   git clone <آدرس-مخزن> /root/bme_bot_telegram
   ```
2. محیط مجازی و `pip install -r requirements.txt` (مرحله‌ی نصب).
3. فایل `.env` را روی سرور بسازید و پر کنید. این فایل هرگز نباید وارد گیت شود.
4. فایل `medical_device.db` با clone از Git دریافت می‌شود. پیش از اجرای بات، وجود فایل و سلامت SQLite را بررسی کنید؛ برای نمونه با `sqlite3 medical_device.db 'PRAGMA integrity_check;'` که باید `ok` برگرداند. در صورت تنظیم `EQUIPMENT_DB_PATH`، همان مسیر را بررسی کنید.
5. اجرا. نمونه‌ی یک سرویس systemd (تست‌نشده؛ بسته به سرور تنظیم کنید):
   ```
   [Unit]
   Description=BME Telegram bot
   After=network-online.target

   [Service]
   WorkingDirectory=/root/bme_bot_telegram
   Environment=PYTHONPATH=src
   ExecStart=/root/bme_bot_telegram/.venv/bin/python -m bme_bot.app
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```

## بکاپ

- `users.db`: بکاپ هفتگی خودکار (تنظیم با `BACKUP_*` در `.env`). فایل بکاپ به چت ادمین‌ها ارسال می‌شود.
- `medical_device.db`: بکاپ فشردهٔ هفتگی با SQLite Backup API، به‌صورت محلی در `backups/equipment/` نگه‌داری می‌شود (پیش‌فرض ۴ نسخه؛ قابل تنظیم با `EQUIPMENT_BACKUP_*`). محتوای دیتابیس به تلگرام ارسال نمی‌شود. برای تغییرات مهم، داشتن یک کپی خارج از همان سرور نیز توصیه می‌شود.

## امنیت

- `.env`، دیتابیس‌های runtime مانند `users.db`، فایل‌های موقت SQLite (`*-journal`، `*-wal` و `*-shm`)، `logs/`، `backups/` و `quiz_archive.jsonl` در `.gitignore` هستند. استثنا: فایل ریشه‌ی `medical_device.db` عمداً نسخه‌بندی و در Git نگهداری می‌شود. فایل `.env` و کلیدهای API را هرگز commit نکنید.
- توکن بات را در هیچ فایل، پیام یا گیت قرار ندهید. اگر منتشر شد، فوراً از @BotFather عوضش کنید.


### مقایسه‌ی نسخه‌ی دیتابیس سرور با نسخه‌ی مخزن (فقط خواندنی)

پس از تهیه‌ی یک snapshot از دیتابیس سرور، از ریشه‌ی پروژه اجرا کنید:

\`\`\`bash
PYTHONPATH=src python tools/compare_equipment_db.py /path/to/server-medical_device.db \\
  --reference medical_device.db \\
  --json-output /tmp/equipment-db-comparison.json
\`\`\`

این ابزار هیچ تغییری در دیتابیس‌ها نمی‌دهد و متن محتوا، شناسه‌ی عکس تلگرام و بایت‌های تصویر را در گزارش نمی‌نویسد؛ فقط نوع داده، طول، خالی‌بودن و SHA-256 هر فیلد را برای مقایسه ثبت می‌کند. فایل JSON خروجی را می‌توان برای بررسی ارسال کرد. برای snapshot سازگار از دیتابیس در حال استفاده، از SQLite Backup API استفاده کنید؛ فایل زنده را دستی کپی نکنید، مگر این‌که بات متوقف باشد.


## بررسی امن بکاپ و Snapshot دیتابیس زنده (پیش از Deploy)

این دو ابزار برای اجرای دستی و کنترل‌شده روی VPS یا یک میزبان امن در نظر گرفته شده‌اند. هیچ‌کدام دیتابیس اصلی را تغییر نمی‌دهند.

### ۱) ساخت Snapshot سازگار از دیتابیس در حال استفاده

ابتدا مسیر واقعی دیتابیس را از تنظیمات سرویس بررسی کنید و سپس خروجی را به یک مسیر جدید و خالی بدهید. ابزار منبع را با SQLite `mode=ro` باز می‌کند و از Backup API استفاده می‌کند؛ فایل مقصد نباید از قبل وجود داشته باشد:

```bash
python tools/create_readonly_sqlite_snapshot.py \
  /absolute/path/to/medical_device.db \
  /tmp/medical_device.snapshot.db
```

برای `users.db` نیز همین ابزار قابل استفاده است. فایل Snapshot را پس از ساخت، با روش امن مورد استفادهٔ سرور به میزبان بررسی منتقل کنید؛ توکن بات، فایل `.env` یا اطلاعات ورود را منتقل نکنید.

### ۲) مقایسهٔ دیتابیس تجهیزات VPS با نسخهٔ مرجع

روی میزبان بررسی، از ریشهٔ مخزن اجرا کنید:

```bash
PYTHONPATH=src python tools/compare_equipment_db.py /path/to/medical_device.snapshot.db \
  --reference medical_device.db \
  --json-output /tmp/equipment-db-comparison.json
```

کد خروج غیرصفر، خطای ساختاری یا ناتوانی در مقایسه را نشان می‌دهد. گزارش شامل متن محتوا، شناسهٔ فایل تلگرام یا بایت عکس نیست؛ برای بررسی، فقط گزارش JSON را به اشتراک بگذارید.

### ۳) Restore Drill بکاپ‌ها بدون دست‌زدن به دیتابیس زنده

بکاپ‌های فشرده را به مسیر امن میزبان بررسی منتقل کنید و اجرا کنید:

```bash
PYTHONPATH=src python tools/verify_db_backups.py \
  --users-backup /path/to/users-backup.db.gz \
  --equipment-backup /path/to/medical_device-backup.db.gz \
  --json-output /tmp/restore-drill-report.json
```

ابزار هر آرشیو را در یک `TemporaryDirectory` جداگانه باز می‌کند، CRC کامل gzip و سقف اندازهٔ استخراج را بررسی می‌کند، `PRAGMA quick_check` را اجرا می‌کند و جدول‌ها/ستون‌های لازم نسخهٔ فعلی برنامه را تطبیق می‌دهد. هیچ migration یا repair اجرا نمی‌شود و فایل restored پس از گزارش حذف می‌شود. سقف پیش‌فرض اندازهٔ دیتابیس بازشده برای هر آرشیو ۲ گیگابایت است؛ در صورت نیاز می‌توان آن را با `--max-uncompressed-mb` تنظیم کرد.

مسیر `--json-output` باید یک فایل جدا از هر دو آرشیو ورودی باشد؛ ابزار مسیر یکسان، symlink یا hard link به فایل بکاپ را رد می‌کند تا گزارش نتواند بکاپ را بازنویسی کند. گزارش ابتدا در فایل موقت خصوصی نوشته و سپس به‌صورت اتمیک منتشر می‌شود. خود آرشیوهای ورودی فقط خوانده می‌شوند.

**شرط توقف:** تا وقتی Snapshot واقعی VPS مقایسه نشده و Restore Drill روی فایل‌های بکاپ واقعی هر دو دیتابیس موفق نشده است، دیتابیس تولیدی را جایگزین نکنید و سرویس را Deploy/Restart نکنید. اگر گزارش schema از کمبود migration خبر داد، ابتدا فقط روی یک کپی ایزوله بررسی و اصلاح کنید؛ این ابزار عمداً migration را اجرا نمی‌کند.
