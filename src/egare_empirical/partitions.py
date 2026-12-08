"""Pairwise group separation and deterministic file freeze manifests."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import hashlib
import json
from pathlib import Path
from typing import Any

PARTITIONS = ("development", "fit", "calibration", "test")


def validate_partitions(partitions: Mapping[str, list[str]]) -> None:
    """Reject duplicate/overlapping group IDs and missing or unknown partitions."""
    if not isinstance(partitions, Mapping) or set(partitions) != set(PARTITIONS):
        raise ValueError("partitions must contain exactly development, fit, calibration, and test")
    owner = {}
    for name in PARTITIONS:
        ids = partitions[name]
        if not isinstance(ids, list):
            raise ValueError(f"{name} must be a list of group IDs")
        seen = set()
        for group in ids:
            if not isinstance(group, str) or not group.strip():
                raise ValueError("group IDs must be nonempty strings")
            if group in seen:
                raise ValueError(f"duplicate group {group} in {name}")
            if group in owner:
                raise ValueError(f"group {group} overlaps {owner[group]} and {name}")
            seen.add(group)
            owner[group] = name


def _canonical(data: Any) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _root(root: str | Path) -> Path:
    p = Path(root).resolve(strict=True)
    if not p.is_dir():
        raise ValueError("root must be a directory")
    return p


def _safe_file(value: str | Path, root: Path) -> tuple[Path, str]:
    p = Path(value)
    if ".." in p.parts:
        raise ValueError("parent traversal is not permitted")
    absolute = p if p.is_absolute() else root / p
    # Reject every symbolic-link component, including in-root links, so one
    # recorded lexical path cannot silently change its referent after freezing.
    try:
        relative = absolute.relative_to(root)
    except ValueError as exc:
        raise ValueError("file must be inside freeze root") from exc
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("symlinks are not allowed in freeze inputs")
    resolved = absolute.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError("freeze input must be a regular file inside root")
    return resolved, relative.as_posix()


def freeze_manifest(paths: Iterable[str | Path], partitions: Mapping[str, list[str]], root: str | Path) -> dict[str, Any]:
    """Hash exact declared inputs without timestamps or absolute local paths.

    The manifest seals only the explicit files. It does not assert that the
    caller included every relevant dependency or prevent future access to
    held-out data. Such workflow enforcement remains the study runner's duty.
    """
    validate_partitions(partitions)
    root = _root(root)
    files, seen = [], set()
    for value in paths:
        path, relative = _safe_file(value, root)
        if relative in seen:
            raise ValueError(f"duplicate freeze path {relative}")
        seen.add(relative)
        files.append({"path": relative, "sha256": _digest(path), "size_bytes": path.stat().st_size})
    if not files:
        raise ValueError("at least one file must be frozen")
    payload = {
        "schema_version": "1.0",
        "partitions": {name: sorted(partitions[name]) for name in PARTITIONS},
        "files": sorted(files, key=lambda x: x["path"]),
    }
    return {**payload, "manifest_sha256": hashlib.sha256(_canonical(payload)).hexdigest()}


def verify_freeze(manifest: Mapping[str, Any], root: str | Path) -> None:
    """Verify manifest identity, partition integrity and every declared byte."""
    if not isinstance(manifest, Mapping) or set(manifest) != {"schema_version", "partitions", "files", "manifest_sha256"}:
        raise ValueError("invalid freeze manifest shape")
    if manifest["schema_version"] != "1.0":
        raise ValueError("unsupported freeze manifest version")
    validate_partitions(manifest["partitions"])
    files = manifest["files"]
    if not isinstance(files, list) or not files:
        raise ValueError("freeze files must be a nonempty list")
    payload = {k: manifest[k] for k in ("schema_version", "partitions", "files")}
    if hashlib.sha256(_canonical(payload)).hexdigest() != manifest["manifest_sha256"]:
        raise ValueError("freeze manifest digest mismatch")
    root = _root(root)
    seen = set()
    for entry in files:
        if not isinstance(entry, Mapping) or set(entry) != {"path", "sha256", "size_bytes"}:
            raise ValueError("invalid file manifest entry")
        if not isinstance(entry["path"], str) or Path(entry["path"]).is_absolute():
            raise ValueError("manifest paths must be relative")
        if type(entry["size_bytes"]) is not int or entry["size_bytes"] < 0:
            raise ValueError("invalid frozen file size")
        path, relative = _safe_file(entry["path"], root)
        if relative in seen:
            raise ValueError("duplicate path in manifest")
        seen.add(relative)
        if path.stat().st_size != entry["size_bytes"] or _digest(path) != entry["sha256"]:
            raise ValueError(f"frozen file changed: {relative}")
