"""Deny real process, network and foreign-library I/O in synthetic CI fixtures."""

from contextlib import contextmanager
import os
import subprocess
import sys


class ExternalIOAttempt(AssertionError):
    pass


class IOSandbox:
    def __init__(self):
        self.events = []

    def reject(self, event):
        self.events.append({"event": event, "handled": False})
        raise ExternalIOAttempt(f"Real external I/O is forbidden in this fixture: {event}")

    def audit(self, event, args):
        if (
            event.startswith(("socket.", "subprocess.", "ctypes."))
            or event.startswith(("os.exec", "os.spawn", "os.posix_spawn", "os.fork"))
            or event == "os.system"
        ):
            self.reject(event)

    def wrap(self, module, name):
        def guarded(*args, **kwargs):
            self.reject(f"{module.__name__}.{name}")

        guarded.__name__ = name
        guarded.__module__ = module.__name__
        setattr(module, name, guarded)

    @contextmanager
    def no_io(self):
        """Check sticky denials; leaving this context never enables real I/O."""
        start = len(self.events)
        try:
            yield
        finally:
            unexpected = [event for event in self.events[start:] if not event["handled"]]
            if unexpected:
                raise ExternalIOAttempt(
                    f"Unrecorded external I/O occurred: {unexpected[0]['event']}"
                ) from None

    @contextmanager
    def expect_denial(self, prefix):
        start = len(self.events)
        try:
            with self.no_io():
                yield
        except ExternalIOAttempt:
            pass
        finally:
            events = self.events[start:]
            for event in events:
                event["handled"] = True
        assert len(events) == 1 and events[0]["event"].startswith(prefix), \
            "The probe must encounter exactly the expected runtime I/O denial."


SANDBOX = IOSandbox()
sys.addaudithook(SANDBOX.audit)
SANDBOX.wrap(subprocess, "Popen")
for name in dir(os):
    if name == "system" or name.startswith(("exec", "posix_spawn", "spawn", "fork")):
        if callable(getattr(os, name)):
            SANDBOX.wrap(os, name)

# CPython's private native launcher predates its public process audit event.
if os.name == "posix":
    import _posixsubprocess

    SANDBOX.wrap(_posixsubprocess, "fork_exec")
    if hasattr(subprocess, "_fork_exec"):
        SANDBOX.wrap(subprocess, "_fork_exec")
