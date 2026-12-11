"""Install the bundled CodexInHA worker in the shared directory."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

WORKER_DIR = Path("/share/rezeptimport-worker")
BUNDLED_WORKER = Path(__file__).with_name("worker")
WORKER_FILES = ("rezept.schema.json", "codexinha-worker.sh")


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
