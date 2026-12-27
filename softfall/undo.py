"""Action-journal undo for Softfall.

Records reversible mutations (typing, window switches, scrolling) and marks
irreversible actions (sent messages, deletions, submissions) so "undo that"
reverses what Softfall did instead of blindly sending Ctrl/Cmd+Z.
"""

import re
import threading
import time
from collections import deque

from intent import MAC, TERMINAL, norm

MAX_ENTRIES = 50
MAX_BACKSPACE = 200

_FILLER = (
    r"^\s*(?:(?:hey|hi|ok|okay|please|wait|hold on|oops|actually|never ?mind|um+|uh+|so)\b[\s,.]*)*"
    r"(?:softfall\b[\s,.]*)?"
    r"(?:(?:please|can you|could you|would you)\b[\s,.]*)*"
)

_UNDO_EN = (
    r"undo(?:\s+(?:that|it|this|last|the\s+last(?:\s+(?:one|step|action|thing|change))?))?|"
    r"take\s+(?:that|it|this)\s+back|"
    r"revert(?:\s+(?:that|it|this|the\s+last(?:\s+(?:step|action|change))?))?|"
    r"scratch\s+that"
)

_UNDO_MULTI = (
    # Hebrew
    r"ת?בטל(?:י)?(?:\s+את\s+זה)?|תחזיר(?:י)?\s+אחורה|החזר\s+אחורה|"
    # Spanish
    r"deshacer(?:\s+eso)?|deshaz(?:\s+eso)?|vuelve\s+atrás|"
    # French
    r"annule(?:r|z)?(?:\s+(?:ça|cela))?|revenir\s+en\s+arrière|"
    # German
    r"rückgängig(?:\s+machen)?|mach\s+das\s+rückgängig|"
    # Portuguese
    r"desfazer(?:\s+isso)?|desfaça(?:\s+isso)?|"
    # Italian
    r"annulla(?:\s+(?:questo|quello))?|"
    # Dutch
    r"ongedaan\s+maken|maak\s+dat\s+ongedaan|"
    # Russian / Ukrainian
    r"отмени(?:ть)?(?:\s+это)?|скасу(?:й|вати)(?:\s+це)?|"
    # Polish
    r"cofnij(?:\s+to)?|"
    # Arabic
    r"تراجع(?:\s+عن\s+(?:هذا|ذلك))?|"
    # CJK
    r"撤销|撤回|元に戻す|取り消す|실행\s*취소|되돌려(?:줘)?"
)

UNDO_INTENT = re.compile(
    rf"{_FILLER}(?:{_UNDO_EN}|{_UNDO_MULTI})[\s.!?]*$",
    re.IGNORECASE,
)

PLAIN_UNDO = re.compile(
    rf"{_FILLER}undo(?:\s+(?:that|it|this))?[\s.!?]*$",
    re.IGNORECASE,
)

_NEGATED = re.compile(
    r"\b(?:don['’]?t|do\s+not|not|never|no\s+need\s+to)\s+(?:undo|revert|take)\b|אל\s+תבטל",
    re.IGNORECASE,
)

_SCROLL_INVERSE = {
    "down": "up",
    "up": "down",
    "to bottom": "to top",
    "bottom": "to top",
    "to top": "to bottom",
    "top": "to bottom",
}


def is_undo_intent(text):
    """True when spoken or typed words ask Softfall to undo its last action."""
    if not text or not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped or _NEGATED.search(stripped):
        return False
    return bool(UNDO_INTENT.fullmatch(stripped))


def is_plain_undo(text):
    """True for plain 'undo' / 'undo that' that may fall back to app Ctrl/Cmd+Z when the journal is empty."""
    if not text or not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped or _NEGATED.search(stripped):
        return False
    return bool(PLAIN_UNDO.fullmatch(stripped))


def _window_app(window):
    if isinstance(window, dict):
        return str(window.get("app") or "")
    return str(window or "")


def _is_terminal(window):
    app = _window_app(window)
    return bool(app and TERMINAL.search(app))


def _canonical_entry(entry_or_kind, **fields):
    if isinstance(entry_or_kind, dict):
        data = {**entry_or_kind, **fields}
        kind = data.get("kind", "")
    else:
        kind = str(entry_or_kind or "")
        data = dict(fields)
    if kind == "switch_window":
        kind = "window"
    elif kind == "non_reversible":
        kind = "irreversible"
    data["kind"] = kind
    data.setdefault("at", time.monotonic())
    if kind == "type":
        text = str(data.get("text") or "")
        data["text"] = text
        data.setdefault("length", len(text))
        data.setdefault("window", None)
        data.setdefault("node", None)
    elif kind == "window":
        data.setdefault("prior_app", "")
        data.setdefault("prior_title", "")
    elif kind == "scroll":
        data.setdefault("direction", "down")
        data.setdefault("amount", 0.5)
    elif kind == "irreversible":
        data.setdefault("what", "that action")
    return data


