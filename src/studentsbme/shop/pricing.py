from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP


@dataclass(frozen=True)
class TrialRate:
    toman: int
    observed: int

    def valid(self, now):
        return 0 < self.toman <= 10**9 and 0 <= now - self.observed < 600

    def amount(self, price):
        return int((Decimal(price) * self.toman).quantize(Decimal(1), rounding=ROUND_HALF_UP))

    def fields(self, price):
        return dict(
            total_toman=f"{self.amount(price):,}",
            rate_toman=f"{self.toman:,}",
            rate_time=datetime.fromtimestamp(self.observed, timezone.utc).strftime("%H:%M UTC"),
        )
