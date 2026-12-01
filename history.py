"""Project saved LangGraph checkpoints into an operator-facing history."""

from collections.abc import Iterable

from langgraph.types import StateSnapshot


def checkpoint_history(snapshots: Iterable[StateSnapshot]) -> list[dict]:
    # LangGraph yields newest first. People read a recovery from start to finish.
    history = []
    for snapshot in reversed(list(snapshots)):
        metadata = snapshot.metadata or {}
        packet = snapshot.values.get("packet") or {}
        review = packet.get("review") or {}
        history.append({
            "checkpoint_id": snapshot.config["configurable"]["checkpoint_id"],
            "step": metadata.get("step"),
            "saved_at": snapshot.created_at,
            "next": list(snapshot.next),
            "decision": packet.get("decision"),
            "review_status": review.get("status"),
            "evidence_id": packet.get("evidence_id"),
            # The same task can retain a previous error and a successful result.
            # Keep both flags and leave raw exceptions and reviewer text in the checkpoint.
            "tasks": [
                {
                    "worker": task.name,
                    "had_error": task.error is not None,
                    "result_saved": task.result is not None,
                    "waiting_for_input": bool(task.interrupts),
                }
                for task in snapshot.tasks
            ],
        })
    return history