def text_unchanged(entry, current):
    """Compare the complete field against the intended edit, including its caret."""
    before = (entry.get("node") or {}).get("text") or {}
    after = current.get("text") or {}
    if before.get("truncated") or after.get("truncated") or after.get("selections"):
        return False
    old, new = before.get("content"), after.get("content")
    if not isinstance(old, str) or not isinstance(new, str):
        return False
    typed = entry["text"].replace("\r\n", "\n").replace("\r", "\n")
    if entry.get("replace"):
        return entry.get("previous_text") == old and new == typed
    if before.get("selections"):
        return False
    offset = before.get("caret_offset", 0 if not old else None)
    if not isinstance(offset, int) or offset < 0:
        return False
    # Accessibility on the Mac counts UTF-16 units. AT-SPI counts characters.
    if MAC:
        raw = old.encode("utf-16-le")
        if offset * 2 > len(raw):
            return False
        try:
            prefix = raw[:offset * 2].decode("utf-16-le")
        except UnicodeDecodeError:
            return False
        end = offset + len(typed.encode("utf-16-le")) // 2
    else:
        if offset > len(old):
            return False
        prefix, end = old[:offset], offset + len(typed)
    if _is_terminal(entry.get("window")) and (prefix != old or after.get("caret_offset") != end):
        return False
    return new == prefix + typed + old[len(prefix):] and after.get("caret_offset", end) == end


class UndoJournal:
    """Bounded in-memory stack of Softfall actions that can be undone (or reported as irreversible)."""

    def __init__(self, maxlen=MAX_ENTRIES):
        self._entries = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(self, entry_or_kind, **fields):
        """Record an action entry (dict or kind + keyword fields)."""
        entry = _canonical_entry(entry_or_kind, **fields)
        with self._lock:
            self._entries.append(entry)
        return entry

    def record_type(self, window, text, node=None, replace=False, previous_text=None):
        return self.record(
            "type",
            window=window,
            text=text,
            length=len(text or ""),
            node=node,
            replace=bool(replace),
            previous_text=previous_text,
        )

    def record_window(self, prior_app, prior_title, prior_id=None):
        return self.record(
            "window",
            prior_app=prior_app or "",
            prior_title=prior_title or "",
            prior_id=prior_id,
        )

    def record_scroll(self, direction, amount=0.5, window=None, node=None):
        return self.record(
            "scroll",
            direction=direction,
            amount=amount,
            window=window,
            node=node,
        )

    def record_irreversible(self, what, reason="", window=None):
        return self.record(
            "irreversible",
            what=what or "that action",
            reason=reason,
            window=window,
        )

    def can_undo(self):
        with self._lock:
            return bool(self._entries)

    def peek(self):
        with self._lock:
            return dict(self._entries[-1]) if self._entries else None

    def pop_undo(self):
        with self._lock:
            return self._entries.pop() if self._entries else None

    def clear(self):
        with self._lock:
            self._entries.clear()

    def __len__(self):
        with self._lock:
            return len(self._entries)

    @staticmethod
    def inverse_steps(entry):
        """Return safe steps to reverse entry, or a warning say-step when irreversible."""
        if not entry or not isinstance(entry, dict):
            return []
        kind = entry.get("kind")
        if kind == "type":
            window = entry.get("window")
            node = entry.get("node")
            if entry.get("replace") and entry.get("previous_text") is not None:
                return [{
                    "do": "type",
                    "text": str(entry["previous_text"]),
                    "replace": True,
                    "window": window,
                    "node": node,
                }]
            text = str(entry.get("text") or "")
            length = int(entry.get("length", len(text)))
            if length <= 0:
                return []
            if _is_terminal(window):
                if length > MAX_BACKSPACE:
                    return [{
                        "do": "say",
                        "warning": True,
                        "text": "That terminal text is too long to erase safely.",
                    }]
                return [{
                    "do": "backspace",
                    "count": length,
                    "window": window,
                    "node": node,
                }]
            return [{
                "do": "key",
                "keys": "cmd+z" if MAC else "ctrl+z",
                "window": window,
                "text": text,
                "length": length,
                "node": node,
            }]
        if kind == "window":
            prior_title = str(entry.get("prior_title") or "").strip()
            prior_app = str(entry.get("prior_app") or "").strip()
            prior_id = entry.get("prior_id")
            if prior_title or prior_id is not None:
                step = {"do": "window", "title": prior_title, "app": prior_app}
                if prior_id is not None:
                    step["window_id"] = prior_id
                return [step]
            if prior_app:
                return [{"do": "open", "app": prior_app}]
            return [{"do": "say", "warning": True, "text": "I can't return to the previous window."}]
        if kind == "scroll":
            direction = norm(str(entry.get("direction") or ""))
            way = _SCROLL_INVERSE.get(direction)
            if not way:
                return [{"do": "say", "warning": True, "text": "I can't reverse that scroll."}]
            return [{
                "do": "scroll",
                "way": way,
                "amount": entry.get("amount", 0.5),
                "window": entry.get("window"),
                "node": entry.get("node"),
            }]
        if kind == "irreversible":
            what = str(entry.get("what") or "that action").strip()
            reason = str(entry.get("reason") or "").strip()
            msg = f"I can't undo {what}. {reason}" if reason else f"I can't undo {what}. It cannot be undone."
            return [{"do": "say", "warning": True, "irreversible": True, "text": msg}]
        return [{"do": "say", "warning": True, "text": "I can't undo that action."}]


def window_matches(expected, current):
    """True if expected window metadata still matches the currently focused window and tab/page."""
    if not expected:
        return True
    if not current:
        return False
    if isinstance(expected, dict):
        if expected.get("id") is not None and current.get("id") is not None:
            if expected["id"] != current["id"]:
                return False
            if expected.get("title") and current.get("title"):
                return norm(expected["title"]) == norm(current["title"])
            return True
        if expected.get("app") and current.get("app"):
            if norm(expected["app"]) != norm(current["app"]):
                return False
            if expected.get("title") and current.get("title"):
                return norm(expected["title"]) == norm(current["title"])
            return True
        return True
    return norm(str(expected)) in (norm(str(current.get("title") or "")), norm(str(current.get("app") or "")))
