"""Versioned desired-state configuration and deterministic capability plans."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tomllib
from typing import Any


class ConfigurationError(ValueError):
    """Raised when a desired-state file is not safe to apply."""


CAPABILITY_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "core": (),
    "pytest": ("core",),
    "gtk": ("core",),
    # Desktop qualification executes the existing reference selftest contract,
    # which is pytest-backed; keep that requirement explicit in the plan.
    "desktop": ("gtk", "pytest"),
    "vision": ("core",),
    "swing": ("core",),
    "javafx": ("core",),
}

PROFILES: dict[str, tuple[str, ...]] = {
    "core": ("core",),
    "headless": ("core",),
    "desktop": ("desktop", "vision", "swing", "javafx"),
    "ersa-compatible": ("desktop", "vision", "swing", "javafx"),
    "development": ("desktop", "vision", "swing", "javafx", "pytest"),
    "custom": (),
}


@dataclass(frozen=True)
class Environment:
    python: Path
    venv: Path
    manifest: Path
    system_site_packages: bool


@dataclass(frozen=True)
class DesiredState:
    source: Path
    profile: str
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    environment: Environment


def _expect_table(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{name} must be a TOML table")
    return value


def _unknown(table: dict[str, Any], allowed: set[str], name: str) -> None:
    extra = sorted(set(table) - allowed)
    if extra:
        raise ConfigurationError(f"unknown {name} field(s): {', '.join(extra)}")


def _capabilities(value: Any, name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigurationError(f"{name} must be an array of capability names")
    unknown = sorted(set(value) - set(CAPABILITY_DEPENDENCIES))
    if unknown:
        raise ConfigurationError(f"unknown capability/capabilities: {', '.join(unknown)}")
    return tuple(value)


def load(path: Path) -> DesiredState:
    path = path.resolve()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigurationError(f"configuration file does not exist: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"invalid TOML in {path}: {exc}") from exc
    _unknown(raw, {"schema_version", "selection", "environment"}, "root")
    if raw.get("schema_version") != 1:
        raise ConfigurationError("schema_version must be 1")
    selection = _expect_table(raw.get("selection"), "selection")
    _unknown(selection, {"profile", "include", "exclude"}, "selection")
    profile = selection.get("profile")
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ConfigurationError(f"selection.profile must be one of: {', '.join(PROFILES)}")
    include = _capabilities(selection.get("include", []), "selection.include")
    exclude = _capabilities(selection.get("exclude", []), "selection.exclude")
    if set(include) & set(exclude):
        raise ConfigurationError("a capability cannot be both included and excluded")
    environment = _expect_table(raw.get("environment"), "environment")
    _unknown(environment, {"python", "venv", "manifest", "system_site_packages"}, "environment")
    base = path.parent
    def resolve(name: str, default: str, *, reject_symlinks: bool = False) -> Path:
        value = environment.get(name, default)
        if not isinstance(value, str) or not value:
            raise ConfigurationError(f"environment.{name} must be a non-empty path")
        candidate = base / value if not Path(value).is_absolute() else Path(value)
        if reject_symlinks:
            current = candidate
            while current != current.parent:
                if current.is_symlink():
                    raise ConfigurationError(f"environment.{name} must not traverse a symlink: {current}")
                current = current.parent
        return candidate.resolve()
    system_site_packages = environment.get("system_site_packages", False)
    if not isinstance(system_site_packages, bool):
        raise ConfigurationError("environment.system_site_packages must be true or false")
    return DesiredState(path, profile, include, exclude, Environment(
        resolve("python", "/usr/bin/python3.12"),
        resolve("venv", ".automation-harness-venv", reject_symlinks=True),
        resolve("manifest", ".automation-harness-manifest.json", reject_symlinks=True),
        system_site_packages,
    ))


def resolve_capabilities(state: DesiredState) -> tuple[str, ...]:
    requested = set(PROFILES[state.profile]) | set(state.include)
    excluded = set(state.exclude)
    ordered: list[str] = []
    visiting: set[str] = set()

    def add(capability: str) -> None:
        if capability in visiting:
            raise ConfigurationError(f"cyclic capability dependency at {capability}")
        if capability in excluded:
            raise ConfigurationError(f"{capability} is required but excluded")
        if capability in ordered:
            return
        visiting.add(capability)
        for dependency in CAPABILITY_DEPENDENCIES[capability]:
            add(dependency)
        visiting.remove(capability)
        ordered.append(capability)

    for capability in sorted(requested):
        add(capability)
    if not ordered:
        raise ConfigurationError("selection resolves to no capabilities")
    return tuple(ordered)


def write(path: Path, *, profile: str, include: tuple[str, ...] = (),
          exclude: tuple[str, ...] = (), python: str = "/usr/bin/python3.12",
          venv: str = ".automation-harness-venv", manifest: str = ".automation-harness-manifest.json",
          system_site_packages: bool = False) -> None:
    """Export an interactive selection as the same TOML used by CI."""
    if profile not in PROFILES:
        raise ConfigurationError(f"unknown profile: {profile}")
    for capability in (*include, *exclude):
        if capability not in CAPABILITY_DEPENDENCIES:
            raise ConfigurationError(f"unknown capability: {capability}")
    quote = lambda value: '"' + value.replace('"', '\\"') + '"'
    lines = ["schema_version = 1", "", "[selection]", f"profile = {quote(profile)}",
             "include = [" + ", ".join(quote(item) for item in include) + "]",
             "exclude = [" + ", ".join(quote(item) for item in exclude) + "]", "", "[environment]",
             f"python = {quote(python)}", f"venv = {quote(venv)}", f"manifest = {quote(manifest)}",
             f"system_site_packages = {'true' if system_site_packages else 'false'}", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
