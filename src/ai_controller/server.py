"""Unified FastMCP server merging Windows-MCP tools with Freefall safety & instant commands."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from mcp.types import TextContent, ToolAnnotations

from ai_controller import fast_input, finder
from ai_controller.instant import InstantAction, parse_command_sequence, parse_instant_command
from ai_controller.safety import (
    MUTATING_TOOLS,
    READ_ONLY_TOOLS,
    ActingLockBusy,
    SafetyGate,
    _normalize_shortcut,
    acting_lock,
)

_BYPASS_CONTROL_TOOLS = frozenset({"ControllerSafety", "SafePreflight"})
_PATCH_LOCK = threading.Lock()
_POLICY_PATCHED = False


def _patch_control_policy() -> None:
    """Allow AI Controller's safety/preflight tools to run even if user owns desktop."""
    global _POLICY_PATCHED
    with _PATCH_LOCK:
        if _POLICY_PATCHED:
            return
        from windows_mcp.tools import control_policy

        orig_requires_control = control_policy.requires_control

        def _requires_control(policy: str, name: str, arguments: dict | None = None) -> bool:
            if name in _BYPASS_CONTROL_TOOLS:
                return False
            if name == "FastFind" and policy in ("relaxed", "balanced"):
                return False
            if name == "InstantCommand" and policy in ("relaxed", "balanced"):
                actions = parse_command_sequence(str((arguments or {}).get("command", "")))
                if actions and all(a.kind in {"open", "scroll"} for a in actions):
                    return policy == "balanced"
            return orig_requires_control(policy, name, arguments)

        control_policy.requires_control = _requires_control
        _POLICY_PATCHED = True


class SafetyMiddleware(Middleware):
    """Outermost FastMCP middleware enforcing KillSwitch, SafetyGate, dry-run, and acting_lock."""

    def __init__(self, gate: SafetyGate, lock_path: Path | None = None) -> None:
        self.gate = gate
        self.lock_path = lock_path

    async def on_call_tool(self, context: MiddlewareContext, call_next: Callable) -> Any:
        name = context.message.name
        args = getattr(context.message, "arguments", None) or {}
        if name in READ_ONLY_TOOLS:
            return await call_next(context)

        if name == "RunScript":
            verdict = self.gate.evaluate_script(
                args.get("steps"),  # type: ignore[arg-type]
                confirm=bool(args.get("confirm") is True),
                dry_run=bool(args.get("dry_run") is True),
            )
        else:
            verdict = self.gate.evaluate(name, args)

        if verdict.decision in {"deny", "confirm"}:
            raise ToolError(verdict.reason)

        if verdict.decision == "dry_run":
            if name == "RunScript":
                steps_arg = args.get("steps")
                payload: dict[str, Any] = {
                    "status": "dry_run",
                    "steps_completed": 0,
                    "total_steps": len(steps_arg) if isinstance(steps_arg, list) else 0,
                    "elapsed_ms": 0.0,
                    "foreground_window": "",
                    "preview": verdict.reason,
                    "results": [],
                }
                if args.get("return_elements"):
                    payload["elements"] = []
                return ToolResult(
                    content=[TextContent(type="text", text=json.dumps(payload, indent=2, ensure_ascii=False))]
                )
            if name == "InstantCommand":
                cmd_text = str(args.get("command", ""))
                actions = parse_command_sequence(cmd_text)
                if not actions:
                    return ToolResult(
                        content=[TextContent(type="text", text=f"[DRY-RUN] Unparsed command '{cmd_text}'")]
                    )
                lines = []
                for action in actions:
                    suffix = f" (would ask confirmation: {action.risky_reason})" if action.risky_reason else ""
                    lines.append(f"[DRY-RUN] {action.describe()}{suffix}")
                return ToolResult(content=[TextContent(type="text", text="\n".join(lines))])
            return ToolResult(content=[TextContent(type="text", text=verdict.reason)])

        if name in MUTATING_TOOLS:
            try:
                with acting_lock(self.lock_path):
                    return await call_next(context)
            except ActingLockBusy as exc:
                raise ToolError(str(exc)) from exc

        return await call_next(context)


