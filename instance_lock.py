"""Single-instance lock guard to prevent multiple Laptop Remote agents."""

from __future__ import annotations

import os
from pathlib import Path


def default_lock_path() -> Path:
    env_path = os.environ.get("LAPTOP_REMOTE_LOCK_PATH", "").strip()
    if env_path:
        return Path(env_path)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home()
    return base / "LaptopRemote" / "agent.lock"


class SingleInstanceLock:
    """Exclusive OS file lock preventing simultaneous agent instances."""

    def __init__(self, lock_path: Path | str | None = None) -> None:
        self.path = Path(lock_path) if lock_path is not None else default_lock_path()
        self._fp = None
        self._acquired = False

    def acquire(self) -> bool:
        """Try to acquire the exclusive lock. Returns True if acquired, False if already held."""
        if self._acquired:
            return True

        self.path.parent.mkdir(parents=True, exist_ok=True)
        fp = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                fp.seek(0)
                if self.path.stat().st_size == 0:
                    fp.write(b"0")
                    fp.flush()
                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fp = fp
            self._acquired = True
            return True
        except OSError:
            fp.close()
            return False

    def release(self) -> None:
        """Release the lock if held."""
        if not self._acquired or self._fp is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._fp.seek(0)
                msvcrt.locking(self._fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fp.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                self._fp.close()
            except OSError:
                pass
            self._fp = None
            self._acquired = False

    def __enter__(self) -> SingleInstanceLock:
        if not self.acquire():
            raise RuntimeError("Another Laptop Remote instance is already running.")
        return self

    def __exit__(self, *_args: object) -> None:
        self.release()
