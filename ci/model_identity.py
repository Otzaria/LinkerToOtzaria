#!/usr/bin/env python3
"""Verify the model files actually loaded by spaCy against their immutable wheels.

Wheel hashes alone do not identify a previously extracted model cache. This
stdlib-only verifier checks every model-subdirectory file and hashes its relative
name plus content. Call before loading models while the host lease is held; keep
that cache immutable for the lifetime of the service. Paths are for loading and
diagnostics, not semantic cache keys.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import zipfile


MODEL_NAMES = ("he_ref_ner", "he_subref_ner")
CHUNK_BYTES = 1024 * 1024


@contextmanager
def _regular_file(path):
    """Reject links and special files before any potentially blocking read."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode) or Path(path).is_symlink():
            raise RuntimeError(f"model identity requires a regular file: {path}")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            yield source
    finally:
        os.close(descriptor)


def _check_path(path, root):
    path = Path(os.path.abspath(path))
    try:
        relative = path.relative_to(root)
    except ValueError as error:
        raise RuntimeError(f"model path is outside the models root: {path}") from error
    current = root
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        if current.is_symlink():
            raise RuntimeError(f"model cache cannot contain symlinks: {current}")
    return path


def _sole_wheel(root, name):
    matches = []
    for directory, subdirectories, filenames in os.walk(root, followlinks=False):
        # A directory named like an archive is also invalid, never ignored.
        for basename in (*subdirectories, *filenames):
            if fnmatch.fnmatchcase(basename, f"{name}-*.whl"):
                matches.append(Path(directory) / basename)
    if len(matches) != 1:
        raise RuntimeError(f"expected exactly one {name} wheel, found {len(matches)}")
    return _check_path(matches[0], root)


def _discover_model(root, name):
    candidates = []
    for package in (root / f"{name}_pkg" / name, root / name):
        _check_path(package, root)
        if package.exists():
            candidates.extend(package.glob(f"{name}-*"))
    if len(candidates) != 1:
        raise RuntimeError(f"expected exactly one extracted {name} model, found {len(candidates)}")
    return _check_path(candidates[0], root)


def _wheel_model_files(archive, name):
    entries, versions, files = set(), set(), {}
    for entry in archive.infolist():
        raw = entry.filename
        canonical = raw[:-1] if entry.is_dir() else raw
        path = PurePosixPath(canonical)
        if (not canonical or "\\" in canonical or path.is_absolute()
                or ".." in path.parts or path.as_posix() != canonical):
            raise RuntimeError(f"unsafe model wheel entry: {raw!r}")
        if canonical in entries:
            raise RuntimeError(f"duplicate model wheel entry: {canonical!r}")
        entries.add(canonical)
        kind = stat.S_IFMT(entry.external_attr >> 16)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise RuntimeError(f"model wheel cannot contain links or special entries: {raw!r}")
        if len(path.parts) < 2 or path.parts[0] != name or not path.parts[1].startswith(name + "-"):
            continue
        versions.add(path.parts[1])
        if not entry.is_dir():
            if len(path.parts) < 3:
                raise RuntimeError("model wheel version root must be a directory")
            files[PurePosixPath(*path.parts[2:]).as_posix()] = entry
    if len(versions) != 1 or not files:
        raise RuntimeError(f"expected one nonempty {name} model in its wheel")
    return next(iter(versions)), files


def _actual_files(model, root):
    _check_path(model, root)
    if not model.is_dir():
        raise RuntimeError(f"extracted model is not a directory: {model}")
    files = {}
    for directory, subdirectories, filenames in os.walk(model, followlinks=False):
        for basename in (*subdirectories, *filenames):
            path = _check_path(Path(directory) / basename, root)
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode):
                raise RuntimeError(f"model cache cannot contain special files: {path}")
            files[path.relative_to(model).as_posix()] = path
    return files


def _verify_one(root, name, model):
    versions = list(model.parent.glob(f"{name}-*"))
    if versions != [model]:
        raise RuntimeError(f"expected exactly one extracted {name} model beside the selected path")
    wheel = _sole_wheel(root, name)
    actual = _actual_files(model, root)
    with _regular_file(wheel) as source:
        wheel_hash = hashlib.sha256()
        while chunk := source.read(CHUNK_BYTES):
            wheel_hash.update(chunk)
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            version, expected = _wheel_model_files(archive, name)
            if model.name != version:
                raise RuntimeError(f"extracted model version differs from wheel for {name}")
            if set(actual) != set(expected):
                missing, extra = sorted(set(expected) - set(actual)), sorted(set(actual) - set(expected))
                raise RuntimeError(f"extracted {name} model files differ from wheel: missing={missing!r}, extra={extra!r}")
            tree = hashlib.sha256(b"otzaria-model-tree-v1\0")
            total = 0
            for relative in sorted(expected):
                entry = expected[relative]
                encoded = relative.encode("utf-8")
                tree.update(len(encoded).to_bytes(8, "big"))
                tree.update(encoded)
                tree.update(entry.file_size.to_bytes(8, "big"))
                with _regular_file(actual[relative]) as extracted, archive.open(entry) as packed:
                    if os.fstat(extracted.fileno()).st_size != entry.file_size:
                        raise RuntimeError(f"extracted model size differs from wheel: {name}/{relative}")
                    consumed = 0
                    while True:
                        original, current = packed.read(CHUNK_BYTES), extracted.read(CHUNK_BYTES)
                        if original != current:
                            raise RuntimeError(f"extracted model content differs from wheel: {name}/{relative}")
                        if not original:
                            break
                        consumed += len(original)
                        tree.update(original)
                    if consumed != entry.file_size:
                        raise RuntimeError(f"model wheel length is inconsistent: {name}/{relative}")
                    total += consumed
    return {"path": str(model), "wheel_sha256": wheel_hash.hexdigest(),
            "tree_sha256": tree.hexdigest(), "file_count": len(actual), "bytes": total}


def verify_models(models_root, model_paths=None):
    """Return verified paths and content identities for both production models.

    ``model_paths`` is an optional exact mapping of MODEL_NAMES to extracted
    directories inside ``models_root``. Discovery accepts production's
    ``<name>_pkg/<name>/<name>-<version>`` and a directly unzipped package layout.
    The complete model directory must exactly equal its sole corresponding wheel.
    """
    root = Path(os.path.abspath(models_root))
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError("models root must be a real directory")
    if model_paths is not None and set(model_paths) != set(MODEL_NAMES):
        raise RuntimeError("explicit model paths must identify exactly both models")
    paths = {name: _check_path(model_paths[name], root) if model_paths is not None
             else _discover_model(root, name) for name in MODEL_NAMES}
    return {name: _verify_one(root, name, paths[name]) for name in MODEL_NAMES}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-root", type=Path, required=True)
    parser.add_argument("--ref-model", type=Path)
    parser.add_argument("--subref-model", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if (args.ref_model is None) != (args.subref_model is None):
        parser.error("--ref-model and --subref-model must be supplied together")
    paths = None if args.ref_model is None else dict(zip(MODEL_NAMES, (args.ref_model, args.subref_model)))
    value = verify_models(args.models_root, paths)
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.output is not None:
        # No identity is emitted until both complete trees have passed verification.
        args.output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")


if __name__ == "__main__":
    main()
