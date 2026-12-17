"""Foreground-only semantic UIA element finder for zero-screenshot action loops."""

from __future__ import annotations

import ctypes
import difflib
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

_MAX_LABEL_CHARS = 60
_META_TEXT_KEYS = ("help_text", "help", "label", "placeholder", "title", "value")
_ACTIONABLE_ROLES = frozenset(
    {
        "button",
        "pushbutton",
        "splitbutton",
        "split button",
        "edit",
        "text box",
        "textbox",
        "search",
        "link",
        "hyperlink",
        "menu item",
        "menuitem",
        "check box",
        "checkbox",
        "radio button",
        "radiobutton",
        "combo box",
        "combobox",
        "tab",
        "tab item",
        "tabitem",
        "slider",
        "spinner",
        "list item",
        "listitem",
        "tree item",
        "treeitem",
        "data item",
        "dataitem",
    }
)
_ROLE_ALIASES = {
    "btn": "button",
    "pushbutton": "button",
    "textbox": "edit",
    "textfield": "edit",
    "text box": "edit",
    "input": "edit",
    "hyperlink": "link",
    "checkbox": "check box",
    "radiobutton": "radio button",
    "combobox": "combo box",
    "menuitem": "menu item",
    "tabitem": "tab item",
    "listitem": "list item",
    "treeitem": "tree item",
    "dataitem": "data item",
}


@dataclass(frozen=True)
class ForegroundElements:
    """Result of a single foreground-window UIA element capture."""

    hwnd: int
    window_name: str
    is_browser: bool
    nodes: list[Any]
    lines: list[str]
    elapsed_ms: float


def clean_label(text: Any) -> str:
    """Collapse whitespace and strip Unicode Cf invisible format characters."""
    if not isinstance(text, str):
        return ""
    if not text.isprintable():
        text = "".join(
            ch if ch.isprintable() else ("" if unicodedata.category(ch) == "Cf" else " ")
            for ch in text
        )
    return " ".join(text.split())


def _normalize_role(role: Any) -> str:
    r = clean_label(role).lower()
    return _ROLE_ALIASES.get(r, r)


def _is_actionable(node: Any) -> bool:
    role = clean_label(getattr(node, "control_type", "") or "").lower()
    if not role or role == "word":
        return False
    if role in _ACTIONABLE_ROLES:
        return True
    return any(tok in role for tok in ("button", "edit", "link", "menu", "check", "radio", "combo", "tab", "slider", "item"))


