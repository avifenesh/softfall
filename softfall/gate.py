"""Is this meant for Softfall? A small word model answers in well under a millisecond, before any planner sees the words."""

import json
import math
import re
from pathlib import Path

# How the speech models write the name. In two words most of these mean something, so they count only where a name
# stands: after "hey", before the first comma, or after the last one.
ODD = r"soft (?:full?|fool|fell|fault|fold|ville|4)"
NAME = re.compile(rf"(?<!\ba )(?<!\bthe )\bsoft ?fall\b|\bsoft(?:full?|fool|fell|fault|fold|vole?|ville|4)\b|(?<=\bhey ){ODD}\b|^{ODD}(?= ?,)|(?<=, ){ODD}(?=\W*$)", re.IGNORECASE)
SLURRED = re.compile(r"^(close|mu[td]e)s? off?(?: and| the)? (?:fall|full)\b(?=\W*$)", re.IGNORECASE)  # the s goes under in "close Softfall"
# The training talk holds few requests to compose something, and they are clear from how they begin.
COMPOSE = re.compile(r"(?:(?:please|ok|okay|now|and|then|can you|could you)[\s,]+)*(?:(?:write|draft|compose|type|dictate)\s+(?:me\s+|up\s+)?(?:a|an|the|some|another|that|to|in|into)\s+\w|(?:answer|reply(?: to)?)\s+(?:him|her|them)\s+(?:that|with)\b)", re.IGNORECASE)
# Orders to Softfall itself, which the training talk does not hold.
OWN = re.compile(r"(?:(?:please|ok|okay|now|and|can you|could you)[\s,]+)*(?:mute yourself|mute the mic|what can (?:you do|i (?:say|ask))|show me what you can do|clear (?:the|all|your|those|that)|remember that (?:i|my)\b|forget (?:that (?:i|my)|what you)|watch (?:this|that|the \w+) (?:and|until|for)|(?:tell|let) me (?:know )?when|draw (?:a|an|the|me|around)|(?:circle|highlight) (?:the|that|this|it))\b", re.IGNORECASE)
weights = {}


def named(text):
    """The same words with the name spelled right."""
    return NAME.sub("Softfall", SLURRED.sub(lambda m: ("Close" if m[1][0] in "cC" else "Mute") + " Softfall", text))


def features(text):
    words = re.findall(r"[a-z']+", text.casefold())
    yield from (f"{a} {b}" for a, b in zip(["^", *words], words))
    yield from words
    yield f"#{min(len(words), 30) // 5}"
    # How it begins says most: "open the", "can you", "yeah I told".
    yield "^ " + " ".join(words[:3])


def chance(text):
    if not weights:
        weights.update(json.loads(Path(__file__).with_name("gate.json").read_text()))
    return 1 / (1 + math.exp(-weights["bias"] - sum(weights.get(f, 0) for f in set(features(text)))))


def clear(text):
    """Whether the words alone say that they are a request."""
    return bool(NAME.search(text) or COMPOSE.match(text.strip()) or OWN.match(text.strip())) or chance(text) > 0.9


def certain(text, attention):
    """Whether no model needs to confirm that this is a request."""
    return attention != "smart" or clear(text)


def for_me(text, attention, engaged):
    """0: other talk, it goes nowhere. 1: perhaps, so wait for the whole sentence. 2: clearly a request.

    engaged: Softfall did something for this person moments ago, so "a bit lower" is likely for it too.
    """
    if attention == "all" or NAME.search(text):
        return 2
    if attention == "name":
        return 2 if engaged else 0
    if COMPOSE.match(text.strip()) or OWN.match(text.strip()):
        return 2
    p = chance(text)
    return 2 if p > (0.3 if engaged else 0.5) else 1 if p > 0.15 else 0
