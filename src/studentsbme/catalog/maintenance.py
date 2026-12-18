"""Shared maintenance section labels."""

MAINTENANCE_ITEMS = [
    ("common_failures", "خرابی‌های رایج"),
    ("troubleshooting", "راهنمای عیب‌یابی و مشاوره"),
    ("spare_parts", "قطعات مهم و یدکی"),
    ("calibration", "دوره‌ی سرویس و کالیبراسیون"),
]

# تنها منبع حقیقت برای اعتبارسنجی item_key — همان الگوی
# equipment_tree.get_allowed_actions().
ITEM_KEYS = frozenset(key for key, _ in MAINTENANCE_ITEMS)

ITEM_LABELS = dict(MAINTENANCE_ITEMS)


def get_label(item_key: str) -> str:
    """برچسب فارسی یک item_key. برای item_key نامعتبر، خودِ کلید را برمی‌گرداند
    (نباید عملاً پیش بیاید چون فراخواننده‌ها قبلش ITEM_KEYS را چک می‌کنند؛ این
    فقط یک محافظ دفاعی ارزان است، نه رفتار اصلی)."""
    return ITEM_LABELS.get(item_key, item_key)
