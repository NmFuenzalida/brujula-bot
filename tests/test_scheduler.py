from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.task import TaskStatus
from app.scheduler import jobs
from app.services.reminder_service import next_notification_at


class FakeJob:
    def __init__(self, name, data=None):
        self.name = name
        self.data = data
        self.removed = False

    def schedule_removal(self):
        self.removed = True


class FakeJobQueue:
    def __init__(self, initial=None):
        self.items = list(initial or [])
        self.calls = []

    def get_jobs_by_name(self, name):
        return tuple(job for job in self.items if job.name == name and not job.removed)

    def jobs(self):
        return tuple(job for job in self.items if not job.removed)

    def run_once(self, callback, when, data, name, job_kwargs=None):
        job = FakeJob(name, data)
        self.items.append(job)
        self.calls.append(
            SimpleNamespace(
                callback=callback, when=when, data=data, name=name, job_kwargs=job_kwargs
            )
        )
        return job


def _task(**kwargs):
    defaults = {
        "id": 7,
        "status": TaskStatus.pending,
        "due_at": datetime(2099, 1, 1, 12, 0, tzinfo=UTC),
        "last_notified_at": None,
        "notify_count": 0,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_next_notification_uses_due_at_for_first_alert():
    now = datetime(2099, 1, 1, 10, 0, tzinfo=UTC)
    due = datetime(2099, 1, 1, 12, 0, tzinfo=UTC)
    assert next_notification_at(_task(due_at=due), now) == due


def test_next_notification_uses_renotify_interval(monkeypatch):
    monkeypatch.setattr(jobs.settings, "reminder_renotify_minutes", 30)
    sent_at = datetime(2099, 1, 1, 12, 0, tzinfo=UTC)
    task = _task(last_notified_at=sent_at, notify_count=1)
    assert next_notification_at(task, sent_at) == sent_at + timedelta(minutes=30)


def test_next_notification_stops_at_limit(monkeypatch):
    monkeypatch.setattr(jobs.settings, "reminder_max_renotifications", 3)
    assert next_notification_at(_task(notify_count=4)) is None


def test_schedule_replaces_only_same_task():
    previous = FakeJob("reminder:7")
    other = FakeJob("reminder:9")
    queue = FakeJobQueue([previous, other])
    when = datetime(2099, 1, 1, 12, 0, tzinfo=UTC)

    jobs.schedule_task_job(queue, 7, when)

    assert previous.removed is True
    assert other.removed is False
    assert queue.calls[-1].name == "reminder:7"
    assert queue.calls[-1].data == {"task_id": 7}
    assert queue.calls[-1].when == when


def test_schedule_allows_overdue_job_to_run():
    """Un aviso vencido debe ejecutarse aunque el job se registre segundos tarde.

    Sin esto, APScheduler lo descarta con su margen por defecto de 1 s y la tarea
    queda con notify_count=0 para siempre (visto en producción con reminder:56).
    """
    queue = FakeJobQueue()
    overdue = datetime(2020, 1, 1, 12, 0, tzinfo=UTC)

    jobs.schedule_task_job(queue, 56, overdue)

    assert queue.calls[-1].job_kwargs == {"misfire_grace_time": None}


def test_reconcile_rebuilds_jobs_from_pending_tasks(monkeypatch):
    task = _task(id=11)
    closed = []
    db = SimpleNamespace(close=lambda: closed.append(True))
    queue = FakeJobQueue([FakeJob("reminder:old"), FakeJob("daily-summary")])

    monkeypatch.setattr(jobs, "SessionLocal", lambda: db)
    monkeypatch.setattr(jobs, "get_all_pending_tasks", lambda current_db: [task])

    assert jobs.reconcile_reminder_jobs(queue) == 1
    assert closed == [True]
    assert queue.get_jobs_by_name("reminder:old") == ()
    assert queue.get_jobs_by_name("daily-summary")
    assert queue.get_jobs_by_name("reminder:11")


@pytest.mark.asyncio
async def test_scheduled_callback_chains_next_notification(monkeypatch):
    queue = FakeJobQueue()
    next_at = datetime(2099, 1, 1, 13, 0, tzinfo=UTC)

    async def fake_send(bot, task_id):
        assert bot == "bot"
        assert task_id == 7
        return next_at

    monkeypatch.setattr(jobs, "send_task_reminder", fake_send)
    context = SimpleNamespace(
        bot="bot",
        job=SimpleNamespace(data={"task_id": 7}),
        job_queue=queue,
    )

    await jobs.send_scheduled_reminder(context)

    assert queue.calls[-1].when == next_at
    assert queue.calls[-1].name == "reminder:7"


@pytest.mark.asyncio
async def test_duplicate_callback_does_not_send_twice(monkeypatch):
    queue = FakeJobQueue()

    async def must_not_run(bot, task_id):
        raise AssertionError("duplicate notification")

    monkeypatch.setattr(jobs, "send_task_reminder", must_not_run)
    context = SimpleNamespace(
        bot="bot",
        job=SimpleNamespace(data={"task_id": 7}),
        job_queue=queue,
    )
    jobs._RUNNING_TASK_IDS.add(7)
    try:
        await jobs.send_scheduled_reminder(context)
    finally:
        jobs._RUNNING_TASK_IDS.discard(7)

    assert not queue.calls
