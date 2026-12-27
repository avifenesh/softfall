"""Local screen-context vocabulary extraction, acoustic retrieval, and conservative snapping.

Everything here stays on this machine. Candidates are harvested from visible controls,
window titles, and an optional user glossary, then filtered down to the small set that
actually sounds like what was spoken.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import settings

# Never harvest text from password or PIN controls.
_SECRET = re.compile(
    r"\bpass(?:word|phrase|code|wort)(?![a-z])|\bpin\b|\bcontraseñ|\bmot de passe|\bsenha\b|\bпарол|סיסמ|密码|パスワード",
    re.IGNORECASE,
)

_UI_ROLES = frozenset({
    "button", "push button", "toggle button", "check box", "link", "menu item",
    "radio button", "check menu item", "radio menu item", "page tab", "tab",
    "list item", "tree item", "combo box", "menu", "switch", "menu button",
    "table cell", "heading",
})

_STOPWORDS = frozenset({
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and",
    "any", "are", "as", "at", "be", "because", "been", "before", "being", "below",
    "between", "both", "but", "by", "can", "could", "did", "do", "does", "doing",
    "done", "down", "during", "each", "few", "for", "from", "further", "get",
    "got", "had", "has", "have", "having", "he", "her", "here", "hers", "herself",
    "him", "himself", "his", "how", "i", "if", "in", "into", "is", "it", "its",
    "itself", "just", "let", "like", "make", "may", "me", "more", "most", "much",
    "must", "my", "myself", "new", "no", "nor", "not", "now", "of", "off", "ok",
    "okay", "on", "once", "one", "only", "or", "other", "our", "ours", "out",
    "over", "own", "please", "put", "same", "say", "see", "she", "should", "so",
    "some", "still", "such", "take", "than", "that", "the", "their", "theirs",
    "them", "themselves", "then", "there", "these", "they", "this", "those",
    "through", "to", "too", "under", "until", "up", "us", "use", "very", "want",
    "was", "way", "we", "well", "were", "what", "when", "where", "which", "while",
    "who", "whom", "why", "will", "with", "would", "yes", "yet", "you", "your",
    "yours", "yourself", "today", "tomorrow", "yesterday", "morning", "evening",
    "night", "good", "bad", "nice", "great", "quick", "slow", "fast", "big",
    "small", "old", "long", "short", "high", "low", "right", "left", "next",
    "last", "first", "second", "third", "time", "day", "week", "month", "year",
    "work", "home", "back", "come", "go", "going", "went", "need", "know",
    "think", "look", "give", "find", "tell", "ask", "try", "leave", "call",
    "keep", "help", "show", "turn", "start", "stop", "open", "close", "move",
    "live", "feel", "seem", "talk", "read", "write", "send", "click", "type",
    "check", "run", "set", "add", "edit", "view", "file", "window", "save",
    "cancel", "delete", "remove", "copy", "paste", "cut", "undo", "redo",
    "weather", "coffee", "water", "food", "meeting", "lunch", "dinner", "brown",
    "fox", "jumps", "lazy", "dog", "hello", "world", "thanks", "thank", "sorry",
})

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_FILE_RE = re.compile(
    r"\b[A-Za-z0-9_][A-Za-z0-9_.-]{0,48}\.(?:py|js|ts|tsx|jsx|rs|go|c|cc|cpp|h|hpp|"
    r"swift|java|kt|rb|php|sh|zsh|bash|toml|yaml|yml|json|jsonl|md|txt|html|css|"
    r"scss|sql|csv|parquet|onnx|pdf|png|jpg|jpeg|svg|env|lock|cfg|ini|xml|db|sqlite)\b",
    re.IGNORECASE,
)
_SNAKE_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b")
_KEBAB_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+\b")
_CAMEL_RE = re.compile(
    r"\b(?:[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*|[A-Z]{2,}[a-z]+[A-Za-z0-9]*)\b"
)
_ACRONYM_RE = re.compile(r"\b[A-Z]{2,8}[0-9]{0,2}\b")
_PROPER_RE = re.compile(r"\b[A-Z][a-z]{1,30}(?:\s+[A-Z][a-z]{1,30}){0,2}\b")
_TITLE_SPLIT_RE = re.compile(r"\s+(?:[-—–|·•]|::)\s+")
_SHORTCUT_TAIL_RE = re.compile(r"\s*\((?:Ctrl|Cmd|Alt|Shift|Meta|Super)[+\-][^\)]{1,20}\)\s*$", re.IGNORECASE)
_TOKEN_SPAN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
_BOUNDARY_GAP_RE = re.compile(r"^[ \t\-]+$")
_CAMEL_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|[0-9]+|[^\x00-\x7f]+")


def load_user_words(path: str | Path | None = None) -> list[str]:
    """Read custom vocabulary terms from ~/.local/share/softfall/words.txt (or path).

    Ignores blank lines and full-line `#` comments. Deduplicates case-insensitively.
    """
    target = Path(path).expanduser() if path is not None else settings.home / "words.txt"
    try:
        if not target.is_file():
            return []
        raw = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for line in raw.splitlines():
        word = line.strip()
        if not word or word.startswith("#"):
            continue
        key = word.casefold()
        if key not in seen:
            seen.add(key)
            out.append(word)
    return out


def _has_rich_casing(term: str) -> bool:
    return any(c.isupper() for c in term) or any(c in term for c in "_@./-")


def _valid_term(term: str, *, allow_short: bool = False) -> bool:
    term = term.strip()
    if not term or len(term) > 64:
        return False
    if not allow_short and len(term) < 2:
        return False
    return any(ch.isalpha() for ch in term)


class _Collector:
    """Case-insensitive deduplicating collector that prefers richer casing and pinned words."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[str, bool]] = {}

    def add(self, term: str, *, pinned: bool = False, allow_short: bool = False) -> None:
        clean = " ".join(term.split()).strip()
        if not _valid_term(clean, allow_short=allow_short):
            return
        key = clean.casefold()
        existing = self._items.get(key)
        if existing is None:
            self._items[key] = (clean, pinned)
            return
        prev_term, prev_pinned = existing
        if prev_pinned:
            return
        if pinned or (_has_rich_casing(clean) and not _has_rich_casing(prev_term)):
            self._items[key] = (clean, pinned)

    def values(self) -> list[str]:
        return [term for term, _ in self._items.values()]


