"""Carry settings over from the product's previous name (SongSnap)."""

import os
from pathlib import Path
import shutil

_OLD = "SONGSNAP"
_OLD_CACHE = ".songsnap_cache"


def adopt_legacy_env(environ=os.environ) -> None:
    """Let existing SONGSNAP_* variables keep working unless the new one is set."""
    for key in list(environ):
        if key.startswith(_OLD + "_"):
            environ.setdefault("HEARSHAPE" + key[len(_OLD):], environ[key])


def current_schema(schema):
    """Map an export schema written under the previous name to the current one."""
    prefix = _OLD.lower() + "-"
    if isinstance(schema, str) and schema.startswith(prefix):
        return "hearshape-" + schema[len(prefix):]
    return schema


def _copy_once(source: Path, target: Path) -> None:
    """Copy a file or folder that is not there yet; a half-finished copy never gets the final name."""
    if target.exists() or not source.exists():
        return
    staging = target.with_name(target.name + ".partial")
    if staging.is_dir():
        shutil.rmtree(staging)
    target.parent.mkdir(parents=True, exist_ok=True)
    (shutil.copytree if source.is_dir() else shutil.copy2)(source, staging)
    staging.replace(target)


def adopt_legacy_install(app_dir: Path, defer_library: bool = False):
    """On first run, copy .env, library and models from a SongSnap install next to this one.

    With defer_library the library is left to the caller: the returned function copies it.
    """
    old = app_dir.parent / "SongSnap"
    marker = app_dir / ".legacy_adopted"
    if marker.exists() or not old.is_dir() or old.samefile(app_dir):
        return
    failed = []

    def adopt(source: Path, target: Path) -> None:
        try:
            _copy_once(source, target)
        except OSError as err:
            failed.append(source.name)
            print(f"[HearShape] Could not copy {source.name} from the previous install, will retry: {err}")

    def adopt_folder(name: str) -> None:
        try:
            entries = list((old / name).iterdir()) if (old / name).is_dir() else []
        except OSError as err:
            failed.append(name)
            print(f"[HearShape] Could not read {name} of the previous install, will retry: {err}")
            return
        for entry in entries:
            adopt(entry, app_dir / name / entry.name)

    def finish() -> None:
        adopt_folder("library")
        if not failed:
            try:
                marker.write_text("copied from the previous install\n", encoding="utf-8")
            except OSError as err:
                print(f"[HearShape] Could not record the copy: {err}")

    adopt(old / ".env", app_dir / ".env")
    adopt_folder("models")
    if defer_library and (old / "library").is_dir():
        return finish
    finish()
    return None


def default_cache_dir(app_dir: Path) -> Path:
    """Return the settings folder, bringing over the old one on first run."""
    custom = os.getenv("HEARSHAPE_CACHE_DIR")
    if custom:
        return Path(custom).expanduser()
    target = app_dir / ".hearshape_cache"
    if target.exists():
        return target
    # A source checkout keeps the folder beside the code; the old installer used a sibling directory.
    for old, move in ((app_dir / _OLD_CACHE, True), (app_dir.parent / "SongSnap" / _OLD_CACHE, False)):
        if not old.is_dir():
            continue
        try:
            if move:
                old.rename(target)
            else:
                _copy_once(old, target)
        except OSError:
            return old
        break
    return target
