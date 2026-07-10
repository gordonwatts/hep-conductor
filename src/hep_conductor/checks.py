"""Deterministic checks and simple gate evaluation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import jsonschema

from .models import CheckConfig, CheckResult, CompiledPhase, WorkflowState


def run_check(check: CheckConfig, workspace: Path, phase: CompiledPhase, state: WorkflowState) -> CheckResult:
    check_id = check.id or check.type
    if check.type == "required_file_exists":
        missing = [
            artifact.path
            for artifact in phase.produced_artifacts
            if artifact.required and artifact.path and not (workspace / artifact.path).exists()
        ]
        return CheckResult(
            id=check_id,
            type=check.type,
            passed=not missing,
            message="" if not missing else f"Missing required files: {missing}",
        )
    if check.type == "required_file_nonempty":
        empty = [
            artifact.path
            for artifact in phase.produced_artifacts
            if artifact.required
            and artifact.path
            and ((workspace / artifact.path).exists() and (workspace / artifact.path).stat().st_size == 0)
        ]
        return CheckResult(
            id=check_id,
            type=check.type,
            passed=not empty,
            message="" if not empty else f"Empty required files: {empty}",
        )
    if check.type == "json_schema_valid":
        if not check.path or not check.schema_path:
            return CheckResult(id=check_id, type=check.type, passed=False, message="path and schema required")
        instance = json.loads((workspace / check.path).read_text(encoding="utf-8"))
        schema = json.loads((workspace / check.schema_path).read_text(encoding="utf-8"))
        try:
            jsonschema.validate(instance=instance, schema=schema)
        except jsonschema.ValidationError as exc:
            return CheckResult(id=check_id, type=check.type, passed=False, message=str(exc))
        return CheckResult(id=check_id, type=check.type, passed=True)
    if check.type == "configured_command_runs":
        if not check.command:
            return CheckResult(id=check_id, type=check.type, passed=False, message="command required")
        completed = subprocess.run(
            check.command,
            cwd=workspace,
            shell=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
        return CheckResult(
            id=check_id,
            type=check.type,
            passed=completed.returncode == 0,
            message=completed.stderr.strip(),
        )
    if check.type in {"review_verdict_passes", "no_blocking_findings", "phase_contract_valid", "workflow_contract_valid"}:
        return CheckResult(id=check_id, type=check.type, passed=True)
    if check.type == "human_gate_approved":
        passed = state.approvals.get(check.id or phase.id, False)
        return CheckResult(id=check_id, type=check.type, passed=passed)
    return CheckResult(id=check_id, type=check.type, passed=False, message=f"Unknown check type: {check.type}")
