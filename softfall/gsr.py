"""Local-first Generative Speech Reformulation (GSR) and app-aware dictation cleanup.

Runs a fast deterministic local pass (filler/stutter removal, inline self-corrections,
lexicon snapping, and app-kind formatting), with an optional BYOM model polish hook.
"""

from __future__ import annotations

import re

import intent
import lexicon

_TERMINAL_EXTRA = re.compile(
    r"wezterm|tmux|iterm2?|ghostty|kitty|alacritty|warp|konsole|ptyxis|foot|tabby|hyper|rio|cmux|xterm|urxvt|terminator",
    re.IGNORECASE,
)
_CODE_APP = re.compile(
    r"visual studio code|vs\s?code|^(?:code|vscodium|codium)(?:\s*-\s*insiders)?$|\bcursor\b|\bzed\b|windsurf|xcode|"
    r"pycharm|intellij|webstorm|clion|goland|rustrover|rubymine|phpstorm|datagrip|rider|android studio|jetbrains|"
    r"sublime\s*text|neovim|\bnvim\b|\bg?vim\b|macvim|emacs|\bhelix\b|\bkate\b|\blapce\b|\bnova\b|bbedit|eclipse|netbeans|spyder",
    re.IGNORECASE,
)
_CODE_TITLE = re.compile(
    r"github\.dev|vscode\.dev|codespaces|codesandbox|stackblitz|replit|jupyter|google colab",
    re.IGNORECASE,
)
_MAIL_EXTRA = re.compile(
    r"apple mail|spark|superhuman|\bhey\b|fastmail|canary mail|airmail|postbox|mailmate|mailspring|bluemail|proton\s*mail|edison mail",
    re.IGNORECASE,
)
_MAIL_TITLE = re.compile(
    r"\bgmail\b|\boutlook\b|proton\s*mail|fastmail|yahoo\s*mail|icloud\s*mail|roundcube|webmail|superhuman|\bmail\s*[-—–|]|inbox\s*\(",
    re.IGNORECASE,
)
_CHAT_APP = re.compile(
    rf"^(?:{intent.MESSAGES})$|messages|messenger|slack|discord|vesktop|telegram|signal|whatsapp|\bteams\b|\belement\b|"
    r"skype|zulip|wechat|mattermost|viber|threema|kakaotalk|rocket\.?chat|google chat|^line$",
    re.IGNORECASE,
)
_CHAT_TITLE = re.compile(
    r"\bslack\b|\bdiscord\b|whatsapp|telegram|messenger|google chat|microsoft teams|\bzulip\b|mattermost|\belement\b",
    re.IGNORECASE,
)

# Spoken hesitation fillers (never match inside hyphenated/dotted/slashed code tokens)
_LEADING_FILLER = re.compile(
    r"^(?:(?:u+h*m+|u+h+|e+r+m*|h+m+m*)\b(?:[,.;:…\s]+|\s*[-—–]\s*))+",
    re.IGNORECASE,
)
_MID_FILLER = re.compile(
    r"(?<!\S)(?:[,;—–-]\s*)?\b(?:u+h*m+|u+h+|e+r+m*|h+m+m*)\b(?:\s*[,…;—–-]+)?(?=\s|$)",
    re.IGNORECASE,
)
_COMMA_FILLER = re.compile(
    r",\s*\b(?:u+h*m+|u+h+|e+r+m*|h+m+m*)\b\s*,",
    re.IGNORECASE,
)
_STUTTER = re.compile(r"\b([A-Za-z][A-Za-z']{0,19})(?:,\s+|\s+)\1\b", re.IGNORECASE)
_VALID_DOUBLES = frozenset({
    "had", "that", "very", "really", "ha", "ho", "blah", "bye", "knock", "yada", "no",
})

# Unambiguous inline self-correction markers
_CORRECTION = re.compile(
    r"(?P<sep>(?:[,;—–-]\s*|\s+))"
    r"(?P<marker>"
    r"no[\s,]+wait|wait[\s,]+no|"
    r"actually[\s,]+make\s+that|"
    r"scratch\s+that|"
    r"sorry[\s,]+make\s+that|"
    r"sorry[\s,]+i\s+mean"
    r")"
    r"(?:[,;:\s—–-]+)",
    re.IGNORECASE,
)
_PUNCT_CORRECTION = re.compile(
    r"(?P<sep>[,;—–-]\s*)"
    r"(?P<marker>make\s+that|i\s+mean|or\s+rather|sorry\s*,)"
    r"(?:[,;:\s—–-]*)",
    re.IGNORECASE,
)

