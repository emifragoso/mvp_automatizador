from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Literal

LocatorType = Literal["css", "xpath"]

@dataclass
class LocatorCandidate:
    kind: LocatorType
    value: str
    score: int  # lower is better (priority)
    meta: Dict[str, Any] = field(default_factory=dict)

@dataclass
class RecordedStep:
    action: Literal["navigate", "click", "fill", "select", "check", "uncheck"]
    name: str
    value: Optional[str] = None
    url: Optional[str] = None
    candidates: List[LocatorCandidate] = field(default_factory=list)
    primary: Optional[LocatorCandidate] = None
    fallbacks: List[LocatorCandidate] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)
