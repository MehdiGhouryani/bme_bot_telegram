# src/bme_bot/handlers/admin_common.py
#
# ثابت‌های مشترک workflowهای پنل مدیریت؛ بدون وابستگی به ماژول‌های سنگین handler.

NOT_ADMIN_MESSAGE = "شما اجازه‌ی دسترسی به این بخش را ندارید."
CONVERSATION_TIMEOUT_SECONDS = 300

# برچسب‌های مشترک فیچرها برای پنل سلامت، مصرف و ویرایش محدودیت‌ها.
# quiz_random عمداً اینجا نیست چون سقف مصرف روزانه ندارد.
_FEATURE_DISPLAY_NAMES = {
    "ai": "🤖 پرسش از AI",
    "ocr": "📸 تبدیل عکس به متن",
    "stt": "🎙 تبدیل ویس به متن",
    "quiz": "🧠 کوییز از متن",
    "jozve": "🎓 ویس استاد به جزوه",
}
