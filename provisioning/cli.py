"""Command-line entry point used by the root setup launcher."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .config import ConfigurationError, PROFILES, load, write
from .engine import ProvisioningError, execute, render_plan, rollback, state_from_manifest


def _default_manifest() -> Path:
    return Path.home() / ".local" / "share" / "automation-harness" / "manifest.json"


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Automation Harness capability provisioning")
    mode = result.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true", help="refresh a managed installation")
    mode.add_argument("--rollback", action="store_true", help="restore an interrupted transaction")
    result.add_argument("--config", type=Path, help="desired-state TOML file")
    result.add_argument("--manifest", type=Path, help="managed manifest for --update")
    result.add_argument("--dry-run", action="store_true", help="validate and print the resolved plan")
    result.add_argument("--cli", action="store_true", help="use terminal configuration mode")
    result.add_argument("--gui", action="store_true", help="require the optional Tkinter configuration UI")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.manifest and not args.update:
        parser().error("--manifest is only valid with --update")
    if args.update and not args.config and not args.manifest:
        args.manifest = _default_manifest()
    if args.dry_run and not args.config and not (args.update and args.manifest):
        parser().error("--dry-run requires --config, or --update with a manifest")
    if args.rollback and not args.config:
        parser().error("--rollback requires --config")
    if (args.cli or args.gui) and (args.config or args.manifest or args.update or args.rollback or args.dry_run):
        parser().error("--cli/--gui cannot be combined with unattended or recovery options")
    if args.cli and args.gui:
        parser().error("--cli and --gui cannot be combined")
    if args.gui or (not args.config and not (args.update and args.manifest) and not args.cli):
        try:
            from .gui import run as run_gui
            return run_gui(source_root=Path(__file__).resolve().parents[1])
        except Exception as exc:
            if args.gui:
                print(f"setup: error: Tkinter setup UI is unavailable: {exc}", file=sys.stderr)
                return 2
            print(f"setup: Tkinter UI unavailable ({exc}); using terminal setup", file=sys.stderr)
            args.cli = True
    try:
        if args.cli:
            profile = input(f"Profile ({', '.join(PROFILES)}) [core]: ").strip() or "core"
            state_root = Path.home() / ".local" / "share" / "automation-harness"
            default_destination = Path.home() / ".config" / "automation-harness" / "setup.toml"
            destination = Path(input(f"Export TOML path [{default_destination}]: ").strip()
                               or default_destination)
            write(destination, profile=profile, venv=str(state_root / "venv"),
                  manifest=str(state_root / "manifest.json"))
            state = load(destination)
            print(render_plan(state), end="")
            if input("Apply this plan? [y/N]: ").strip().lower() not in {"y", "yes"}:
                print(f"setup: configuration exported to {destination}; no changes made")
                return 0
            result = execute(state, root=Path(__file__).resolve().parents[1])
            print(__import__("json").dumps(result, indent=2, sort_keys=True))
            return 0
        state = state_from_manifest(args.manifest) if args.manifest else load(args.config)
        if args.rollback:
            rollback(state, root=Path(__file__).resolve().parents[1])
            print("setup: rollback completed")
            return 0
        if args.dry_run:
            print(render_plan(state), end="")
            return 0
        result = execute(state, root=Path(__file__).resolve().parents[1], update=args.update)
        print(__import__("json").dumps(result, indent=2, sort_keys=True))
        return 0
    except (ConfigurationError, ProvisioningError) as exc:
        print(f"setup: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
