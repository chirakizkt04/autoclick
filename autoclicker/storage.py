"""Persistent JSON storage for application configuration and profiles."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from autoclicker.models import AppConfig, ClickStep, LoopConfig, Profile

_WINDOWS_FORBIDDEN_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _sanitize_filename(name: str) -> str:
    """Convert a profile display name into a Windows-safe filename stem."""
    cleaned = _WINDOWS_FORBIDDEN_RE.sub("_", name).strip(" .")
    if not cleaned:
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]
        return f"profile_{digest}"
    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON data atomically using UTF-8 encoding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.stem}_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _read_json_file(path: Path) -> dict[str, Any]:
    """Read and parse a JSON object file using UTF-8 encoding."""
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


class ProfileManager:
    """Manages app config and CRUD/import/export operations for profiles."""

    DEFAULT_PROFILE_NAME = "Default"

    def __init__(self, base_dir: Path | str | None = None) -> None:
        """Initialize storage directories and ensure a Default profile exists."""
        if base_dir is None:
            self.base_dir = Path(__file__).resolve().parent.parent
        else:
            self.base_dir = Path(base_dir)
        self.profiles_dir = self.base_dir / "profiles"
        self.config_path = self.base_dir / "config.json"

        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)

        if not self._scan_profiles():
            self.save_profile(Profile(name=self.DEFAULT_PROFILE_NAME))

    def _scan_profiles(self) -> dict[str, Path]:
        """Scan profiles/ and map each profile's JSON display name to its file."""
        mapping: dict[str, Path] = {}
        if not self.profiles_dir.exists():
            return mapping

        for path in sorted(self.profiles_dir.glob("*.json")):
            try:
                data = _read_json_file(path)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            raw_name = data.get("name")
            name = str(raw_name).strip() if raw_name is not None else ""
            if not name:
                name = path.stem
            if name not in mapping:
                mapping[name] = path
        return mapping

    def _resolve_target_path(self, profile_name: str, existing: dict[str, Path]) -> Path:
        """Return existing path for profile_name or a non-colliding safe path."""
        if profile_name in existing:
            return existing[profile_name]

        stem = _sanitize_filename(profile_name)
        candidate = self.profiles_dir / f"{stem}.json"
        used_paths = {p.resolve() for p in existing.values()}
        if not candidate.exists() and candidate.resolve() not in used_paths:
            return candidate

        digest = hashlib.sha1(profile_name.encode("utf-8")).hexdigest()[:8]
        counter = 0
        while True:
            suffix = digest if counter == 0 else f"{digest}_{counter}"
            candidate = self.profiles_dir / f"{stem}_{suffix}.json"
            if not candidate.exists() and candidate.resolve() not in used_paths:
                return candidate
            counter += 1

    def load_config(self) -> AppConfig:
        """Load AppConfig from config.json, falling back to defaults if absent."""
        if not self.config_path.exists():
            config = AppConfig()
        else:
            try:
                config = AppConfig.from_dict(_read_json_file(self.config_path))
            except (OSError, ValueError, json.JSONDecodeError):
                config = AppConfig()

        profiles = self.list_profiles()
        if profiles and config.active_profile not in profiles:
            config.active_profile = (
                self.DEFAULT_PROFILE_NAME
                if self.DEFAULT_PROFILE_NAME in profiles
                else profiles[0]
            )
        return config

    def save_config(self, config: AppConfig) -> None:
        """Persist AppConfig to config.json."""
        _atomic_write_json(self.config_path, config.to_dict())

    def list_profiles(self) -> list[str]:
        """Return available profile display names sorted with Default first."""
        names = list(self._scan_profiles().keys())
        names.sort(key=lambda n: (0 if n == self.DEFAULT_PROFILE_NAME else 1, n.casefold()))
        return names

    def load_profile(self, name: str) -> Profile:
        """Load a profile by its display name."""
        mapping = self._scan_profiles()
        if name not in mapping:
            raise FileNotFoundError(f"Profile not found: {name!r}")
        data = _read_json_file(mapping[name])
        profile = Profile.from_dict(data)
        profile.name = name
        return profile

    def save_profile(self, profile: Profile) -> Path:
        """Save a profile to disk, updating its UTC ISO updated_at timestamp."""
        clean_name = profile.name.strip()
        if not clean_name:
            raise ValueError("Profile name must not be empty.")
        profile.name = clean_name
        profile.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

        existing = self._scan_profiles()
        target_path = self._resolve_target_path(profile.name, existing)
        _atomic_write_json(target_path, profile.to_dict())
        return target_path

    def create_profile(
        self,
        name: str,
        steps: list[ClickStep] | None = None,
        loop_config: LoopConfig | None = None,
    ) -> Profile:
        """Create and persist a new profile."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Profile name must not be empty.")
        if clean_name in self._scan_profiles():
            raise ValueError(f"Profile already exists: {clean_name!r}")

        cloned_steps = [ClickStep.from_dict(step.to_dict()) for step in (steps or [])]
        cfg = (
            LoopConfig.from_dict(loop_config.to_dict())
            if loop_config is not None
            else LoopConfig()
        )
        profile = Profile(name=clean_name, steps=cloned_steps, loop_config=cfg)
        self.save_profile(profile)
        return profile

    def rename_profile(self, old_name: str, new_name: str) -> Profile:
        """Rename an existing profile and update config.json if it was active."""
        clean_new = new_name.strip()
        if not clean_new:
            raise ValueError("New profile name must not be empty.")

        mapping = self._scan_profiles()
        if old_name not in mapping:
            raise FileNotFoundError(f"Profile not found: {old_name!r}")
        if old_name == clean_new:
            return self.load_profile(old_name)
        if clean_new in mapping:
            raise ValueError(f"Profile already exists: {clean_new!r}")

        old_path = mapping[old_name]
        profile = self.load_profile(old_name)
        profile.name = clean_new
        new_path = self.save_profile(profile)

        if old_path.resolve() != new_path.resolve() and old_path.exists():
            old_path.unlink()

        if self.config_path.exists():
            cfg = self.load_config()
            if cfg.active_profile == old_name:
                cfg.active_profile = clean_new
                self.save_config(cfg)

        return profile

    def duplicate_profile(self, source_name: str, new_name: str) -> Profile:
        """Duplicate an existing profile under a new name with fresh step IDs."""
        clean_new = new_name.strip()
        if not clean_new:
            raise ValueError("New profile name must not be empty.")
        if clean_new in self._scan_profiles():
            raise ValueError(f"Profile already exists: {clean_new!r}")

        source = self.load_profile(source_name)
        cloned_steps = [step.clone() for step in source.steps]
        cloned_loop = LoopConfig.from_dict(source.loop_config.to_dict())
        duplicate = Profile(name=clean_new, steps=cloned_steps, loop_config=cloned_loop)
        self.save_profile(duplicate)
        return duplicate

    def delete_profile(self, name: str) -> None:
        """Delete a profile while ensuring a Default profile always remains."""
        mapping = self._scan_profiles()
        if name not in mapping:
            raise FileNotFoundError(f"Profile not found: {name!r}")

        target_path = mapping[name]
        if target_path.exists():
            target_path.unlink()

        remaining = self._scan_profiles()
        if not remaining or (
            name == self.DEFAULT_PROFILE_NAME
            and self.DEFAULT_PROFILE_NAME not in remaining
        ):
            self.save_profile(Profile(name=self.DEFAULT_PROFILE_NAME))

    def export_profile(self, profile: Profile, file_path: Path | str) -> None:
        """Export a profile to an arbitrary JSON file path."""
        _atomic_write_json(Path(file_path), profile.to_dict())

    def import_profile(
        self,
        file_path: Path | str,
        target_name: str | None = None,
    ) -> Profile:
        """Import a profile from JSON, resolving name collisions automatically."""
        src_path = Path(file_path)
        data = _read_json_file(src_path)
        profile = Profile.from_dict(data)

        base_name = (
            target_name.strip() if target_name is not None else profile.name.strip()
        )
        if not base_name:
            base_name = "Imported Profile"

        existing = set(self._scan_profiles().keys())
        resolved_name = base_name
        if resolved_name in existing:
            suffix = 2
            while f"{base_name} ({suffix})" in existing:
                suffix += 1
            resolved_name = f"{base_name} ({suffix})"

        profile.name = resolved_name
        self.save_profile(profile)
        return profile