def _ensure_start_menu_cache(desktop: Any, ttl_s: float = 120.0) -> None:
    """Cache Windows Start Menu app discovery on Desktop to avoid repeated PowerShell Get-StartApps scans."""
    orig = getattr(desktop, "get_apps_from_start_menu", None)
    if not callable(orig) or getattr(desktop, "_ai_controller_apps_cached", False):
        return
    cache: dict[str, Any] = {"t": 0.0, "apps": None}

    def _cached_apps() -> dict[str, str]:
        now = time.monotonic()
        if cache["apps"] is not None and (now - cache["t"]) < ttl_s:
            return dict(cache["apps"])
        apps = orig()
        cache["apps"] = dict(apps)
        cache["t"] = now
        return apps

    try:
        desktop.get_apps_from_start_menu = _cached_apps
        desktop._ai_controller_apps_cached = True
    except Exception:
        pass


def _fast_open_app(desktop: Any, mode: str, name: str, *, force_launch: bool = False) -> str:
    """Focus already-open windows via switch_app (~60ms) before cold PowerShell launch (~2-20s)."""
    _ensure_start_menu_cache(desktop)
    if mode == "launch" and not force_launch and hasattr(desktop, "switch_app"):
        msg, status = desktop.switch_app(name)
        if status == 0:
            return str(msg)
    return str(desktop.app(mode=mode, name=name))


def _execute_instant_on_desktop(desktop: Any, action: InstantAction) -> str:
    """Run a parsed InstantAction on Windows-MCP's Desktop inside the UIA-affine thread."""
    if action.kind == "open":
        return _fast_open_app(desktop, "launch", action.params["app"])

    if action.kind == "scroll":
        desktop.scroll(
            loc=None,
            type="vertical",
            direction=action.params["direction"],
            wheel_times=action.params["wheel_times"],
        )
        return f"Executed: {action.describe()}"

    if action.kind in {"click", "double_click", "right_click"}:
        from windows_mcp.desktop.control import get_controller

        from ai_controller.fast_input import fast_click_mouse

        loc = desktop.get_cursor_location()
        owner = get_controller()
        fast_click_mouse(
            int(loc[0]),
            int(loc[1]),
            button=action.params["button"],
            clicks=action.params["clicks"],
            smooth=False,
            checkpoint_cb=owner.checkpoint_current,
        )
        owner.record_step_current()
        return f"Executed: {action.describe()} at {loc}"

    if action.kind == "press":
        combo = "+".join(action.params["keys"])
        desktop.shortcut(combo)
        return f"Executed: {action.describe()}"

    if action.kind == "type":
        from windows_mcp.desktop.control import get_controller

        from ai_controller.fast_input import fast_type_unicode

        text = action.params["text"]
        owner = get_controller()
        owner.checkpoint_current()
        fast_type_unicode(text)
        owner.record_step_current()
        return f"Executed: {action.describe()}"

    raise ValueError(f"Unsupported instant action kind: {action.kind}")


def _foreground_window_title() -> str:
    """Return active foreground window title without scanning UIA trees."""
    try:
        import win32gui

        hwnd = int(win32gui.GetForegroundWindow() or 0)
        return finder.clean_label(win32gui.GetWindowText(hwnd) or "") if hwnd else ""
    except Exception:
        return ""


def _node_xy(node: Any, cands: list[dict[str, Any]]) -> tuple[int, int]:
    """Extract integer (x, y) center from a matched UIA node or candidate list."""
    pt = finder._extract_center(node)
    if pt is not None:
        return pt
    if cands:
        return int(cands[0]["x"]), int(cands[0]["y"])
    raise ValueError("Matched node has no valid screen coordinates.")


def _step_xy(step: dict[str, Any]) -> tuple[int, int]:
    loc = step.get("loc")
    if isinstance(loc, (list, tuple)) and len(loc) == 2:
        return int(loc[0]), int(loc[1])
    return int(step["x"]), int(step["y"])


