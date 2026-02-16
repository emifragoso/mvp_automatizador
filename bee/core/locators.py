from __future__ import annotations

import re
from typing import Dict, List, Tuple, Optional

from .models import LocatorCandidate

# Selector policy (web): prefer XPath.
#
# Priority order (best -> worst):
#   1) XPath by data-testid
#   2) XPath by stable id
#   3) XPath by aria-label
#   4) XPath by name
#   5) XPath contains(text()/normalize-space(.))  ("partial text")
#   6) CSS simple (e.g. #id, [data-testid],...)
#   7) CSS full path ("a > b:nth-of-type(...)")
#   8) Absolute XPath (/html/body/...)
#
# The recorder JS emits its own score values, but this module re-scores
# candidates using heuristics (especially to demote dynamic IDs) so replay is
# more stable.

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)

# Common patterns that usually indicate generated identifiers
_DYNAMIC_ID_PATTERNS = re.compile(r"(ember|react|vue|ng-|mat-|mui|chakra|ant)-?\d+", re.I)

# Extract attribute value from a simple XPath: //*[@id='foo']
def _extract_attr_from_xpath(xpath: str, attr: str) -> Optional[str]:
    if not xpath:
        return None
    # matches [@id='...'] or [@id="..."]
    m = re.search(r"\[@" + re.escape(attr) + r"\s*=\s*(['\"])(.*?)\1\]", xpath)
    if not m:
        return None
    val = (m.group(2) or "").strip()
    return val or None


def _extract_id_from_css(css: str) -> Optional[str]:
    if not css:
        return None
    css = css.strip()
    if not css.startswith("#"):
        return None
    # take until first separator char
    m = re.match(r"^#([^\s\[\]>\.:]+)", css)
    if not m:
        return None
    return (m.group(1) or "").strip() or None


def looks_dynamic_id(id_value: str) -> bool:
    if not id_value:
        return False
    v = id_value.strip()
    if _UUID_RE.match(v):
        return True
    # lots of digits often means generated
    if re.search(r"\d{10,}", v):
        return True
    # common generated patterns
    if _DYNAMIC_ID_PATTERNS.search(v):
        return True
    # mixed long token
    if len(v) >= 28 and re.search(r"[0-9]", v) and re.search(r"[a-zA-Z]", v):
        return True
    return False


def _is_absolute_xpath(xpath: str) -> bool:
    x = (xpath or "").strip()
    return x.startswith("/html") or (x.startswith("/") and not x.startswith("//"))


def _contains_text_xpath(xpath: str) -> bool:
    x = (xpath or "").lower()
    return "contains(text" in x or "contains(normalize-space" in x


def _extract_first_quoted_text(s: str) -> str:
    # best-effort extraction of the first quoted literal in a string
    if not s:
        return ""
    m = re.search(r"'([^']{1,80})'", s)
    if m:
        return m.group(1)
    m = re.search(r'"([^\"]{1,80})"', s)
    if m:
        return m.group(1)
    return ""


def _score_xpath(xpath: str) -> Tuple[int, str]:
    x = (xpath or "").strip()

    dt = _extract_attr_from_xpath(x, "data-testid")
    if dt:
        return 1, "xpath:data-testid"

    xid = _extract_attr_from_xpath(x, "id")
    if xid:
        # demote dynamic IDs (often change per run)
        if looks_dynamic_id(xid):
            return 12, "xpath:id(dynamic)"
        return 2, "xpath:id"

    aria = _extract_attr_from_xpath(x, "aria-label")
    if aria:
        return 3, "xpath:aria-label"

    nm = _extract_attr_from_xpath(x, "name")
    if nm:
        return 4, "xpath:name"

    if _contains_text_xpath(x):
        # very short labels are noisy: "OK", "No", etc.
        txt = _extract_first_quoted_text(x)
        if len(txt.strip()) < 3:
            return 15, "xpath:contains-text(short)"
        return 5, "xpath:contains-text"

    if _is_absolute_xpath(x):
        return 20, "xpath:absolute"

    return 10, "xpath:other"


def _score_css(css: str) -> Tuple[int, str]:
    c = (css or "").strip()
    # #id
    cid = _extract_id_from_css(c)
    if cid:
        if looks_dynamic_id(cid):
            return 14, "css:#id(dynamic)"
        return 6, "css:#id"

    if "data-testid" in c:
        return 7, "css:data-testid"

    if "aria-label" in c or "[name=" in c:
        return 8, "css:aria/name"

    if ">" in c or ":nth-of-type" in c:
        return 11, "css:path"

    return 12, "css:other"


def _final_score(kind: str, value: str, raw_score: int) -> Tuple[int, str]:
    k = (kind or "").lower()
    if k == "xpath":
        base, strategy = _score_xpath(value)
    elif k == "css":
        base, strategy = _score_css(value)
    else:
        return raw_score if raw_score is not None else 999, f"{k}:unknown"

    # Small tie-breaker bucket by length (prefer shorter selectors, but don't dominate)
    ln = len(value or "")
    length_penalty = 0
    if ln >= 180:
        length_penalty = 3
    elif ln >= 120:
        length_penalty = 2
    elif ln >= 80:
        length_penalty = 1

    return base + length_penalty, strategy


def rank_candidates(raw: List[Dict]) -> List[LocatorCandidate]:
    """Convert recorder JS candidates into ranked LocatorCandidate objects.

    The JS recorder emits a `score` field, but we re-score with heuristics to:
      - prefer XPath
      - promote stable attribute-based XPaths
      - demote dynamic IDs
    """
    ranked: List[LocatorCandidate] = []
    for c in raw or []:
        kind = c.get("kind")
        value = c.get("value")
        if not kind or not value:
            continue
        try:
            raw_score = int(c.get("score", 999))
        except Exception:
            raw_score = 999

        score, strategy = _final_score(str(kind), str(value), raw_score)
        meta = dict(c.get("meta") or {})
        meta.setdefault("raw_score", raw_score)
        meta.setdefault("strategy", strategy)

        ranked.append(LocatorCandidate(kind=str(kind).lower(), value=str(value), score=int(score), meta=meta))

    ranked.sort(key=lambda x: (x.score, len(x.value)))
    return ranked


def choose_primary(ranked: List[LocatorCandidate]) -> Tuple[Optional[LocatorCandidate], List[LocatorCandidate]]:
    if not ranked:
        return None, []
    primary = ranked[0]
    fallbacks = ranked[1:4]  # keep up to 3 fallbacks by default
    return primary, fallbacks
