"""Guard against stale backend-pending placeholders in the console (#400).

Once a bot-uni API is merged into ``ui/wireframes-240-256`` the console must not
keep telling users that the feature is waiting for backend ``#31x``. The check
is deliberately structural so it runs without Streamlit or a live API.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_BASE = Path(__file__).resolve().parents[1]
UI_DIR = REPO_BASE / "ui"

STALE_PATTERNS = (
    re.compile(r"\bbackend\s+#\d+", re.IGNORECASE),
    re.compile(r"\b(?:until|requires|waiting\s+for)\s+(?:the\s+)?backend\b", re.IGNORECASE),
)

ALLOWED_PENDING_REFS: frozenset[str] = frozenset()


def _stale_hits(text: str) -> list[str]:
    hits: list[str] = []
    for line in text.splitlines():
        for pattern in STALE_PATTERNS:
            for match in pattern.finditer(line):
                if match.group(0).lstrip("#").strip() in ALLOWED_PENDING_REFS:
                    continue
                hits.append(line.strip())
                break
    return hits


def test_stale_placeholder_detector_trips_on_known_phrase() -> None:
    stale = "No evaluation jobs yet. Jobs run locally until backend #318 provides runs."
    assert _stale_hits(stale)


def test_no_ui_module_warns_about_a_pending_backend_issue() -> None:
    offenders: list[str] = []
    for path in sorted(UI_DIR.glob("*.py")):
        hits = _stale_hits(path.read_text(encoding="utf-8"))
        offenders.extend(f"{path.name}: {hit}" for hit in hits)
    assert not offenders, "stale backend-pending placeholders:\n" + "\n".join(offenders)
