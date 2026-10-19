# تغییرات نسبت به نسخه‌ی قبلی

## کد

- **callback_data کوتاه شد.** فیلد `line` از callback دکمه‌های تجهیزات حذف شد تا از سقف ۶۴ بایتی تلگرام رد نشود (خطای `Button_data_invalid`). فرمت قدیمی با سه فیلد هنوز پشتیبانی می‌شود، پس دکمه‌های پیام‌های قدیمی کار می‌کنند. (`handlers/equipment_callbacks.py`، `keyboards/menu_builder.py`، `equipment_tree.py`، `handlers/equipment_admin_edit.py`)
- **بررسی طول callback هنگام بارگذاری منو.** اگر یکی از callbackها از ۶۴ بایت بیشتر شود، برنامه از ابتدا بالا نمی‌آید (`equipment_tree.py`).
- **تبدیل Rich به Markdown قدیمی.** وقتی ارسال Rich شکست بخورد، متن به Markdown قدیمی تبدیل و در صورت بلندبودن (بیش از ۴۰۹۶ کاراکتر) تکه‌تکه می‌شود (`utils/legacy_markdown.py`).
- **circuit breaker.** کلاس `utils/circuit_breaker.py` اضافه شد، اما هنوز در هیچ جای برنامه استفاده نشده است.
- **معرفی بدون عکس.** اگر ردیف معرفی متن داشته باشد ولی عکس نداشته باشد، متن بدون عکس نمایش داده می‌شود (به‌جای خطای «سرویس موقتاً در دسترس نیست»).
- **وابستگی:** `pytz==2026.5` صریحاً به `requirements.txt` اضافه شد. قبلاً فقط از وابستگی APScheduler می‌آمد.

## تست‌ها

- ۳ فایل تست جدید: `test_callback_invariants.py`، `test_legacy_markdown.py`، `test_circuit_breaker.py`.
- تست‌های `test_equipment_tree.py` و `test_handler_registration.py` با فرمت جدید callback به‌روز شدند.
- نتیجه: ۷۶۵ تست پاس، ۱ skip.

## ابزارهای دیتابیس

- `tools/check_equipment_db.py` به‌روز شد.
- `tools/apply_rewrites.py` و `tools/add_rows.py` به `tools/` منتقل شدند و مسیر ثابت محیط توسعه از آن‌ها حذف شد.
- `tools/send_rich_samples.py` بدون تغییر منتقل شد.

## محتوا

- متن ۷۸ دستگاه بازنویسی شد (`content/rewrites/`). این متن منبع است، و دیتابیس نهایی دقیقاً همین متن را دارد.
- هشت فایل تکراری که در `patch_db_tools/` بودند حذف شدند. محتوایشان با `content/rewrites/` یکسان بود.

## ساختار مخزن

- `.gitignore`: الگوهای داده‌ی زمان اجرا (`*.db`، `*.sqlite`، `quiz_archive.jsonl`) اضافه شد. قبلاً `users.db` قابل commit بود.
- `README.md`: جای README قبلی (یک خط) نوشته شد.
