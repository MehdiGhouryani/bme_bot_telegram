"""Versioned shop drafts. No public checkout."""

import re
from .formatting import rich
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,24}$")]
Label = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[^\r\n{}]+$")]
Text = Annotated[str, Field(min_length=1, max_length=4096)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Button(Model):
    id: Key
    title: Label
    parent: Key | None
    kind: Literal["category", "product", "plan", "info", "back", "home", "details", "summary"]
    enabled: bool = True
    message: str = Field(default="", max_length=4096)
    price: str = Field(default="1.00", pattern=r"^(?:0|[1-9][0-9]{0,5})\.[0-9]{2}$")
    days: int = Field(default=30, ge=1, le=3650)
    hours: int = Field(default=24, ge=1, le=87600)
    first: bool = False
    codex: bool = False
    capacity: int = Field(default=0, ge=0, le=1000000)
    summary: str = Field(default="", max_length=4096)
    full: str = Field(default="", max_length=4096)


def render(text, values):
    def substitute(match):
        if match[1] not in values:
            raise ValueError("متغیر نامعتبر")
        return str(values[match[1]])

    result = re.sub(r"\{([a-z_]+)\}", substitute, text)
    if "{" in result or "}" in result or len(result.encode("utf-16-le")) > 8192:
        raise ValueError("قالب نامعتبر یا بلند")
    return result


class Catalog(Model):
    intro: Text
    summary: Text
    full: Text
    buttons: list[Button] = Field(max_length=150)

    def preview(self, pricing=None):
        items = {b.id: b for b in self.buttons}
        if len(items) != len(self.buttons):
            raise ValueError("شناسه تکراری")
        result = {}
        rich(render(self.intro, {}))
        for b in self.buttons:
            if (
                "[" in b.title
                or "]" in b.title
                or not b.title.strip()
                or len(b.title.encode("utf-16-le")) > 128
            ):
                raise ValueError("عنوان نامعتبر")
            rich(render(b.message, {}))
            chain = [b]
            while chain[-1].parent:
                parent = items.get(chain[-1].parent)
                if (
                    not parent
                    or parent in chain
                    or parent.kind not in ("category", "product", "plan")
                ):
                    raise ValueError("مسیر نامعتبر")
                chain.append(parent)
            if (
                b.kind == "category"
                and b.parent
                or b.kind in ("product", "plan")
                and (
                    len(chain) < 2
                    or chain[1].kind != ("product" if b.kind == "plan" else "category")
                )
            ):
                raise ValueError("والد نامعتبر")
            if b.kind != "plan":
                continue
            if b.price == "0.00":
                raise ValueError("قیمت نامعتبر")
            warranty = f"{b.hours // 24} روز" if not b.hours % 24 else f"{b.hours} ساعت"
            values = dict(
                plan_title=b.title,
                subscription_days=b.days,
                price_usdt=b.price,
                warranty_label=("ورود اول · " if b.first else "") + warranty,
                codex="فعال‌سازی Codex و تأیید شماره از قبل انجام شده است"
                if b.codex
                else "فعال‌سازی و تأیید شماره در صورت نیاز با کاربر است",
                total_toman="—",
                rate_toman="—",
                rate_time="—",
            )
            if pricing:
                values.update(pricing(b.price))
            for name in ("summary", "full"):
                texts = [getattr(x, name) for x in [*chain, self] if getattr(x, name)]
                result.setdefault(b.id, {})[name] = [render(t, values) for t in texts][0]
                result[b.id][name + "_rich"] = rich(result[b.id][name])
        return result

    def resolve(self, callback, revision):
        for b in self.buttons:
            if callback == f"shop:{revision}:{b.id}":
                node = b
                while node.enabled:
                    if not node.parent:
                        return b
                    node = next(x for x in self.buttons if x.id == node.parent)
        raise ValueError("دکمه قدیمی یا غیرفعال")

    @model_validator(mode="after")
    def validate_catalog(self):
        self.preview()
        return self


def initial():
    summary = "فروشگاه › ChatGPT\n⭐ {plan_title} · {subscription_days} روزه · {price_usdt} تتر\n👤 خصوصی\n⚡ تحویل پیشنهادی ۲ تا ۶ ساعت پس از تأیید پرداخت\n🛡 گارانتی {warranty_label} از تحویل\n🏦 {total_toman} تومان · نرخ {rate_toman} در {rate_time}"
    buttons = [
        Button(id="plus", parent=None, title="GPT Plus", kind="category"),
        Button(
            id="gpt",
            parent="plus",
            title="ChatGPT Plus",
            kind="product",
            message="📅 همه طرح‌ها ۳۰ روزه‌اند. قیمت به گارانتی و خدمات Codex بستگی دارد.\n💻 Codex دستیار برنامه‌نویسی است. برای استفاده روزمره طرح پایه کافی است.\n👇 طرح را انتخاب کن.",
        ),
    ]
    for i, (price, hours, label) in enumerate(
        zip(
            ["4.20", "5.20", "6.00", "8.70", "9.50"],
            [1, 120, 120, 720, 720],
            ["ورود", "5D", "5D + Codex", "30D", "30D + Codex"],
        ),
        1,
    ):
        buttons.append(
            Button(
                id=f"GP0{i}",
                kind="plan",
                parent="gpt",
                title="GPT Plus (1 Month) — گارانتی " + label,
                price=price,
                hours=hours,
                first=i == 1,
                codex=i in (3, 5),
                enabled=False,
            )
        )
    buttons.append(Button(id="return", kind="back", parent="gpt", title="بازگشت"))
    return Catalog(
        intro="دسته‌بندی مورد نظر رو انتخاب کن",
        summary=summary,
        full=summary + "\nفقط قطع اشتراک Plus در بازه ضمانت برای جایگزینی بررسی می‌شود.\n{codex}",
        buttons=buttons,
    )
