"""Shared group greeting template."""
DEFAULT_WELCOME_TEXT = (
    "🎉 به گروه دانشجویان مهندسی پزشکی خوش اومدی {name}!\n"
    "برای استفاده از امکانات بات (پرسش‌وپاسخ هوشمند، تبدیل عکس/ویس به متن، "
    "کوییز و ...) کافیه وارد چت خصوصی با بات بشی و /start رو بزنی."
)


def render(template: str, name: str) -> str:
    return template.replace("{name}", name)


def plain(text: str) -> bool:
    return not any(ch in text for ch in "\\*_[]`~|<>#") and not any(
        line.lstrip().startswith(("- ", "+ ")) for line in text.splitlines()
    )


def valid(text: str) -> bool:
    return (
        bool(text.strip()) and plain(text)
        and all(ch == "\n" or ord(ch) >= 32 for ch in text)
        and len(render(text, "🙂" * 64).encode("utf-16-le")) <= 8192
    )
