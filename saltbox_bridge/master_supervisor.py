"""Supervise the local master without a Docker socket or a running Bridge."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from uuid import uuid4

from saltbox_bridge.managed import LINK, ROOT, activate, locked, provision, read, write

START_TIMEOUT = 120


def finish_request(root: Path, request: dict[str, str], status: str) -> None:
    # Called under the configuration lock. A late startup must not clear a newer request.
    write(root / request['operation'], status)
    if read(root / 'restart') == request:
        (root / 'restart').unlink()


def rollback(root: Path, failed: str, request: dict[str, str] | None) -> bool:
    with locked(root):
        good = read(root / 'good', 'initial')
        if failed == good or (root / 'current').readlink().name != failed:
            if request:
                finish_request(root, request, 'failed')
            return False
        activate(root, good)
        return True


def confirm_start(root: Path, generation: str, request: dict[str, str] | None) -> None:
    with locked(root):
        previous = read(root / 'good', 'initial')
        if previous != generation:
            write(root / 'previous', previous)
        write(root / 'good', generation)
        if request:
            status = 'applied' if request['generation'] == generation else 'rolled_back'
            finish_request(root, request, status)
        (root / 'awaiting_ready').unlink(missing_ok=True)


def check_local_start(root: Path, boot: str, request: dict[str, str]) -> bool:
    if read(root / 'engine') != boot:
        return False
    # Redis may be unreachable. Release the request without promoting the
    # generation until the same boot reports full readiness.
    with locked(root):
        write(root / 'awaiting_ready', {'boot': boot, 'operation': request['operation']})
        finish_request(root, request, 'unknown')
    return True


def stop_child(child: subprocess.Popen[bytes]) -> None:
    child.terminate()
    try:
        child.wait(timeout=25)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()


def monitor_child(
    child: subprocess.Popen[bytes],
    root: Path,
    boot: str,
    generation: str,
    request: dict[str, str] | None,
    stopping: Callable[[], bool],
) -> tuple[bool, bool]:
    started = False
    restart_requested = False
    deadline = time.monotonic() + START_TIMEOUT if request else None
    while child.poll() is None and not stopping():
        if not started and read(root / 'invalid') == boot:
            break
        if not started and read(root / 'ready') == boot:
            confirm_start(root, generation, request)
            started = True
        if not started and request and deadline is not None and time.monotonic() >= deadline:
            if not check_local_start(root, boot, request):
                break
            deadline = None
        if started and (root / 'restart').exists():
            restart_requested = True
            time.sleep(1)  # let the signed response reach Core before stopping the worker
            break
        time.sleep(0.25)
    return started, restart_requested


def supervise(command: list[str], root: Path) -> int:
    stopping = False

    def stop(_signal: int, _frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        boot = uuid4().hex
        generation = (root / 'current').readlink().name
        request = read(root / 'restart')
        env = dict(os.environ, SALTBOX_CONFIGURATION_BOOT=boot)
        child = subprocess.Popen(command, env=env, start_new_session=True)  # noqa: S603
        started, restart_requested = monitor_child(child, root, boot, generation, request, lambda: stopping)
        if child.poll() is None:
            stop_child(child)
        if stopping or restart_requested or (not started and rollback(root, generation, request)):
            continue
        return child.returncode or 1
    return 0


if __name__ == '__main__':
    provision(ROOT, LINK)
    sys.exit(supervise(sys.argv[1:], ROOT))