def _desktop_preflight_point(desktop: Any, x: int, y: int) -> str:
    """Run Windows-MCP point validation, UIPI block check, and modal warning if available."""
    if hasattr(desktop, "_validate_screen_point"):
        desktop._validate_screen_point(x, y)
    if hasattr(desktop, "_refuse_if_blocked"):
        desktop._refuse_if_blocked(x, y)
    if hasattr(desktop, "_modal_dialog_warning"):
        return str(desktop._modal_dialog_warning(x, y) or "")
    return ""


def _click_point(
    desktop: Any,
    owner: Any,
    x: int,
    y: int,
    *,
    button: str = "left",
    clicks: int = 1,
    checkpoint_cb: Callable[[], None],
) -> str:
    from windows_mcp.desktop import control_overlay

    warning = _desktop_preflight_point(desktop, x, y)
    control_overlay.ripple(x, y)
    fast_input.fast_click_mouse(
        x,
        y,
        button=button,
        clicks=clicks,
        smooth=True,
        checkpoint_cb=checkpoint_cb,
    )
    owner.record_step_current()
    return warning


def _type_into_focus(
    desktop: Any,
    owner: Any,
    text: str,
    *,
    clear: bool = False,
    press_enter: bool = False,
) -> int:
    if clear and hasattr(desktop, "shortcut"):
        desktop.shortcut("ctrl+a")
        desktop.shortcut("backspace")
    fast_input.check_foreground_uipi()
    sent = fast_input.fast_type_unicode(text, press_enter=press_enter)
    owner.record_step_current()
    return sent


def _not_found_json(
    desktop: Any,
    *,
    idx: int,
    op: str,
    query: str,
    conf: float,
    cands: list[dict[str, Any]],
    results: list[dict[str, Any]],
    total_steps: int,
    t0: float,
    return_elements: bool,
) -> str:
    payload: dict[str, Any] = {
        "status": "not_found",
        "error": f"Step {idx} ({op}): element {query!r} not found (best_score={conf:.2f})",
        "candidates": cands,
        "steps_completed": len(results),
        "total_steps": total_steps,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "foreground_window": _foreground_window_title(),
        "results": results,
    }
    if return_elements:
        payload["elements"] = finder.get_foreground_elements(desktop).lines
    return json.dumps(payload, indent=2, ensure_ascii=False)


