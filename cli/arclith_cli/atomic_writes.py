"""Atomic, no-replace writes for generated project files."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO


@dataclass(frozen=True)
class FilePublication:
    """Identity of one file atomically published by this process."""

    path: Path
    device: int
    inode: int


def write_new_text_file(path: Path, content: str) -> FilePublication:
    """Publish complete UTF-8 content only if ``path`` is still absent."""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = -1
    temporary_path: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        temporary_path = Path(temporary_name)
        stream = os.fdopen(descriptor, mode="w", encoding="utf-8", newline="")
        descriptor = -1
        with stream:
            _write_and_sync(stream, content)
        temporary_path.chmod(0o644)
        identity = temporary_path.lstat()
        # A hard link publishes the complete inode atomically and, unlike
        # os.replace(), fails if a concurrent writer already created ``path``.
        os.link(temporary_path, path)
        return FilePublication(
            path=path,
            device=identity.st_dev,
            inode=identity.st_ino,
        )
    finally:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                # Cleanup is best-effort and must not hide the write outcome.
                pass
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                # A leaked hidden temporary is safer than masking the primary result.
                pass


def replace_text_file_if_unchanged(
    path: Path,
    *,
    expected: bytes,
    content: str,
) -> FilePublication:
    """Publish a complete replacement without overwriting a concurrent save.

    Blueprint migrations are explicit updates, unlike initial scaffolding where a
    no-replace hard link is sufficient.  The caller supplies the exact snapshot
    it planned against.  The live path is first detached into a private quarantine,
    then the replacement is linked with no-replace semantics.  A locally edited or
    concurrently recreated target is therefore retained instead of being silently
    overwritten.
    """

    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Migration target must be a regular file: {path}")
    if path.read_bytes() != expected:
        raise ValueError(f"File changed after migration planning; rerun the command: {path}")

    descriptor = -1
    temporary_path: Path | None = None
    quarantine_dir: Path | None = None
    displaced_path: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        temporary_path = Path(temporary_name)
        stream = os.fdopen(descriptor, mode="w", encoding="utf-8", newline="")
        descriptor = -1
        with stream:
            _write_and_sync(stream, content)
        temporary_path.chmod(0o644)
        published_identity = temporary_path.lstat()
        quarantine_dir = Path(
            tempfile.mkdtemp(
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".replace",
            )
        )
        displaced_path = quarantine_dir / "displaced"
        path.rename(displaced_path)
        if not _matches_expected_file(displaced_path, expected):
            _restore_quarantined_path(displaced_path, path)
            raise ValueError(
                f"File changed after migration planning; rerun the command: {path}"
            )
        try:
            # The hard link fails if another writer publishes a new target after
            # the atomic detach.  ``os.replace`` would overwrite that save.
            os.link(temporary_path, path)
        except OSError:
            _restore_quarantined_path(displaced_path, path)
            raise
        try:
            displaced_path.unlink()
        except OSError:
            # The displaced file was validated as the expected canonical snapshot.
            # A leaked private copy is safer than failing after the new inode became
            # visible without returning its publication identity to the caller.
            pass
        return FilePublication(
            path=path,
            device=published_identity.st_dev,
            inode=published_identity.st_ino,
        )
    finally:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                # Cleanup must not hide the original write or replacement failure.
                pass
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                # A leaked hidden temporary is safer than masking the primary error.
                pass
        if quarantine_dir is not None:
            try:
                quarantine_dir.rmdir()
            except OSError:
                # A non-empty quarantine preserves displaced concurrent content.
                pass


def remove_text_file_if_unchanged(
    publication: FilePublication,
    *,
    expected: bytes,
) -> bool:
    """Atomically detach and remove only the unchanged inode we published.

    ``False`` means rollback could not prove ownership.  Unexpected content is
    restored without replacing a newer target, or retained in the private
    quarantine if a concurrent target already occupies the path.
    """

    try:
        quarantine_dir = Path(
            tempfile.mkdtemp(
                dir=publication.path.parent,
                prefix=f".{publication.path.name}.",
                suffix=".rollback",
            )
        )
    except OSError:
        return False
    quarantine = quarantine_dir / "published"
    try:
        try:
            publication.path.rename(quarantine)
        except OSError:
            return False
        if _matches_publication(quarantine, publication, expected):
            try:
                quarantine.unlink()
            except OSError:
                return False
            return True
        _restore_quarantined_path(quarantine, publication.path)
        return False
    finally:
        try:
            quarantine_dir.rmdir()
        except OSError:
            # A non-empty quarantine preserves concurrently written content.
            pass


def validate_file_targets(project_dir: Path, targets: tuple[Path, ...]) -> None:
    """Reject target and ancestor collisions before any filesystem write."""

    for target in targets:
        relative = target.relative_to(project_dir)
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"Application blueprint target is not a file: {relative}")
        for parent in target.parents:
            if parent == project_dir:
                break
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise ValueError(
                    "Application blueprint parent must be a directory without "
                    f"symlinks: {parent.relative_to(project_dir)}"
                )


def _matches_expected_file(path: Path, expected: bytes) -> bool:
    try:
        return not path.is_symlink() and path.is_file() and path.read_bytes() == expected
    except OSError:
        return False


def _matches_publication(
    path: Path,
    publication: FilePublication,
    expected: bytes,
) -> bool:
    try:
        identity = path.lstat()
        return (
            not path.is_symlink()
            and path.is_file()
            and (identity.st_dev, identity.st_ino)
            == (publication.device, publication.inode)
            and path.read_bytes() == expected
        )
    except OSError:
        return False


def _restore_quarantined_path(quarantine: Path, target: Path) -> bool:
    """Restore a detached file without replacing a concurrently created target."""

    try:
        os.link(quarantine, target, follow_symlinks=False)
    except OSError:
        return False
    try:
        quarantine.unlink()
    except OSError:
        # Both hard links preserve the same inode; cleanup remains best-effort.
        pass
    return True


def _write_and_sync(stream: TextIO, content: str) -> None:
    stream.write(content)
    stream.flush()
    os.fsync(stream.fileno())
