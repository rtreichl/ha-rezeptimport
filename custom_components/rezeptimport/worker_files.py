"""Install the bundled CodexInHA worker in the shared directory."""

import os
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

WORKER_DIR = Path("/share/rezeptimport-worker")
BUNDLED_WORKER = Path(__file__).with_name("worker")
WORKER_FILES = ("rezept.schema.json", "codexinha-worker.sh")
WORKER_HEARTBEAT = WORKER_DIR / "heartbeat"


def heartbeat_mtime(heartbeat):
    try:
        return heartbeat.stat().st_mtime
    except FileNotFoundError:
        return 0


def worker_current(heartbeat=WORKER_HEARTBEAT):
    """Check that the heartbeat belongs to the bundled worker version."""
    try:
        running = heartbeat.with_suffix(".sha256").read_text(encoding="ascii").strip()
        return running == sha256((BUNDLED_WORKER / "codexinha-worker.sh").read_bytes()).hexdigest()
    except (OSError, UnicodeError):
        return False


def install_worker_files(destination=WORKER_DIR):
    """Replace only bundled files whose contents have changed."""
    destination.mkdir(mode=0o755, parents=True, exist_ok=True)
    if destination.is_symlink():
        raise OSError("Recipe worker directory must not be a symbolic link")

    for name in WORKER_FILES:
        contents = (BUNDLED_WORKER / name).read_bytes()
        target = destination / name
        if not target.is_symlink() and target.is_file() and target.read_bytes() == contents:
            continue

        with NamedTemporaryFile(dir=destination, prefix=f".{name}.", delete=False) as staged:
            temporary = Path(staged.name)
            try:
                staged.write(contents)
                staged.close()
                temporary.chmod(0o644)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