def _extract_tokens(text: str, out: _Collector) -> None:
    if not text:
        return
    if len(text) > 4000:
        text = text[:4000]
    for match in _EMAIL_RE.finditer(text):
        out.add(match.group(0))
    for match in _FILE_RE.finditer(text):
        out.add(match.group(0))
    for match in _SNAKE_RE.finditer(text):
        out.add(match.group(0))
    for match in _KEBAB_RE.finditer(text):
        token = match.group(0)
        if len(token) <= 48:
            out.add(token)
    for match in _CAMEL_RE.finditer(text):
        out.add(match.group(0))
    for match in _ACRONYM_RE.finditer(text):
        token = match.group(0)
        if token.lower() not in _STOPWORDS:
            out.add(token)
    for match in _PROPER_RE.finditer(text):
        phrase = match.group(0)
        parts = phrase.split()
        if len(parts) > 1:
            non_stop = [p for p in parts if p.lower() not in _STOPWORDS]
            if non_stop:
                if parts[0].lower() not in _STOPWORDS:
                    out.add(phrase)
                for p in non_stop:
                    out.add(p)
        else:
            if phrase.lower() not in _STOPWORDS:
                out.add(phrase)


def _extract_window(win: dict | None, out: _Collector) -> None:
    if not isinstance(win, dict):
        return
    app = win.get("app")
    if isinstance(app, str):
        app_clean = " ".join(app.split()).strip()
        if app_clean and len(app_clean) <= 48 and app_clean.lower() not in _STOPWORDS:
            out.add(app_clean)
        _extract_tokens(app_clean, out)
    title = win.get("title")
    if isinstance(title, str) and title.strip():
        for seg in _TITLE_SPLIT_RE.split(title):
            seg_clean = " ".join(seg.split()).strip()
            words = seg_clean.split()
            if 1 <= len(words) <= 4 and len(seg_clean) <= 48:
                if not (len(words) == 1 and words[0].lower() in _STOPWORDS):
                    out.add(seg_clean)
        _extract_tokens(title, out)


