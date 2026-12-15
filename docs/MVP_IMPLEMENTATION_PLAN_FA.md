# StudentsBME — برنامه مادر توسعه

دامنه: تکمیل وب آموزشی و دستیار AI، کاتالوگ فروشگاه تلگرام، مدیریت پویای سرویس‌های AI و پنل کامل مدیریت وب. این سند تنها مرجع اجرایی است؛ README فقط معرفی و اجرا. گزارش روزانه، changelog موقت و فایل MD موازی ایجاد نشود؛ تاریخچه در Git و CI باقی می‌ماند.

## ۱. مبنا و محدودیت‌ها

- مبنای کد ممیزی‌شده: `main / 06f9949`؛ فایل مرجع `medical_device.db` در GitHub با blob SHA `66830eacbb0028dea2cd192217d691bcadb9f353` (snapshot commit `1cbc486`). CI #49614099828 سبز: 1279 passed، 8 warnings؛ lint، database audit، taxonomy audit و export موفق؛ frontend موفق؛ browser-baseline شامل 24 screenshot و صفر overflow.
- ساختار موجود: Python 3.13، PTB 21.4، FastAPI، Next.js/TypeScript، SQLite/WAL، LiteLLM 1.94.1. حفظ پشته؛ تغییر فناوری فقط با دلیل و تست.
- وب فعلی: کاتالوگ و جزئیات تجهیزات SSR، FAQ/سنسورها/قطعات، ورود deep-link تلگرام، دستیار AI و بکاپ ادمین. پنل جامع مدیریت و آزمون مرورگر واقعی هنوز موجود نیست.
- ربات فعلی: آموزش، تجهیزات، تعمیرات، AI، OCR، STT، آزمون، جزوه، کاربران، مدیریت ادمین، سهمیه، آمار، سلامت، ارسال همگانی، تنظیم خوشامدگویی، بکاپ و audit.
- ۱۱ PR باز (#20–30)؛ #19 و #31 بسته‌اند. #20/#21 و #25–30 در وضعیت dirty و غیرقابل ادغام مستقیم‌اند؛ #22 طرح مستند، #23/#24 از نظر GitHub clean اما draft و مبتنی بر base قدیمی‌اند. PRها منبع استخراج انتخابی‌اند، نه چیزی برای merge کورکورانه.
- هدف وب عمومی فعلاً آموزش تجهیزات و چت AI است؛ انتقال ابزارهای کاربری OCR/STT/Quiz/Jozve به وب خارج از دامنه فعلی است؛ مدیریت همه آن‌ها در پنل وب داخل دامنه است. FAQ و سنسورها/قطعات موجود حذف نشوند؛ در آموزش به‌صورت ثانویه حفظ شوند.
- ربات و وب از هسته مشترک استفاده کنند؛ هیچ قابلیت سالم، داده، callback قدیمی، قرارداد سهمیه یا سطح دسترسی موجود از بین نرود.
- هیچ deployment یا تغییر دیتابیس واقعی/secret بدون backup، تأیید محیط و برنامه بازگشت. پیاده‌سازی و تست روی داده موقت؛ نه VPS زنده.

## ۲. پژوهش و تصمیم فنی

| مرجع | نتیجه قابل اعمال |
|---|---|
| [iFixit Biomedical Library](https://www.ifixit.com/biomed) و [MedlinePlus](https://medlineplus.gov/healthtopics.html) | مرور دسته‌بندی، جست‌وجو، صفحه دستگاه با ساختار ثابت، منابع و بازبینی محتوای آموزشی؛ نه کپی متن/دارایی |
| [European Commission — EMDN](https://health.ec.europa.eu/medical-devices-topics-interest/european-medical-device-nomenclature-emdn_en) و [MDCG 2021-12 Rev.2](https://health.ec.europa.eu/document/download/d90b3f63-1d62-43e6-bf5f-fb32ea7c47a2_en?filename=mdcg_2021-12_en.pdf) | EMDN یک nomenclature تک‌سلسله‌مراتبی با ۷ سطح است: Category، Group و Type که Type می‌تواند تا پنج سطح جزئی‌تر شود. برای تطبیق باید دقیق‌ترین اصطلاح انتهایی موجود انتخاب و نسخه سالانه جاری ثبت شود؛ taxonomy آموزشی ما جایگزین EMDN نیست. |
| [GMDN Agency](https://www.gmdnagency.org/) و [GMDN white paper](https://www.gmdnagency.org/wp-content/uploads/2024/08/GMDN-white-paper_Medical-Device-Nomenclature-GMDN-website-version.pdf) | هر Term نام، تعریف بالینی و کد عددی پنج‌رقمی دارد؛ طبقه‌بندی بالادستی GMDN چندسلسله‌مراتبی است و Termها mutually exclusive هستند. خود کد شناسه است، نه کد سلسله‌مراتبی. دسترسی/استفاده از Termها تابع شرایط مجوز است؛ هیچ کد یا تعریفی حدس یا بازنشر نمی‌شود. |
| [FDA Product Code Classification](https://www.fda.gov/medical-devices/classify-your-medical-device/product-code-classification-database) و [Classify Your Medical Device](https://www.fda.gov/medical-devices/overview-device-regulation/classify-your-medical-device) | Product Code طبقه عمومی نظارتی دستگاه در چارچوب مقررات FDA/CFR را مشخص می‌کند و پایگاه مرتب به‌روزرسانی می‌شود. برای cross-check نظارتی مفید است؛ معادل EMDN/GMDN یا taxonomy آموزشی نیست. |
| [WCAG 2.2](https://www.w3.org/TR/WCAG22/) | AA، focus، contrast، دسترسی صفحه‌کلید، اندازه هدف لمسی، reduced motion و RTL |
| [GOV.UK Design System](https://design-system.service.gov.uk/components/) | فرم‌های ساده، جدول قابل اسکن، خطای نزدیک فیلد و خلاصه خطا، تأیید تغییر حساس |
| [Playwright](https://playwright.dev/docs/emulation) و [accessibility](https://playwright.dev/docs/accessibility-testing) | آزمون مرورگر موبایل و دسکتاپ، مسیرهای واقعی و axe همراه بررسی دستی |
| [Telegram deep links](https://core.telegram.org/api/links) و [Bot API](https://core.telegram.org/bots/api) | پیش‌نویس پیام به مقصد با username عمومی، inline keyboard، ویرایش همان پیام، entities برای حفظ قالب |
| [LiteLLM routing](https://docs.litellm.ai/docs/routing)، [providers](https://docs.litellm.ai/docs/providers)، [fallback](https://docs.litellm.ai/docs/proxy/reliability) | تنظیم deployment، مدل و مسیر مستقل، fallback و API base؛ سازگاری با نسخه pin‌شده باید با contract test اثبات شود |
| [OWASP authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)، [secrets](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)، [SSRF](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)، [CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) | مجوز هر درخواست، چرخش امن کلید، کنترل مقصد واقعی شبکه، CSRF و جلسات |
| [SQLite WAL](https://www.sqlite.org/wal.html) و [backup](https://www.sqlite.org/backup.html) | خواندن هم‌زمان با نویسنده، تراکنش کوتاه، بکاپ سازگار؛ WAL محدودیت تک‌نویسنده را حذف نمی‌کند |
| [OpenAI Terms](https://openai.com/policies/terms-of-use/)، [Account Sharing](https://help.openai.com/en/articles/10471989-openai-account-sharing-policy)، [Telegram Stars](https://core.telegram.org/bots/payments-stars) | انتشار پیشنهاد تجاری تنها با احراز مجوز فروش/عرضه، شرایط گارانتی و انطباق روش پرداخت؛ حساب مشترک، انتقال دسترسی نامجاز یا دور زدن پرداخت مجاز نیست |

این پژوهش مبنای تصمیم است، نه جایگزین آزمون روی کد/کلاینت واقعی. پیش از هر فاز منابع رسمی نسخه نصب‌شده، رفتار واقعی کد، گزینه‌های جایگزین و هزینه نگهداری بررسی شوند. از افزودن وابستگی یا سرویس بدون نیاز اجتناب شود.

## ۳. معماری و قراردادهای غیرقابل نقض

- `studentsbme`: domain/application/infrastructure بدون import از Telegram، FastAPI یا UI. `bme_bot` و `bme_web` adapterهای مستقل. route/handler فقط validation، authorization، orchestration رابط و ارائه پاسخ؛ SQL و منطق مشترک در repository/use-case.
- کاربران، quota، cooldown، runtime settings، فروشگاه، registry و session در users.db؛ محتوای تجهیزات و تعمیرات در medical_device.db. ادغام دیتابیس ممنوع. دیتابیس مرجع Git هرگز جایگزین فایل عملیاتی نشود.
- کاتالوگ: `information.name` شناسه داخلی دستگاه است و در callbackها و جدول‌های تعمیرات با `device_name` مصرف می‌شود؛ شناسه‌ها تا مهاجرت سازگار تغییر نکنند. هویت canonical دستگاه از مسیرهای دسته‌بندی مستقل باشد؛ چند مسیر نباید ردیف/محتوای تکراری بسازند. کدهای EMDN/GMDN mapping بیرونی‌اند، نه جایگزین taxonomy آموزشی.
- migration نسخه‌دار، افزایشی و idempotent؛ deploy-time با توقف سرویس‌ها و snapshot؛ مسیر نصب تازه و ارتقا از schema واقعی تست شود. bootstrap موجود ربات و migration وب هم‌زمان اجرا نشوند.
- حفظ callback قدیمی و محدودیت 64 بایت، UTF-16 entities، fallback ارسال Rich/Markdown/plain؛ عدم retry کور ارسال نامعلوم؛ cancellation و cleanup و عملیات مدیریت‌شده حفظ شوند.
- تعمیرات: ۴ زیربخش داخلی غیرقابل حذف، زیربخش سفارشی با ID پایدار، نام ۱–۶۴ واحد UTF-16، ترتیب پایدار، حذف زیربخش سفارشی فقط خالی؛ text/photo/video، شناسه پایدار، کپشن قدیمی در جایگزینی بدون متن حفظ شود. متن ذخیره‌شده 4096 واحد UTF-16، کپشن مستقیم 1024؛ متن بلند جدا ارسال شود. revision + ledger/outbox + تراکنش، audit و تأیید عملیات حساس؛ فایل‌های Telegram file_id فقط سمت سرور و media adapter، بدون افشای token.
- سیاست ادمین و کاربر banned در هر adapter مشترک؛ quota اتمیک bot/web و reservation/release حتی هنگام cancellation؛ خطا و telemetry بدون متن خصوصی/secret.
- احراز هویت وب فعلی حفظ شود: deep-link تصادفی یک‌بارمصرف، hash-only token/session، شناسه واقعی کاربر از Telegram، HttpOnly Secure SameSite cookie، logout/revoke، منع کاربر banned. auth با schema یا username ناقص fail closed؛ same-origin و rate limit. برای ادمین session کوتاه/step-up روی عملیات حساس.
- بکاپ هفتگی کاربران/تجهیزات و ماهانه تجهیزات حفظ شود؛ بکاپ فوری ادمین snapshot با integrity check و gzip verification، فایل خصوصی، بدون ارسال فایل به مرورگر یا تلگرام. restore drill ضروری.
- کامنت کوتاه و ضروری؛ log فشرده و تشخیصی با correlation id، category، duration و outcome؛ secret، URL حساس، body و متن گفتگو ممنوع. هشدار شبکه تجمیعی حفظ شود.

## ۴. فاز صفر — آماده‌سازی و مرتب‌سازی مخزن

- [x] فهرست مستندات main: README و همین سند؛ گزارش مستقل منسوخ یافت نشد. requirements*.txt فایل اجرایی‌اند.
- [x] فشرده‌سازی README و جایگزینی گزارش‌ها/وضعیت‌های تکراری سند قدیمی با برنامه مادر؛ تاریخچه در Git محفوظ.
- [ ] ممیزی فایل‌ها: در head 90b0fc2، ۳۴۵ blob، بدون blob غیرخالی تکراری و بدون مسیر حساس شناخته‌شده؛ CI #49549762943 سبز. ممیزی کد مرده و اسکن محتوای secret/تاریخچه هنوز کامل نیست؛ حذف فقط با اثبات عدم reference و تست. ابزار ممیزی و منابع بازنویسی تجهیزات بدون دلیل حذف نشوند.
- [x] ممیزی ساختاری ۳۴ شاخه و ۱۲ PR؛ #19 منتقل و بسته شد. ۳ شاخه بدون commit منحصربه‌فرد: feature/admin-content-edit-hardening، fix/stability-maintenance-ux، hardening/pr7-maintenance-base. ۲ شاخه one و riazi بدون نیای مشترک‌اند؛ حذف ممنوع تا بررسی مستقل. ۱۶ شاخه واگرای دیگر خارج از ۱۲ PR نیز در سطح blob با main مقایسه شدند؛ همه حداقل یک فایل متفاوت دارند. اختلاف blob دلیل کافی برای وجود قابلیت مفقود نیست؛ تطبیق semantic در فاز مربوط و حفظ شاخه‌ها تا آن زمان.
- [ ] حذف شاخه‌های اثبات‌شده زائد (ابزار اتصال فعلی حذف branch را پشتیبانی نمی‌کند) و تعیین تکلیف شاخه‌های واگرا. شاخه‌های merged/obsolete فقط پس از اثبات حفظ کامل commit/diff قابل جمع‌آوری‌اند؛ شاخه‌های unique، #19 و زنجیره AI حفظ شوند تا تصمیم مستند و کد منتقل/تست شود.
- [x] بررسی ۹ هشدار CI: ۷ هشدار PTB ناشی از گردش ترکیبی callback و پیام در ConversationHandler است؛ per_message=True این گردش را می‌شکند، پس تنظیم حفظ می‌شود ([راهنما](https://docs.python-telegram-bot.org/en/v21.4/telegram.ext.conversationhandler.html)). یک هشدار TestClient/HTTPX فقط در تست‌هاست؛ مهاجرت سازگار httpx2 یا transport در فاز تست API بررسی شود ([راهنما](https://starlette.dev/testclient/)). هشدار ZIP عمدی با pytest.warns در همان تست ثبت شد. هیچ suppression سراسری اعمال نشد.
- [ ] تفکیک تدریجی maintenance_repository (~934 خط) پس از تست قرارداد؛ تست چندفرایندی و تزریق شکست/rollback و outbox تأیید شده‌اند. تفکیک مدیریت زیربخش‌ها به _maintenance_sections.py با API عمومی ثابت انجام شد؛ CI #49549194556 موفق: 1260 passed، هر ۳۲ تابع بدون تغییر بدنه حفظ شده‌اند. بررسی app.py و config و handlerهای بزرگ بدون refactor گسترده بی‌دلیل.
- [x] اصلاح CI پس از sync دیتابیس: self-comparison نامعتبر حذف شد؛ تست restore به‌جای عدد ثابت، تعداد رکورد snapshot ورودی را مبنا می‌گیرد. audit تعمیرات به checker اضافه شد. CI #49595998737 سبز: 1267 passed، 8 warnings؛ frontend و browser-baseline نیز موفق.
- [x] baseline snapshot GitHub: 70 رکورد information، 76 شناسه منو، 78 فایل rewrite؛ 8 شناسه منویی بدون ردیف اطلاعات و 2 رکورد DB خارج از منو (`pacemaker` و `home_respiratory_equipment`). هر 70 ردیف در dump snapshot دارای تصویر است. جداول تعمیرات 25 item، 42 section، 25 revision و 2 status دارند؛ 9 شناسه دستگاه ارجاع تعمیراتی دارند و `cpr` بدون ردیف information باید حفظ شود.
- [x] ایجاد و بازطراحی `data/equipment_taxonomy.json` به‌صورت draft v0.2.0: 7 دسته اصلی، 33 زیرشاخه، 70 شناسه DB با دقیقاً یک مسیر، 8 ورودی legacy، 2 ورودی DB-only، facetهای تخصص/محل استفاده/نقش و 37 رکورد metadata برای نوع entity و وضعیت بررسی. هیچ کد EMDN/GMDN حدس زده نشده و runtime هنوز از `equipment_menu.json` استفاده می‌کند.
- [x] افزودن validator مستقل، ابزار audit read-only و export snapshot برای بازبینی محتوای کامل 70 رکورد؛ validator اکنون پوشش شناسه‌ها، metadata، صف بررسی، legacy و تعمیرات را کنترل می‌کند. CI #49607350115 موفق: 1273 تست، 8 warnings، 70 تصویر، 19 موضوع بررسی، frontend و 24 screenshot بدون overflow.
- [x] ممیزی محتوایی 70 رکورد از دیتابیس tracked در GitHub؛ 70 تصویر موجود است. 19 موضوع بازبینی در taxonomy ثبت شد: هم‌پوشانی X-ray/CT/ماموگرافی/فلوروسکوپی، محتوای نادرست Breast Ultrasound در صفحه ماموگرافی، EEG، Audiometer، گلوکومترها، فشارسنج‌ها، ECG/مانیتور، پایش جنین، مجموعه تنفسی خانگی، پروتز/ارتز، لیزرها و خانواده‌های آزمایشگاهی. هیچ رکوردی ادغام یا حذف نشده است.
- [x] موج اول بازبینی محتوای تصویربرداری: پیش‌نویس X-ray عمومی از CT، ماموگرافی، فلوروسکوپی و تصویربرداری دندانی تفکیک شد؛ Breast Ultrasound از انواع ماموگرافی خارج و به‌عنوان آزمون مکمل مستقل ثبت شد؛ اکوکاردیوگرافی و سامانه‌ی OB/GYN از انواع عمومی اولتراسوند جدا شدند. فایل‌های `content/rewrites/xray.py`، `mammography.py` و `ultrasound.py` اصلاح و تست‌های قرارداد محتوا افزوده شدند. این تغییرها فقط در پیش‌نویس‌های بازنویسی‌اند؛ دیتابیس و runtime عمداً دست‌نخورده‌اند تا ممیزی تمام 70 رکورد کامل شود. مبنا: [FDA — Medical X-ray Imaging](https://www.fda.gov/radiation-emitting-products/medical-imaging/medical-x-ray-imaging)، [FDA — Ultrasound Imaging](https://www.fda.gov/radiation-emitting-products/medical-imaging/ultrasound-imaging) و [RadiologyInfo — Breast Ultrasound](https://www.radiologyinfo.org/en/info/breastus).
- [x] ممیزی تصویری: ابزار خروجی CI اکنون 70 تصویر BLOB را بدون تغییر دیتابیس استخراج می‌کند (70 موفق، 0 فرمت ناشناخته). تصویر eeg_machines متعلق به ECG است؛ تصاویر ecg و ecg_monitors دقیقاً یکسان‌اند؛ تصویر fetal_heart_rate متعلق به CTG است، نه FHR Doppler. تصویر home_glucose و portable_glucose هر دو گلوکومترند؛ home_blood بازویی و automatic_pressure مچی است. هیچ تصویر یا رکوردی حذف یا جابه‌جا نشده است.
- [x] ممیزی محتوایی موج دوم: هم‌پوشانی EEG/Audiometer، SMBG/CGM، فشارسنج خانگی/خودکار، ECG/Holter و FHR/CTG ثبت شد؛ تصمیم ادغام و جابه‌جایی تصویر تا تکمیل ممیزی و حفظ شناسه‌ها به تعویق افتاده است. منابع: [FDA — Blood Glucose Monitoring Devices](https://www.fda.gov/medical-devices/in-vitro-diagnostics/blood-glucose-monitoring-devices)، [FDA — Artificial Pancreas / CGM](https://www.fda.gov/medical-devices/artificial-pancreas-device-system/what-pancreas-what-artificial-pancreas-device-system)، [AHA — Home Blood Pressure Monitoring](https://www.heart.org/en/health-topics/high-blood-pressure/understanding-blood-pressure-readings/monitoring-your-blood-pressure-at-home) و [AHA — AFib Diagnosis / Holter](https://www.heart.org/en/health-topics/atrial-fibrillation/treatment-and-prevention-of-atrial-fibrillation/afib-diagnosis).
- [x] موج سوم بازبینی محتوایی: SMBG از CGM، ECG تشخیصی از Holter/Event/Patch، و داپلر FHR از CTG جدا شدند. «خانگی» در فشارسنج و گلوکومتر به‌عنوان زمینه‌ی استفاده ثبت شد، نه فناوری مستقل؛ برای فشارسنج خانگی، توصیه‌ی AHA درباره‌ی کاف بازویی اعتبارسنجی‌شده اعمال شد. پیش‌نویس‌ها و تست‌های مرزی به‌روزرسانی شدند؛ دیتابیس و منوی عملیاتی همچنان بدون تغییرند. منابع: [FDA — Blood Glucose Monitoring Devices](https://www.fda.gov/medical-devices/in-vitro-diagnostics/blood-glucose-monitoring-devices)، [FDA — CGM and Interstitial Fluid](https://www.fda.gov/medical-devices/artificial-pancreas-device-system/what-pancreas-what-artificial-pancreas-device-system)، [AHA — Home Blood Pressure Monitoring](https://www.heart.org/en/health-topics/high-blood-pressure/understanding-blood-pressure-readings/monitoring-your-blood-pressure-at-home)، [AHA — ECG and Holter](https://www.heart.org/en/health-topics/atrial-fibrillation/treatment-and-prevention-of-atrial-fibrillation/afib-diagnosis) و [NHS — Home Doppler limitations](https://www.dgft.nhs.uk/service/maternity/community-midwives/your-babys-movements-in-pregnancy/).
- [x] موج چهارم، بخش گردش خون و دیالیز: همودیالیز از دیالیز صفاقی تفکیک شد؛ APD Cycler به‌عنوان دستگاه مستقل و CAPD به‌عنوان روش دستی بدون دستگاه برقی مشخص شد. پمپ خون برون‌بدنی از پمپ انفوزیون جدا شد؛ سازوکارهای Roller/Centrifugal از کاربردهای CPB/ECMO/VAD تفکیک شدند. در پمپ انفوزیون، سازوکار حجمی/سرنگی/الاستومری از کاربردهای PCA/انسولین/تغذیه روده‌ای جدا شد. سه تست مرزی افزوده شد؛ دیتابیس و منو تغییر نکرده‌اند. منابع: [FDA — Hemodialysis Delivery Systems](https://www.fda.gov/medical-devices/guidance-documents-medical-devices-and-radiation-emitting-products/guidance-content-premarket-notifications-hemodialysis-delivery-systems-guidance-cdrh-reviewers-and)، [NIDDK — Peritoneal Dialysis](https://www.niddk.nih.gov/health-information/kidney-disease/kidney-failure/peritoneal-dialysis)، [FDA — Infusion Pumps](https://www.fda.gov/medical-devices/general-hospital-devices-and-supplies/infusion-pumps) و [FDA — Blood Pump Classification](https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfPCD/classification.cfm?id=1068).
- [x] موج چهارم، بخش تنفسی: صفحه‌ی تجهیزات تنفسی خانگی به‌عنوان collection/صفحه‌ی ناوبری تعریف شد؛ اکسیژن‌ساز، نبولایزر و ونتیلاتور رکوردهای مستقل‌اند و CPAP/BiPAP به‌عنوان دستگاه‌های PAP مرتبط از ونتیلاتور تهاجمی جدا شدند. انواع ونتیلاتور بر اساس رابط تهاجمی/غیرتهاجمی تفکیک شد؛ حالت‌های حجم/فشارکنترل و پیکربندی‌های خانگی/قابل‌حمل به‌عنوان نوع مستقل حذف شدند. اکسیژن‌ساز ثابت/قابل‌حمل از حالت جریان پیوسته/پالسی جدا شد؛ انواع نبولایزر بر اساس جت/اولتراسونیک/مش و اسپیرومتر تشخیصی از Incentive Spirometer جدا شدند. پنج تست مرزی افزوده شد. منو و دیتابیس عملیاتی دست‌نخورده‌اند. منابع: [FDA — Respiratory Devices](https://www.fda.gov/medical-devices/products-and-medical-procedures/respiratory-devices)، [American Lung Association — Oxygen Delivery Devices](https://www.lung.org/lung-health-diseases/lung-procedures-and-tests/oxygen-therapy/oxygen-delivery-devices)، [ATS — Pulmonary Function Tests](https://site.thoracic.org/advocacy-patients/patient-resources/pulmonary-function-tests) و [21 CFR 868 — Nebulizer / Incentive Spirometer](https://www.govinfo.gov/content/pkg/CFR-2024-title21-vol8/xhtml/CFR-2024-title21-vol8-part868.html).
- [x] موج پنجم، توان‌بخشی و تحریک الکتریکی: physical_therapy و electrotherapy به‌عنوان صفحه‌های مجموعه مشخص شدند؛ TENS و EMS به‌عنوان دستگاه‌های مستقل حفظ شدند. electrotherapy به TENS/NMES-EMS/FES/IFC محدود شد؛ اولتراسوند، لیزر و موج شوکی به‌عنوان عوامل صوتی/نوری/مکانیکی از تحریک الکتریکی تفکیک شدند. پیکربندی‌های TENS و EMS (خانگی، قابل‌حمل، چندکاناله، دیجیتال) از انواع واقعی دستگاه جدا شدند؛ NMES توان‌بخشی، FES عملکردی و Muscle Conditioning غیرپزشکی مرزبندی شدند. نکات ایمنی TENS/EMS بر اساس برچسب دستگاه و راهنمای NHS/FDA بازنویسی شدند. چهار تست مرزی افزوده شد؛ منو و دیتابیس عملیاتی تغییر نکرده‌اند. منابع: [FDA — 21 CFR 890.5850 Powered Muscle Stimulator](https://www.govinfo.gov/content/pkg/CFR-2025-title21-vol8/xhtml/CFR-2025-title21-vol8-part890.html)، [FDA — 21 CFR 882.5890 TENS](https://www.govinfo.gov/content/pkg/CFR-2025-title21-vol8/xhtml/CFR-2025-title21-vol8-part882.html)، [NHS — TENS](https://www.nhs.uk/tests-and-treatments/transcutaneous-electrical-nerve-stimulation-tens/) و [FDA — FES/NMES classification](https://www.accessdata.fda.gov/cdrh_docs/pdf10/k102115.pdf).
- [x] موج ششم، پروتز/ارتز و فیکساتور: prosthes به صفحه‌ی مجموعه‌ای برای دو خانواده‌ی متمایز تبدیل شد؛ پروتز جایگزین عضو غایب است و ارتز از عضو موجود حمایت/اصلاح می‌کند. جزئیات پروتز اندام در prosthetics متمرکز شد و سطح قطع عضو از روش کنترل (passive/body-powered/myoelectric) تفکیک شد. فیکساتور خارجی به‌عنوان دستگاه جراحی تثبیت استخوان مستقل ماند و انواع آن بر اساس پیکربندی قاب (unilateral، circular، hybrid، hexapod) بازنویسی شدند؛ «ساده/پیشرفته/معلق» به‌عنوان نوع فنی حذف شد. عوارض مسیر پین و محدودیت تنظیم خودسرانه در ایمنی ثبت شد. سه تست مرزی افزوده شد؛ منو و دیتابیس عملیاتی تغییر نکرده‌اند. منابع: [FDA — 21 CFR 890 Prosthetic Devices](https://www.govinfo.gov/content/pkg/CFR-2025-title21-vol8/xhtml/CFR-2025-title21-vol8-part890.html)، [FDA — External Fixation Review Guidance](https://www.fda.gov/regulatory-information/search-fda-guidance-documents/reviewers-guidance-checklist-orthopedic-external-fixation-devices-version-5) و [FDA — External Fixation System 510(k)](https://www.accessdata.fda.gov/cdrh_docs/pdf20/K201253.pdf).
- [x] موج هفتم، خانواده‌ی لیزرها: لیزر درمانی فیزیوتراپی به PBM/LLLT و HILT محدود شد؛ کلاس 1/2/3B/4 به‌عنوان طبقه‌بندی خطر، نه نوع درمان، تفکیک شد. لیزر پوست بر اساس CO2/Er:YAG/Alexandrite/Nd:YAG/PDL سازمان‌دهی شد و IPL به‌عنوان نور پالسی غیرلیزری از Types خارج شد. لیزر دندان بر اساس محیط/طول موج و بافت هدف بازنویسی شد؛ لیزر جراحی بر اساس CO2/Argon/Diode/Nd:YAG/Ho:YAG/Excimer تفکیک شد؛ EVLT به‌عنوان روش درمانی، نه منبع لیزر، ثبت شد. ایمنی چشم، plume، خطر آتش و آموزش اپراتور به‌روزرسانی شد. چهار تست مرزی افزوده شد؛ منو و دیتابیس عملیاتی تغییر نکرده‌اند. منابع: [FDA — Medical Lasers](https://www.fda.gov/radiation-emitting-products/surgical-and-therapeutic-products/medical-lasers)، [FDA — Laser Hazard Classes](https://www.fda.gov/radiation-emitting-products/laser-products-and-instruments/frequently-asked-questions-about-lasers)، [AAPD — Use of Lasers in Dentistry](https://www.aapd.org/media/policies_guidelines/p_lasersuse.pdf)، [StatPearls — IPL is non-laser](https://www.ncbi.nlm.nih.gov/books/NBK580525/) و [FDA — Surgical Laser Classification Guidance](https://www.fda.gov/regulatory-information/search-fda-guidance-documents/guidance-content-and-organization-premarket-notification-medical-laser).
- [x] موج هشتم، اتوسکوپ و اندوسکوپی گوش: اتوسکوپ مستقیم به‌عنوان ابزار دستی با نور، بزرگ‌نمایی و اسپکولوم تعریف شد؛ پنوماتیک یک قابلیت برای ارزیابی تحرک پرده است و LED/دیجیتال ویژگی یا پیکربندی‌اند. اتوآندوسکوپ صلب/انعطاف‌پذیر از اتوسکوپ پایه جدا شد؛ زاویه‌ی دید ویژگی اپتیک و 3D بدون مشخصات مدل نوع عمومی نیست. در صفحه‌ی اندوسکوپی، Otoscopy از Otoendoscopy تفکیک شد. بازفرآوری اسکوپ‌های قابل‌استفاده مجدد و خطر آسیب ناشی از ورود اسکوپ صلب در ایمنی ثبت شد. سه تست مرزی افزوده شد؛ منو و دیتابیس عملیاتی تغییر نکرده‌اند. منابع: [21 CFR 874.4770 — Otoscope](https://www.govinfo.gov/content/pkg/CFR-2025-title21-vol8/xhtml/CFR-2025-title21-vol8-part874.html)، [21 CFR 876.1500 — Endoscope](https://www.govinfo.gov/content/pkg/CFR-2024-title21-vol8/xhtml/CFR-2024-title21-vol8-part876.html) و [Systematic Review — Video Otoscopy / Otoendoscopy](https://pmc.ncbi.nlm.nih.gov/articles/PMC7828099/).
- [x] موج نهم، تجهیزات آزمایشگاهی خون: blood_analyzers بر اساس خانواده‌ی دستگاه (هماتولوژی، شیمی بالینی، انعقاد، گازهای خون و ایمونواسی) بازنویسی شد؛ CBC، PT/INR، aPTT و الکترولیت‌ها به‌عنوان آزمون/پارامتر از نوع دستگاه جدا شدند. در اسپکتروفتومتر، UV-Vis/NIR از single/double-beam و diode-array تفکیک شد؛ فلورومتر به‌عنوان ابزار نشر فلورسانس جدا ثبت شد. الکتروفورز به قالب ژل صفحه‌ای/موئینه محدود شد؛ IEF و 2D روش، SPEP و immunofixation کاربرد آزمایشگاهی، و mass spectrometry/chromatography روش‌های مستقل معرفی شدند. سه تست مرزی افزوده شد؛ دیتابیس و منو تغییر نکرده‌اند. منابع: [21 CFR 864 — Hematology/Coagulation Devices](https://www.govinfo.gov/content/pkg/CFR-2025-title21-vol8/xhtml/CFR-2025-title21-vol8-part864.html)، [21 CFR 862 — Clinical Chemistry Instruments](https://www.govinfo.gov/content/pkg/CFR-2025-title21-vol8/xhtml/CFR-2025-title21-vol8-part862.html)، [NCBI — Electrophoresis](https://www.ncbi.nlm.nih.gov/books/NBK585057/) و [NCBI — Spectrophotometry Instrumentation](https://www.ncbi.nlm.nih.gov/sites/books/NBK92014/).
- [ ] تکمیل بازبینی معنایی تک‌تک 70 ورودی با متن/تصویر و سوابق تعمیرات؛ تعیین نوع entity و نهایی‌سازی محتوای صفحات تکراری/مجموعه‌ای. سپس تأیید نهایی taxonomy و طراحی migration سازگار. تا آن زمان تغییر runtime و دیتابیس ممنوع.
- [ ] baseline CI، audit دیتابیس و تست عدم تغییر رفتار. معیار پایان: مخزن کوچک و قابل فهم، فقط دو MD، هیچ کار منحصر به‌فرد از دست نرود.

- پاک‌سازی asset: assets/readmeLogo.jpg دقیقاً با web/public/brand-logo.jpg یک blob بود؛ فایل بدون استفاده حذف و نسخه مورد استفاده وب حفظ شد. تست‌های چندفرایندی و rollback تعمیرات در ef54e07 اضافه و در CI #49548210949 تأیید شدند: 1260 passed، 9 warnings.

- سخت‌سازی ورودی: updateهای ویرایش‌شده به‌عنوان عملیات جدید پردازش نشوند؛ کلیدها و شناسه‌های نمونه در .env.example خالی و با تست محافظت شوند. CI #49549762943 تأیید شد: 1263 passed، 8 warnings؛ frontend، lint و audit موفق.

## ۵. فاز یک — تکمیل وب‌اپ عمومی

**تصمیم جدید کاربر:** طراحی mobile-first داخل Telegram، دو تم light/dark، فونت Vazirmatn، فقط کتابخانه تجهیزات و دستیار AI؛ محتوای آموزش تکمیلی داخل کتابخانه، مسیر /education به کتابخانه منتقل شود. لوگوی قرمز قلب/چرخ‌دنده از تصویر کاربر، بدون نوشته، با SVG برداری و حرکت ملایم CSS؛ Three.js و وابستگی WebGL حذف شدند، حرکت ۲ چرخه کوتاه و رعایت reduced-motion. لوگو فقط در مرکز خانه، عنوان «دسترسی آسان به دنیای مهندسی پزشکی»، حذف متن ورود زیر کارت‌ها. ورود خودکار Mini App با HMAC-SHA256، کنترل auth_date، منع replay در migration 2، حفظ ban و نشست HttpOnly؛ نام تأییدشده در بالای سمت راست. برای production، migration و Token سمت سرور، HTTPS و Mini App واقعی BotFather لازم است؛ تست واقعی Telegram و تصاویر CI لازم‌اند.

### طراحی UX

ناوبری اصلی خلوت: خانه / کتابخانه / دستیار AI؛ نشان موقعیت صفحه با آیکون و لینک بازگشت به خانه در راست؛ در چپ، منو، تم و ورود یا نام تأییدشده با نماد کاربر و پنل خروج. بدون لوگوی تکراری، با تست RTL، Escape، وضعیت مهمان/حساب آزمایشی و مسیرهای اصلی. CI #49556778272 برای نسخه قبل سبز؛ CI #49558375130 برای نسخه نهایی هدر سبز؛ صفحه خانه از نظر پیاده‌سازی و CI تکمیل است، تست واقعی تلگرام باقی است. آموزش به‌عنوان مقصد واحد، با کتابخانه تجهیزات در اولویت و محتوای موجود در بخش ثانویه. حفظ URLهای فعلی و SEO؛ redirect فقط در صورت نیاز. پالت از برند موجود، تایپوگرافی فارسی، RTL، light/dark در صورت نیاز واقعی، بدون شلوغی. Hero سبک؛ لوگوی سه‌بعدی به دلیل نبود SVG و عدم نیاز عملکردی فعلاً الزامی نیست.

- خانه: پیام ارزش کوتاه، دو CTA اصلی، پیش‌نمایش محدود دسته‌ها؛ حذف CTA و تزئینات تکراری.
- آموزش: بازطراحی اولیه کتابخانه mobile-first؛ جست‌وجو پیش از دسته‌بندی، select دسته، کارت‌های تک‌ستونه موبایل، نام انگلیسی خوانا و ۷۶ نماد برداری مختص دستگاه با تطبیق شناسه کاتالوگ؛ جست‌وجوی نام دقیق انگلیسی و normalization ی/ک، حفظ شمارش، pagination، empty/retry/loading و لغو پاسخ قدیمی. CI و بررسی بصری جدید، URL قابل اشتراک و تکمیل جست‌وجوی نام‌های جزئی باقی است.
- جزئیات: تصویر، عنوان، دسته، خلاصه، بخش‌های داده موجود با ترتیب ثابت و navigation داخلی؛ عدم نمایش بخش خالی؛ دکمه سؤال از AI با context تجهیز، منابع علمی قابل بررسی و هشدار آموزشی/ایمنی.
- رسانه تعمیرات عمومی فقط در صورت دسترسی و adapter امن؛ نبود رسانه با خطای شفاف، نه لینک خام Telegram.
- چت: ورود فقط برای AI، نمایش سهمیه واقعی، composer ساده، پیام خوانا و امن، پاسخ streaming فقط با contract/cancellation سالم؛ stop، retry با جلوگیری از مصرف دوگانه، copy، گفتگو جدید، وضعیت session/خطا و حفظ سؤال ارسال‌نشده. اگر ذخیره تاریخچه اضافه شد، opt-in/حذف و retention مشخص؛ متن گفتگو به telemetry نرود.
- backend: تکمیل usage/me، API error schema، pagination، image MIME/ETag/cache، SSR بدون timeout نامحدود، محدودیت history فعلی ۲۰ پیام/۱۲هزار کاراکتر، context مبتنی بر رکورد، و quota مشترک.
- [ ] prototype و بازبینی طراحی روی موبایل/دسکتاپ (عرض‌های 360، 390، 768، 1440)؛ ابزار tools/check_web_browser.py و job مرورگر با Playwright 1.66.0 روی Chromium/WebKit اضافه شد. خروجی screenshot و layout.json در GitHub Actions، نه Git. CI #49550357191 موفق: ۳۰ تصویر و صفر overflow؛ تصاویر موبایل/دسکتاپ بررسی شدند، تزئینات و تکرار CTA در خانه زیاد و دستیار کم‌دسترسی بود. هشدار hydration مربوط به caret پنهان‌شده حین screenshot در dev مشاهده شد؛ caret=initial اعمال شد، بازآزمایی لازم است. نخستین بازطراحی: خانه با دو مسیر، آموزش با ورودی تجهیزات و nav فعال، timeout ۱۵ثانیه برای SSR و تست مسیرهای اصلی؛ dev server و API واقعی محلی، بدون حساب/کلید و بدون ادعای تست production یا AI زنده.
- [ ] بازآرایی design tokens/componentها و مسیرهای عمومی.
- [ ] آزمون جست‌وجو/جزئیات/تصویر و خطا؛ ورود/خروج/انقضا؛ چت/سهمیه/لغو/قطع شبکه.
- [ ] Playwright Chromium و یک موتور دیگر، mobile viewport، keyboard، axe، SSR metadata و build؛ بررسی دستی فارسی، dark/light در صورت فعال بودن، بدون overflow. هدف عملکرد: اندازه‌گیری LCP/INP/CLS در محیط نماینده، LCP≤2.5s، INP≤200ms، CLS≤0.1 در صدک ۷۵ در صورت وجود داده میدانی؛ قبل از آن معیار آزمایشگاهی جدا.
- معیار پایان: دو جریان اصلی آموزش و AI بدون خطای باز، build و E2E سبز؛ عدم کاهش قابلیت ربات. تغییرات طراحی فقط با شواهد تست، نه ظاهر فرضی.

## ۶. فاز دو — زیرساخت فروشگاه تلگرام

### مسیر موردنظر

منوی اصلی → فروشگاه → GPT Plus → فهرست محصولات → کارت خلاصه → جزئیات/بازگشت/درخواست خرید مجاز. پنج عنوان درخواستی (پیش‌نویس غیرفعال، نه ادعای عرضه یا ضمانت رسمی):

1. GPT Plus (1 Month) | گارانتی ورود
2. GPT Plus (1 Month) | گارانتی 5D
3. GPT Plus (1 Month) | گارانتی 5D + Codex
4. GPT Plus (1 Month) | گارانتی 30D
5. GPT Plus (1 Month) | گارانتی 30D + Codex

### قرارداد UI و داده

- Reply keyboard فقط ورودی فروشگاه؛ زیرمنوها InlineKeyboard. هر محصول ID کوتاه پایدار، یک ردیف مستقل، callback محدود 64 بایت. تغییر نام محصول callback قدیمی را نشکند.
- کارت خلاصه: سه دکمه «خرید محصول» (فقط پس از احراز انطباق عرضه)، «توضیحات کامل»، «بازگشت». جزئیات با edit همان پیام، حفظ دکمه اقدام و بازگشت به محصولات؛ دکمه وسط «بازگشت به توضیح خلاصه» اختیاری برای جلوگیری از تکرار دو دکمه بازگشت. برای پیام غیرقابل ویرایش fallback کنترل‌شده؛ query.answer.
- الگوی رسمی برای پیش‌نویس پیام: t.me/{support_username}?text={urlencoded_draft}، بدون profile و بدون share chooser. کاربر باید اجازه نوشتن در مقصد داشته باشد؛ ارسال خودکار نیست. support username عمومی و متن هر محصول قابل تنظیم؛ در نبود مقصد معتبر، اقدام نمایش داده نشود. آزمون واقعی Android/iOS/Desktop/Web. اگر مقصد Telegram Business باشد لینک رسمی business chat نیز بررسی شود.
- نمونه متن درخواستی برای بررسی محتوا: «سلام! [عنوان محصول] موجود است؟»؛ متن با placeholder مجاز و title ثابت از دیتابیس، URL encoding استاندارد، نه template اجرایی. در نسخه اولیه هیچ پرداخت یا ارسال اعتبارنامه خودکار.
- مدل پیشنهادی shop_categories، shop_products، shop_settings؛ id/slug، عنوان، ترتیب، enabled/draft، وضعیت موجودی، قیمت اختیاری، واحد، شرح کوتاه/کامل، متن استعلام، support username، revision، timestamps و audit. هیچ قیمت/شرایط واقعی بدون داده کاربر اختراع نشود.
- rich text: ذخیره متن + entities معتبر با offset/length UTF-16؛ استفاده از ابزارهای فعلی فقط اگر round-trip بدون افت قالب باشد. bold، italic، underline، code، link، quote، spoiler و custom emoji در حد پشتیبانی واقعی Bot API. متن کوتاه/کامل مستقل؛ سقف editMessageText 4096، رد متن بیش‌ازحد با پیام واضح (نه truncate). validate entities و URL، بدون HTML خام در وب.
- پنل تلگرام و وب: ساخت/ویرایش/حذف منطقی محصول و دسته، title، ترتیب، موجودی، فعال/غیرفعال، قیمت، متن استعلام، مقصد پشتیبانی، توضیح کوتاه/کامل با پیش‌نمایش و تأیید، undo/revision و audit. دسترسی main admin برای مقصد/انتشار؛ مجوز server-side برای همه mutationها.
- قابلیت در ابتدا feature flag خاموش. چون ChatGPT Plus عرضه شخص ثالث و اشتراک حساب تابع شرایط OpenAI است و فروش دیجیتال در ربات تابع Telegram Stars است، انتشار پنج محصول و فعال‌سازی مسیر خرید تا احراز اجازه عرضه، تعریف واقعی گارانتی/Codex و روش پرداخت منطبق مسدود است. لینک استعلام صرفاً برای پرسش غیرپرداختی؛ نباید وسیله دورزدن Stars یا انتقال حساب باشد. اگر مجوز روشن نیست، کاتالوگ عمومی برای محصولات مجاز/راهنمای خرید رسمی طراحی شود و این پنج مورد منتشر نشوند.
- [ ] schema/migration، shared shop use-case، seed draft، admin CRUD و audit.
- [ ] منوها و حفظ قالب، edit-in-place و navigation، تست لینک پیش‌نویس با مقصد آزمایشی.
- [ ] تست نقش، داده نامعتبر، stale callback، concurrent edit، text entities/emoji، disable و نبود مقصد، عدم ارسال پیام خودکار.
- [ ] دریافت username پشتیبانی، محتوای واقعی، تعریف دقیق گارانتی‌ها/موجودی/قیمت و تأیید انطباق قبل از انتشار.
- معیار پایان فنی: کاتالوگ مستقل قابل مدیریت و تست شده؛ انتشار تجاری معیار جدا و مشروط.

## ۷. فاز سه — مدیریت پویای API و مدل‌ها

### معماری

یک Registry مشترک در studentsbme؛ Bot و Web از همان snapshot versioned و service adapters استفاده کنند؛ از ایجاد دو موتور AI مجزا جلوگیری شود. provider ≠ credential ≠ model ≠ route. جدول‌های پیشنهادی ai_providers، ai_credentials، ai_models، ai_routes، ai_route_models، ai_provider_test_runs، revision/audit. طرح قبلی PR23–30 بازیابی و با schema فعلی تطبیق داده شود؛ اگر نام‌های موجود مناسب‌اند حفظ شوند.

- مسیرها: general/chat، quiz، jozve، vision/OCR، audio/STT. قابلیت و اولویت مستقل، timeout per model و chain، token cap، retry محدود، circuit breaker مستقل provider/model، health و cooldown.
- provider جدید بدون commit/restart: presetهای نسخه پشتیبانی‌شده LiteLLM یا endpoint سازگار OpenAI با HTTPS base و مدل صریح. پروتکل کاملاً جدید/SDK اختصاصی نیازمند adapter کد و تست است؛ پشتیبانی هر API دلخواه وعده داده نشود. Google Vision/Azure و STT اختصاصی موجود مرحله‌ای migrate شوند.
- فرم ادمین اصلی: name، protocol، base URL، secret، model id، قابلیت chat/vision/audio، timeout، output cap، route و priority؛ default disabled. تست اتصال کوچک و محدود هزینه با نمونه مصنوعی برای هر capability؛ پاسخ موفق واقعی و latency/category، نه صرفاً HTTP 200. نتیجه موقت و وابسته به revision تنظیمات/credential. مدل ناسازگار فعال نشود.
- تعویض کلید: ثبت candidate رمزگذاری‌شده → تست مستقل → تأیید فعال‌سازی اتمیک → invalidation snapshot در هر دو فرایند → بررسی سلامت → حذف credential قبلی از storage و revoke در provider (اگر API پشتیبانی ندارد، دستورالعمل دستی). کلید قبلی تا تست موفق جایگزین نشود؛ در خطای اتصال/429 خودکار حذف نشود؛ 401/403 موجب quarantine و هشدار، نه نابودی کلید. revoke سریع در رخداد compromise. rollback فقط به credential هنوز مجاز؛ کلید revoked قابل بازیابی نیست.
- secrets: AES-GCM با nonce تازه و AAD شناسه، master key خارج DB/Git، key version/rotation و بکاپ امن جداگانه. secret فقط write-only در فرم HTTPS، هرگز در پیام تلگرام/response/log/telemetry. پنل تلگرام لینک intake یک‌بارمصرف یا لینک پنل وب با step-up ارائه کند؛ main-admin، TTL، hash token، atomic consume، no-store، CSP، Origin و محدودیت اندازه. از PR24–25 استفاده با بازبینی.
- SSRF: URL canonical و HTTPS، منع credentials/query/fragment، loopback/private/link-local/metadata/IP غیرعمومی، IPv4/IPv6 و DNS rebinding؛ allowlist protocol و host در صورت امکان؛ کنترل اتصال واقعی با egress firewall/gateway و IP validation/pinning، عدم redirect به مقصد نامعتبر. تا زمان enforcement واقعی custom endpoint غیرفعال.
- migration: import تنظیمات legacy فقط با دستور کنترل‌شده، بدون log کلید، no overwrite، dry-run و backup؛ ابتدا legacy fallback حفظ شود. خاموش‌کردن صریح fallback پس از تأیید سلامت، بدون fallback پنهانی. تغییر admin در runtime بدون restart با revision polling/invalidation و snapshot اتمیک؛ درخواست جاری snapshot قدیمی را تا پایان نگه دارد.
- خطای provider: auth/permission، quota/rate-limit، transient، timeout، unsupported، invalid request/content؛ fallback فقط در خطای مجاز و قبل از ارائه خروجی streaming به کاربر؛ جلوگیری از تکرار عملیات billable نامعلوم. محتوای خطای خام provider منتشر نشود.
- [ ] PR20 نقش ادمین و PR21/26 هم‌پوشانی منوها بررسی؛ PR22 طراحی، PR23/24 data/crypto، PR25/26 UX، PR27/28 text router/test، PR29/30 vision/audio به ترتیب dependency بازیابی؛ هر diff با main مقایسه و تست شود، نه merge همه یکجا.
- [ ] Registry + migration + role policy، secret store و rotation.
- [ ] shared runtime text + connection test و admin controls، سپس OCR و STT با حفظ adapters اختصاصی. آزمون یک provider OpenAI-compatible جدید که قبلاً در کد نام ندارد.
- [ ] contract test با نسخه نصب‌شده LiteLLM، mock HTTP واقعی برای headers/payload و عدم leakage، invalid credential/timeout/429، priority، disabled model، key rotation، SSRF/DNS/redirect، rollback و multiprocess hot reload.
- [ ] آزمون live فقط با secret مجاز و بودجه محدود روی staging؛ بدون پرسش واقعی کاربران. deployment و activation مستقل.
- معیار پایان: main admin می‌تواند provider/model اضافه کند، تست کند، اولویت/فعال‌سازی و کلید را تغییر دهد؛ bot و web تغییر را بدون restart با سیاست یکسان مصرف کنند و شکست کنترل‌شده باشد.

## ۸. فاز چهار — پنل کامل ادمین وب

ناوبری جدا از وب عمومی، sidebar جمع‌شونده، RTL، جست‌وجو و جدول صفحه‌بندی‌شده، summary محدود، وضعیت‌های empty/loading/error، form inline errors، پیش‌نمایش و تأیید برای عملیات حساس. منو بر اساس role، اما backend مرجع مجوز. از UI مشابه ابزار مدیریت حرفه‌ای و نه صفحه پر از کارت و نمودار استفاده شود.

| ماژول | پوشش لازم (معادل تلگرام + امکانات جدید) |
|---|---|
| داشبورد | آمار واقعی کاربران/استفاده/شکست و سلامت، دوره زمانی، آخرین اقدامات |
| کاربران | جست‌وجو، پروفایل، مصرف و سهمیه، ban/unban، reset usage، audit |
| تجهیزات | دسته/جست‌وجو، ویرایش فیلدها و تصویر با پیش‌نمایش، revision و audit |
| تعمیرات | enable/disable، زیربخش داخلی/سفارشی، افزودن/ویرایش/حذف/پاک‌سازی، ترتیب، متن/عکس/ویدیو و کپشن، کنترل هم‌زمانی |
| سرویس‌ها | وضعیت AI/OCR/STT، تست اتصال، Provider/Model/Credential/Route و اولویت، خطا و هزینه/مصرف فقط در صورت داده معتبر |
| محدودیت‌ها | همه quota/cooldownهای AI/OCR/STT/Quiz/Jozve، validation واحدها، تغییر فوری و ثبت قبل/بعد بدون secret |
| ارسال همگانی | قابلیت فعلی عکس/کپشن، پیش‌نمایش، تأیید تعداد مخاطب، job با idempotency، progress/failure/cancel و rate limit؛ ارسال مستقیم در HTTP handler ممنوع |
| تنظیمات | خوشامدگویی فعال/غیرفعال، متن و پیش‌نمایش با قالب واقعی؛ تنظیمات مجاز موجود |
| فروشگاه | مدیریت کامل دسته/محصول/محتوا/وضعیت/مقصد با شرایط انتشار فاز دو |
| ادمین‌ها | نقش عادی/اصلی، افزودن/تغییر/حذف مجاز، حفاظت آخرین main admin، شناسه محیطی غیرقابل ویرایش |
| خطا و ممیزی | خطاهای اخیر/تجمیعی، فیلتر، زمان و correlation id، اطلاعات حساس ماسک/حذف |
| بکاپ و سلامت | اجرای بکاپ فوری، وضعیت بکاپ دوره‌ای، health، نتایج integrity و restore drill؛ دانلود DB زنده ممنوع |

- ابتدا matrix قابلیت‌های موجود در handlerها و routeهای وب + نقش و contract هر عملیات، سپس استخراج use-case واقعی؛ پس از هر ماژول parity test بین Telegram و HTTP.
- مسیر /admin و /api/v1/admin/...؛ تقسیم routerها بر اساس دامنه. تمام درخواست‌ها session + role + banned check، deny-by-default؛ هر mutation Origin/CSRF، revision یا idempotency، audit، محدودیت ورودی؛ خطای 401/403/409/429/503 مشخص. GET بدون side effect. عملیات حساس main-admin + تأیید مجدد هویت؛ حذف یا تنزل آخرین main admin ممنوع.
- برای broadcast و ارسال رسانه: durable job/outbox و worker ربات؛ تحویل at-least-once با مدیریت نتیجه نامعلوم، نه ادعای exactly-once Telegram. آپلود محدود MIME/حجم، نام فایل امن، کنترل دسترسی و بدون token Telegram در مرورگر.
- [ ] نقش‌ها و shell پنل، مسیرهای read-only و dashboard/users/health.
- [ ] mutation کاربران و محدودیت‌ها، تنظیمات و مدیریت ادمین با audit.
- [ ] تجهیزات و تعمیرات با shared repository/ledger، media adapter، تست simultaneous edit بین bot/web.
- [ ] سرویس‌ها و فروشگاه با use-caseهای فاز ۲/۳، secret UI write-only.
- [ ] ارسال همگانی و job status، خطاها و بکاپ؛ ماتریس کامل parity.
- [ ] E2E هر نقش، CSRF/IDOR/banned/revoke، دو مرورگر و mobile، undo/409، دوبار کلیک و failure injection.
- معیار پایان: همه قابلیت‌های فعلی مدیریتی ربات معادل عملی وب داشته باشند؛ هیچ دکمه نمایشی بدون backend، هیچ bypass نقش، و هیچ قابلیت قبلی حذف نشود.

## ۹. فاز پنج — اعتبارسنجی، استقرار و تحویل

- [ ] CI: ruff، pytest، database audit، read-only compare، frontend lint/typecheck/build، Playwright و گزارش عدم regression. ممیزی dependency و secret scan بدون چاپ secret؛ رفع ریسک‌ها بر اساس severity.
- [ ] تست load نماینده برای خواندن تجهیزات، quota مشترک، قفل SQLite، درخواست AI، media upload، و job؛ هدف عددی بر اساس ظرفیت واقعی VPS، نه تخمین بی‌پشتوانه.
- [ ] staging با داده sanitized، migration و restore drill؛ سرویس‌های مستقل bot/API/Next.js، HTTPS/reverse proxy same-origin، API_ORIGIN داخلی، rate limit برای auth/AI/admin/upload، request limit، timeout، egress policy و health monitoring. Uvicorn access log و proxy log نباید query/token را افشا کنند.
- [ ] backup و rollback با شناسه release و schema compatibility؛ production DB از Git overwrite نشود. log rotation، permissions، فایل‌های secret و مسیر بکاپ پایدار.
- [ ] مرور دستی همه مسیرها و کلاینت‌های Telegram، UI screenshot قبل/بعد، آزمون accessibility و content audit علمی. انتشار feature flag فروشگاه فقط با شرایط فاز دو؛ provider سفارشی فقط با SSRF enforcement.
- [ ] تأیید readiness واقعی، migration و smoke test، انتشار کنترل‌شده و بررسی خطا. هیچ گزارش آمادگی production قبل از شواهد staging/CI/restore و smoke واقعی.

### تعیین تکلیف PRهای قبلی (ممیزی ۱۵ دسامبر ۲۰۲۶)

۱۱ PR باز (#20–30) با main مقایسه شدند. همه بر پایه SHA قدیمی `00f9681` هستند. وضعیت mergeability فعلی: #20/#21 و #25–30 دارای conflict (`dirty`)؛ #22–24 از نظر GitHub clean، اما draft و بدون review رسمی‌اند. PR23–30 یک زنجیره خطی‌اند؛ اختلاف commit بین headها به‌ترتیب 2، 8، 3، 3، 1، 2 و 3 commit است. هر PR بعدی تغییرات قبلی را در خود دارد؛ PR30 را نباید یکجا روی main ادغام کرد.

| PR | تصمیم اجرایی |
|---|---|
| #19 | انجام شد: انتقال اصلاح‌شده به main در 3e7ca68؛ CI #49547715091: 1258 passed؛ PR بسته شد، بدون merge شاخه قدیمی |
| #20 | بازیابی نقش چند ادمین اصلی و حفاظت آخرین ادمین؛ سازگاری با policy مشترک و وب، در نخستین نیاز زیرساختی |
| #21 | بررسی هم‌پوشانی منوی سرویس‌ها با #26؛ انتقال فقط بخش منحصربه‌فرد |
| #22 | طرح فنی مرجع؛ نکات لازم در همین سند، بدون افزودن MD موازی |
| #23 | schema و repository رجیستری؛ ۶ commit مستقل، انتقال به shared core و migration |
| #24 | رمزگذاری و چرخش کلید؛ ۲ commit افزایشی |
| #25 | دریافت امن کلید؛ ۸ commit افزایشی؛ هماهنگی با auth و HTTPS وب |
| #26 | پنل provider/model؛ ۳ commit افزایشی؛ مجوز مشترک و منوی سرویس |
| #27 | router متنی؛ ۳ commit افزایشی؛ سازگاری با use-case مشترک bot/web |
| #28 | تست اتصال مدل؛ ۱ commit افزایشی |
| #29 | OCR/Vision؛ ۲ commit افزایشی |
| #30 | STT/Audio؛ ۳ commit افزایشی |

در PRهای #20–30 هیچ review رسمی یا inline review comment ثبت نشده است؛ بنابراین هیچ‌کدام تأیید کد محسوب نمی‌شوند. #22 فقط سند معماری 507 خطی است و محتوای لازم آن در برنامه مادر نگه‌داری می‌شود؛ MD موازی وارد main نمی‌شود. #23/#24 نامزد استخراج مرحله‌ای Registry و Secret Store هستند؛ #25–30 به‌دلیل conflict و انباشت تغییرات باید با ترتیب dependency بازبینی و روی main فعلی بازسازی شوند. #20/#21 نیز پس از حل تعارض و تطبیق policy ادمین/وب بررسی می‌شوند. PRها فعلاً باز بمانند؛ پس از انتقال کامل بخش لازم به main، تست و ثبت commit متناظر، PR مربوط به‌عنوان superseded/انتقال‌یافته بسته شود. حذف شاخه فقط پس از اثبات حفظ تغییرات لازم و عدم وابستگی سایر شاخه‌ها. تست موفق تاریخی PR جای تست روی main فعلی را نمی‌گیرد. این ممیزی ساختاری است، نه تأیید خط‌به‌خط یا امنیتی همه کدهای PR.

## ۱۰. شیوه اجرا

ترتیب: فاز صفر و تثبیت taxonomy → وب عمومی → زیرساخت فروشگاه → AI Registry → پنل کامل ادمین وب → staging/release. مبانی مشترک auth/roles/schema در اولین نیاز استخراج شوند؛ توسعه فروشگاه و registry به انتشار تجاری وابسته نیست. هر فاز شامل پژوهش تکمیلی و بررسی کد مرتبط، تغییر کوچک قابل بازگشت، تست هدفمند، CI کامل، بازبینی diff و رفع نقص است. فقط موارد اثبات‌شده تیک بخورند. تمام پیاده‌سازی و commitهای جدید مستقیماً روی main انجام شوند؛ شاخه کاری یا PR جدید نسازید. پیش از هر تغییر، head و CI مبنا را بررسی کنید. تغییرات PRهای قدیمی را با مقایسه سه‌طرفه و diff افزایشی، به‌صورت انتخابی با معماری فعلی تطبیق دهید؛ فایل فعلی را با نسخه قدیمی overwrite نکنید. تغییر پرریسک ابتدا روی کپی/محیط تست اعتبارسنجی شود، سپس commit کوچک اتمیک روی main، CI و در صورت شکست اصلاح یا revert؛ بدون force push. فایل گزارش جدید ایجاد نشود؛ خلاصه commit و وضعیت CI مرجع پیشرفت‌اند. اگر داده خارجی/مجوز/سرور موجود نیست، آن قسمت را مسدود ثبت کنید و بخش مستقل را ادامه دهید؛ هیچ نتیجه تست، قیمت، ضمانت یا قابلیت واقعی اختراع نشود.

### ورودی‌های لازم پیش از فعال‌سازی

username عمومی پشتیبانی، شرح کوتاه و کامل و شرایط حقیقی پنج پیشنهاد، مجوز عرضه و پرداخت منطبق؛ دسترسی staging/VPS و دامنه/TLS؛ کلیدهای آزمایشی provider تحت کنترل مالک. نبود این موارد مانع طراحی و تست mock نیست، اما مانع انتشار یا تست زنده است.
