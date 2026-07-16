"""Prompt assembly from role, phase, policy, and runtime context."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Template

from .models import CompiledPhase, CompiledWorkflow, WorkflowState


def assemble_prompt(
    compiled: CompiledWorkflow,
    phase: CompiledPhase,
    role: str,
    state: WorkflowState,
    user_prompt: str,
    output_path: Path,
    input_files: list[str] | None = None,
) -> str:
    role_text = compiled.role_paths[role].read_text(encoding="utf-8")
    phase_text = phase.prompt_path.read_text(encoding="utf-8")
    policy_text = ""
    if compiled.technology_policy is not None:
        policy_text = "\n".join(f"- {line}" for line in compiled.technology_policy.instructions)

    context = {
        "analysis_id": state.analysis_id,
        "workflow_name": compiled.workflow.workflow.name,
        "phase_id": phase.id,
        "phase_name": phase.name,
        "role": role,
        "user_prompt": user_prompt,
        "technology_policy": policy_text,
        "expected_outputs": [artifact.path for artifact in phase.produced_artifacts],
        "known_artifacts": [artifact.model_dump(mode="json") for artifact in state.artifacts],
        "input_files": [f"inputs/{path}" for path in (input_files or [])],
    }
    rendered_phase = Template(phase_text).render(**context)

    prompt = "\n\n".join(
        [
            "# Worker Role",
            role_text,
            "# Phase Prompt",
            rendered_phase,
            "# Runtime Context",
            Template(
                "Analysis ID: {{ analysis_id }}\n"
                "Workflow: {{ workflow_name }}\n"
                "Phase: {{ phase_id }} ({{ phase_name }})\n"
                "Role: {{ role }}\n\n"
                "Original user prompt:\n{{ user_prompt }}\n\n"
                "Technology policy:\n{{ technology_policy }}\n\n"
                "Expected outputs:\n{% for output in expected_outputs %}- {{ output }}\n{% endfor %}\n"
                "User input bundle (read-only):\n"
                "{% for input_file in input_files %}- {{ input_file }}\n{% endfor %}"
            ).render(**context),
        ]
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(prompt, encoding="utf-8")
    return prompt