_ANCHOR_STOP = frozenset({
    "a", "an", "the", "my", "your", "his", "her", "our", "their", "this", "that",
    "in", "on", "at", "to", "for", "from", "with", "by", "of", "about", "until", "till",
    "into", "onto", "over", "under", "between", "after", "before", "around", "near",
    "meet", "meeting", "send", "email", "call", "text", "message", "write", "book",
    "schedule", "set", "make", "use", "try", "need", "want", "have", "get", "give",
    "tell", "ask", "buy", "order", "pay", "move", "put", "change", "update", "pick",
    "is", "are", "was", "were", "be", "been", "being", "will", "would", "should", "could",
    "let's", "lets", "we", "i", "you", "they", "he", "she", "it",
})

_CLAUSE_SUBJECTS = frozenset({
    "i", "i'm", "i'll", "i've", "i'd", "we", "we're", "we'll", "you", "you're", "they",
    "he", "she", "it", "let's", "please", "tell", "send", "don't", "do", "can", "could",
})

_DAYS = frozenset({
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "today", "tomorrow", "yesterday",
})
_DAY_PARTS = frozenset({"morning", "afternoon", "evening", "night"})
_AMPM = frozenset({"am", "pm", "a.m.", "p.m.", "o'clock"})

_CHAT_ABBREV = re.compile(
    r"\b(?:mr|mrs|ms|dr|prof|jr|sr|vs|etc|e\.g|i\.e|a\.m|p\.m|u\.s|inc|ltd|st)\.$",
    re.IGNORECASE,
)
_GREETING_LINE = re.compile(r"^(?:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening))\b.{0,40}[,!]\s*$", re.IGNORECASE)
_SIGNOFF_LINE = re.compile(r"^(?:best|thanks|thank\s+you|regards|kind\s+regards|best\s+regards|cheers|sincerely|warmly),?\s*$", re.IGNORECASE)
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([,.;:!?])")
_CODE_IDENT_START = re.compile(r"^(?:[a-z]+_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]*|--?[a-zA-Z]|/|\./|~/)")

_POLISH_REFUSAL = re.compile(
    r"(?=.*\b(?:sorry|can(?:no|'|’)t|unable|as an ai)\b).*\b(?:assist|help|comply|polish|rewrite|text|request)\b",
    re.IGNORECASE,
)


def app_kind(app: str, title: str = "") -> str:
    """Classify the active desktop context as 'code', 'terminal', 'mail', 'chat', or 'prose'."""
    app_str = (app or "").strip()
    title_str = (title or "").strip()

    if app_str and (intent.TERMINAL.search(app_str) or _TERMINAL_EXTRA.search(app_str)):
        return "terminal"
    if app_str and _CODE_APP.search(app_str):
        return "code"
    if app_str and (intent.MAIL.search(app_str) or _MAIL_EXTRA.search(app_str)):
        return "mail"
    if app_str and _CHAT_APP.search(app_str):
        return "chat"

    is_browser = bool(app_str and intent.BROWSER.search(app_str))
    if title_str and (is_browser or not app_str):
        if _CODE_TITLE.search(title_str):
            return "code"
        if _MAIL_TITLE.search(title_str):
            return "mail"
        if _CHAT_TITLE.search(title_str):
            return "chat"

    return "prose"


def _is_code_token(word: str) -> bool:
    return bool(_CODE_IDENT_START.match(word)) or ("_" in word) or ("/" in word) or ("." in word and not word.endswith("."))


def _capitalize_first(text: str, kind: str) -> str:
    if not text or kind in ("code", "terminal"):
        return text
    first_word = text.split(None, 1)[0]
    if _is_code_token(first_word) or any(ch.isupper() for ch in first_word[1:]):
        return text
    for i, ch in enumerate(text):
        if ch.isalpha():
            return text[:i] + ch.upper() + text[i + 1 :]
        if not ch.isspace():
            return text
    return text


def _strip_fillers_and_stutters(text: str, kind: str) -> str:
    had_cap = bool(text) and text.lstrip()[:1].isupper()

    # Remove fillers wrapped in commas cleanly: "I think, uh, we" -> "I think we"
    text = _COMMA_FILLER.sub(" ", text)

    # Remove leading hesitation fillers: "Um, let's meet" -> "Let's meet"
    stripped = _LEADING_FILLER.sub("", text)
    removed_leading = stripped != text
    text = stripped

    # Remove mid-sentence standalone fillers
    if kind not in ("code", "terminal"):
        text = _MID_FILLER.sub("", text)
    else:
        # In code/terminal, still drop unambiguous spoken fillers (um, uh, erm, hmm)
        text = re.sub(r"(?<!\S)(?:,\s*)?\b(?:u+h*m+|u+h+|e+r+m+|h+m+m*)\b(?:[,…]+)?(?=\s|$)", "", text, flags=re.IGNORECASE)

    # Remove immediate repeated stutter tokens ("I I want" -> "I want", "the, the file" -> "the file")
    def _dedup_stutter(match: re.Match[str]) -> str:
        word = match.group(1)
        if word.lower() in _VALID_DOUBLES:
            return match.group(0)
        return word

    for _ in range(4):
        updated = _STUTTER.sub(_dedup_stutter, text)
        if updated == text:
            break
        text = updated

    if kind == "code":
        text = re.sub(r"(?<=\S)[ \t]{2,}", " ", text)
    else:
        text = re.sub(r"[ \t]{2,}", " ", text)
        if kind != "terminal":
            text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
        text = text.strip()
    if removed_leading and had_cap:
        text = _capitalize_first(text, kind)
    return text


