"""Tickets that carry the user's approval from the Claude Code permission prompt to a script.

.claude/hooks/guard_params.py leaves a ticket while it asks the user; the script takes it once. The hook
removes unused tickets before every other command, so a rejected request leaves nothing usable behind.
"""
import hashlib
import os
from pathlib import Path

DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
PREFIX = f"groot-approval-{os.getuid()}-"


def _file(purpose, subject):
    """subject: a plan file (its content counts) or the exact list of arguments."""
    data = subject.read_bytes() if isinstance(subject, Path) else "\0".join(subject).encode()
    return DIR / f"{PREFIX}{purpose}-{hashlib.sha256(data).hexdigest()}"


def clear():
    for old in DIR.glob(PREFIX + "*"):
        old.unlink(missing_ok=True)


def grant(purpose, subject):
    os.close(os.open(_file(purpose, subject), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))


def take(purpose, subject):
    """True once if the user was asked for exactly this."""
    ticket = _file(purpose, subject)
    try:
        own = ticket.lstat().st_uid == os.getuid()
        ticket.unlink()
    except OSError:
        return False
    return own
