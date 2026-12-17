"""Standalone CLI runner for AI Controller (supports single/chained instant commands & dry-run)."""

from __future__ import annotations

import argparse
import sys
import time
from typing import Callable

from ai_controller.instant import InstantAction, parse_command_sequence
from ai_controller.safety import ActingLockBusy, SafetyGate, acting_lock
from ai_controller.server import _execute_instant_on_desktop


def run_command_text(
    text: str,
    *,
    gate: SafetyGate,
    desktop: object | None = None,
    confirm_cb: Callable[[str], bool] | None = None,
    step_delay_s: float = 0.15,
) -> list[str]:
    """Parse and run a single or chained command through SafetyGate + acting_lock."""
    actions = parse_command_sequence(text)
    if not actions:
        return [
            f"Unrecognized command {text!r}. Try 'open notepad', 'open notepad and type hello', "
            "'scroll down 3', 'press ctrl+c', or use Antigravity MCP for complex multi-app tasks."
        ]

    outputs: list[str] = []
    for idx, action in enumerate(actions):
        verdict = gate.evaluate(
            "InstantCommand",
            {"command": action.describe(), "dry_run": gate.dry_run},
        )
        if verdict.decision == "deny":
            raise RuntimeError(verdict.reason)
        if verdict.decision == "dry_run":
            suffix = f" (would confirm: {action.risky_reason})" if action.risky_reason else ""
            outputs.append(f"[DRY-RUN] {action.describe()}{suffix}")
            continue

        if action.risky_reason:
            approved = confirm_cb(f"Allow sensitive action: {action.describe()} ({action.risky_reason})?") if confirm_cb else False
            if not approved:
                raise RuntimeError(f"Cancelled sensitive action: {action.risky_reason}")

        if desktop is None:
            from windows_mcp.desktop.service import Desktop

            desktop = Desktop()

        try:
            with acting_lock():
                result = _execute_instant_on_desktop(desktop, action)
        except ActingLockBusy as exc:
            raise RuntimeError(str(exc)) from exc
        outputs.append(result)

        # Wait briefly after launching an app before typing into it in chained commands.
        if action.kind == "open" and idx < len(actions) - 1:
            time.sleep(step_delay_s)

    return outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai-controller-cli", description="Run desktop voice/text commands.")
    parser.add_argument("command", nargs="+", help="Command text, e.g. 'open notepad and type hello'")
    parser.add_argument("--dry-run", action="store_true", help="Preview steps without touching mouse/keyboard.")
    parser.add_argument("--yes", action="store_true", help="Auto-confirm sensitive steps.")
    args = parser.parse_args(argv)

    gate = SafetyGate(dry_run=args.dry_run)
    prompt_cb = (lambda _msg: True) if args.yes else None
    try:
        lines = run_command_text(" ".join(args.command), gate=gate, confirm_cb=prompt_cb)
        for line in lines:
            print(line)
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