def extract(look, desk: dict | None = None, user_words: list[str] | None = None) -> list[str]:
    """Extract deduplicated vocabulary candidates from user_words, desk, and look.nodes."""
    out = _Collector()

    if user_words:
        for word in user_words:
            if isinstance(word, str):
                out.add(word, pinned=True, allow_short=True)

    if isinstance(desk, dict):
        focus = desk.get("focus")
        if isinstance(focus, dict):
            _extract_window(focus, out)
        if "title" in desk or "app" in desk:
            _extract_window(desk, out)
        windows = desk.get("windows")
        if isinstance(windows, (list, tuple)):
            for win in windows:
                _extract_window(win, out)

    if look is not None:
        win = getattr(look, "win", None)
        if isinstance(win, dict):
            _extract_window(win, out)
        nodes = getattr(look, "nodes", None) or ()
        for node in nodes:
            if not isinstance(node, dict):
                continue
            role = str(node.get("role") or "").lower()
            name = node.get("name")
            name_str = name if isinstance(name, str) else ""
            if "password" in role or _SECRET.search(name_str):
                continue
            if name_str.strip():
                cleaned = _SHORTCUT_TAIL_RE.sub("", " ".join(name_str.split())).strip()
                words = cleaned.split()
                if cleaned and (role in _UI_ROLES or len(words) <= 4) and 1 <= len(words) <= 4 and len(cleaned) <= 48:
                    if not (len(words) == 1 and words[0].lower() in _STOPWORDS):
                        out.add(cleaned)
                _extract_tokens(cleaned, out)
            text_obj = node.get("text")
            if isinstance(text_obj, dict):
                content = text_obj.get("content")
            elif isinstance(text_obj, str):
                content = text_obj
            else:
                content = ""
            if isinstance(content, str) and content.strip():
                _extract_tokens(content, out)

    return out.values()


def _fold(text: str) -> str:
    normed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normed if not unicodedata.combining(ch)).lower()


def _collapse_doubles(s: str) -> str:
    if len(s) < 2:
        return s
    out = [s[0]]
    for ch in s[1:]:
        if ch != out[-1]:
            out.append(ch)
    return "".join(out)


def _phonetic(compact: str) -> str:
    """Metaphone-style phonetic skeleton preserving consonant structure and initial vowel."""
    s = _fold(compact)
    s = re.sub(r"[^a-z0-9\u0080-\uffff]", "", s)
    if not s:
        return ""
    if any(ord(ch) > 127 for ch in s):
        return _collapse_doubles(s)
    s = _collapse_doubles(s)
    if s.startswith(("kn", "gn", "pn")):
        s = s[1:]
    elif s.startswith("wr"):
        s = s[1:]
    elif s.startswith("ps"):
        s = s[1:]
    elif s.startswith("wh"):
        s = "w" + s[2:]
    elif s.startswith("x"):
        s = "z" + s[1:]

    out: list[str] = []
    i = 0
    n = len(s)
    vowels = "aeiou"
    while i < n:
        ch = s[i]
        nxt = s[i + 1] if i + 1 < n else ""
        nxt2 = s[i + 2] if i + 2 < n else ""
        prev = s[i - 1] if i > 0 else ""

        if i == 0 and ch in vowels:
            out.append("A")
            i += 1
            continue
        if ch == "y":
            if i == 0:
                out.append("y")
            i += 1
            continue
        if ch in vowels:
            i += 1
            continue
        if ch == "s" and nxt == "c" and nxt2 == "h":
            out.append("sk")
            i += 3
            continue
        if ch == "t" and nxt == "c" and nxt2 == "h":
            out.append("x")
            i += 3
            continue
        if ch in ("t", "s") and s[i : i + 4] in ("tion", "sion"):
            out.append("xn")
            i += 4
            continue
        if ch == "c" and nxt == "h":
            out.append("x")
            i += 2
            continue
        if ch == "s" and nxt == "h":
            out.append("x")
            i += 2
            continue
        if ch == "p" and nxt == "h":
            out.append("f")
            i += 2
            continue
        if ch == "t" and nxt == "h":
            out.append("0")
            i += 2
            continue
        if ch == "c" and nxt == "k":
            out.append("k")
            i += 2
            continue
        if ch == "q" and nxt == "u":
            out.append("kw")
            i += 2
            continue
        if ch == "d" and nxt == "g" and nxt2 in "eiy":
            out.append("j")
            i += 2
            continue
        if ch == "g" and nxt == "h":
            if prev in vowels and (i + 2 == n or nxt2 not in vowels):
                i += 2
                continue
            out.append("g")
            i += 2
            continue
        if ch == "c":
            out.append("s" if nxt in "eiy" else "k")
            i += 1
            continue
        if ch == "q":
            out.append("k")
            i += 1
            continue
        if ch == "x":
            out.append("ks")
            i += 1
            continue
        if ch == "z":
            out.append("s")
            i += 1
            continue
        out.append(ch)
        i += 1

    return _collapse_doubles("".join(out))


