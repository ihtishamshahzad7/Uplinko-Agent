"""Reminder schedule. The worker calls process(), so reminders work without any browser being open."""
import calendar
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Group, Reminder, ReminderNotification, Tenant, now

AGAIN_AFTER = timedelta(hours=24)


def next_due(due: datetime, repeat: str, day: int | None, after: datetime) -> datetime:
    """The first date of the series that is later than 'after'. Missed dates are skipped instead of piling up."""
    months = {"monthly": 1, "yearly": 12}.get(repeat)
    d = due
    while d <= after:
        if months:
            m = d.month - 1 + months
            y, m = d.year + m // 12, m % 12 + 1
            d = d.replace(year=y, month=m, day=min(day or d.day, calendar.monthrange(y, m)[1]))
        else:
            step = timedelta(days=1 if repeat == "daily" else 7)
            d += step * max(1, (after - d) // step)
    return d


def process(db: Session) -> int:
    """Marks reminders as due and writes a notification; a reminder that stays open is repeated once a day."""
    t, sent = now(), 0
    active = select(Group.id).where(or_(Group.tenant_id.is_(None), Group.tenant_id.not_in(select(Tenant.id).where(Tenant.status == "disabled"))))
    for r in db.scalars(select(Reminder).where(Reminder.group_id.in_(active), Reminder.status.in_(("pending", "due")), Reminder.due_at <= t)):
        last = db.scalar(select(ReminderNotification.created_at).where(ReminderNotification.reminder_id == r.id, ReminderNotification.due_at == r.due_at)
                         .order_by(ReminderNotification.id.desc()).limit(1))
        if r.status == "due" and last and t - last < AGAIN_AFTER:
            continue
        r.status = "due"
        db.add(ReminderNotification(group_id=r.group_id, reminder_id=r.id, due_at=r.due_at, owner_id=r.owner_id, private=r.private,
                                    text=r.title if not last else f"Still open: {r.title}"[:300], source="monitor"))
        sent += 1
    db.commit()
    return sent


def complete(r: Reminder, username: str) -> None:
    t = now()
    r.completed_at, r.completed_by = t, username
    if r.repeat == "none":
        r.status = "done"
    else:
        r.due_at, r.status = next_due(r.due_at, r.repeat, r.repeat_day, max(t, r.due_at)), "pending"
