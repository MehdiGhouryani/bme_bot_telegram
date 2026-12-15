# StudentsBME — برنامه اجرایی وب‌اپ

> **وضعیت فعلی:** ۵۳ مورد از ۶۳ مورد قابل‌شمارش تکمیل شده‌اند (حدود ۸۴٪ چک‌لیست؛ وزن‌دهی‌شده نیست). مرحله صفر، یک و دو تکمیل‌اند. مرحله سه Backend، ۱۳/۱۴ مورد تکمیل دارد؛ فعال‌سازی rate limit روی reverse proxy واقعی باقی است. مرحله چهار Frontend، ۱۶/۱۷ مورد تکمیل دارد؛ Hero سه‌بعدی تا دریافت لوگوی برداری به تعویق افتاده است.
> **شاخه:** `main`  
> **مبنای بررسی کد:** `87d31a7906ca3d29684cfd4877e5889292bb35b5`  
> **آخرین commit کد اعتبارسنجی‌شده:** `87d31a7906ca3d29684cfd4877e5889292bb35b5`  
> **تاریخ بازبینی:** ۱۴۰۵/۰۹/۲۴  
> **CI آخرین commit کد:** موفق — ۱۲۱۴ تست Python، صفر Skip و ۹ هشدار؛ ESLint، TypeScript و Next.js production build نیز موفق؛ نصب Frontend با `npm ci` — [مشاهده GitHub Actions](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49412791322)

این سند تنها برنامه اجرایی وب‌اپ است. README فقط برای معرفی و اجرای ربات نگه داشته می‌شود. سند یا فایل Markdown جدید نسازید مگر نیاز فنی واقعی و مشخصی وجود داشته باشد.

### ادامه بازبینی تعمیرات — ۱۵ دسامبر ۲۰۲۶