def _token_spans(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"[^\s,;—–-]+", text)]


def _drop_corrected_tail(before: str, after: str, marker: str) -> str:
    """Drop the superseded phrase at the end of `before` given replacement `after`."""
    b_toks = _token_spans(before)
    a_toks = _token_spans(after)
    if not b_toks or not a_toks:
        return before

    a_first = a_toks[0][2].rstrip(",.;:!?").lower()
    a_second = a_toks[1][2].rstrip(",.;:!?").lower() if len(a_toks) > 1 else ""

    # 1. Repeated leading anchor within last 5 tokens (e.g. "meet on Thursday" + "on Friday")
    for idx in range(len(b_toks) - 1, max(-1, len(b_toks) - 6), -1):
        bt = b_toks[idx][2].rstrip(",.;:!?").lower()
        if bt == a_first and (idx < len(b_toks) - 1 or bt in _ANCHOR_STOP):
            return before[: b_toks[idx][0]].rstrip(" ,;—–-")

    # 2. Full-clause restart for "scratch that" when replacement starts a new clause
    if "scratch" in marker.lower() and len(a_toks) >= 3 and a_first in _CLAUSE_SUBJECTS:
        # Keep any completed prior sentences ending with . ! ?
        m = re.search(r"[.!?]\s+[^.!?]*$", before)
        if m:
            return before[: m.start() + 1]
        return ""

    # 3. Slot replacement: decide whether to drop 1 or 2 trailing tokens without eating anchors
    drop = 1
    if len(b_toks) >= 2:
        last_tok = b_toks[-1][2].rstrip(",.;:!?")
        prev_tok = b_toks[-2][2].rstrip(",.;:!?")
        last_low, prev_low = last_tok.lower(), prev_tok.lower()

        if last_low in _AMPM and any(ch.isdigit() for ch in prev_low):
            drop = 2
        elif last_low in _DAY_PARTS and prev_low in _DAYS and (a_first in _DAYS or a_second in _DAY_PARTS):
            drop = 2
        elif prev_low in ("next", "this", "last") and last_low in _DAYS and a_first in ("next", "this", "last"):
            drop = 2
        elif (
            prev_tok[:1].isupper()
            and last_tok[:1].isupper()
            and prev_low not in _ANCHOR_STOP
            and len(a_toks) >= 2
            and a_toks[0][2][:1].isupper()
            and a_toks[1][2][:1].isupper()
        ):
            drop = 2

    cut_idx = max(0, len(b_toks) - drop)
    return before[: b_toks[cut_idx][0]].rstrip(" ,;—–-")


def _resolve_corrections(text: str, kind: str) -> str:
    """Resolve unambiguous inline spoken self-corrections."""
    for _ in range(5):
        match = _CORRECTION.search(text) or _PUNCT_CORRECTION.search(text)
        if not match:
            break
        before = text[: match.start()].rstrip()
        after = text[match.end() :].lstrip()
        if not before or not after:
            break
        marker = match.group("marker")
        had_cap = before[:1].isupper()
        kept = _drop_corrected_tail(before, after, marker)
        if kept:
            joiner = " " if not kept.endswith("\n") else ""
            text = f"{kept}{joiner}{after}"
        else:
            text = _capitalize_first(after, kind) if had_cap else after
    return text


