"""Wildcard folder registration and a WildcardManager that tracks file changes."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from pathlib import Path

import folder_paths
from dynamicprompts.wildcards import WildcardManager

logger = logging.getLogger(__name__)

_SIG_TTL = 5.0  # seconds ; 0 to disable
_sig_cache: tuple[tuple[str, ...], float, str] | None = None
_EXTS = {".txt", ".json", ".yaml"}


FOLDER_NAME = "wildcards"
EXTENSION_WILDCARDS = Path(__file__).resolve().parent.parent / "wildcards"

_cached_manager: tuple[str | None, WildcardManager] | None = None


def register_wildcard_folders() -> None:
    """Register ComfyUI's and this extension's wildcard folders with ComfyUI."""
    EXTENSION_WILDCARDS.mkdir(parents=True, exist_ok=True)
    base_wildcards = Path(folder_paths.base_path) / "wildcards"
    folder_paths.add_model_folder_path(FOLDER_NAME, str(base_wildcards))
    folder_paths.add_model_folder_path(FOLDER_NAME, str(EXTENSION_WILDCARDS))


def wildcard_roots() -> list[Path]:
    """The registered wildcard folders that exist, in registration order."""
    paths = [Path(p) for p in folder_paths.get_folder_paths(FOLDER_NAME)]
    return [p for p in paths if p.is_dir()]


def _walk_sig(root: str, h) -> None:
    try:
        with os.scandir(root) as it:
            entries = sorted(it, key=lambda e: e.name)
    except OSError:
        return
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=True):
                if not e.name.startswith("."):
                    _walk_sig(e.path, h)
            elif os.path.splitext(e.name)[1] in _EXTS:
                st = e.stat()
                h.update(f"{e.path}\0{st.st_mtime_ns}\0{st.st_size}\0".encode())
        except OSError:
            continue


def wildcard_signature(roots: list[Path]) -> str:
    global _sig_cache
    key = tuple(str(r) for r in roots)
    now = time.monotonic()
    if _sig_cache and _sig_cache[0] == key and now - _sig_cache[1] < _SIG_TTL:
        return _sig_cache[2]
    h = hashlib.blake2b(digest_size=16)
    for root in roots:
        h.update(f"{root}\0".encode())
        _walk_sig(str(root), h)
    sig = h.hexdigest()
    _sig_cache = (key, now, sig)
    return sig


def may_use_wildcards(text: str) -> bool:
    """Whether a standard (non-Jinja) template can reach wildcard files: only `__name__` does."""
    return "__" in text


def change_key(
    *parts: str | int,
    scan_wildcards: bool = True,
    refresh: bool = False,
) -> str:
    """An IS_CHANGED value derived from node inputs and, with `refresh`, the wildcard signature.

    By default wildcard files are not scanned, so edits to them don't change the key.
    """
    signature = wildcard_signature(wildcard_roots()) if scan_wildcards and refresh else ""
    return hashlib.sha256(repr((*parts, signature)).encode()).hexdigest()


def get_wildcard_manager(
    scan_wildcards: bool = True,
    refresh: bool = False,
) -> WildcardManager:
    """A manager over all wildcard roots.

    By default the manager is built once and kept: wildcard folders are not scanned again, so edits
    to wildcard files are not seen. With `refresh`, the folders are scanned and the manager is rebuilt
    if any wildcard file was added, removed or modified.

    Without `scan_wildcards`, return a manager with no roots, for templates that can't reach files.
    """
    global _cached_manager
    if not scan_wildcards:
        return WildcardManager()
    if _cached_manager is not None and not refresh:
        return _cached_manager[1]
    roots = wildcard_roots()
    # A static build skips the scan, so its signature is unknown: a later refresh rebuilds once.
    signature = wildcard_signature(roots) if refresh else None
    if _cached_manager is None or _cached_manager[0] != signature:
        logger.debug("Loading wildcards from %s", roots)
        _cached_manager = (signature, WildcardManager(root_map={"": list(roots)}))
    return _cached_manager[1]
