"""Five-field cron matching (minute hour day-of-month month day-of-week), UTC, with the
same rules GitHub's scheduler uses: *, lists, ranges, steps, and day-of-month OR
day-of-week when both are restricted."""
from __future__ import annotations

from datetime import datetime, timedelta

_LIMITS = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def _field(text: str, lo: int, hi: int) -> set[int]:
    values: set[int] = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = int(step_text)
            if step < 1:
                raise ValueError(f"bad step in {text!r}")
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = int(part)
            end = hi if step > 1 else start
        if start < lo or end > hi or start > end:
            raise ValueError(f"{text!r} is outside {lo}-{hi}")
        values.update(range(start, end + 1, step))
    return values


class Cron:
    def __init__(self, expr: str):
        parts = expr.split()
        if len(parts) != 5:
            raise ValueError(f"cron needs 5 fields: {expr!r}")
        self.expr = expr
        self.minute, self.hour, self.dom, self.month, dow = (
            _field(p, lo, hi) for p, (lo, hi) in zip(parts, _LIMITS))
        self.dow = {d % 7 for d in dow}
        self.dom_any = parts[2] == "*"
        self.dow_any = parts[4] == "*"

    def matches(self, t: datetime) -> bool:
        if t.minute not in self.minute or t.hour not in self.hour or t.month not in self.month:
            return False
        dom_ok = t.day in self.dom
        dow_ok = (t.isoweekday() % 7) in self.dow
        if self.dom_any or self.dow_any:
            return dom_ok and dow_ok
        return dom_ok or dow_ok


def fired_between(expr: str, after: datetime, until: datetime) -> bool:
    """Whether the cron fires at any whole minute in (after, until]."""
    cron = Cron(expr)
    t = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    while t <= until:
        if cron.matches(t):
            return True
        t += timedelta(minutes=1)
    return False
