# src/bme_bot/db/admins_repository.py
#
# ادمین‌های اضافه‌شده از داخل بات توسط ادمین اصلی — مکمل فهرست استاتیک
# config.ADMIN_CHAT_ID (که فقط با ویرایش .env + ریستارت عوض می‌شه). این
# مخزن فقط لایه‌ی خام دیتابیسه؛ منطق «چه کسی ادمینه» و cache حافظه‌ای برای
# جلوگیری از async-کردن is_admin() سراسر کدبیس، تو utils/admin.py هست —
# نگاه کنید به کامنت آنجا برای توضیح کامل تصمیم.

from datetime import datetime, timezone

from . import app_connection


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


async def add_admin(user_id: int, added_by: int, role: str = "regular") -> None:
    """Add or update a dynamic admin and persist its authorization role.

    Existing rows default to regular during the additive schema migration.
    """
    if role not in {"regular", "main"}:
        raise ValueError("role must be 'regular' or 'main'")

    now = _now_iso()
    async with app_connection.get_connection() as conn:
        await conn.execute(
            "INSERT INTO admins (user_id, added_by, added_at, role) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "added_by = excluded.added_by, added_at = excluded.added_at, role = excluded.role",
            (user_id, added_by, now, role),
        )
        await conn.commit()


async def remove_admin(user_id: int) -> bool:
    """حذف می‌کند؛ True اگر واقعاً ردیفی حذف شد (یعنی از قبل ادمین دینامیک
    بود)، False اگر اصلاً نبود."""
    async with app_connection.get_connection() as conn:
        cursor = await conn.execute("DELETE FROM admins WHERE user_id = ?", (user_id,))
        await conn.commit()
        return cursor.rowcount > 0


async def list_admins() -> list[dict]:
    """همه‌ی ادمین‌های دینامیک، قدیمی‌ترین اول (ترتیب افزوده‌شدن)."""
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT user_id, added_by, added_at, role FROM admins ORDER BY added_at ASC"
        ) as cursor:
            rows = await cursor.fetchall()

    columns = ("user_id", "added_by", "added_at", "role")
    return [dict(zip(columns, row)) for row in rows]
