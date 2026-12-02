"""SHA-256 helpers for the video core's artifact records."""

import hashlib
from pathlib import Path


def sha256_file(path: Path) -> str:
    """Hash a file using read_bytes; propagate its original filesystem errors."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hash_file(path: Path) -> str:
    """Hash a file in 1 MiB chunks; propagate its original filesystem errors."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
