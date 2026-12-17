"""Version 1 diagnostic contract. Keep both repositories in sync via contract tests."""
from __future__ import annotations

from graphlib import TopologicalSorter, CycleError
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
Score = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Task(Contract):
    task_id: Identifier
    depends_on: list[Identifier]


class Constraint(Contract):
    task_id: Identifier
    is_valid: bool
    unsatisfied_dependencies: list[Identifier]


class Impact(Contract):
    task_id: Identifier
    affected_tasks: list[Identifier]
    impact_score: Score


class AnalysisInput(Contract):
    trace_id: Identifier
    execution_id: Identifier
    tasks: list[Task] = Field(min_length=1, max_length=500)
    constraint_results: list[Constraint] = Field(max_length=500)
    propagation_results: list[Impact] = Field(max_length=500)

    @model_validator(mode="after")
    def check_graph(self) -> AnalysisInput:
        graph = {task.task_id: set(task.depends_on) for task in self.tasks}
        checks = {row.task_id: row for row in self.constraint_results}
        impacts = {row.task_id for row in self.propagation_results}
        if (len(graph) != len(self.tasks) or len(checks) != len(self.constraint_results)
                or len(impacts) != len(self.propagation_results)):
            raise ValueError("Duplicate task rows")
        if graph.keys() != checks.keys() or not impacts <= graph.keys():
            raise ValueError("Incomplete task coverage")
        for task_id, deps in graph.items():
            check = checks[task_id]
            if not deps <= graph.keys() or not set(check.unsatisfied_dependencies) <= deps:
                raise ValueError("Unknown dependency")
            if check.is_valid and check.unsatisfied_dependencies:
                raise ValueError("Valid task has unmet dependencies")
            if not check.is_valid and task_id not in impacts:
                raise ValueError("Missing impact for blocked task")
        if any(not set(row.affected_tasks) <= graph.keys() for row in self.propagation_results):
            raise ValueError("Unknown affected task")
        try:
            TopologicalSorter(graph).prepare()
        except CycleError as exc:
            raise ValueError("Circular dependencies require review") from exc
        return self


class AnalysisResult(Contract):
    trace_id: Identifier
    execution_id: Identifier
    root_cause: Identifier | None
    resolution_signal: str | None
    impact_score: Score
    severity: Literal["LOW", "MEDIUM", "HIGH"]
    timestamp: AwareDatetime = Field(strict=False)