def _extract_center(node: Any) -> tuple[int, int] | None:
    center = getattr(node, "center", None)
    if center is not None:
        if hasattr(center, "x") and hasattr(center, "y"):
            return int(center.x), int(center.y)
        if isinstance(center, (tuple, list)) and len(center) >= 2:
            return int(center[0]), int(center[1])
    bbox = getattr(node, "bounding_box", None)
    if bbox is not None and hasattr(bbox, "left") and hasattr(bbox, "top"):
        w = getattr(bbox, "width", None)
        h = getattr(bbox, "height", None)
        if w is None and hasattr(bbox, "right"):
            w = bbox.right - bbox.left
        if h is None and hasattr(bbox, "bottom"):
            h = bbox.bottom - bbox.top
        if w is not None and h is not None:
            return int(bbox.left + w // 2), int(bbox.top + h // 2)
    return None


def _has_valid_box(node: Any) -> bool:
    bbox = getattr(node, "bounding_box", None)
    if bbox is None:
        return _extract_center(node) is not None
    w = getattr(bbox, "width", None)
    h = getattr(bbox, "height", None)
    if w is None and hasattr(bbox, "right") and hasattr(bbox, "left"):
        w = bbox.right - bbox.left
    if h is None and hasattr(bbox, "bottom") and hasattr(bbox, "top"):
        h = bbox.bottom - bbox.top
    if w is None or h is None:
        return True
    return w > 0 and h > 0


def _virtual_screen_bounds(screen_box: Any = None) -> tuple[int, int, int, int]:
    if screen_box is not None and all(hasattr(screen_box, a) for a in ("left", "top", "right", "bottom")):
        return int(screen_box.left), int(screen_box.top), int(screen_box.right), int(screen_box.bottom)
    try:
        user32 = ctypes.windll.user32
        left = int(user32.GetSystemMetrics(76))
        top = int(user32.GetSystemMetrics(77))
        w = int(user32.GetSystemMetrics(78))
        h = int(user32.GetSystemMetrics(79))
        if w > 0 and h > 0:
            return left, top, left + w, top + h
    except Exception:
        pass
    return 0, 0, 16384, 16384


def _get_foreground_hwnd() -> int:
    try:
        import win32gui

        hwnd = int(win32gui.GetForegroundWindow() or 0)
        if hwnd:
            return hwnd
    except Exception:
        pass
    try:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def format_element_lines(nodes: Sequence[Any], limit: int = 60) -> list[str]:
    """Format compact `#idx role "name" @x,y` summary lines (capped, actionable first)."""
    if limit <= 0 or not nodes:
        return []
    indexed = list(enumerate(nodes))
    ordered = sorted(indexed, key=lambda pair: (0 if _is_actionable(pair[1]) else 1, pair[0]))
    lines: list[str] = []
    for idx, node in ordered:
        if len(lines) >= limit:
            break
        if not _has_valid_box(node):
            continue
        pt = _extract_center(node)
        if pt is None:
            continue
        role = clean_label(getattr(node, "control_type", "") or "").lower() or "element"
        name = clean_label(getattr(node, "name", "") or "")[:_MAX_LABEL_CHARS].replace('"', '\\"')
        lines.append(f'#{idx} {role} "{name}" @{pt[0]},{pt[1]}')
    return lines


def get_foreground_elements(desktop: Any, limit: int = 60) -> ForegroundElements:
    """Capture UIA nodes for ONLY the active foreground window (zero screenshots)."""
    t0 = time.perf_counter()
    hwnd = _get_foreground_hwnd()
    if not hwnd or desktop is None or getattr(desktop, "tree", None) is None:
        return ForegroundElements(
            hwnd=hwnd,
            window_name="",
            is_browser=False,
            nodes=[],
            lines=[],
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    is_browser = False
    window_name = ""
    try:
        from windows_mcp.uia import ControlFromHandle

        ctrl = ControlFromHandle(hwnd)
        if ctrl is not None:
            window_name = clean_label(getattr(ctrl, "Name", "") or "")
            is_browser = bool(desktop.is_window_browser(ctrl))
    except Exception:
        is_browser = False

    tree = desktop.tree
    # Reset tree capture state so consecutive foreground calls don't inherit an exhausted budget.
    if hasattr(tree, "element_budget") and tree.element_budget is not None:
        if hasattr(tree.element_budget, "count"):
            tree.element_budget.count = 0
        if hasattr(tree.element_budget, "truncated"):
            tree.element_budget.truncated = False
    for attr, val in (("dom", None), ("dom_bounding_box", None), ("dom_is_ia2", False)):
        if hasattr(tree, attr):
            setattr(tree, attr, val)
    if hasattr(desktop, "get_screen_box") and hasattr(tree, "screen_box"):
        try:
            tree.screen_box = desktop.get_screen_box()
        except Exception:
            pass

    interactive_nodes, _scroll, _info, win_sem_node = tree.get_nodes(
        hwnd,
        is_browser=is_browser,
        wait_time=0,
        use_dom=False,
    )
    raw_nodes = list(interactive_nodes or [])
    nodes = [n for n in raw_nodes if _is_actionable(n)] + [n for n in raw_nodes if not _is_actionable(n)]
    if not window_name:
        window_name = clean_label(
            getattr(win_sem_node, "name", "") or (getattr(nodes[0], "window_name", "") if nodes else "")
        )
    lines = format_element_lines(nodes, limit=limit)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return ForegroundElements(
        hwnd=hwnd,
        window_name=window_name,
        is_browser=is_browser,
        nodes=nodes,
        lines=lines,
        elapsed_ms=elapsed_ms,
    )


def _score_text(query_norm: str, candidate_norm: str) -> float:
    if not query_norm or not candidate_norm:
        return 0.0
    if candidate_norm == query_norm:
        return 1.0
    if candidate_norm.startswith(query_norm):
        return 0.92
    cand_tokens = candidate_norm.split()
    query_tokens = query_norm.split()
    if any(tok.startswith(query_norm) for tok in cand_tokens):
        return 0.86
    if query_tokens and all(any(ct.startswith(qt) for ct in cand_tokens) for qt in query_tokens):
        return 0.86
    if query_norm in candidate_norm:
        return 0.78
    whole_ratio = difflib.SequenceMatcher(None, query_norm, candidate_norm).ratio()
    tok_ratio = max((difflib.SequenceMatcher(None, query_norm, tok).ratio() for tok in cand_tokens), default=0.0) * 0.95
    return max(whole_ratio, tok_ratio) * 0.75


def score_node(
    node: Any,
    query: str,
    role: str | None = None,
    screen_box: Any = None,
) -> float:
    """Score a UIA node against query and optional role hint; reject empty/off-screen boxes."""
    q = clean_label(query).lower()
    if not q or not _has_valid_box(node):
        return 0.0
    pt = _extract_center(node)
    if pt is None:
        return 0.0
    left, top, right, bottom = _virtual_screen_bounds(screen_box)
    if pt[0] < left or pt[0] >= right or pt[1] < top or pt[1] >= bottom:
        return 0.0

    name_norm = clean_label(getattr(node, "name", "") or "").lower()
    best = _score_text(q, name_norm)

    meta = getattr(node, "metadata", None) or {}
    if isinstance(meta, dict):
        for key in _META_TEXT_KEYS:
            val = clean_label(meta.get(key) or "").lower()
            if val and val != "(empty)":
                best = max(best, _score_text(q, val) * 0.90)

    if best <= 0.0:
        return 0.0

    node_role = _normalize_role(getattr(node, "control_type", "") or "")
    if role:
        want_role = _normalize_role(role)
        role_matches = want_role == node_role or want_role in node_role or node_role in want_role
        best = min(1.0, best + 0.05) if role_matches else best * 0.50
    elif node_role == "word":
        best *= 0.95

    return round(best, 4)


def find_best_node(
    nodes: Sequence[Any],
    query: str,
    role: str | None = None,
    min_score: float = 0.55,
) -> tuple[Any | None, float, list[dict[str, Any]]]:
    """Return `(best_node_or_None, confidence, top_candidates)` for disambiguation."""
    scored: list[tuple[float, int, Any]] = []
    for idx, node in enumerate(nodes):
        s = score_node(node, query, role=role)
        if s > 0.0:
            scored.append((s, idx, node))
    scored.sort(key=lambda item: (-item[0], item[1]))

    candidates: list[dict[str, Any]] = []
    for s, idx, node in scored[:5]:
        pt = _extract_center(node)
        candidates.append(
            {
                "index": idx,
                "role": clean_label(getattr(node, "control_type", "") or "").lower() or "element",
                "name": clean_label(getattr(node, "name", "") or "")[:_MAX_LABEL_CHARS],
                "x": pt[0] if pt else 0,
                "y": pt[1] if pt else 0,
                "score": round(s, 3),
            }
        )

    if not scored:
        return None, 0.0, []
    best_score, _idx, best_node = scored[0]
    if best_score < min_score:
        return None, best_score, candidates
    return best_node, best_score, candidates


def wait_for_element(
    desktop: Any,
    query: str,
    role: str | None = None,
    timeout_s: float = 1.2,
    poll_s: float = 0.12,
    min_score: float = 0.55,
    stop_check: Callable[[], bool] | None = None,
) -> tuple[Any | None, float, list[dict[str, Any]]]:
    """Poll foreground UIA nodes until a match meets `min_score`, timeout, or `stop_check()`."""
    deadline = time.monotonic() + max(0.0, timeout_s)
    step_s = max(0.01, poll_s)
    best_conf = 0.0
    best_cands: list[dict[str, Any]] = []

    while True:
        if stop_check is not None and stop_check():
            raise RuntimeError("KillSwitch active")
        fg = get_foreground_elements(desktop)
        match, conf, cands = find_best_node(fg.nodes, query, role=role, min_score=min_score)
        if match is not None:
            return match, conf, cands
        if conf >= best_conf:
            best_conf, best_cands = conf, cands

        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            return None, best_conf, best_cands

        wait_until = time.monotonic() + min(step_s, remaining)
        while True:
            if stop_check is not None and stop_check():
                raise RuntimeError("KillSwitch active")
            slice_rem = wait_until - time.monotonic()
            if slice_rem <= 0.0:
                break
            time.sleep(min(0.05, slice_rem))
