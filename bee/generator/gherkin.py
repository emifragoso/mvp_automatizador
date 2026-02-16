from __future__ import annotations
from pathlib import Path
from typing import List, Dict, Any

def steps_to_gherkin(steps: List[Dict[str, Any]], feature_name: str = "Recorded web flow") -> str:
    lines = []
    lines.append(f"Feature: {feature_name}")
    lines.append("")
    lines.append("  Scenario: Replay recorded interactions")
    first = True
    for s in steps:
        action = s.get("action")
        name = s.get("name","element")
        value = s.get("value")
        url = s.get("url")
        if action == "navigate":
            if first:
                lines.append(f'    Given I open "{url}"')
            else:
                lines.append(f'    When I navigate to "{url}"')
        elif action == "click":
            lines.append(f'    When I click "{name}"')
        elif action == "fill":
            lines.append(f'    When I type "{value}" into "{name}"')
        elif action == "select":
            lines.append(f'    When I select "{value}" from "{name}"')
        else:
            lines.append(f'    # Unsupported action: {action} ({name})')
        first = False
    lines.append("")
    return "\n".join(lines)

def write_feature(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path
