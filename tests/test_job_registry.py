"""One live job per mode, independent cancellation, stale-callback safety."""

from __future__ import annotations

from services.job_registry import JobRegistry


class _Task:
    def __init__(self):
        self.cancelled = False

    def done(self):
        return self.cancelled

    def cancel(self):
        self.cancelled = True


class _Engine:
    def __init__(self):
        self.cancelled = 0

    def cancel(self):
        self.cancelled += 1


def test_one_job_per_mode_and_cross_mode_concurrency():
    reg = JobRegistry()
    u_engine, e_engine = _Engine(), _Engine()
    assert reg.begin("username", "alice", u_engine) is not None
    assert reg.begin("username", "bob", u_engine) is None
    assert reg.begin("email", "a@b.co", e_engine) is not None
    assert reg.active_count() == 2
    assert reg.get("username").target == "alice"
    assert reg.get("email").target == "a@b.co"


def test_cancel_only_touches_one_mode():
    reg = JobRegistry()
    u_engine, e_engine = _Engine(), _Engine()
    utask, etask = _Task(), _Task()
    reg.begin("username", "alice", u_engine)
    reg.attach_task("username", utask)
    reg.begin("email", "a@b.co", e_engine)
    reg.attach_task("email", etask)

    assert reg.cancel("username") is True
    assert utask.cancelled is True
    assert etask.cancelled is False
    assert u_engine.cancelled == 1
    assert e_engine.cancelled == 0
    assert reg.active_count() == 1
    assert reg.get("email") is not None


def test_a_stale_done_callback_cannot_clear_a_new_job():
    reg = JobRegistry()
    old, new = _Task(), _Task()
    reg.begin("username", "alice", _Engine())
    reg.attach_task("username", old)
    reg.cancel("username")
    reg.begin("username", "bob", _Engine())
    reg.attach_task("username", new)

    reg.finish("username", task=old)
    assert reg.get("username") is not None
    assert reg.get("username").target == "bob"

    reg.finish("username", task=new)
    assert reg.get("username") is None


def test_reset_cancels_and_drops_everything():
    reg = JobRegistry()
    task = _Task()
    reg.begin("email", "a@b.co", _Engine())
    reg.attach_task("email", task)
    reg.reset_for_tests()
    assert task.cancelled is True
    assert reg.active_count() == 0