def _vowel_norm(compact: str) -> str:
    """Normalize common English/ASR vowel spellings while keeping vowel slots intact."""
    s = _fold(compact)
    s = re.sub(r"[^a-z0-9\u0080-\uffff]", "", s)
    if not s:
        return ""
    if any(ord(ch) > 127 for ch in s):
        return _collapse_doubles(s)
    s = _collapse_doubles(s)
    for old, new in (
        ("ph", "f"),
        ("ck", "k"),
        ("qu", "kw"),
        ("ie", "i"),
        ("ei", "i"),
        ("ea", "i"),
        ("ee", "i"),
        ("ou", "u"),
        ("oo", "u"),
        ("ew", "u"),
        ("ai", "a"),
        ("ay", "a"),
        ("y", "i"),
    ):
        s = s.replace(old, new)
    s = _collapse_doubles(s)
    if len(s) > 3 and s.endswith("e") and s[-2] not in "aeiou":
        s = s[:-1]
    return s


def _edit_distance(a: str, b: str, max_dist: int | None = None) -> int:
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if max_dist is not None and abs(la - lb) > max_dist:
        return max_dist + 1
    if la == 0:
        return lb
    if lb == 0:
        return la
    if la < lb:
        a, b = b, a
        la, lb = lb, la
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * lb
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr[j] = val
            if val < row_min:
                row_min = val
        if max_dist is not None and row_min > max_dist:
            return max_dist + 1
        prev = curr
    return prev[lb]


def _spoken_forms(term: str) -> list[tuple[str, str]]:
    """Return deduplicated (space_form, compact_form) representations of a candidate."""
    forms: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def push(words: list[str]) -> None:
        cleaned = [_fold(w) for w in words if w and any(c.isalnum() for c in w)]
        cleaned = [re.sub(r"[^\w]", "", w) for w in cleaned]
        cleaned = [w for w in cleaned if w]
        if not cleaned:
            return
        sp = " ".join(cleaned)
        cp = "".join(cleaned)
        pair = (sp, cp)
        if pair not in seen:
            seen.add(pair)
            forms.append(pair)

    # 1. Plain word split (preserving tokens as written, splitting on separators)
    plain_words = re.findall(r"[^\W_]+", term, re.UNICODE)
    push(plain_words)

    # 2. Identifier camelCase / snake_case split
    split_words: list[str] = []
    for chunk in re.split(r"[\s_/\-]+", term):
        if not chunk:
            continue
        if "@" in chunk or "." in chunk:
            sub = re.split(r"([@.])", chunk)
            for part in sub:
                if part == "@":
                    split_words.append("at")
                elif part == ".":
                    split_words.append("dot")
                elif part:
                    split_words.extend(_CAMEL_SPLIT_RE.findall(part) or [part])
        else:
            split_words.extend(_CAMEL_SPLIT_RE.findall(chunk) or [chunk])
    push(split_words)

    # 3. Email/filename form without spoken "dot" (e.g. "settings toml")
    if "." in term or "@" in term:
        no_dot = [w for w in split_words if w != "dot"]
        push(no_dot)

    return forms


def _transcript_spans(transcript: str, max_words: int = 5) -> list[dict]:
    matches = list(_TOKEN_SPAN_RE.finditer(transcript))
    spans: list[dict] = []
    n = len(matches)
    for i in range(n):
        words: list[str] = []
        start = matches[i].start()
        for j in range(i, min(n, i + max_words)):
            if j > i:
                gap = transcript[matches[j - 1].end() : matches[j].start()]
                if not _BOUNDARY_GAP_RE.match(gap):
                    break
            raw_tok = matches[j].group(0)
            tok = re.sub(r"['’]", "", _fold(raw_tok))
            if not tok:
                break
            words.append(tok)
            end = matches[j].end()
            space = " ".join(words)
            compact = "".join(words)
            spans.append({
                "start": start,
                "end": end,
                "n_words": len(words),
                "space": space,
                "compact": compact,
                "phon": _phonetic(compact),
                "vnorm": _vowel_norm(compact),
                "stop": len(words) == 1 and tok in _STOPWORDS,
            })
    return spans


