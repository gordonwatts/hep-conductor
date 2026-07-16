"""Backend interface and v1 implementations."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import uuid
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath

from ..models import WorkerConfig, WorkerInvocation, WorkerResult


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
                encoding="utf-8",
                errors="replace",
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


class ContainerBackend(WorkerBackend):
    def __init__(self, config: WorkerConfig):
        self.config = config

    def build_image(self) -> subprocess.CompletedProcess[str] | None:
        if not self.config.auto_build:
            return None
        if worker_image_exists(self.config.image, docker_command=self.config.docker_command):
            return None
        return build_worker_image(
            self.config.build_context,
            image=self.config.image,
            docker_command=self.config.docker_command,
        )

    def run_worker(self, invocation: WorkerInvocation) -> WorkerResult:
        invocation_id = str(uuid.uuid4())
        transcript = invocation.workspace_path / "logs" / f"{invocation.phase_id}_{invocation.role}_{invocation_id}.log"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        command = self.docker_run_command(invocation)
        configured_environment = self.config.environment | invocation.environment
        env = os.environ.copy()
        env.update(configured_environment)
        build = self.build_image()
        if build is not None:
            if build.returncode != 0:
                transcript.write_text(
                    f"$ {' '.join(build.args)}\n\nSTDOUT\n{build.stdout}\n\nSTDERR\n{build.stderr}",
                    encoding="utf-8",
                )
                return WorkerResult(
                    status="failed",
                    invocation_id=invocation_id,
                    transcript_path=transcript,
                    error_message=f"docker build returned {build.returncode}",
                    metadata={"returncode": build.returncode, "command": list(build.args)},
                )
        try:
            completed = subprocess.run(
                command,
                cwd=invocation.workspace_path,
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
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
                metadata={"command": command},
            )
        transcript.write_text(
            f"$ {' '.join(command)}\n\nSTDOUT\n{completed.stdout}\n\nSTDERR\n{completed.stderr}",
            encoding="utf-8",
        )
        produced = [path for path in invocation.expected_outputs if path.exists()]
        return WorkerResult(
            status="succeeded" if completed.returncode == 0 else "failed",
            invocation_id=invocation_id,
            transcript_path=transcript,
            produced_outputs=produced,
            modified_files=produced,
            error_message=None if completed.returncode == 0 else f"return code {completed.returncode}",
            metadata={
                "returncode": completed.returncode,
                "command": command,
                "backend": "container",
                "provider": self.config.provider,
                "image": self.config.image,
            },
        )

    def docker_run_command(self, invocation: WorkerInvocation) -> list[str]:
        """Build the Docker command used for an automatic worker invocation."""

        workspace = invocation.workspace_path.resolve()
        container_prompt = self._container_path(invocation.prompt_path, workspace)
        container_outputs = [self._container_path(path, workspace) for path in invocation.expected_outputs]
        command = self._docker_command_prefix(
            workspace,
            invocation.environment,
            analysis_id=invocation.analysis_id,
        )
        command.extend(
            [
                "--env",
                f"HEP_CONDUCTOR_PROMPT_PATH={container_prompt}",
                "--env",
                f"HEP_CONDUCTOR_EXPECTED_OUTPUTS={' '.join(container_outputs)}",
                "--env",
                f"HEP_CONDUCTOR_PHASE_ID={invocation.phase_id}",
                "--env",
                f"HEP_CONDUCTOR_ROLE={invocation.role}",
            ]
        )
        if self.config.provider:
            command.extend(["--env", f"HEP_CONDUCTOR_PROVIDER={self.config.provider}"])
        command.append(self.config.image)
        command.extend(self._provider_args(container_prompt, container_outputs, invocation))
        return command

    def _docker_run_command(self, invocation: WorkerInvocation) -> list[str]:
        """Backward-compatible private alias for the automatic run command."""

        return self.docker_run_command(invocation)

    def shell_command(self, workspace_path: Path, analysis_id: str) -> list[str]:
        """Build an interactive shell command using this worker's runtime configuration."""

        workspace = workspace_path.resolve()
        command = self._docker_command_prefix(workspace, analysis_id=analysis_id)
        if self.config.provider:
            command.extend(["--env", f"HEP_CONDUCTOR_PROVIDER={self.config.provider}"])
        command.extend(
            [
                "--env",
                "HEP_CONDUCTOR_INTERACTIVE_SHELL=1",
                "--interactive",
                "--tty",
                self.config.image,
            ]
        )
        return command

    def provider_shell_command(self, invocation: WorkerInvocation) -> str:
        """Build the provider command to run manually inside the worker shell."""

        workspace = invocation.workspace_path.resolve()
        prompt_path = self._container_path(invocation.prompt_path, workspace)
        provider_args = self._provider_args(prompt_path, [], invocation)
        if provider_args:
            return shlex.join([self.config.provider, *provider_args])
        prompt = f"$(cat {shlex.quote(prompt_path)})"
        if self.config.provider == "codex":
            args = ["codex", "exec", "--sandbox", "workspace-write", "--ask-for-approval", "never", "--ignore-rules"]
            if self.config.provider_profile:
                args.extend(["--profile", self.config.provider_profile])
        elif self.config.provider == "claude_code":
            args = ["claude", "-p"]
        elif self.config.provider == "copilot":
            args = ["copilot", "-p"]
        else:
            args = [self.config.provider]
        return f"{shlex.join(args)} {prompt}"

    def run_shell(self, workspace_path: Path, analysis_id: str) -> subprocess.CompletedProcess[str]:
        """Open an interactive shell without a worker timeout or captured output."""

        return subprocess.run(self.shell_command(workspace_path, analysis_id), check=False, text=True)

    def _docker_command_prefix(
        self,
        workspace: Path,
        invocation_environment: dict[str, str] | None = None,
        analysis_id: str | None = None,
    ) -> list[str]:
        command = [
            self.config.docker_command,
            "run",
            "--rm",
            "--workdir",
            self.config.container_workspace,
            "--volume",
            f"{workspace}:{self.config.container_workspace}",
        ]
        input_bundle = workspace / "inputs"
        if not input_bundle.is_dir():
            raise ValueError(f"Input bundle does not exist: {input_bundle}")
        command.extend(
            [
                "--volume",
                f"{input_bundle}:{self.config.container_workspace}/inputs:ro",
            ]
        )
        for key in self.config.env_passthrough:
            if key in os.environ:
                command.extend(["--env", key])
        configured_environment = self.config.environment | (invocation_environment or {})
        for key, value in configured_environment.items():
            command.extend(["--env", f"{key}={value}"])
        for mount in self.config.mounts:
            source = self._expand_mount_source(mount.source)
            if not Path(source).exists():
                raise ValueError(f"Mount source does not exist: {source}")
            mount_value = f"{source}:{mount.target}"
            if mount.read_only:
                mount_value += ":ro"
            command.extend(["--volume", mount_value])
        if self.config.managed_state_path is not None:
            if analysis_id is None:
                raise ValueError("Managed provider state requires an analysis ID")
            command.extend(
                [
                    "--volume",
                    f"{self._managed_volume_name(analysis_id)}:{self.config.managed_state_path}",
                ]
            )
            if self.config.managed_state_env is not None:
                command.extend(["--env", f"{self.config.managed_state_env}={self.config.managed_state_path}"])
        if self.config.provider_profile_path is not None:
            command.extend(
                [
                    "--volume",
                    f"{self.config.provider_profile_path}:/opt/hep-conductor-profiles/profile.config.toml:ro",
                    "--env",
                    f"HEP_CONDUCTOR_PROVIDER_PROFILE={self.config.provider_profile or ''}",
                    "--env",
                    f"HEP_CONDUCTOR_PROVIDER_STATE_PATH={self.config.managed_state_path or ''}",
                ]
            )
        command.extend(self.config.docker_args)
        return command

    def _managed_volume_name(self, analysis_id: str) -> str:
        identity = self.config.worker_environment or self.config.provider or self.config.role
        slug = re.sub(r"[^a-z0-9_.-]+", "-", f"{analysis_id}-{identity}".lower()).strip("-.")
        return f"hep-conductor-{slug}"

    @staticmethod
    def _expand_mount_source(source: str) -> str:
        def replace(match: re.Match[str]) -> str:
            variable = match.group(1)
            if variable not in os.environ:
                raise ValueError(f"Mount source references unset environment variable: {variable}")
            return os.environ[variable]

        expanded = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", replace, source)
        return os.path.expanduser(expanded)

    def _container_path(self, host_path: Path, workspace: Path) -> str:
        relative = host_path.resolve().relative_to(workspace)
        return str(PurePosixPath(self.config.container_workspace, *relative.parts))

    def _provider_args(
        self,
        prompt_path: str,
        expected_outputs: list[str],
        invocation: WorkerInvocation,
    ) -> list[str]:
        placeholders = {
            "prompt_path": prompt_path,
            "workspace_path": self.config.container_workspace,
            "phase_id": invocation.phase_id,
            "role": invocation.role,
            "expected_outputs": " ".join(expected_outputs),
        }
        if self.config.provider_args:
            return [arg.format(**placeholders) for arg in self.config.provider_args]
        return []


def build_worker_image(
    build_context: str | Path | None = None,
    *,
    image: str = "hep-conductor-worker:local",
    docker_command: str = "docker",
) -> subprocess.CompletedProcess[str]:
    context = Path(build_context) if build_context else Path(__file__).resolve().parents[3] / "docker" / "worker"
    command = [docker_command, "build", "-t", image, str(context)]
    if not context.exists():
        return subprocess.CompletedProcess(
            command,
            2,
            "",
            f"Docker build context does not exist: {context}",
        )
    return subprocess.run(
        command,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )


def worker_image_exists(image: str, *, docker_command: str = "docker") -> bool:
    completed = subprocess.run(
        [docker_command, "image", "inspect", image],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    return completed.returncode == 0


def backend_for_worker(worker: WorkerConfig) -> WorkerBackend:
    if worker.backend == "mock":
        return MockBackend()
    if worker.backend == "command_template":
        if worker.command_template is None:
            raise ValueError(f"Worker '{worker.role}' uses command_template but did not set command_template")
        return CommandTemplateBackend(worker.command_template)
    if worker.backend == "container":
        return ContainerBackend(worker)
    raise ValueError(f"Unknown worker backend: {worker.backend}")
