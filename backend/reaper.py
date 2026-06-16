"""Subprocess reaper -- stop the SDK's worker CLI subprocesses from leaking.

Each ClaudeSDKClient spawns a `claude` CLI subprocess. The SDK does not always
clean these up, so on a hard server kill they orphan (with a cwd inside the
project), which can even lock the project directory. This reaper:

  * on graceful shutdown, kills our whole subprocess tree;
  * persists live child PIDs to a file so that, even after a HARD kill where no
    shutdown code runs, the NEXT startup can find and reap the orphans.

PID reuse is guarded against by checking the process name before killing a
persisted PID.
"""

from __future__ import annotations

import os
from pathlib import Path

import psutil


def _terminate(p: psutil.Process) -> None:
    try:
        p.terminate()
    except psutil.Error:
        pass


def _kill(p: psutil.Process) -> None:
    try:
        p.kill()
    except psutil.Error:
        pass


class ProcessReaper:
    def __init__(self, pid_file: Path) -> None:
        self.pid_file = pid_file

    def _children(self) -> list[psutil.Process]:
        try:
            return psutil.Process(os.getpid()).children(recursive=True)
        except psutil.Error:
            return []

    def persist(self) -> None:
        """Record the current set of child PIDs so a future run can reap them."""
        pids = [c.pid for c in self._children()]
        try:
            self.pid_file.write_text("\n".join(str(p) for p in pids))
        except OSError:
            pass

    def reap_orphans(self) -> int:
        """Kill leftover subprocesses recorded by a previously hard-killed run."""
        if not self.pid_file.exists():
            return 0
        try:
            pids = [int(x) for x in self.pid_file.read_text().split() if x.strip()]
        except (OSError, ValueError):
            pids = []

        killed = 0
        for pid in pids:
            try:
                p = psutil.Process(pid)
                name = (p.name() or "").lower()
                # Guard against PID reuse: only kill if it still looks like our
                # spawned CLI subprocess.
                if "claude" in name or "node" in name:
                    for child in p.children(recursive=True):
                        _kill(child)
                    _kill(p)
                    killed += 1
            except psutil.NoSuchProcess:
                pass
            except psutil.Error:
                pass

        try:
            self.pid_file.unlink()
        except OSError:
            pass
        return killed

    def kill_tree(self) -> None:
        """Terminate, then force-kill, every subprocess we spawned."""
        children = self._children()
        for c in children:
            _terminate(c)
        _gone, alive = psutil.wait_procs(children, timeout=3)
        for c in alive:
            _kill(c)
        try:
            if self.pid_file.exists():
                self.pid_file.unlink()
        except OSError:
            pass
