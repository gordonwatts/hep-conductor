"""Normalize user prompt sources into a canonical input bundle."""

from __future__ import annotations

import shutil
from pathlib import Path


class InputBundleError(ValueError):
    """Raised when a prompt source cannot become a valid input bundle."""


def prepare_input_bundle(destination: Path | str, prompt_source: str | Path) -> Path:
    """Create ``destination`` with a root ``prompt.md`` and optional inputs.

    ``prompt_source`` may be inline text, a text file, or a directory. Directory
    sources are copied as-is and must already contain ``prompt.md`` at their
    root.
    """

    bundle = Path(destination).resolve()
    source = Path(prompt_source).expanduser().resolve() if isinstance(prompt_source, Path) else Path(prompt_source).expanduser().resolve()
    if source.exists():
        if source.is_dir():
            _validate_directory_source(source)
            if source != bundle:
                _prepare_empty_destination(bundle)
                shutil.copytree(source, bundle, dirs_exist_ok=True)
            return bundle
        if not source.is_file():
            raise InputBundleError(f"Prompt source is not a regular file or directory: {source}")
        try:
            prompt_text = source.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise InputBundleError(f"Prompt file is not valid UTF-8 text: {source}") from exc
        _prepare_empty_destination(bundle)
        (bundle / "prompt.md").write_text(prompt_text, encoding="utf-8")
        return bundle

    _prepare_empty_destination(bundle)
    (bundle / "prompt.md").write_text(str(prompt_source), encoding="utf-8")
    return bundle


def validate_input_bundle(bundle: Path | str) -> Path:
    """Validate and return a canonical input bundle path."""

    path = Path(bundle).resolve()
    if not path.is_dir():
        raise InputBundleError(f"Input bundle directory does not exist: {path}")
    _validate_directory_source(path)
    return path


def input_bundle_files(bundle: Path | str) -> list[Path]:
    """Return regular files in a validated bundle in stable path order."""

    root = validate_input_bundle(bundle)
    return sorted(
        (path for path in root.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(root).as_posix(),
    )


def _prepare_empty_destination(destination: Path) -> None:
    if destination.exists():
        if not destination.is_dir():
            raise InputBundleError(f"Input bundle destination is not a directory: {destination}")
        if any(destination.iterdir()):
            raise InputBundleError(f"Refusing to overwrite non-empty input bundle: {destination}")
    else:
        destination.mkdir(parents=True, exist_ok=True)


def _validate_directory_source(source: Path) -> None:
    prompt = source / "prompt.md"
    if not prompt.is_file():
        raise InputBundleError(f"Input directory must contain a root prompt.md file: {source}")
    for path in source.rglob("*"):
        if path.is_symlink():
            raise InputBundleError(f"Input directories cannot contain symlinks: {path}")