- مبنای پیش از اصلاح: `6a0e0cf`، GitHub Actions #704 موفق (Python، frontend، database audit).
- اصلاحات روی `main`: `e102a3b`، `4b7761d`، `6fa59f8`، `0019f5e`.
- متن ذخیره‌شده همراه رسانه تا **۴۰۹۶ واحد UTF-16** معتبر است؛ محدودیت ۱۰۲۴ فقط هنگام ارسال **کپشن مستقیم تلگرام** اعمال می‌شود. ارسال متن جداگانه حفظ می‌شود.
- پیش‌نمایش جایگزینی رسانه با محدودیت ذخیره‌سازی یکسان شد و `update_caption` تنها مقدار Boolean می‌پذیرد؛ تست مرزی UTF-16 و ورودی غیرBoolean افزوده شد.
- CI آخرین Commit در زمان ثبت این یادداشت **در انتظار تأیید** است: [Actions #708](https://github.com/MehdiGhouryani/bme_bot_telegram/actions/runs/49436449014).
- گام بعدی: بررسی و تفکیک `maintenance_repository.py`، تست هم‌زمانی چندفرایندی و شکست تراکنش/rollback، سپس بازبینی API و وب؛ بدون استقرار Production.

---

## ۱. هدف محصول و فرض اجرایی

توسعه مخزن فعلی به اکوسیستم **StudentsBME** با دو رابط:

- **Telegram Bot:** قابلیت‌ها، کاربران، داده‌ها و روند فعلی حفظ شوند.
- **Web App:** تجربه مرورگری مستقل، واکنش‌گرا و فارسی برای محتوای مهندسی پزشکی و ابزارهای آموزشی.

فرض کاری فعلی، وب‌سایت مستقل است؛ نه صرفاً Telegram Mini App. در صورت نیاز، امکان افزودن Mini App به‌عنوان پوسته/ورودی دیگر در آینده باز می‌ماند.

**اصل اصلی:** ربات و وب‌اپ باید از use-caseها و منطق مشترک استفاده کنند. منطق کسب‌وکار را در دو مجموعه Handler و API جداگانه کپی نکنید. در عین حال، برای رسیدن به این هدف کل ربات را یک‌باره بازنویسی نکنید.

## ۲. وضعیت واقعی کد فعلی

### پشته و اجرا

- Python 3.13 و `python-telegram-bot 21.4`
- اجرای ربات با polling
- SQLite و `aiosqlite`
- CI با pytest و GitHub Actions؛ workflow فعلی روی commit مبنا موفق است.
- سرویس AI مبتنی بر LiteLLM و زنجیره providerهای جایگزین
- سرویس‌های جداگانه AI، OCR و STT در `src/bme_bot/services/`

### داده‌ها و مسئولیت‌ها

| بخش | نقش |
|---|---|
| `medical_device.db` | محتوای تجهیزات و رسانه‌های ثابت؛ نسخه‌بندی‌شده در Git |
| `users.db` | کاربران، سهمیه‌ها، تنظیمات و اطلاعات runtime؛ نباید وارد Git شود |
| `equipment_menu.json` | درخت دسته‌بندی و اتصال شناسه دستگاه‌ها به منوها |
| `equipment_repository.py` | خواندن/ویرایش فیلدهای تجهیز و تصویر |
| `maintenance_repository.py` | زیربخش‌ها، آیتم‌های تعمیرات، revision و عملیات ممیزی |
| `usage_limit_helper.py` | سهمیه، cooldown و رزرو اتمیک مصرف |
| `equipment_operation_ledger.py` | ثبت idempotent عملیات و صف ممیزی |
| `data/` | FAQ، محتوای سنسورها/قطعات، promptها و منوی تجهیزات |
| `content/rewrites/` | ۷۸ فایل منبع بازنویسی محتوای تجهیزات؛ باید با دیتابیس مرجع همگام بمانند |

### مرزهای واقعی کد که در طراحی وب باید رعایت شوند

1. **کتابخانه تجهیزات هنوز API-ready نیست.** `equipment_repository.py` فعلاً متدهای جزئیات، متن فیلد و ویرایش را دارد؛ متدهای امن فهرست، جست‌وجو و صفحه‌بندی باید اضافه شوند. ورودی کاربر نباید به نام ستون یا SQL آزاد تبدیل شود.
2. **دسته‌بندی‌ها در دیتابیس نیستند.** منبع ساختار دسته‌بندی `data/equipment_menu.json` و منطق `equipment_tree.py` است. API باید شناسه‌های دستگاه را با رکوردهای `information` تطبیق دهد و داده ناسازگار را آشکار کند.
3. **adapter درخت تجهیزات هنوز تنظیمات ربات را می‌خواند؛ منطق کاتالوگ مستقل شده است.** `bme_bot.equipment_tree` فقط مسیر `data/equipment_menu.json` را از `bme_bot.config` می‌گیرد و قرارداد callback تلگرام را حفظ می‌کند. اعتبارسنجی ساختار و دسترسی به دسته‌ها/اکشن‌ها در `studentsbme.catalog.equipment_tree` با مسیر صریح و بدون وابستگی به تنظیمات انجام می‌شود.
4. **رابط آموزشی هنوز در Handler تلگرام است، ولی بارگذاری داده جدا شده است.** `handlers/education.py` همچنان مسئول پیام و کیبورد تلگرام است؛ خواندن JSON از `studentsbme.content.json_loader` انجام می‌شود. وب باید loader مشترک را مستقیم مصرف کند و Handler را import نکند.
5. **سرویس AI از Handler جداست، اما جریان کامل AI نیست.** `ai_service.ask` قابل استفاده مجدد است؛ بااین‌حال رزرو سهمیه، تکمیل/آزادسازی رزرو، ثبت مصرف و پیام‌رسانی در `handlers/ai_assistant.py` orchestration شده‌اند. این جریان باید به use-case مشترک منتقل شود؛ صرفاً صدا زدن `ai_service.ask` از API کافی نیست.
6. **تنظیمات فعلی متعلق به ربات است.** `bme_bot.config` توکن تلگرام، کلید providerها، مسیر دیتابیس و تنظیمات ربات را با بارگذاری سراسری `.env` مدیریت می‌کند. وب نباید به‌صورت ضمنی این ماژول را به‌عنوان تنظیمات عمومی خود مصرف کند.
7. **adapter ادمین هنوز Telegram-aware است، اما policy عضویت مشترک شده است.** `utils.admin` همچنان cache ادمین‌های ربات و ارسال اعلان را مدیریت می‌کند؛ توابع تشخیص ادمین اصلی/عادی و ادغام شناسه‌ها در `studentsbme.application.admin_policy` قرار دارند. Web باید شناسه‌های static/dynamic خود را به همین policy تزریق کند؛ مخفی‌کردن کنترل‌ها در frontend مجوز محسوب نمی‌شود.
8. **راه‌اندازی دیتابیس در startup ربات انجام می‌شود.** `app._post_init`، `setup_users_database()` و `setup_maintenance_tables()` را اجرا می‌کند. API نباید این bootstrapها را مستقل و هم‌زمان در startup خود اجرا کند.
9. **رسانه‌ها دو مدل متفاوت دارند.** تصویرهای ثابت جدول تجهیزات به‌صورت BLOB در SQLite ذخیره شده‌اند؛ آیتم‌های تعمیرات، `file_id` تلگرام نگه می‌دارند. `file_id` را نمی‌توان مستقیماً به مرورگر داد؛ نمایش وبِ رسانه‌های تعمیرات به media-delivery/storage adapter امن نیاز دارد.
10. **سهمیه AI رزرو اتمیک دارد.** `reserve_ai_usage`، `complete_ai_reservation` و `release_ai_reservation` باید در use-case مشترک حفظ شوند تا درخواست هم‌زمان از وب و ربات سقف مصرف را دور نزند.

### لایه مشترک پیاده‌سازی‌شده

- `src/studentsbme/catalog/equipment_tree.py`: بارگذاری با مسیر صریح، اعتبارسنجی گراف منو و دسترسی به دسته‌ها و اکشن‌ها؛ بدون import از ربات یا frameworkها.
- `src/studentsbme/content/json_loader.py`: loader عمومی UTF-8 JSON با مسیر صریح؛ انتخاب مسیر و cache به caller واگذار شده است.
- `src/bme_bot/equipment_tree.py`: adapter سازگار Telegram که callbackهای قدیمی و محدودیت ۶۴ بایتی همه دکمه‌های منو و اکشن‌ها را حفظ می‌کند.
- `src/bme_bot/handlers/education.py`: پیام‌ها و کیبوردهای تلگرام را مدیریت می‌کند، اما داده FAQ و سنسورها/قطعات را از loader مشترک می‌خواند.
- `src/studentsbme/catalog/models.py`: مدل دامنه `EquipmentRecord` که application و infrastructure هر دو به آن وابسته‌اند؛ جهت وابستگی برعکس نشده است.
- `src/studentsbme/infrastructure/sqlite_equipment_repository.py`: repository خواندنی با اتصال تزریق‌شده، allow-list ستون‌ها، query پارامتری، جست‌وجوی escape‌شده، تشخیص ردیف تکراری و دریافت مستقل تصویر فقط از BLOBهای شناخته‌شده؛ file_id و URL متنی تلگرام/خارجی افشا نمی‌شوند.
- `src/studentsbme/application/equipment_catalog.py`: use-case مستقل از framework برای فهرست مرتب، جست‌وجوی نام/دسته/محتوا، صفحه‌بندی، جزئیات و endpoint-ready دریافت جداگانه تصویر.
- `src/studentsbme/application/ai_assistant.py`: use-case مشترک AI با رزرو سهمیه، اجرای provider تزریق‌شده، commit/release و ثبت telemetry؛ مدیریت cancellation و معافیت ادمین را هم پوشش می‌دهد. `bme_bot.services.ai_service` همچنان provider adapter فعلی است و exceptionهای مشترک را re-export می‌کند.
- `src/studentsbme/application/admin_policy.py`: policy خالص تشخیص ادمین عادی/اصلی و ادغام شناسه‌ها؛ دریافت شناسه‌ها و storage در adapterها باقی می‌مانند.
- `src/bme_web/`: API مستقل FastAPI با تنظیمات جدا، اتصال فقط‌خواندنی به دیتابیس تجهیزات، health/readiness، تجهیزات، تصاویر، آموزش، ورود Telegram و endpoint دستیار AI.
- `src/bme_web/middleware.py`: request ID و log ساختاریافته بدون query string، بدنه درخواست یا token؛ هدرهای امنیتی پیش‌فرض.
- `src/studentsbme/infrastructure/sqlite_ai_usage_repository.py`: adapter مستقل به همان ledger سهمیه و telemetry دیتابیس کاربران؛ بدون import از ماژول‌های ربات.
- `src/studentsbme/infrastructure/litellm_web_provider.py`: provider مستقل وب با زنجیره fallback، timeout، سقف خروجی و ثبت تجمیعی مصرف token بدون ذخیره متن گفتگو.

### قراردادهای رفتاری ربات که نباید پس‌رفت کنند

- callback تجهیزات سقف ۶۴ بایت تلگرام را رعایت می‌کند و parser همچنان فرمت قدیمی `device:action:line` و فرمت قدیمی دکمه ویرایش ادمین را برای پیام‌های موجود می‌پذیرد.
- اعتبارسنجی درخت منو باید در startup حفظ شود؛ مقصد نامعتبر یا callback بیش‌ازحدطولانی باید پیش از استفاده آشکار شود.
- ارسال محتوای Rich در صورت شکست باید مسیر fallback فعلی Rich → Markdown قدیمی → متن ساده و chunking را حفظ کند.
- در Conversationها از `Update.effective_message` برای ورودی‌هایی که ممکن است پیام معمولی نداشته باشند استفاده شود.
- خطاهای موقت polling شبکه نباید به هشدارهای تکراری و بی‌ارزش تبدیل شوند؛ رفتار retry کتابخانه حفظ شود و برای ارسال‌هایی که نتیجه تحویلشان نامعلوم است retry کور انجام نشود.
- مسیر مشاهده تعمیرات برای کاربر عادی و ادمین یکسان بماند؛ کنترل مدیریت جدا و فقط برای ادمین نمایش داده شود. پیام موفقیت اضافه پس از نمایش عادی ارسال نشود و فقط شکست جزئی به کاربر اطلاع داده شود.
- ابزارهای ممیزی دیتابیس در `tools/` حفظ شوند؛ CI فعلی `check_equipment_db.py` و مقایسه read-only دیتابیس را اجرا می‌کند. پیش از هر تغییر دیتابیس مرجع، همین ابزارها و تست‌های مرتبط اجرا شوند.

### قراردادهای تعمیرات و نگهداری که باید حفظ شوند

- چهار زیربخش داخلی `common_failures`، `troubleshooting`، `spare_parts` و `calibration` و محتوای قدیمی آن‌ها با مهاجرت lazy و idempotent حفظ شوند.
- زیربخش سفارشی برای هر دستگاه شناسه opaque با ۱۲۰ بیت تصادفی و کدگذاری base64url دارد؛ تغییر نام نباید شناسه یا آیتم‌ها را تغییر دهد.
- نام نرمال‌شده ۱ تا ۶۴ واحد UTF-16 است و در همان دستگاه، بدون حساسیت به بزرگی/کوچکی حروف لاتین، تکراری نیست.
- زیربخش داخلی قابل حذف نیست؛ زیربخش سفارشی فقط در صورت خالی‌بودن حذف می‌شود. ترتیب زیربخش‌ها و ترتیب آیتم‌ها باید حفظ شوند.
- انواع آیتم فعلی متن، عکس و ویدیو هستند. شناسه و ترتیب آیتم پایدار است؛ جایگزینی رسانه نوع را عوض نمی‌کند. ارسال رسانه بدون کپشن، کپشن قبلی را نگه می‌دارد و کپشن جدید آن را جایگزین می‌کند.
- نوشتن‌ها با تراکنش SQLite، revision برای جلوگیری از ویرایش کهنه، و ledger/outbox برای idempotency و ممیزی انجام می‌شوند.
- مجوز ادمین پیش از شروع و پیش از تأیید نهایی بررسی شود؛ پیش‌نمایش، تأیید صریح، توکن یک‌بارمصرف، تطبیق پیام تأیید و پاک‌سازی stateهای معلق در لغو/timeout حفظ شوند.
- محدودیت ۶۴ بایتی callback_data فقط قرارداد adapter تلگرام است؛ API وب باید شناسه‌های مستقل و پایدار خود را داشته باشد.

### قابلیت‌های فعلی ربات

- کتابخانه و معرفی تجهیزات و تصاویر
- پرسش و پاسخ AI با providerهای جایگزین
- OCR و تبدیل گفتار به متن
- آزمون‌ساز از متن/فایل
- تولید جزوه از صوت
- FAQ و محتوای سنسورها و قطعات
- تعمیرات و نگهداری تجهیزات و رسانه‌های آن
- پنل ادمین، کاربران، سهمیه‌ها، گزارش‌ها، بکاپ و ممیزی

### وضعیت وب در commit مبنا

در commit مبنای بررسی اولیه، API مستقل، فرانت‌اند، `package.json` و پیکربندی build/deploy وب وجود نداشت. این توضیح، baseline تاریخی پیش از اجرای برنامه است. پس از آن، API مستقل FastAPI، ورود تلگرام، دستیار AI، بکاپ ادمین و رابط Next.js اضافه شده‌اند؛ مسیرهای عملیاتی ربات و schema اصلی آن همچنان حفظ شده‌اند.

## ۳. معماری هدف

### ۳.۱. مرزبندی لایه‌ها

```text
StudentsBME
├── Telegram adapter (python-telegram-bot)
├── Web adapter (FastAPI)
└── Web UI (Next.js / React / TypeScript)
          │
          ▼
Shared application / use-cases
          │
          ▼
Repositories and provider adapters
          │
          ├── users.db
          └── medical_device.db
```

### ۳.۲. بسته مشترک

ساختار هدف برای منطق مستقل از رابط:

```text
src/
  bme_bot/                 # adapter تلگرام فعلی؛ حفظ و مهاجرت تدریجی
  studentsbme/
    application/           # use-caseهای مشترک
    domain/                # قواعد و مدل‌های مستقل از UI
    infrastructure/        # repository و provider adapterهای مشترک
  bme_web/
    app.py
    api/
    auth/
    schemas/
    dependencies/
web/
  src/
    app/
    components/
    features/
    lib/
    styles/
  public/
```

این ساختار مقصد تدریجی است؛ همه پوشه‌ها را از ابتدا خالی ایجاد نکنید. ابتدا یک use-case واقعی (AI یا تجهیزات) را با تست به لایه مشترک منتقل کنید، سپس adapter تلگرام و وب را به آن وصل کنید.

**قواعد وابستگی:**

- `studentsbme` نباید Telegram، FastAPI یا React را import کند.
- `bme_web` نباید Handler، keyboard، ConversationHandler یا `utils.admin` را import کند.
- `bme_bot` می‌تواند به‌تدریج use-caseهای مشترک را مصرف کند.
- تنظیمات Bot، Web و providerها جدا و صریح تزریق شوند؛ کلیدها و توکن‌ها در ماژول‌های global رابط‌ها قاطی نشوند.
- route فقط ورودی را اعتبارسنجی و use-case را اجرا کند؛ SQL و منطق سهمیه در route نوشته نشود.

### ۳.۳. فناوری پیشنهادی

- **Backend:** FastAPI، مستقل و async
- **Frontend:** Next.js App Router، React و TypeScript
- **Database:** در MVP همان دو SQLite فعلی، بدون ادغام
- **UI:** فارسی و RTL، mobile-first
- **Deployment:** سه فرایند مستقل برای bot، API و frontend؛ reverse proxy و TLS در لایه استقرار

Next.js برای صفحات عمومی تجهیزات و آموزش، SEO و توسعه UI مناسب است. اگر در مرحله طراحی، نیاز واقعی به SEO وجود نداشت، انتخاب frontend دوباره با هزینه نگهداری سنجیده شود؛ فناوری را صرفاً برای مد روز اضافه نکنید.

## ۴. محدوده MVP

### عمومی و بدون ورود

1. صفحه اصلی و معرفی StudentsBME
2. کتابخانه تجهیزات با دسته‌بندی، جست‌وجو و صفحه‌بندی
3. صفحه جزئیات تجهیز و تصویر
4. FAQ و محتوای سنسورها/قطعات
5. صفحات قابل ایندکس و metadata مناسب

### نیازمند ورود

1. اتصال حساب Telegram به حساب وب
2. دستیار AI با سهمیه و cooldown مشترک
3. صفحه حساب کاربر و نمایش مصرف/سهمیه

بازدید و جست‌وجوی محتوای عمومی نباید کاربر را مجبور به ورود کند. ورود فقط برای امکاناتی لازم باشد که هویت یا سهمیه می‌خواهند.

### خارج از MVP اولیه

OCR، STT، آزمون‌ساز، تولید جزوه از صوت، پنل کامل مدیریت تعمیرات/محتوا، مدیریت کاربران و broadcast در ربات حفظ می‌شوند و بعداً جداگانه ارزیابی و منتقل خواهند شد. حذف یا غیرفعال‌کردن قابلیت سالم ربات برای ساده‌کردن وب مجاز نیست.

## ۵. قرارداد داده و API اولیه

دسته‌بندی‌ها از درخت منو می‌آیند؛ فهرست واقعی دستگاه‌ها از repository دیتابیس. API باید برای شناسه ناموجود یا داده ناسازگار پاسخ کنترل‌شده بدهد.

| روش | مسیر پیشنهادی | دسترسی |
|---|---|---|
| GET | `/api/v1/health/live` | عمومی |
| GET | `/api/v1/health/ready` | داخلی/محدود |
| GET | `/api/v1/equipment/categories` | عمومی |
| GET | `/api/v1/equipment` | عمومی |
| GET | `/api/v1/equipment/{id}` | عمومی |
| GET | `/api/v1/equipment/{id}/image` | عمومی |
| GET | `/api/v1/education/faq` | عمومی |
| GET | `/api/v1/education/components` | عمومی |
| POST | `/api/v1/auth/telegram/link/start` | عمومی با rate limit |
| GET | `/api/v1/auth/telegram/link/status` | نشست موقت |
| GET | `/api/v1/auth/me` | واردشده |
| POST | `/api/v1/auth/logout` | واردشده |
| POST | `/api/v1/ai/ask` | واردشده |
| GET | `/api/v1/usage/me` | واردشده |

قرارداد endpointهای فهرست باید شامل page/limit محدود، sort allow-list، اعتبارسنجی query، پاسخ خطای یکدست و جلوگیری از queryهای پرهزینه باشد. تصویر BLOB به‌صورت پاسخ باینری با MIME درست و ETag/cache headers ارائه شود؛ نه Base64 داخل JSON.

## ۶. ورود و امنیت حساب

**روش پیاده‌سازی‌شده:** اتصال حساب با deep-link یک‌بارمصرف به ربات؛ مرورگر هیچ‌گاه Telegram ID را تعیین نمی‌کند.

1. `POST /api/v1/auth/telegram/link/start` یک request ID و token تصادفی می‌سازد و deep-link با payload `link_<token>` می‌دهد. token با طول ۴۳ کاراکتر URL-safe و prefix پنج‌کاراکتری، در محدودیت ۶۴ کاراکتری Telegram می‌ماند.
2. کاربر لینک را در چت خصوصی ربات باز می‌کند. Handler دستور `/start` ابتدا کاربر را در دیتابیس فعلی ذخیره می‌کند، سپس شناسه واقعی `effective_user.id` را به use-case مشترک می‌دهد.
3. repository وضعیت banned بودن کاربر را بررسی و token را با یک UPDATE اتمیک و یک‌بارمصرف مصرف می‌کند؛ پیام‌های گروهی اجازه مصرف لینک ندارند.
4. مرورگر `GET /api/v1/auth/telegram/link/status` را poll می‌کند. پس از وضعیت `linked`، `POST /api/v1/auth/telegram/link/complete` درخواست را اتمیک تکمیل و session را در همان تراکنش می‌سازد.
5. request ID، token و session token خام در دیتابیس ذخیره یا log نمی‌شوند؛ فقط SHA-256 hash آن‌ها نگه‌داری می‌شود.
6. cookie با نام `studentsbme_session`، تنظیمات HttpOnly، Secure (قابل تنظیم برای توسعه محلی)، SameSite=Lax، Path=/ و TTL پیش‌فرض هفت روز صادر می‌شود. خروج و ابطال سمت دیتابیس انجام می‌شود.
7. POSTهای auth هدر Origin را با scheme و host درخواست تطبیق می‌دهند؛ CORS باز یا wildcard فعال نیست.
8. auth فقط وقتی فعال می‌شود که `WEB_TELEGRAM_BOT_USERNAME` تنظیم شده، جدول‌های وب migration شده و جدول `users` با ستون `is_banned` وجود داشته باشد. کاربر banned در مصرف token و هر بار اعتبارسنجی session رد می‌شود.
9. rate limit برای `POST /auth/telegram/link/start` هنوز داخل برنامه پیاده‌سازی نشده و باید در reverse proxy پیش از انتشار عمومی اجباری شود. نقش ادمین و دسترسی عملیات حساس نیز باید سمت سرور کنترل شوند.

مسیرهای auth از طریق `SQLiteWebAuthRepository` به `users.db` متصل‌اند. جدول‌های `web_auth_requests` و `web_sessions` با migration نسخه‌دار و جدول تاریخچه مستقل `web_schema_migrations` ساخته می‌شوند؛ migration خودکار در startup ربات یا API اجرا نمی‌شود.

## ۷. دیتابیس و مهاجرت امن

- دو فایل دیتابیس جدا باقی بمانند؛ `users.db` برای کاربر/سهمیه و `medical_device.db` برای محتوای تجهیزات.
- اتصال‌ها async و از repository انجام شوند. connection factory فعلی WAL و busy timeout ده‌ثانیه‌ای دارد؛ این موضوع جای تست هم‌زمانی چندفرایندی را نمی‌گیرد.
- bootstrap فعلی ربات شامل `CREATE TABLE IF NOT EXISTS` و تغییرات افزایشی است؛ آن را با migration versioned یکسان فرض نکنید.
- migration runner نسخه‌دار و دستور deploy-time وب در `src/bme_web/migrate.py` ایجاد شده است. تاریخچه وب در `web_schema_migrations` نگه‌داری می‌شود تا با schema ربات اشتباه نشود. migration فقط یک‌بار و با توقف bot/API اجرا می‌شود؛ نه در startup هم‌زمان هر دو سرویس.
- هر migration ابتدا روی کپی دیتابیس آزمایش شود. از SQLite Backup API برای snapshot دیتابیس فعال استفاده شود.
- فایل دیتابیس production هرگز با نسخه Git overwrite نشود.
- تست‌ها باید هم‌زمانی bot و API، رزرو سهمیه از دو فرایند، قفل SQLite، migration از نسخه قبلی و restore را پوشش دهند.
- انتقال از SQLite به دیتابیس دیگر فقط در صورت مشاهده نیاز واقعی و پس از سنجش بار، نه پیشاپیش.

### رسانه تعمیرات در وب

مقادیر `file_id` تلگرام برای مرورگر قابل استفاده مستقیم نیستند. در زمان انتقال این بخش، media adapter امن باید فایل را با دسترسی سروری دریافت/کش کند یا به object storage منتقل کند؛ token ربات و `file_id` نباید در پاسخ عمومی افشا شوند.

## ۸. هویت بصری و لوگوی سه‌بعدی

در مخزن فعلی فقط فایل raster با نام `assets/readmeLogo.jpg` به‌عنوان دارایی تصویری برند شناسایی شد؛ فایل برداری یا مدل سه‌بعدی در مخزن مشاهده نشد.

- نسخه JPG فعلاً مرجع بصری است؛ برای هندسه دقیق، SVG یا فایل برداری اصلی لازم است.
- رنگ‌های قرمز و خاکستری فعلاً فقط توکن‌های پیشنهادی‌اند؛ مقدار نهایی باید از لوگوی اصلی نمونه‌برداری شود.
- مدل Three.js فقط در Hero صفحه اصلی و به‌صورت lazy بارگذاری شود.
- نسخه دوبعدی برای موبایل ضعیف، WebGL ناموجود، reduced motion و خطای بارگذاری همیشه موجود باشد.
- مدل سه‌بعدی نباید تناسبات یا هویت لوگو را تغییر دهد و نباید محتوای اصلی را مسدود کند.

## ۹. مراحل اجرا و معیار پایان

### مرحله صفر — پاک‌سازی مبنا (تکمیل‌شده)

- [x] حذف سه سند Markdown منسوخ/تکراری
- [x] کوتاه‌سازی README
- [x] نگه‌داشتن فقط README و برنامه مادر
- [x] آماده‌سازی ignore برای Node/Next و محیط‌های محلی
- [x] ثبت تغییرات روی main
- [x] موفقیت CI روی commit مبنا

### مرحله یک — قرارداد و طراحی فنی (تکمیل‌شده)

- [x] بررسی ساختار واقعی مخزن و تعیین منبع حقیقت تجهیزات، دسته‌بندی‌ها و محتوای آموزشی
- [x] تعیین مرز اولیه بین کاتالوگ/محتوای مستقل و adapterهای Telegram
- [x] ثبت قرارداد loaderهای path-injected و تست نبود وابستگی به framework
- [x] نهایی‌کردن فرض وب‌سایت مستقل و جریان اتصال Telegram با deep-link یک‌بارمصرف
- [x] طراحی schema/API برای تجهیزات، آموزش، link request و session
- [x] طراحی migration runner و دستور deploy-time مستقل برای schema وب
- [x] تعریف settings مستقل Bot/Web/provider
- [x] استخراج use-case مشترک AI و policy ادمین
- [x] تست معماری برای جلوگیری از import شدن Telegram در لایه مشترک و API

**معیار پایان:** قراردادها و مرزها با کد فعلی سازگار و ریسک migration/auth روشن باشند؛ این معیار تکمیل شده است.

### مرحله دو — لایه مشترک (تکمیل‌شده)

- [x] ایجاد بسته اولیه framework-neutral در `src/studentsbme/`
- [x] انتقال منطق عمومی کاتالوگ و loader درخت تجهیزات با مسیر صریح؛ نگه‌داشتن callback codec و محدودیت ۶۴ بایتی در adapter ربات
- [x] انتقال بارگذاری JSON مربوط به FAQ و سنسورها/قطعات به loader مستقل؛ نگه‌داشتن cache و تنظیم مسیر در adapter ربات
- [x] استخراج use-case کامل AI شامل reserve، provider، complete/release، usage log و cancellation
- [x] استخراج policy دسترسی ادمین عادی/اصلی و ادغام شناسه‌ها
- [x] نگه‌داشتن adapter سازگار برای Handlerهای فعلی و حفظ قرارداد callbackهای قدیمی
- [x] تست رگرسیون رفتار ربات و لایه مشترک؛ آخرین CI شامل ۱۲۱۴ تست Python موفق است
- [x] رزرو اتمیک سهمیه STT بر مبنای ثانیه؛ timestamp و تاریخ تجاری پس از قفل تراکنش SQLite خوانده می‌شوند تا هم‌زمانی درخواست‌ها باعث رد کاذب نشود

**معیار پایان:** منطق کاتالوگ، AI و policy ادمین مستقل از framework باشد؛ adapter ربات از این لایه استفاده کند و adapter وب بتواند بدون import کردن `bme_bot` آن را مصرف کند. این معیار تکمیل شده است.

### مرحله سه — Backend وب (در حال اجرا؛ قابلیت بکاپ هم اضافه شده است)

- [x] آماده‌سازی repository و use-case مستقل برای فهرست، جست‌وجو، دسته‌بندی، جزئیات و دریافت تصویر تجهیزات
- [x] ایجاد FastAPI مستقل و تنظیمات جدا از `bme_bot.config`
- [x] health/live و readiness با fail-fast در صورت نبود دیتابیس مرجع
- [x] API عمومی تجهیزات، دسته‌بندی‌ها، تصاویر و محتوای آموزشی
- [x] اتصال فقط‌خواندنی به `medical_device.db`; تنها auth repository مجاز به نوشتن در `users.db` است
- [x] logging امن، request ID، هدرهای امنیتی و ثبت متادیتای درخواست بدون query/body/token
- [x] احراز هویت deep-link، مصرف یک‌بار token در bot، polling وضعیت، session cookie امن، logout، رد کاربران banned و `Cache-Control: no-store` برای پاسخ 401 نشست
- [ ] فعال‌سازی و آزمون rate limit لبه شبکه برای ساخت لینک ورود، AI و بکاپ ادمین؛ templateهای Nginx در `deploy/nginx/` آماده‌اند اما هنوز به دامنه/upstream production متصل نشده‌اند
- [x] AI API با نشست معتبر، conversation turns محدود، policy آموزشی، context اختیاری از رکورد واقعی تجهیز، سهمیه و cooldown مشترک با ربات، bypass مجاز ادمین و telemetry بدون متن گفتگو
- [x] بکاپ فوری دیتابیس تجهیزات از endpoint ادمین: SQLite Backup API، integrity check، gzip round-trip، فایل/پوشه خصوصی، rotation و عدم ارسال داده به مرورگر
- [x] تست مسیرهای عمومی API، اعتبارسنجی query/pagination و enforce شدن read-only بودن دیتابیس تجهیزات
- [x] تست‌های auth برای replay، مصرف هم‌زمان، Origin، cookie، session revocation، banned user و AI quota
- [x] تست واحد بکاپ فوری، سازگاری WAL، سطح دسترسی فایل، rotation و کنترل نقش ادمین
- [x] تست چندفرایندی مستقل بین adapter وب و adapter ربات برای اثبات اتمیک بودن سهمیه مشترک AI روی SQLite WAL
- [ ] فعال‌سازی و آزمون rate limit لبه شبکه در محیط استقرار واقعی

**معیار پایان:** API مستقل و قابل آزمون باشد و هیچ Handler تلگرامی را import نکند.

### مرحله چهار — Frontend

- [x] ایجاد Next.js/TypeScript
- [x] RTL، فونت fallback و design tokens بر اساس لوگوی موجود
- [x] layout، navigation و اجزای پایه با skip navigation و focus states
- [x] صفحه اصلی و صفحات عمومی اولیه
- [x] کتابخانه، جست‌وجو، دسته‌بندی و جزئیات تجهیزات
- [x] صفحات آموزش، FAQ، سنسورها و قطعات
- [x] ورود Telegram، نمایش وضعیت حساب و گفتگوی AI
- [x] loading/empty/error/retry و پایه‌های دسترس‌پذیری
- [x] Server-render فهرست اولیه تجهیزات و hydrate کردن تعاملات جست‌وجو و صفحه‌بندی
- [x] Server-render صفحه جزئیات تجهیز همراه metadata و canonical اختصاصی
- [x] Server-render محتوای FAQ، سنسورها و قطعات
- [x] لغو درخواست قدیمی کاتالوگ هنگام تغییر فیلتر/صفحه برای جلوگیری از نمایش پاسخ stale
- [x] محدودکردن تاریخچه ارسالی دستیار به سقف ۱۲٬۰۰۰ کاراکتر و ۲۰ پیام
- [x] بازیابی polling و تلاش مجدد برای تکمیل ورود Telegram پس از خطای موقت
- [x] هدرهای امنیتی پاسخ‌های Next.js و HSTS در محیط production
- [x] ثبت `web/package-lock.json`، تثبیت نصب با `npm ci` و فعال‌سازی npm cache در CI
- [ ] Hero سه‌بعدی پس از تأیید asset برداری

**معیار پایان:** مسیرهای اصلی در موبایل و دسکتاپ کامل، قابل استفاده و سریع باشند.

### مرحله پنج — انتشار

- [ ] build production فرانت‌اند و API
- [ ] reverse proxy، TLS و same-origin API
- [ ] اجرای bot/API/frontend به‌عنوان فرایندهای مستقل
- [ ] مدیریت secretها و دسترسی فایل‌ها
- [x] بکاپ محلی هفتگی و ماهانهٔ دیتابیس تجهیزات؛ endpoint بکاپ فوری ادمین و تست بازیابی آرشیو
- [ ] log rotation، health check و تنظیم/تأیید مسیر پایدار ذخیره بکاپ در محیط production
- [ ] migration و restore drill در محیط استقرار واقعی
- [ ] smoke test پس از deploy و برنامه rollback

**معیار پایان:** استقرار قابل تکرار، پایدار و قابل بازگشت باشد.

### مرحله شش — انتقال قابلیت‌های بعدی

به‌ترتیب و فقط پس از ارزیابی جداگانه: OCR، STT، آزمون‌ساز، تولید جزوه از صوت، مدیریت تعمیرات/محتوا و پنل ادمین وب. برای رسانه‌های Telegram `file_id` ابتدا media adapter لازم است.

## ۱۰. معیارهای کیفیت و انتشار

- همه ورودی‌ها validate شوند؛ SQL پارامتری و نام ستون/مرتب‌سازی allow-list باشد.
- quota و cooldown فقط در backend و از مسیر use-case مشترک اعمال شوند.
- providerها timeout، retry کنترل‌شده و مدیریت خطا داشته باشند.
- token، session secret، متن خصوصی و کلید provider در log ثبت نشود.
- پاسخ‌های عمومی cache شوند؛ داده خصوصی cache عمومی نشود.
- RTL واقعی، contrast، focus، keyboard navigation و reduced motion رعایت شوند.
- تصاویر بهینه و بارگذاری Three.js غیرمسدودکننده باشد.
- CI شامل pytest، تست API، lint/typecheck و build frontend شود.
- تست‌های فعلی ربات حذف یا تضعیف نشوند.

## ۱۱. ریسک‌ها و موارد باز

- دامنه، DNS و روش استقرار production هنوز در این بازبینی مشخص نشده‌اند؛ templateهای Nginx آماده‌اند اما فعال‌سازی rate limit به سرور واقعی وابسته است.
- نسخه SVG/برداری لوگو در مخزن وجود ندارد؛ به همین دلیل Hero سه‌بعدی اجرا نشده و فعلاً از طرح CSS سبک استفاده می‌شود.
- آزمون مرورگر واقعی و بررسی دستی کامل روی موبایل/دسکتاپ هنوز انجام نشده؛ CI فعلاً lint، typecheck و production build را پوشش می‌دهد.
- روش اتصال حساب پیشنهادی deep-link است؛ باید تجربه کاربری آن تأیید شود.
- SQLite برای شروع حفظ می‌شود؛ ظرفیت هم‌زمانی باید با تست واقعی سنجیده شود.
- داده‌های FAQ و تجهیزات پیش از انتشار عمومی باید از نظر کیفیت، لینک و محتوای خالی بازبینی شوند.
- فایل‌های رسانه تعمیرات مبتنی بر Telegram `file_id` هستند و برای وب نیازمند adapter هستند.

## ۱۲. قاعده تحویل

در پایان هر مرحله فقط مواردی را تکمیل‌شده علامت بزن که معیار پذیرش آن‌ها با تست یا شواهد قابل بررسی پاس شده باشد. گزارش هر مرحله باید شامل commit، فایل‌های تغییرکرده، تست‌های اجراشده، نتیجه CI، ریسک‌های باقی‌مانده و درصد واقعی پیشرفت باشد.

**وضعیت فعلی:** مرحله صفر، یک و دو تکمیل شده‌اند. مرحله سه Backend، ۱۳/۱۴ مورد تکمیل دارد: API تجهیزات و آموزش، ورود Telegram، logging امن، دستیار AI با context تجهیز و سهمیه مشترک، بکاپ فوری ادمین، بکاپ هفتگی/ماهانه و تست چندفرایندی Bot/Web آماده‌اند. تنها مورد باقی‌مانده فعال‌سازی و آزمون rate limit در reverse proxy واقعی است؛ templateهای Nginx آماده‌اند. مرحله چهار Frontend، ۱۶/۱۷ مورد تکمیل دارد: صفحات اصلی، کاتالوگ، جزئیات و آموزش server-render می‌شوند؛ کنترل درخواست‌های stale، بازیابی دسته‌بندی، سقف context دستیار، بازیابی ورود تکمیل‌شده، هدرهای امنیتی، lockfile و نصب تکرارپذیر نیز آماده‌اند. فقط Hero سه‌بعدی به asset برداری تأییدشده وابسته است. آخرین CI روی commit `87d31a7`: ۱۲۱۴ تست Python موفق، صفر Skip و ۹ هشدار؛ ESLint، TypeScript و production build فرانت‌اند نیز موفق.
