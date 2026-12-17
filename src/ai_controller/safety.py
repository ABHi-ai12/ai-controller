"""Freefall-inspired safety runtime for Windows AI Controller.

Provides:
- KillSwitch: Esc twice within 1.0s halts automation (uses GetAsyncKeyState).
- acting_lock: Windows msvcrt.locking single-agent exclusion lock.
- SafetyGate: dry-run preview, hard-deny shell rules, and sensitive-action gating.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Literal

try:
    import msvcrt
except ImportError:  # pragma: no cover - non-Windows fallback for static checks
    msvcrt = None  # type: ignore[assignment]

VK_ESCAPE = 0x1B

READ_ONLY_TOOLS = frozenset(
    {
        "Snapshot",
        "Screenshot",
        "Scrape",
        "Wait",
        "WaitFor",
        "DisplayInventory",
        "ControlStatus",
        "ControllerSafety",
        "SafePreflight",
        "FastFind",
    }
)

MUTATING_TOOLS = frozenset(
    {
        "Click",
        "Type",
        "Scroll",
        "Move",
        "Shortcut",
        "MultiSelect",
        "MultiEdit",
        "App",
        "PowerShell",
        "Clipboard",
        "FileSystem",
        "Process",
        "Registry",
        "InstantCommand",
        "FastType",
        "FastClick",
        "FastMove",
        "RunScript",
    }
)

_HARD_DENY_TOOLS = frozenset({"PowerShell", "App", "FileSystem", "Process", "Registry"})
_PLAIN_TEXT_TOOLS = frozenset({"Type", "FastType", "Clipboard"})

_HARD_DENY_PATTERNS = (
    re.compile(r"\b(?:curl|wget|irm|iwr)\b[^\r\n|]*\|\s*(?:sh|bash|pwsh|powershell|python|iex)\b", re.I),
    re.compile(r"\b(?:iex|invoke-expression)\b\s*(?:\(|\"|'|\$|\b(?:irm|iwr|curl|wget)\b)", re.I),
    re.compile(r"\bformat(?:\.com)?\s+[a-z]:", re.I),
    re.compile(r"\bbcdedit\b|\bcipher\s+/w\b|\breg\s+delete\s+hklm\\", re.I),
    re.compile(r"\bremove-item\b[^\r\n]*(?:-recurse[^\r\n]*-force|-force[^\r\n]*-recurse)\s+[\"']?(?:[a-z]:\\|/|~)", re.I),
)

_RISKY_TEXT_RE = re.compile(
    r"\b(?:delete|del|erase|rmdir|remove-item|unlink|truncate|drop\s+table|"
    r"send|submit|pay|purchase|checkout|transfer|wire)\b",
    re.I,
)
_RISKY_SHORTCUTS = frozenset({"alt+f4", "ctrl+w", "shift+delete", "shift+del"})
_DANGEROUS_HOTKEYS = frozenset({"win+r", "ctrl+alt+del", "ctrl+alt+delete"})
_SUBMIT_CONTEXT_RE = re.compile(
    r"\b(?:send|submit|pay|purchase|checkout|transfer|wire|delete|chat|message|reply|post|comment|order)\b",
    re.I,
)
_SCRIPT_OPS = frozenset(
    {
        "app",
        "find_click",
        "find_double_click",
        "find_right_click",
        "find_type",
        "click",
        "move",
        "type",
        "shortcut",
        "scroll",
        "wait",
        "inspect",
    }
)


class KillSwitch:
    """Esc pressed twice within window_s stops execution."""

    def __init__(self, window_s: float = 1.0) -> None:
        self.window_s = window_s
        self._lock = threading.Lock()
        self._last_esc: float | None = None
        self._stopped = threading.Event()
        self.reason: str | None = None
        self._stop_watcher = threading.Event()
        self._thread: threading.Thread | None = None

    def on_escape(self, t: float | None = None) -> bool:
        """Record an Esc key-down timestamp (monotonic seconds). True if triggered."""
        now = time.monotonic() if t is None else t
        with self._lock:
            if self._last_esc is not None and 0.0 <= now - self._last_esc <= self.window_s:
                self._last_esc = None
                self.reason = "Esc pressed twice within 1.0s"
                self._stopped.set()
                return True
            self._last_esc = now
            return False

    def trigger(self, reason: str = "Manual kill switch") -> None:
        with self._lock:
            if not self._stopped.is_set():
                self.reason = reason
                self._stopped.set()

    def reset(self) -> None:
        with self._lock:
            self._last_esc = None
            self.reason = None
            self._stopped.clear()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def start(self, poll_interval: float = 0.035) -> None:
        """Start background Esc-Esc polling on Windows."""
        # ponytail: polling GetAsyncKeyState at 35ms avoids a dedicated WH_KEYBOARD_LL
        # message pump thread; upgrade to WH_KEYBOARD_LL if sub-35ms tap detection is needed.
        if sys.platform != "win32":
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_watcher.clear()
            self._thread = threading.Thread(
                target=self._watch_loop,
                args=(poll_interval,),
                name="ai-controller-killswitch",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_watcher.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)
        self._thread = None

    def _watch_loop(self, poll_interval: float) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        prev_down = False
        while not self._stop_watcher.is_set():
            down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
            if down and not prev_down:
                self.on_escape()
            prev_down = down
            self._stop_watcher.wait(poll_interval)


_IN_PROCESS_ACTING_LOCK = threading.Lock()


class ActingLockBusy(RuntimeError):
    """Raised when another controller session already holds the desktop acting lock."""


@contextmanager
def acting_lock(lock_path: Path | None = None) -> Iterator[None]:
    """Ensure only one AI Controller agent injects OS input at a time."""
    target = lock_path or (Path.home() / ".ai-controller" / "acting.lock")
    if not _IN_PROCESS_ACTING_LOCK.acquire(blocking=False):
        raise ActingLockBusy("Another AI Controller action is already running in this server.")
    fd: int | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_CREAT | os.O_RDWR, 0o600)
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"0")
        if msvcrt is not None:
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                raise ActingLockBusy(
                    "Another AI Controller process is acting on this computer. Stop it first."
                ) from None
        try:
            yield
        finally:
            if msvcrt is not None:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
    finally:
        if fd is not None:
            os.close(fd)
        _IN_PROCESS_ACTING_LOCK.release()


@dataclass(frozen=True)
class SafetyVerdict:
    decision: Literal["allow", "dry_run", "confirm", "deny"]
    reason: str


SafetyDecision = SafetyVerdict


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _normalize_shortcut(raw_keys: Any, fallback_keys: Any = None) -> str:
    """Normalize a shortcut string ('Ctrl + F') or sequence (['ctrl', 'f']) to 'ctrl+f'."""
    if isinstance(raw_keys, str) and raw_keys.strip():
        return "+".join(p.strip().lower() for p in raw_keys.split("+") if p.strip())
    seq = raw_keys if isinstance(raw_keys, (list, tuple)) else fallback_keys
    if isinstance(seq, (list, tuple)):
        return "+".join(str(k).strip().lower() for k in seq if str(k).strip())
    return ""


def _collect_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out: list[str] = []
        for item in value.values():
            out.extend(_collect_strings(item))
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            out.extend(_collect_strings(item))
        return out
    return []


def _is_read_only_call(tool_name: str, args: dict[str, Any]) -> bool:
    if tool_name in READ_ONLY_TOOLS:
        return True
    mode = str(args.get("mode", "")).lower()
    if tool_name == "FileSystem" and mode in {"read", "list", "search", "info"}:
        return True
    if tool_name == "Registry" and mode in {"get", "list"}:
        return True
    if tool_name == "Process" and mode == "list":
        return True
    if tool_name == "Clipboard" and mode == "get":
        return True
    return False


def _sensitive_reason(tool_name: str, args: dict[str, Any]) -> str | None:
    if tool_name in _PLAIN_TEXT_TOOLS:
        return None
    mode = str(args.get("mode", "")).lower()
    if tool_name == "Process" and mode == "kill":
        return "terminating a running process"
    if tool_name == "Registry" and mode in {"set", "delete"}:
        return f"modifying Windows Registry ({mode})"
    if tool_name == "FileSystem" and mode == "delete":
        return "deleting files or directories"
    if tool_name == "Shortcut":
        keys = _normalize_shortcut(args.get("shortcut"), args.get("keys"))
        if keys in _RISKY_SHORTCUTS:
            return f"running shortcut {keys}"
    for text in _collect_strings(args):
        match = _RISKY_TEXT_RE.search(text)
        if match:
            return f"sensitive action keyword '{match.group(0)}'"
    return None


def _validate_script_step(idx: int, step: Any) -> tuple[str | None, str | None]:
    """Validate a RunScript step dict. Returns (op, error_reason)."""
    if not isinstance(step, dict):
        return None, f"Step {idx}: must be a dict."
    raw_op = step.get("op")
    op = str(raw_op).strip().lower() if raw_op is not None else ""
    if op not in _SCRIPT_OPS:
        return None, f"Step {idx}: unknown op {raw_op!r}."

    for text in _collect_strings(step):
        for pattern in _HARD_DENY_PATTERNS:
            if pattern.search(text):
                return op, f"Blocked by hard safety policy (matched dangerous pattern in step {idx} '{op}')."

    if op == "app":
        name = step.get("name")
        if not isinstance(name, str) or not name.strip():
            return op, f"Step {idx} ('app'): non-empty 'name' string is required."
        mode = str(step.get("mode", "launch")).strip().lower()
        if mode not in {"launch", "switch"}:
            return op, f"Step {idx} ('app'): invalid mode {step.get('mode')!r}; expected 'launch' or 'switch'."
    elif op in {"find_click", "find_double_click", "find_right_click"}:
        query = step.get("query")
        if not isinstance(query, str) or not query.strip():
            return op, f"Step {idx} ({op!r}): non-empty 'query' string is required."
    elif op == "find_type":
        query = step.get("query")
        if not isinstance(query, str) or not query.strip():
            return op, f"Step {idx} ('find_type'): non-empty 'query' string is required."
        if not isinstance(step.get("text"), str):
            return op, f"Step {idx} ('find_type'): 'text' string is required."
    elif op == "type":
        if not isinstance(step.get("text"), str):
            return op, f"Step {idx} ('type'): 'text' string is required."
    elif op in {"click", "move"}:
        loc = step.get("loc")
        has_xy = _is_number(step.get("x")) and _is_number(step.get("y"))
        has_loc = isinstance(loc, (list, tuple)) and len(loc) == 2 and all(_is_number(v) for v in loc)
        if not (has_xy or has_loc):
            return op, f"Step {idx} ({op!r}): numeric 'x' and 'y' (or 'loc') are required."
    elif op == "shortcut":
        raw_keys = step.get("keys") if step.get("keys") is not None else step.get("shortcut")
        if not _normalize_shortcut(raw_keys):
            return op, f"Step {idx} ('shortcut'): non-empty 'keys' string or list is required."
    elif op == "scroll":
        direction = str(step.get("direction", "down")).strip().lower()
        if direction not in {"up", "down", "left", "right"}:
            return op, f"Step {idx} ('scroll'): invalid direction {step.get('direction')!r}."
    elif op == "wait":
        ms = step.get("ms")
        if not _is_number(ms) or ms < 0:
            return op, f"Step {idx} ('wait'): non-negative numeric 'ms' is required."

    return op, None


def _step_sensitive_reason(step: dict[str, Any], op: str, prev_context: str) -> str | None:
    """Return a confirmation reason if a validated script step is sensitive/destructive."""
    if step.get("require_confirm") is True:
        return f"step '{op}' marked require_confirm=True"

    if op == "shortcut":
        raw_keys = step.get("keys") if step.get("keys") is not None else step.get("shortcut")
        keys = _normalize_shortcut(raw_keys)
        if keys in _RISKY_SHORTCUTS:
            return f"running shortcut {keys}"
        if keys in _DANGEROUS_HOTKEYS:
            return f"running dangerous hotkey {keys}"
        if keys in {"enter", "return"}:
            ctx = " ".join(str(step.get(k, "")) for k in ("context", "target", "description") if step.get(k))
            combined_ctx = f"{ctx} {prev_context}".strip()
            if combined_ctx and (_SUBMIT_CONTEXT_RE.search(combined_ctx) or _RISKY_TEXT_RE.search(combined_ctx)):
                return f"pressing {keys} in submit/chat context"
        return None

    if op in {"type", "find_type"}:
        if not step.get("press_enter"):
            return None
        text = str(step.get("text", ""))
        match = _RISKY_TEXT_RE.search(text)
        if match:
            return f"submitting sensitive text ('{match.group(0)}')"
        if op == "find_type":
            query = str(step.get("query", ""))
            if _RISKY_TEXT_RE.search(query) or _SUBMIT_CONTEXT_RE.search(query):
                return f"submitting in '{query}' field"
        return None

    if op in {"find_click", "find_double_click", "find_right_click"}:
        query = str(step.get("query", ""))
        match = _RISKY_TEXT_RE.search(query)
        if match:
            return f"clicking sensitive target '{query}'"
        return None

    if op == "app":
        name = str(step.get("name", ""))
        match = _RISKY_TEXT_RE.search(name)
        if match:
            return f"sensitive keyword '{match.group(0)}' in app '{name}'"
        return None

    return None


def _describe_script_step(step: dict[str, Any], op: str) -> str:
    if op == "app":
        return f"app({step.get('mode', 'launch')}, {step['name']!r})"
    if op in {"find_click", "find_double_click", "find_right_click"}:
        return f"{op}({step['query']!r})"
    if op == "find_type":
        return f"find_type({step['query']!r}, {len(step['text'])} chars, press_enter={bool(step.get('press_enter'))})"
    if op == "type":
        return f"type({len(step['text'])} chars, press_enter={bool(step.get('press_enter'))})"
    if op in {"click", "move"}:
        loc = step.get("loc")
        x, y = (loc[0], loc[1]) if isinstance(loc, (list, tuple)) and len(loc) == 2 else (step["x"], step["y"])
        return f"{op}({x}, {y})"
    if op == "shortcut":
        raw_keys = step.get("keys") if step.get("keys") is not None else step.get("shortcut")
        return f"shortcut({_normalize_shortcut(raw_keys)})"
    if op == "scroll":
        return f"scroll({step.get('direction', 'down')} x{step.get('times', 1)})"
    if op == "wait":
        return f"wait({step['ms']}ms)"
    return f"{op}()"


@dataclass
class SafetyGate:
    """Evaluates desktop/system tool calls against KillSwitch, deny rules, dry-run, and confirmation."""

    kill_switch: KillSwitch = field(default_factory=KillSwitch)
    dry_run: bool = False
    _approved_once: dict[str, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def approve_next(self, tool_name: str = "*") -> None:
        """Grant a single-use confirmation token for the next sensitive call."""
        with self._lock:
            self._approved_once[tool_name] = self._approved_once.get(tool_name, 0) + 1

    def _consume_approval(self, tool_name: str) -> bool:
        with self._lock:
            for key in (tool_name, "*"):
                count = self._approved_once.get(key, 0)
                if count > 0:
                    self._approved_once[key] = count - 1
                    if self._approved_once[key] == 0:
                        del self._approved_once[key]
                    return True
            return False

    def status(self) -> dict[str, Any]:
        with self._lock:
            pending_approvals = dict(self._approved_once)
        return {
            "dry_run": self.dry_run,
            "kill_switch_stopped": self.kill_switch.stopped,
            "kill_switch_reason": self.kill_switch.reason,
            "pending_approvals": pending_approvals,
        }

    def evaluate_script(
        self,
        steps: list[dict[str, Any]],
        confirm: bool = False,
        dry_run: bool = False,
    ) -> SafetyDecision:
        """Validate and safety-gate a batched RunScript step list."""
        if self.kill_switch.stopped:
            return SafetyDecision(
                "deny",
                f"KillSwitch active ({self.kill_switch.reason}). "
                "Call ControllerSafety(action='reset_killswitch') to resume.",
            )

        if not isinstance(steps, list) or not steps:
            return SafetyDecision("deny", "RunScript requires a non-empty list of step dicts.")

        summaries: list[str] = []
        sensitive_reasons: list[str] = []
        prev_context = ""

        for idx, step in enumerate(steps, start=1):
            op, err = _validate_script_step(idx, step)
            if err is not None or op is None:
                return SafetyDecision("deny", err or f"Step {idx}: invalid step.")

            reason = _step_sensitive_reason(step, op, prev_context)
            desc = _describe_script_step(step, op)
            if reason is not None:
                sensitive_reasons.append(reason)
                summaries.append(f"{idx}. {desc} [confirm: {reason}]")
            else:
                summaries.append(f"{idx}. {desc}")

            if op in {"find_click", "find_double_click", "find_right_click", "find_type"}:
                prev_context = str(step.get("query", ""))
            elif op == "app":
                prev_context = str(step.get("name", ""))
            else:
                prev_context = ""

        if self.dry_run or dry_run:
            return SafetyDecision(
                "dry_run",
                f"[DRY-RUN] RunScript ({len(steps)} steps): " + "; ".join(summaries),
            )

        if sensitive_reasons:
            joined = "; ".join(sensitive_reasons)
            if confirm or self._consume_approval("RunScript"):
                return SafetyDecision("allow", f"confirmed sensitive script ({joined})")
            return SafetyDecision(
                "confirm",
                f"Confirmation required before {joined} in RunScript. "
                "Pass confirm=True or call SafePreflight(..., target_tool='RunScript', confirm=True) first.",
            )

        return SafetyDecision("allow", f"safe script ({len(steps)} steps)")

    def evaluate(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        confirm: bool = False,
    ) -> SafetyVerdict:
        args = arguments or {}
        if _is_read_only_call(tool_name, args):
            return SafetyVerdict("allow", "read-only tool")

        if tool_name == "RunScript" and "steps" in args:
            return self.evaluate_script(
                args.get("steps"),  # type: ignore[arg-type]
                confirm=bool(confirm or args.get("confirm") is True),
                dry_run=bool(args.get("dry_run") is True),
            )

        if self.kill_switch.stopped:
            return SafetyVerdict(
                "deny",
                f"KillSwitch active ({self.kill_switch.reason}). "
                "Call ControllerSafety(action='reset_killswitch') to resume.",
            )

        if tool_name in _HARD_DENY_TOOLS:
            for text in _collect_strings(args):
                for pattern in _HARD_DENY_PATTERNS:
                    if pattern.search(text):
                        return SafetyVerdict(
                            "deny",
                            f"Blocked by hard safety policy (matched dangerous pattern in {tool_name}).",
                        )

        if self.dry_run or (tool_name == "InstantCommand" and args.get("dry_run") is True):
            return SafetyVerdict("dry_run", f"[DRY-RUN] Would execute {tool_name} with {args}")

        risk = _sensitive_reason(tool_name, args)
        if risk is not None:
            if confirm or args.get("confirm") is True or self._consume_approval(tool_name):
                return SafetyVerdict("allow", f"confirmed sensitive action ({risk})")
            return SafetyVerdict(
                "confirm",
                f"Confirmation required before {risk} in {tool_name}. "
                "Call SafePreflight(..., confirm=True) first (or pass confirm=True to InstantCommand).",
            )

        return SafetyVerdict("allow", "safe action")
