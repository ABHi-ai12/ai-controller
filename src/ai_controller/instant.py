"""Freefall-inspired instant command grammar (<1ms parse, zero model roundtrip)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

ActionKind = Literal[
    "open",
    "scroll",
    "click",
    "double_click",
    "right_click",
    "type",
    "press",
]

_POLITE_PREFIX = re.compile(
    r"^(?:please\s+|hey\s+ai\s+|hey\s+controller\s+|can you\s+|could you\s+|bhai\s+|zara\s+)+",
    re.I,
)
_TASKY_RE = re.compile(r"\b(?:and|then|into|until|after|before|so|that|which|if)\b|[,;!?]", re.I)
_SCROLL_RE = re.compile(r"^scroll\s+(up|down)(?:\s+(\d{1,2}))?(?:\s+(?:times|notches|lines))?$", re.I)
_CLICK_RE = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it))?$", re.I)
_OPEN_RE = re.compile(r"^(?:open|launch|start)\s+(.+)$", re.I)
_TYPE_RE = re.compile(r"^(?:type|write)\s+(.+)$", re.I)
_PRESS_RE = re.compile(r"^(?:press|hotkey|shortcut)\s+([a-z0-9_+ -]+)$", re.I)

# Hinglish conveniences for standalone voice/GUI use
_HINGLISH_OPEN_RE = re.compile(r"^(.+?)\s+(?:kholo|khol\s+do|chalao|open\s+karo)$", re.I)
_HINGLISH_SCROLL_RE = re.compile(r"^(?:scroll\s+)?(upar|neeche|niche)(?:\s+(\d{1,2}))?$", re.I)
_HINGLISH_TYPE_RE = re.compile(r"^(?:type\s+karo|likho)\s+(.+)$", re.I)
_SEQ_SPLIT_RE = re.compile(r"\s+(?:and\s+then|then|and|aur|phir)\s+|[,;]+", re.I)

_SHORTCUT_MAP: dict[str, tuple[list[str], str | None]] = {
    "next tab": (["ctrl", "tab"], None),
    "previous tab": (["ctrl", "shift", "tab"], None),
    "prev tab": (["ctrl", "shift", "tab"], None),
    "new tab": (["ctrl", "t"], None),
    "close tab": (["ctrl", "w"], "closing active tab"),
    "close window": (["alt", "f4"], "closing active window"),
    "zoom in": (["ctrl", "equal"], None),
    "zoom out": (["ctrl", "minus"], None),
    "find": (["ctrl", "f"], None),
    "back": (["alt", "left"], None),
    "go back": (["alt", "left"], None),
    "forward": (["alt", "right"], None),
    "go forward": (["alt", "right"], None),
    "reload": (["ctrl", "r"], None),
    "refresh": (["ctrl", "r"], None),
    "undo": (["ctrl", "z"], None),
    "copy": (["ctrl", "c"], None),
    "paste": (["ctrl", "v"], None),
    "save": (["ctrl", "s"], None),
    "enter": (["enter"], None),
    "send": (["enter"], "sending message / submitting with Enter"),
}


@dataclass(frozen=True)
class InstantAction:
    kind: ActionKind
    params: dict[str, Any]
    risky_reason: str | None = None

    def describe(self) -> str:
        if self.kind == "open":
            return f"Launch/focus app '{self.params['app']}'"
        if self.kind == "scroll":
            return f"Scroll {self.params['direction']} by {self.params['wheel_times']} notches"
        if self.kind in {"click", "double_click", "right_click"}:
            return f"{self.kind} at current cursor"
        if self.kind == "type":
            return f"Type text ({len(self.params['text'])} chars) into focused window"
        return f"Press shortcut {'+'.join(self.params['keys'])}"


def parse_instant_command(raw_text: str) -> InstantAction | None:
    """Parse short voice/Wispr-Flow-friendly desktop commands into structured actions."""
    # ponytail: compact English + Hinglish grammar matching Freefall's core instant verbs;
    # complex multi-step phrases return None here so single-step MCP calls stay exact.
    text = _POLITE_PREFIX.sub("", raw_text.strip()).strip()
    if not text:
        return None

    lowered = text.lower()
    if lowered in _SHORTCUT_MAP:
        keys, risky = _SHORTCUT_MAP[lowered]
        return InstantAction("press", {"keys": keys}, risky_reason=risky)

    if m := _CLICK_RE.match(text):
        mod = (m.group(1) or "").lower()
        if mod == "double":
            return InstantAction("double_click", {"button": "left", "clicks": 2})
        if mod == "right":
            return InstantAction("right_click", {"button": "right", "clicks": 1})
        return InstantAction("click", {"button": "left", "clicks": 1})

    if m := _SCROLL_RE.match(text):
        direction = m.group(1).lower()
        notches = max(1, min(30, int(m.group(2) or 3)))
        return InstantAction("scroll", {"direction": direction, "wheel_times": notches})

    if m := _HINGLISH_SCROLL_RE.match(text):
        direction = "up" if m.group(1).lower() == "upar" else "down"
        notches = max(1, min(30, int(m.group(2) or 3)))
        return InstantAction("scroll", {"direction": direction, "wheel_times": notches})

    if m := _OPEN_RE.match(text):
        app_name = m.group(1).strip().strip("\"'")
        if app_name and not _TASKY_RE.search(app_name) and len(app_name) <= 60:
            return InstantAction("open", {"app": app_name})

    if m := _HINGLISH_OPEN_RE.match(text):
        app_name = m.group(1).strip().strip("\"'")
        if app_name and not _TASKY_RE.search(app_name) and len(app_name) <= 60:
            return InstantAction("open", {"app": app_name})

    if m := _TYPE_RE.match(text):
        payload = m.group(1)
        if len(payload) >= 2 and payload[0] == payload[-1] and payload[0] in ("'", '"'):
            payload = payload[1:-1]
        if payload:
            return InstantAction("type", {"text": payload})

    if m := _HINGLISH_TYPE_RE.match(text):
        payload = m.group(1).strip().strip("\"'")
        if payload:
            return InstantAction("type", {"text": payload})

    if m := _PRESS_RE.match(text):
        raw_keys = re.split(r"[+\s]+", m.group(1).strip().lower())
        keys = [k for k in raw_keys if k]
        if keys:
            combo = "+".join(keys)
            risky = f"closing shortcut '{combo}'" if combo in {"alt+f4", "ctrl+w"} else None
            return InstantAction("press", {"keys": keys}, risky_reason=risky)

    return None


def parse_command_sequence(raw_text: str) -> list[InstantAction]:
    """Parse single or chained commands ('open notepad and type hello') atomically.

    Returns an empty list if any segment cannot be parsed as a known instant action.
    """
    single = parse_instant_command(raw_text)
    if single is not None:
        return [single]

    parts = [p.strip() for p in _SEQ_SPLIT_RE.split(raw_text.strip()) if p.strip()]
    if len(parts) <= 1:
        return []

    actions: list[InstantAction] = []
    for part in parts:
        action = parse_instant_command(part)
        if action is None:
            return []
        actions.append(action)
    return actions
