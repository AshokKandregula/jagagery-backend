"""Keeps two payment checks apart and remembers when the last one finished."""

from contextlib import contextmanager
from datetime import datetime, timedelta

from django.db import DatabaseError
from django.utils import timezone

from .models import ReconcileHeartbeat

# Two checks missed at the slowest pace we allow, ten minutes.
LATE_AFTER = timedelta(minutes=20)
# Any number, as long as nothing else in this database locks the same one.
LOCK_ID = 340_034


@contextmanager
def only_run(connection):
    """Yield True if no other check is running, and keep others out until the end.

    The lock belongs to the database connection: a check that dies gives it back.
    """
    if connection.vendor != 'postgresql':
        yield True
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)', [LOCK_ID])
        [is_ours] = cursor.fetchone()
    try:
        yield is_ours
    finally:
        if is_ours:
            _unlock(connection)


def _unlock(connection):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [LOCK_ID])
    except DatabaseError:
        connection.close()   # which gives the lock back too


def record_finished_run() -> None:
    ReconcileHeartbeat.objects.update_or_create(
        pk=ReconcileHeartbeat.ONLY_ROW, defaults={'finished_at': timezone.now()},
    )


def is_reconcile_late(now: datetime | None = None) -> bool:
    """True if no check has finished lately, or none ever has."""
    since = (now or timezone.now()) - LATE_AFTER
    return not ReconcileHeartbeat.objects.filter(finished_at__gte=since).exists()
