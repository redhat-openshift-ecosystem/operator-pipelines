"""Guards for the Tekton manifests deployed from this repository.

Ansible renders these manifests before it applies them, but developers also
apply them directly with ``oc apply -R -f``. An Ansible placeholder therefore
ends up in the cluster unchanged and Tekton cannot start a pod for it.
"""

import pathlib
import re
from typing import Any

import yaml

PARENT_DIR = pathlib.Path(__file__).parent.parent.resolve()
OPENSHIFT_DIR = PARENT_DIR / "ansible/roles/operator-pipeline/templates/openshift"
TASKS_DIR = OPENSHIFT_DIR / "tasks"
PIPELINES_DIR = OPENSHIFT_DIR / "pipelines"

JINJA_PATTERN = re.compile(r"\{[{%]")
PARAM_REFERENCE_PATTERN = re.compile(r"\$\(params\.([A-Za-z0-9_-]+)\)")


def _load(path: pathlib.Path) -> dict[str, Any]:
    manifest: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return manifest


def _steps(task: dict[str, Any]) -> list[dict[str, Any]]:
    spec = task.get("spec", {})
    steps: list[dict[str, Any]] = spec.get("steps", []) + spec.get("sidecars", [])
    return steps


def _task_files() -> list[pathlib.Path]:
    files = sorted(TASKS_DIR.glob("*.yml")) + sorted(TASKS_DIR.glob("*.yaml"))
    assert files, f"No task manifests found in {TASKS_DIR}"
    return files


def _tasks_by_name() -> dict[str, dict[str, Any]]:
    return {_load(path)["metadata"]["name"]: _load(path) for path in _task_files()}


def test_task_step_images_do_not_use_ansible_placeholders() -> None:
    """A step image must be a real image reference in the applied manifest."""
    violations = []
    for path in _task_files():
        for step in _steps(_load(path)):
            image = str(step.get("image", ""))
            if JINJA_PATTERN.search(image):
                violations.append(f"{path.name}: step {step['name']} uses {image}")

    assert not violations, (
        "Task step images must be plain image references, because developers "
        f"apply these manifests without Ansible: {violations}"
    )


def test_task_step_images_reference_declared_params() -> None:
    """Every ``$(params.<name>)`` in a step image must be a declared param."""
    violations = []
    for path in _task_files():
        task = _load(path)
        declared = {param["name"] for param in task.get("spec", {}).get("params", [])}
        for step in _steps(task):
            image = str(step.get("image", ""))
            for name in PARAM_REFERENCE_PATTERN.findall(image):
                if name not in declared:
                    violations.append(
                        f"{path.name}: step {step['name']} uses undeclared "
                        f"param {name}"
                    )

    assert not violations, violations


def test_pipelines_pass_all_required_task_params() -> None:
    """A required task param without a default must be set by the pipeline."""
    tasks = _tasks_by_name()
    violations = []
    for path in sorted(PIPELINES_DIR.glob("*.yml")):
        pipeline = _load(path)
        for pipeline_task in pipeline.get("spec", {}).get("tasks", []):
            task_ref = pipeline_task.get("taskRef", {})
            task = tasks.get(task_ref.get("name", ""))
            if task is None:
                continue
            provided = {
                param["name"] for param in pipeline_task.get("params", []) or []
            }
            for param in task.get("spec", {}).get("params", []):
                if "default" in param:
                    continue
                if param["name"] not in provided:
                    violations.append(
                        f"{path.name}: task {pipeline_task['name']} does not set "
                        f"required param {param['name']} of task {task_ref['name']}"
                    )

    assert not violations, violations