def _format_by_kind(text: str, kind: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    if kind == "code":
        lines = [re.sub(r"(?<=\S)[ \t]{2,}", " ", line.rstrip()) for line in text.split("\n")]
        return "\n".join(lines).strip("\n")

    if kind == "terminal":
        lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in text.split("\n")]
        cleaned_lines = []
        for line in lines:
            # Strip trailing lone ASR period on commands without touching `git add .` or `cd ..`
            if line.endswith(".") and not line.endswith(("..", " .", "/.")):
                if len(line) >= 2 and (line[-2].isalnum() or line[-2] in "\"')}]"):
                    line = line[:-1]
            cleaned_lines.append(line)
        return "\n".join(cleaned_lines).strip()

    if kind == "mail":
        raw_lines = [re.sub(r"[ \t]{2,}", " ", _SPACE_BEFORE_PUNCT.sub(r"\1", line)).strip() for line in text.split("\n")]
        out_lines: list[str] = []
        for line in raw_lines:
            if not line:
                if out_lines and out_lines[-1] != "":
                    out_lines.append("")
                continue
            prev = out_lines[-1] if out_lines else ""
            if prev and _GREETING_LINE.match(prev):
                out_lines.append("")
            elif prev and _SIGNOFF_LINE.match(line) and not _SIGNOFF_LINE.match(prev):
                out_lines.append("")
            if not out_lines or out_lines[-1] == "":
                line = _capitalize_first(line, kind)
            out_lines.append(line)
        result = "\n".join(out_lines).strip()
        return re.sub(r"\n{3,}", "\n\n", result)

    # prose or chat
    lines = [re.sub(r"[ \t]{2,}", " ", _SPACE_BEFORE_PUNCT.sub(r"\1", line)).strip() for line in text.split("\n")]
    result = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

    if kind == "chat" and result and "\n" not in result:
        words = result.split()
        if (
            len(words) <= 12
            and result.endswith(".")
            and not result.endswith("...")
            and not _CHAT_ABBREV.search(result)
            and not re.search(r"[.!?]\s+\S", result[:-1])
        ):
            result = result[:-1]

    return result


def _bound_hints(hints: list[str] | None, max_terms: int = 32, max_chars: int = 240) -> str:
    if not hints:
        return ""
    out: list[str] = []
    seen: set[str] = set()
    total = 0
    for raw in hints:
        if not isinstance(raw, str):
            continue
        term = " ".join(raw.split()).strip()
        if not term:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        sep = 2 if out else 0
        if len(out) >= max_terms:
            break
        if total + sep + len(term) > max_chars:
            if not out:
                out.append(term[:max_chars])
            break
        out.append(term)
        total += sep + len(term)
    return ", ".join(out)


POLISH_SYSTEM = (
    "Clean dictated text for the target app. Keep the exact meaning, remove disfluencies, "
    "fix spelling and casing using the screen terms when relevant, and return only the cleaned text "
    "with no quotes or explanation."
)


def _polish_with_model(text: str, kind: str, hints: list[str] | None, model, alive=None) -> str:
    hint_line = _bound_hints(hints)
    parts = [
        POLISH_SYSTEM,
        f"App kind: {kind}",
    ]
    if hint_line:
        parts.append(f"Terms: {hint_line}")
    parts.append(f"Text: {text}")
    prompt = "\n".join(parts)
    check = alive if callable(alive) else (lambda: None)

    try:
        if hasattr(model, "ask") and callable(model.ask):
            raw = "\n".join(str(chunk) for chunk in model.ask(prompt, check)).strip()
        elif callable(model):
            raw = str(model(prompt) or "").strip()
        else:
            return text
    except Exception as err:
        if type(err).__name__ == "Stopped":
            raise
        return text

    if not raw:
        return text
    # Strip fenced markdown blocks if the model wrapped the reply
    if raw.startswith("```") and raw.endswith("```"):
        inner = raw.split("\n", 1)[-1]
        raw = inner.rsplit("```", 1)[0].strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'") and not (text[:1] == raw[0] and text[-1:] == raw[0]):
        raw = raw[1:-1].strip()
    if not raw or _POLISH_REFUSAL.search(raw):
        return text
    orig_words, new_words = len(text.split()), len(raw.split())
    if new_words > 2 * orig_words + 8 or orig_words > 2 * new_words + 8:
        return text
    return raw


def clean(text: str, kind: str = "prose", hints: list[str] | None = None, model=None, alive=None) -> str:
    """Clean dictated text locally (fillers, self-corrections, lexicon snap, app formatting) with optional BYOM polish."""
    if not isinstance(text, str) or not text.strip():
        return ""

    target_kind = kind if kind in ("code", "terminal", "mail", "chat", "prose") else "prose"
    out = _strip_fillers_and_stutters(text, target_kind)
    out = _resolve_corrections(out, target_kind)

    selected_hints: list[str] = []
    if hints:
        selected_hints = lexicon.select(out, list(hints))
        if selected_hints:
            out = lexicon.snap(out, selected_hints)

    out = _format_by_kind(out, target_kind)

    if model is not None and out:
        out = _polish_with_model(out, target_kind, selected_hints or hints, model, alive=alive)

    return out
