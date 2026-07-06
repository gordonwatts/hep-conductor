"""Append-only provenance events."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import ProvenanceEvent


class EventRecorder:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        event_type: str,
        analysis_id: str,
        *,
        phase_id: str | None = None,
        role: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> ProvenanceEvent:
        event = ProvenanceEvent(
            event_type=event_type,
            analysis_id=analysis_id,
            phase_id=phase_id,
            role=role,
            payload=payload or {},
        )
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(event.model_dump_json() + "\n")
        return event