def build_server(
    *,
    dry_run: bool = False,
    lock_path: Path | None = None,
) -> tuple[FastMCP, SafetyGate]:
    """Build the unified AI Controller FastMCP server wrapping Windows-MCP."""
    import windows_mcp.__main__ as wm

    os.environ.setdefault("WINDOWS_MCP_MERGE_WORD_NODES", "1")
    os.environ.setdefault("WINDOWS_MCP_SKIP_DOC_WORDS", "1")
    _patch_control_policy()
    wm._control_config.idle_timeout_seconds = float(
        os.getenv("AI_CONTROLLER_IDLE_TIMEOUT", "0.5")
    )
    mcp = wm._build_mcp()
    gate = SafetyGate(dry_run=dry_run)

    # Place SafetyMiddleware outermost (index 0) so dry-run, KillSwitch,
    # and safety gates run before ControlToolGate.
    mcp.middleware.insert(0, SafetyMiddleware(gate, lock_path=lock_path))

    @mcp.tool(
        name="ControllerSafety",
        description=(
            "Inspect or configure AI Controller safety controls: check status, toggle dry_run mode "
            "(preview actions without clicking/typing), or reset/trigger the double-Esc KillSwitch."
        ),
        annotations=ToolAnnotations(title="ControllerSafety", readOnlyHint=False),
    )
    def controller_safety(
        action: Literal["status", "set_dry_run", "reset_killswitch", "trigger_killswitch"] = "status",
        dry_run: bool | None = None,
    ) -> str:
        if action == "set_dry_run":
            if dry_run is None:
                raise ToolError("dry_run boolean is required for action='set_dry_run'")
            gate.dry_run = bool(dry_run)
        elif action == "reset_killswitch":
            gate.kill_switch.reset()
        elif action == "trigger_killswitch":
            gate.kill_switch.trigger("Triggered via ControllerSafety")
        return json.dumps(gate.status(), indent=2)

    @mcp.tool(
        name="SafePreflight",
        description=(
            "Freefall-style preflight check & one-shot approval gate before sensitive desktop actions "
            "(delete, send, pay, submit, Registry edits, Process kill). Set confirm=True only after "
            "explicit user approval."
        ),
        annotations=ToolAnnotations(title="SafePreflight", readOnlyHint=True),
    )
    def safe_preflight(
        action_description: str,
        target_tool: str = "*",
        command_text: str = "",
        confirm: bool = False,
    ) -> str:
        verdict = gate.evaluate(
            target_tool if target_tool != "*" else "PowerShell",
            {"command": command_text, "description": action_description},
            confirm=confirm,
        )
        if verdict.decision == "deny":
            return json.dumps({"allowed": False, "decision": "deny", "reason": verdict.reason})
        if confirm:
            gate.approve_next(target_tool)
            return json.dumps(
                {
                    "allowed": True,
                    "decision": "approved_once",
                    "target_tool": target_tool,
                    "action": action_description,
                }
            )
        return json.dumps(
            {
                "allowed": verdict.decision == "allow",
                "decision": verdict.decision,
                "reason": verdict.reason,
            }
        )

    @mcp.tool(
        name="InstantCommand",
        description=(
            "Execute or dry-run a short natural/voice command (e.g. from Wispr Flow or chat) in <1ms "
            "without extra planning roundtrips: 'open notepad', 'scroll down 3', 'click', 'double click', "
            "'right click', 'type hello', 'press ctrl+c', 'next tab', 'zoom in', 'find', 'undo'."
        ),
        annotations=ToolAnnotations(
            title="InstantCommand",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
        ),
    )
    async def instant_command(
        command: str,
        dry_run: bool | None = None,
        confirm: bool = False,
    ) -> str:
        actions = parse_command_sequence(command)
        if not actions:
            return (
                f"No instant grammar match for {command!r}. "
                "Use Snapshot + Click/Type/FastType/App/PowerShell for multi-step tasks."
            )
        effective_dry_run = gate.dry_run if dry_run is None else dry_run
        if effective_dry_run:
            lines = []
            for action in actions:
                suffix = f" (would ask confirmation: {action.risky_reason})" if action.risky_reason else ""
                lines.append(f"[DRY-RUN] {action.describe()}{suffix}")
            return "\n".join(lines)

        risky = [a.risky_reason for a in actions if a.risky_reason]
        if risky and not confirm:
            raise ToolError(
                f"Confirmation required before {', '.join(risky)}. "
                "Re-run InstantCommand with confirm=True after user approval."
            )

        from windows_mcp.desktop.control import get_controller
        from windows_mcp.infrastructure.thread_affinity import run_uia_affine

        desktop = wm._get_desktop()
        if desktop is None:
            raise ToolError("Desktop runtime is not initialized.")

        def _run_seq() -> str:
            import time

            owner = get_controller()
            results: list[str] = []
            for idx, action in enumerate(actions):
                if gate.kill_switch.stopped:
                    raise RuntimeError(f"KillSwitch active ({gate.kill_switch.reason})")
                owner.checkpoint_current()
                results.append(_execute_instant_on_desktop(desktop, action))
                if action.kind == "open" and idx < len(actions) - 1:
                    time.sleep(0.15)
            return "\n".join(results)

        return await run_uia_affine(_run_seq)

    @mcp.tool(
        name="FastType",
        description=(
            "Ultra-fast (~10ms) Unicode/Hindi/English typing via Freefall-style chunked Win32 SendInput. "
            "Optionally fast-clicks loc=[x, y] first (checking UIPI & modals), then injects text without "
            "per-character delays or clipboard overwrites. Prefer FastType over Type."
        ),
        annotations=ToolAnnotations(
            title="FastType",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
        ),
    )
    async def fast_type(
        text: str,
        loc: list[int] | None = None,
        press_enter: bool = False,
    ) -> str:
        from windows_mcp.desktop import control_overlay
        from windows_mcp.desktop.control import get_controller
        from windows_mcp.infrastructure.thread_affinity import run_uia_affine

        from ai_controller.fast_input import fast_type_unicode

        desktop = wm._get_desktop()
        if desktop is None:
            raise ToolError("Desktop runtime is not initialized.")

        def _do_fast_type() -> str:
            from ai_controller.fast_input import fast_click_mouse

            owner = get_controller()
            owner.checkpoint_current()
            warning = ""
            if loc is not None:
                if len(loc) != 2:
                    raise ValueError("loc must be [x, y]")
                x, y = int(loc[0]), int(loc[1])
                desktop._validate_screen_point(x, y)
                desktop._refuse_if_blocked(x, y)
                warning = desktop._modal_dialog_warning(x, y)
                control_overlay.ripple(x, y)
                fast_click_mouse(
                    x,
                    y,
                    smooth=True,
                    checkpoint_cb=lambda: (owner.checkpoint_current(), _abort_if_stopped()),
                )
                owner.record_step_current()
            sent = fast_type_unicode(text, press_enter=press_enter)
            owner.record_step_current()
            msg = f"Fast-typed {len(text)} chars ({sent} SendInput events)"
            return f"{warning} {msg}".strip() if warning else msg

        def _abort_if_stopped() -> None:
            if gate.kill_switch.stopped:
                raise RuntimeError(f"KillSwitch active ({gate.kill_switch.reason})")

        return await run_uia_affine(_do_fast_type)

    @mcp.tool(
        name="FastMove",
        description=(
            "Human-fluent 120Hz minimum-jerk cursor glide to loc=[x, y] via Win32 SendInput "
            "(no 15.6ms Windows timer stutter; stops immediately on user takeover or Esc×2)."
        ),
        annotations=ToolAnnotations(title="FastMove", readOnlyHint=False, idempotentHint=True),
    )
    async def fast_move(loc: list[int], duration: float | None = None) -> str:
        from windows_mcp.desktop.control import get_controller
        from windows_mcp.infrastructure.thread_affinity import run_uia_affine

        from ai_controller.fast_input import smooth_move_mouse

        desktop = wm._get_desktop()
        if desktop is None:
            raise ToolError("Desktop runtime is not initialized.")
        if len(loc) != 2:
            raise ValueError("loc must be [x, y]")
        x, y = int(loc[0]), int(loc[1])

        def _do_move() -> str:
            owner = get_controller()
            desktop._validate_screen_point(x, y)
            owner.checkpoint_current()
            smooth_move_mouse(
                x,
                y,
                duration=duration,
                checkpoint_cb=lambda: (
                    owner.checkpoint_current(),
                    (_ for _ in ()).throw(RuntimeError("KillSwitch active")) if gate.kill_switch.stopped else None,
                ),
            )
            owner.record_step_current()
            return f"Moved cursor smoothly to ({x}, {y})"

        return await run_uia_affine(_do_move)

    @mcp.tool(
        name="FastClick",
        description=(
            "Human-fluent click at loc=[x, y]: glides cursor smoothly at 120Hz, pauses 15ms for hover, "
            "and clicks via SendInput without a 500ms post-click freeze (checks UIPI & modals)."
        ),
        annotations=ToolAnnotations(
            title="FastClick",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
        ),
    )
    async def fast_click(
        loc: list[int],
        button: Literal["left", "right", "middle"] = "left",
        clicks: int = 1,
        smooth: bool = True,
    ) -> str:
        from windows_mcp.desktop import control_overlay
        from windows_mcp.desktop.control import get_controller
        from windows_mcp.infrastructure.thread_affinity import run_uia_affine

        from ai_controller.fast_input import fast_click_mouse

        desktop = wm._get_desktop()
        if desktop is None:
            raise ToolError("Desktop runtime is not initialized.")
        if len(loc) != 2:
            raise ValueError("loc must be [x, y]")
        x, y = int(loc[0]), int(loc[1])

        def _do_click() -> str:
            owner = get_controller()
            owner.checkpoint_current()
            desktop._validate_screen_point(x, y)
            desktop._refuse_if_blocked(x, y)
            warning = desktop._modal_dialog_warning(x, y)
            control_overlay.ripple(x, y)
            fast_click_mouse(
                x,
                y,
                button=button,
                clicks=clicks,
                smooth=smooth,
                checkpoint_cb=lambda: (
                    owner.checkpoint_current(),
                    (_ for _ in ()).throw(RuntimeError("KillSwitch active")) if gate.kill_switch.stopped else None,
                ),
            )
            owner.record_step_current()
            msg = f"Fast-clicked {button} x{clicks} at ({x}, {y})"
            return f"{warning} {msg}".strip() if warning else msg

        return await run_uia_affine(_do_click)

    @mcp.tool(
        name="FastFind",
        description=(
            "Fast foreground-only UIA search (NO screenshot!). Scans only the active foreground window "
            "and returns compact '#idx role \"name\" @x,y' lines, optional best match (x, y), and elapsed ms."
        ),
        annotations=ToolAnnotations(title="FastFind", readOnlyHint=True, idempotentHint=True),
    )
    async def fast_find(
        query: str = "",
        role: str | None = None,
        limit: int = 60,
    ) -> str:
        from windows_mcp.infrastructure.thread_affinity import run_uia_affine

        desktop = wm._get_desktop()
        if desktop is None:
            raise ToolError("Desktop runtime is not initialized.")

        def _do_fast_find() -> str:
            fg = (
                finder.get_foreground_elements(desktop)
                if limit == 60
                else finder.get_foreground_elements(desktop, limit=limit)
            )
            lines = fg.lines
            if not query.strip() and role:
                want = finder._normalize_role(role)
                filtered = [
                    n
                    for n in fg.nodes
                    if want in finder._normalize_role(getattr(n, "control_type", "") or "")
                ]
                lines = finder.format_element_lines(filtered, limit=limit)

            out: list[str] = [
                f"Window: {fg.window_name or '(untitled)'} (hwnd={fg.hwnd}, browser={fg.is_browser}) "
                f"| {fg.elapsed_ms:.2f}ms | {len(lines)} elements"
            ]
            if query.strip():
                match, conf, cands = finder.find_best_node(fg.nodes, query, role=role)
                if match is not None:
                    mx, my = _node_xy(match, cands)
                    m_role = finder.clean_label(getattr(match, "control_type", "") or "").lower() or "element"
                    m_name = finder.clean_label(getattr(match, "name", "") or "")
                    out.append(f'Match: ({mx}, {my}) score={conf:.2f} {m_role} "{m_name}"')
                else:
                    cand_str = ", ".join(
                        f'{c["role"]} "{c["name"]}" @{c["x"]},{c["y"]} ({c["score"]:.2f})' for c in cands[:3]
                    )
                    out.append(
                        f"No match >= 0.55 for {query!r} (best={conf:.2f})"
                        + (f"; top: {cand_str}" if cand_str else "")
                    )
            if lines:
                out.extend(lines)
            else:
                out.append("(no foreground elements)")
            return "\n".join(out)

        return await run_uia_affine(_do_fast_find)

    @mcp.tool(
        name="RunScript",
        description=(
            "Single-call Antigravity-browser-style desktop script runner (NO screenshots during execution!). "
            "Executes app, find_click, find_double_click, find_right_click, find_type, click, move, "
            "type, shortcut, scroll, wait, and inspect in one MCP call."
        ),
        annotations=ToolAnnotations(
            title="RunScript",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
        ),
    )
    async def run_script(
        steps: list[dict[str, Any]],
        dry_run: bool = False,
        confirm: bool = False,
        return_elements: bool = False,
    ) -> str:
        from windows_mcp.desktop.control import get_controller
        from windows_mcp.infrastructure.thread_affinity import run_uia_affine

        if gate.kill_switch.stopped:
            raise ToolError(f"KillSwitch active ({gate.kill_switch.reason})")

        if gate.dry_run or dry_run:
            decision = gate.evaluate_script(steps, confirm=confirm, dry_run=True)
            if decision.decision == "deny":
                raise ToolError(decision.reason)
            preview_payload: dict[str, Any] = {
                "status": "dry_run",
                "steps_completed": 0,
                "total_steps": len(steps) if isinstance(steps, list) else 0,
                "elapsed_ms": 0.0,
                "foreground_window": "",
                "preview": decision.reason,
                "results": [],
            }
            if return_elements:
                preview_payload["elements"] = []
            return json.dumps(preview_payload, indent=2, ensure_ascii=False)

        desktop = wm._get_desktop()
        if desktop is None:
            raise ToolError("Desktop runtime is not initialized.")

        t0 = time.perf_counter()

        def _exec_script() -> str:
            owner = get_controller()

            def _checkpoint() -> None:
                owner.checkpoint_current()
                if gate.kill_switch.stopped:
                    raise ToolError(f"KillSwitch active ({gate.kill_switch.reason})")

            def _stop_check() -> bool:
                owner.checkpoint_current()
                return gate.kill_switch.stopped

            results: list[dict[str, Any]] = []
            last_fg: finder.ForegroundElements | None = None

            for idx, step in enumerate(steps, start=1):
                _checkpoint()
                op = str(step.get("op", "")).strip().lower()

                if op == "app":
                    mode = str(step.get("mode", "launch")).strip().lower()
                    name = str(step["name"])
                    detail = _fast_open_app(
                        desktop,
                        mode,
                        name,
                        force_launch=bool(step.get("force_launch", False)),
                    )
                    owner.record_step_current()
                    results.append({"step": idx, "op": op, "mode": mode, "name": name, "detail": str(detail)})

                elif op in {"find_click", "find_double_click", "find_right_click"}:
                    query = str(step["query"])
                    role = step.get("role")
                    timeout_s = float(step["timeout_s"]) if step.get("timeout_s") is not None else 1.2
                    match, conf, cands = finder.wait_for_element(
                        desktop,
                        query,
                        role=role,
                        timeout_s=timeout_s,
                        stop_check=_stop_check,
                    )
                    if match is None:
                        return _not_found_json(
                            desktop,
                            idx=idx,
                            op=op,
                            query=query,
                            conf=conf,
                            cands=cands,
                            results=results,
                            total_steps=len(steps),
                            t0=t0,
                            return_elements=return_elements,
                        )

                    x, y = _node_xy(match, cands)
                    button = "right" if op == "find_right_click" else "left"
                    clicks = 2 if op == "find_double_click" else 1
                    warning = _click_point(
                        desktop, owner, x, y, button=button, clicks=clicks, checkpoint_cb=_checkpoint
                    )
                    entry: dict[str, Any] = {
                        "step": idx,
                        "op": op,
                        "query": query,
                        "x": x,
                        "y": y,
                        "score": round(conf, 3),
                    }
                    if warning:
                        entry["warning"] = warning
                    results.append(entry)

                elif op == "find_type":
                    query = str(step["query"])
                    text = str(step["text"])
                    role = step.get("role")
                    timeout_s = float(step["timeout_s"]) if step.get("timeout_s") is not None else 1.2
                    match, conf, cands = finder.wait_for_element(
                        desktop,
                        query,
                        role=role,
                        timeout_s=timeout_s,
                        stop_check=_stop_check,
                    )
                    if match is None:
                        return _not_found_json(
                            desktop,
                            idx=idx,
                            op=op,
                            query=query,
                            conf=conf,
                            cands=cands,
                            results=results,
                            total_steps=len(steps),
                            t0=t0,
                            return_elements=return_elements,
                        )

                    x, y = _node_xy(match, cands)
                    warning = _click_point(
                        desktop, owner, x, y, button="left", clicks=1, checkpoint_cb=_checkpoint
                    )
                    sent = _type_into_focus(
                        desktop,
                        owner,
                        text,
                        clear=bool(step.get("clear", False)),
                        press_enter=bool(step.get("press_enter", False)),
                    )
                    entry = {
                        "step": idx,
                        "op": op,
                        "query": query,
                        "x": x,
                        "y": y,
                        "chars": len(text),
                        "events": sent,
                    }
                    if warning:
                        entry["warning"] = warning
                    results.append(entry)

                elif op == "click":
                    x, y = _step_xy(step)
                    button = str(step.get("button", "left")).strip().lower()
                    clicks = int(step.get("clicks", 1))
                    warning = _click_point(
                        desktop, owner, x, y, button=button, clicks=clicks, checkpoint_cb=_checkpoint
                    )
                    entry = {"step": idx, "op": op, "x": x, "y": y, "button": button, "clicks": clicks}
                    if warning:
                        entry["warning"] = warning
                    results.append(entry)

                elif op == "move":
                    x, y = _step_xy(step)
                    if hasattr(desktop, "_validate_screen_point"):
                        desktop._validate_screen_point(x, y)
                    fast_input.smooth_move_mouse(x, y, checkpoint_cb=_checkpoint)
                    owner.record_step_current()
                    results.append({"step": idx, "op": op, "x": x, "y": y})

                elif op == "type":
                    text = str(step["text"])
                    sent = _type_into_focus(
                        desktop,
                        owner,
                        text,
                        clear=bool(step.get("clear", False)),
                        press_enter=bool(step.get("press_enter", False)),
                    )
                    results.append({"step": idx, "op": op, "chars": len(text), "events": sent})

                elif op == "shortcut":
                    raw_keys = step.get("keys") if step.get("keys") is not None else step.get("shortcut")
                    combo = _normalize_shortcut(raw_keys)
                    desktop.shortcut(combo)
                    owner.record_step_current()
                    results.append({"step": idx, "op": op, "keys": combo})

                elif op == "scroll":
                    direction = str(step.get("direction", "down")).strip().lower()
                    times = max(1, int(step.get("times", 1)))
                    scroll_type = "horizontal" if direction in {"left", "right"} else "vertical"
                    if ("x" in step and "y" in step and step["x"] is not None and step["y"] is not None) or (
                        step.get("loc") is not None
                    ):
                        sx, sy = _step_xy(step)
                        if hasattr(desktop, "_validate_screen_point"):
                            desktop._validate_screen_point(sx, sy)
                        fast_input.smooth_move_mouse(sx, sy, checkpoint_cb=_checkpoint)
                    desktop.scroll(loc=None, type=scroll_type, direction=direction, wheel_times=times)
                    owner.record_step_current()
                    results.append({"step": idx, "op": op, "direction": direction, "times": times})

                elif op == "wait":
                    ms = min(3000, max(0, int(step.get("ms", 0))))
                    deadline = time.monotonic() + (ms / 1000.0)
                    while True:
                        _checkpoint()
                        rem = deadline - time.monotonic()
                        if rem <= 0.0:
                            break
                        time.sleep(min(0.05, rem))
                    results.append({"step": idx, "op": op, "ms": ms})

                elif op == "inspect":
                    last_fg = finder.get_foreground_elements(desktop)
                    results.append(
                        {
                            "step": idx,
                            "op": op,
                            "window": last_fg.window_name,
                            "count": len(last_fg.lines),
                            "elapsed_ms": last_fg.elapsed_ms,
                        }
                    )

                else:
                    raise ToolError(f"Step {idx}: unsupported op {op!r}")

            last_op = str(steps[-1].get("op", "")).strip().lower() if steps else ""
            if return_elements or last_op == "inspect":
                if last_fg is None or last_op != "inspect":
                    last_fg = finder.get_foreground_elements(desktop)

            payload: dict[str, Any] = {
                "status": "ok",
                "steps_completed": len(results),
                "total_steps": len(steps),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "foreground_window": last_fg.window_name if last_fg is not None else _foreground_window_title(),
                "results": results,
            }
            if last_fg is not None:
                payload["elements"] = last_fg.lines
            return json.dumps(payload, indent=2, ensure_ascii=False)

        return await run_uia_affine(_exec_script)

    return mcp, gate
