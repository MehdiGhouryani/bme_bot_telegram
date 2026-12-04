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


class LastMainAdminRequired(ValueError):
    """Raised when an operation would remove the last dynamic main admin."""


async def remove_admin(user_id: int, *, allow_no_main: bool = False) -> bool:
    """Delete one dynamic admin without orphaning main-admin authorization."""
    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            async with conn.execute(
                "SELECT role FROM admins WHERE user_id = ?", (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                await conn.rollback()
                return False
            if row[0] == "main" and not allow_no_main:
                async with conn.execute(
                    "SELECT COUNT(*) FROM admins WHERE role = 'main'",
                ) as cursor:
                    count = (await cursor.fetchone())[0]
                if count <= 1:
                    raise LastMainAdminRequired(
                        "at least one main admin must remain configured"
                    )
            cursor = await conn.execute(
                "DELETE FROM admins WHERE user_id = ?", (user_id,),
            )
            await conn.commit()
            return cursor.rowcount > 0
        except BaseException:
            await conn.rollback()
            raise


async def update_admin_role(
    user_id: int,
    role: str,
    *,
    allow_no_main: bool = False,
) -> bool:
    """Change one dynamic admin role and preserve at least one main admin."""
    if role not in {"regular", "main"}:
        raise ValueError("role must be 'regular' or 'main'")

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            async with conn.execute(
                "SELECT role FROM admins WHERE user_id = ?", (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                await conn.rollback()
                return False
            if row[0] == "main" and role != "main" and not allow_no_main:
                async with conn.execute(
                    "SELECT COUNT(*) FROM admins WHERE role = 'main'",
                ) as cursor:
                    count = (await cursor.fetchone())[0]
                if count <= 1:
                    raise LastMainAdminRequired(
                        "at least one main admin must remain configured"
                    )
            cursor = await conn.execute(
                "UPDATE admins SET role = ? WHERE user_id = ?",
                (role, user_id),
            )
            await conn.commit()
            return cursor.rowcount > 0
        except BaseException:
            await conn.rollback()
            raise


async def list_admins() -> list[dict]:
    """همه‌ی ادمین‌های دینامیک، قدیمی‌ترین اول (ترتیب افزوده‌شدن)."""
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT user_id, added_by, added_at, role FROM admins ORDER BY added_at ASC"
        ) as cursor:
            rows = await cursor.fetchall()

    columns = ("user_id", "added_by", "added_at", "role")
    return [dict(zip(columns, row)) for row in rows]
