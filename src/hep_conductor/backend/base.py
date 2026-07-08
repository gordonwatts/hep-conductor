"""Backend interface and v1 implementations."""

from __future__ import annotations

import os
import subprocess
import uuid
from abc import ABC, abstractmethod
from pathlib import Path

from ..models import WorkerInvocation, WorkerResult


class WorkerBackend(ABC):
    @abstractmethod
    def run_worker(self, invocation: WorkerInvocation) -> WorkerResult:
        raise NotImplementedError


class MockBackend(WorkerBackend):
    def __init__(self, output_text: str = "mock worker output\n"):
        self.output_text = output_text

    def run_worker(self, invocation: WorkerInvocation) -> WorkerResult:
        invocation_id = str(uuid.uuid4())
        prompt_text = invocation.prompt_path.read_text(encoding="utf-8")
        for output in invocation.expected_outputs:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(self.output_text, encoding="utf-8")
        transcript = invocation.workspace_path / "logs" / f"{invocation.phase_id}_{invocation.role}_{invocation_id}.log"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text(prompt_text, encoding="utf-8")
        return WorkerResult(
            invocation_id=invocation_id,
            transcript_path=transcript,
            produced_outputs=invocation.expected_outputs,
            modified_files=invocation.expected_outputs,
        )


class CommandTemplateBackend(WorkerBackend):
    def __init__(self, command_template: str):
        self.command_template = command_template

    def run_worker(self, invocation: WorkerInvocation) -> WorkerResult:
        invocation_id = str(uuid.uuid4())
        transcript = invocation.workspace_path / "logs" / f"{invocation.phase_id}_{invocation.role}_{invocation_id}.log"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        placeholders = {
            "prompt_path": str(invocation.prompt_path),
            "workspace_path": str(invocation.workspace_path),
            "phase_id": invocation.phase_id,
            "role": invocation.role,
            "invocation_id": invocation_id,
            "expected_outputs": " ".join(str(path) for path in invocation.expected_outputs),
        }
        command = self.command_template.format(**placeholders)
        env = os.environ.copy()
        env.update(invocation.environment)
        try:
            completed = subprocess.run(
                command,
                cwd=invocation.workspace_path,
                env=env,
                shell=True,
                text=True,
                capture_output=True,
                timeout=invocation.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            transcript.write_text(str(exc), encoding="utf-8")
            return WorkerResult(
                status="timeout",
                invocation_id=invocation_id,
                transcript_path=transcript,
                error_message=str(exc),
            )
        transcript.write_text(
            f"$ {command}\n\nSTDOUT\n{completed.stdout}\n\nSTDERR\n{completed.stderr}",
            encoding="utf-8",
        )
        produced = [path for path in invocation.expected_outputs if Path(path).exists()]
        return WorkerResult(
            status="succeeded" if completed.returncode == 0 else "failed",
            invocation_id=invocation_id,
            transcript_path=transcript,
            produced_outputs=produced,
            modified_files=produced,
            error_message=None if completed.returncode == 0 else f"return code {completed.returncode}",
            metadata={"returncode": completed.returncode, "command": command},
        )