def _score_pair(
    cand_space: str,
    cand_compact: str,
    cand_phon: str,
    cand_vnorm: str,
    span: dict,
    *,
    allow_near_phonetic: bool,
) -> float:
    """Return acoustic match score in [0.0, 1.0], or 0.0 when not plausibly matched."""
    # Exact normalized match (space-separated or compound-joined)
    if span["space"] == cand_space or span["compact"] == cand_compact:
        if span["stop"] and len(cand_compact) < 2:
            return 0.0
        return 1.0

    # Never fuzzy-match a single common stopword or very short strings
    if span["stop"]:
        return 0.0
    lc, ls = len(cand_compact), len(span["compact"])
    if lc < 3 or ls < 3:
        return 0.0
    if max(lc, ls) > 0 and min(lc, ls) / max(lc, ls) < 0.62:
        return 0.0

    # Exact phonetic skeleton match (e.g. "pie test" -> "pytest", "donna" -> "Dana", "claud" -> "Claude")
    if cand_phon and cand_phon == span["phon"]:
        max_v = max(len(cand_vnorm), len(span["vnorm"]))
        v_dist = _edit_distance(cand_vnorm, span["vnorm"], max_dist=2)
        v_sim = 1.0 - (v_dist / max_v) if max_v else 0.0
        max_r = max(lc, ls)
        r_dist = _edit_distance(cand_compact, span["compact"], max_dist=max(2, max_r // 3))
        r_sim = 1.0 - (r_dist / max_r) if max_r else 0.0
        if v_dist == 0 and r_sim >= 0.65:
            return 0.90 + 0.09 * r_sim
        if v_dist <= 1 and v_sim >= 0.75 and r_sim >= 0.60 and abs(lc - ls) <= 2:
            return 0.78 + 0.10 * v_sim + 0.10 * r_sim
        return 0.0

    # Near-phonetic match (1-consonant slip on longer words, used for retrieval only, not snap)
    if allow_near_phonetic and lc >= 5 and ls >= 5 and len(cand_phon) >= 3 and len(span["phon"]) >= 3:
        if cand_phon[0] != span["phon"][0]:
            return 0.0
        p_dist = _edit_distance(cand_phon, span["phon"], max_dist=1)
        if p_dist <= 1:
            p_sim = 1.0 - p_dist / max(len(cand_phon), len(span["phon"]))
            max_r = max(lc, ls)
            r_dist = _edit_distance(cand_compact, span["compact"], max_dist=2)
            r_sim = 1.0 - r_dist / max_r
            if p_sim >= 0.80 and r_sim >= 0.80:
                return 0.45 * p_sim + 0.45 * r_sim

    return 0.0


def select(transcript: str, candidates: list[str], limit: int = 32) -> list[str]:
    """Select up to `limit` acoustically plausible candidates for `transcript`."""
    if not transcript or not candidates or limit <= 0:
        return []
    spans = _transcript_spans(transcript)
    if not spans:
        return []

    exact_space: set[str] = set()
    exact_compact: set[str] = set()
    by_phon: dict[str, list[dict]] = {}
    by_first: dict[str, list[dict]] = {}

    for sp in spans:
        exact_space.add(sp["space"])
        exact_compact.add(sp["compact"])
        ph = sp["phon"]
        if ph:
            by_phon.setdefault(ph, []).append(sp)
            if not sp["stop"] and len(sp["compact"]) >= 5 and len(ph) >= 3:
                by_first.setdefault(ph[0], []).append(sp)

    scored: list[tuple[float, int, int, str]] = []
    seen: set[str] = set()

    for idx, cand in enumerate(candidates):
        if not isinstance(cand, str):
            continue
        clean = " ".join(cand.split()).strip()
        if not clean:
            continue
        key = clean.casefold()
        if key in seen:
            continue
        seen.add(key)

        forms = _spoken_forms(clean)
        if not forms:
            continue

        # Skip pure lowercase single stopwords from retrieval unless multi-word/rich
        is_plain_stop = len(clean.split()) == 1 and clean.islower() and clean in _STOPWORDS and not _has_rich_casing(clean)
        if is_plain_stop:
            continue

        best = 0.0
        for cand_space, cand_compact in forms:
            if cand_space in exact_space or cand_compact in exact_compact:
                best = 1.0
                break
            cand_phon = _phonetic(cand_compact)
            if not cand_phon:
                continue
            cand_vnorm = _vowel_norm(cand_compact)

            for sp in by_phon.get(cand_phon, ()):
                sc = _score_pair(cand_space, cand_compact, cand_phon, cand_vnorm, sp, allow_near_phonetic=False)
                if sc > best:
                    best = sc

            if best < 0.90 and len(cand_compact) >= 5 and len(cand_phon) >= 3:
                for sp in by_first.get(cand_phon[0], ()):
                    if sp["phon"] == cand_phon:
                        continue
                    sc = _score_pair(cand_space, cand_compact, cand_phon, cand_vnorm, sp, allow_near_phonetic=True)
                    if sc > best:
                        best = sc

        if best > 0.0:
            scored.append((best, len(clean), -idx, clean))

    scored.sort(key=lambda item: (-item[0], -item[1], -item[2]))
    return [item[3] for item in scored[:limit]]


def _at_sentence_start(text: str, pos: int) -> bool:
    before = text[:pos].rstrip()
    return not before or before[-1] in ".!?\n"


def snap(transcript: str, matched: list[str]) -> str:
    """Conservatively replace spans in `transcript` that exactly match a candidate by case/form or phonetics."""
    if not transcript or not matched:
        return transcript

    spans = _transcript_spans(transcript)
    if not spans:
        return transcript

    # Precompute candidate metadata
    cand_info: list[tuple[str, list[tuple[str, str, str, str]]]] = []
    seen: set[str] = set()
    for raw in matched:
        if not isinstance(raw, str):
            continue
        cand = " ".join(raw.split()).strip()
        if not cand or cand.casefold() in seen:
            continue
        seen.add(cand.casefold())
        forms = _spoken_forms(cand)
        if not forms:
            continue
        form_data = [(sp, cp, _phonetic(cp), _vowel_norm(cp)) for sp, cp in forms]
        cand_info.append((cand, form_data))

    if not cand_info:
        return transcript

    # Score candidate replacements; prefer longer spans, then higher score
    replacements: list[tuple[int, float, int, int, str]] = []
    for sp in spans:
        span_text = transcript[sp["start"] : sp["end"]]
        best_score = 0.0
        best_cand = ""
        for cand, form_data in cand_info:
            for cand_space, cand_compact, cand_phon, cand_vnorm in form_data:
                sc = _score_pair(cand_space, cand_compact, cand_phon, cand_vnorm, sp, allow_near_phonetic=False)
                if sc <= 0.0:
                    continue
                # Extra conservative guard for fuzzy (non-exact) phonetic snap on single words:
                if sc < 1.0 and sp["n_words"] == 1:
                    if sp["compact"] in _STOPWORDS:
                        continue
                # Avoid downgrading sentence-start capitalization for plain all-lowercase words
                if (
                    sp["n_words"] == 1
                    and span_text.casefold() == cand.casefold()
                    and cand.islower()
                    and not _has_rich_casing(cand)
                    and span_text[:1].isupper()
                    and _at_sentence_start(transcript, sp["start"])
                ):
                    continue
                if sc > best_score:
                    best_score = sc
                    best_cand = cand
        if best_score > 0.0 and best_cand:
            replacements.append((sp["n_words"], best_score, sp["end"] - sp["start"], sp["start"], best_cand))

    if not replacements:
        return transcript

    # Greedy longest-span non-overlapping selection
    replacements.sort(key=lambda r: (-r[0], -r[1], -r[2], r[3]))
    chosen: list[tuple[int, int, str]] = []
    for _nw, _sc, length, start, cand in replacements:
        end = start + length
        if any(not (end <= s or start >= e) for s, e, _ in chosen):
            continue
        chosen.append((start, end, cand))

    chosen.sort(key=lambda item: item[0])
    out: list[str] = []
    cursor = 0
    for start, end, cand in chosen:
        out.append(transcript[cursor:start])
        out.append(cand)
        cursor = end
    out.append(transcript[cursor:])
    return "".join(out)
