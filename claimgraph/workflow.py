"""Executable description of ClaimGraph's bounded investigation workflow.

The controller in :mod:`claimgraph.engine` implements these transitions.  Keeping
the graph as typed data makes the workflow easy to inspect during a check-off and
prevents the documentation diagram from being the only source of truth.
"""

from dataclasses import asdict, dataclass
from enum import StrEnum


class WorkflowState(StrEnum):
    ENTRY = "ENTRY"
    INITIALIZE = "INITIALIZE"
    PLAN = "PLAN"
    SEARCH = "SEARCH"
    EXTRACT = "EXTRACT"
    INSPECT = "INSPECT"
    COMPARE = "COMPARE"
    VALIDATE_EDGE = "VALIDATE_EDGE"
    REPAIR_EDGE = "REPAIR_EDGE"
    RECOVER = "RECOVER"
    UPDATE_GRAPH = "UPDATE_GRAPH"
    BUDGET_CHECK = "BUDGET_CHECK"
    FINALIZE = "FINALIZE"
    STORE = "STORE"
    SUCCESS_REPORT_SAVED = "SUCCESS_REPORT_SAVED"
    FAILURE_VALIDATION = "FAILURE_VALIDATION"
    FAILURE_CONFIGURATION = "FAILURE_CONFIGURATION"
    FAILURE_REPORT = "FAILURE_REPORT"
    FAILURE_STORAGE = "FAILURE_STORAGE"


@dataclass(frozen=True)
class Transition:
    source: WorkflowState
    event: str
    target: WorkflowState
    repeat_limit: str


# This is the inspectable state-machine graph used by the bounded controller.
# Retry details remain inside provider operations; every loop is also constrained
# by the request's source, step, search, extraction, and monotonic time budgets.
WORKFLOW_GRAPH: tuple[Transition, ...] = (
    Transition(WorkflowState.ENTRY, "valid request", WorkflowState.INITIALIZE, "once"),
    Transition(WorkflowState.ENTRY, "invalid request", WorkflowState.FAILURE_VALIDATION, "terminal"),
    Transition(WorkflowState.INITIALIZE, "invalid live configuration", WorkflowState.FAILURE_CONFIGURATION, "terminal"),
    Transition(WorkflowState.INITIALIZE, "supplied articles", WorkflowState.INSPECT, "max_sources"),
    Transition(WorkflowState.INITIALIZE, "live mode", WorkflowState.PLAN, "once"),
    Transition(WorkflowState.PLAN, "search action", WorkflowState.SEARCH, "max_searches"),
    Transition(WorkflowState.PLAN, "extract action", WorkflowState.EXTRACT, "max_extractions"),
    Transition(WorkflowState.PLAN, "accepted stop", WorkflowState.FINALIZE, "once"),
    Transition(WorkflowState.PLAN, "invalid or unsafe action", WorkflowState.RECOVER, "max_steps"),
    Transition(WorkflowState.SEARCH, "full-text candidates", WorkflowState.INSPECT, "max_searches"),
    Transition(WorkflowState.SEARCH, "failure or empty result", WorkflowState.RECOVER, "max_searches"),
    Transition(WorkflowState.EXTRACT, "full-text candidates", WorkflowState.INSPECT, "max_extractions"),
    Transition(WorkflowState.EXTRACT, "failure or empty result", WorkflowState.RECOVER, "max_extractions"),
    Transition(WorkflowState.INSPECT, "new valid source", WorkflowState.COMPARE, "max_sources"),
    Transition(WorkflowState.INSPECT, "duplicate source", WorkflowState.BUDGET_CHECK, "candidate consumed once"),
    Transition(WorkflowState.COMPARE, "edge proposed", WorkflowState.VALIDATE_EDGE, "190 unordered pairs"),
    Transition(WorkflowState.COMPARE, "text evidence decides the pair", WorkflowState.UPDATE_GRAPH, "one result per pair"),
    Transition(WorkflowState.COMPARE, "tool failure", WorkflowState.RECOVER, "one result per pair"),
    Transition(WorkflowState.VALIDATE_EDGE, "valid evidence", WorkflowState.UPDATE_GRAPH, "one result per pair"),
    Transition(WorkflowState.VALIDATE_EDGE, "invalid evidence", WorkflowState.REPAIR_EDGE, "one repair per pair"),
    Transition(WorkflowState.REPAIR_EDGE, "corrected evidence", WorkflowState.VALIDATE_EDGE, "one repair per pair"),
    Transition(WorkflowState.REPAIR_EDGE, "repair failed", WorkflowState.RECOVER, "one repair per pair"),
    Transition(WorkflowState.RECOVER, "safe continuation", WorkflowState.PLAN, "max_steps"),
    Transition(WorkflowState.RECOVER, "pair abstention", WorkflowState.UPDATE_GRAPH, "190 unordered pairs"),
    Transition(WorkflowState.UPDATE_GRAPH, "source complete", WorkflowState.BUDGET_CHECK, "max_sources"),
    Transition(WorkflowState.BUDGET_CHECK, "pending candidate", WorkflowState.INSPECT, "max_sources"),
    Transition(WorkflowState.BUDGET_CHECK, "retrieval remains", WorkflowState.PLAN, "max_steps"),
    Transition(WorkflowState.BUDGET_CHECK, "budget or evidence exhausted", WorkflowState.FINALIZE, "once"),
    Transition(WorkflowState.FINALIZE, "valid report", WorkflowState.STORE, "once"),
    Transition(WorkflowState.FINALIZE, "invalid report", WorkflowState.FAILURE_REPORT, "terminal"),
    Transition(WorkflowState.STORE, "transaction committed", WorkflowState.SUCCESS_REPORT_SAVED, "terminal"),
    Transition(WorkflowState.STORE, "transaction failed", WorkflowState.FAILURE_STORAGE, "terminal"),
)


def workflow_graph() -> dict:
    """Return a JSON-safe graph for the UI, API docs, and check-off."""
    terminal = {state.value for state in WorkflowState if state.value.startswith(("SUCCESS_", "FAILURE_"))}
    return {
        "entry": WorkflowState.ENTRY.value,
        "success_terminal": WorkflowState.SUCCESS_REPORT_SAVED.value,
        "failure_terminals": sorted(terminal - {WorkflowState.SUCCESS_REPORT_SAVED.value}),
        "states": [state.value for state in WorkflowState],
        "transitions": [
            {**asdict(transition), "source": transition.source.value, "target": transition.target.value}
            for transition in WORKFLOW_GRAPH
        ],
    }
