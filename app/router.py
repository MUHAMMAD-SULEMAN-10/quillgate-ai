"""Privacy router: decides per task whether it may use the cloud.

Policy
- offline mode: always local
- public data (web pages): local by default; cloud only if the user enabled it
- sensitive data (uploads, or text containing personal/health data): local only
- sensitive + user opted in to cloud: redact first, show the exact payload, send only after approval
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .redact import redact

SourceKind = Literal["public_web", "upload", "user_input"]

HEALTH_WORDS = re.compile(
    r"\b(patient|diagnos\w*|prescri\w+|medical record|lab result|mrn|symptom\w*|"
    r"medication|treatment plan|discharge)\b", re.I)


@dataclass
class RouteDecision:
    route: Literal["local", "cloud"]
    level: Literal["public", "sensitive"]
    reason: str  # shown to the user in the UI
    needs_redaction: bool = False
    needs_approval: bool = False


def detect_level(text: str, source_kind: SourceKind) -> tuple[Literal["public", "sensitive"], str]:
    if source_kind == "public_web":
        return "public", "public web sources"
    if source_kind == "upload":
        return "sensitive", "uploaded documents are treated as sensitive"
    _, found = redact(text)
    if found:
        return "sensitive", "personal identifiers detected in your input"
    if HEALTH_WORDS.search(text):
        return "sensitive", "health-related personal terms detected in your input"
    return "public", "no personal data detected"


def decide_route(text: str, *, source_kind: SourceKind = "public_web", offline: bool = False,
                 allow_cloud: bool = False, user_opted_in_cloud: bool = False) -> RouteDecision:
    level, why = detect_level(text, source_kind)
    if offline:
        return RouteDecision("local", level, "offline mode: nothing leaves this device")
    if level == "public":
        if allow_cloud:
            return RouteDecision("cloud", level, f"{why}; cloud enabled by you")
        return RouteDecision("local", level, f"{why}; staying local by default")
    if not user_opted_in_cloud:
        return RouteDecision("local", level, f"{why}: stays on this device")
    return RouteDecision("cloud", level,
                         f"{why}: redacted copy goes to the cloud only if you approve",
                         needs_redaction=True, needs_approval=True)
