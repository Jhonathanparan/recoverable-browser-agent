"""Build a review packet, then optionally pause for a manager decision."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from browser_worker import browse_invoice
from history import checkpoint_history
from portal import PortalFault
from review import ReviewerResponse, State, judge, manager_review, review_evidence_id, review_route

INVOICES = {
    "INV-103": {"vendor": "Cedar Courier", "lines": [3500, 1500]},
    "INV-104": {"vendor": "Cedar Courier", "lines": [6000, 725]},
}


def plan(state: State) -> State:
    invoice = state["invoice"]
    return {"plan": {"invoice": invoice, "vendor": INVOICES[invoice]["vendor"]}}


def audit_amounts(state: State) -> State:
    print("amount worker: summed submitted line items", flush=True)
    lines = INVOICES[state["plan"]["invoice"]]["lines"]
    return {"amounts": {"total_cents": sum(lines)}}


def audit_policy(_state: State) -> State:
    print("policy worker: loaded independent approval rule", flush=True)
    return {"policy": {"currency": "USD", "review_threshold_cents": 6000}}


def build_graph(
    fault: PortalFault | None, channel: str | None, model: str | None, model_url: str,
    checkpointer: SqliteSaver,
):
    def browser_worker(state: State) -> State:
        print("browser worker: collecting portal evidence", flush=True)
        return {"browser_evidence": browse_invoice(state["plan"], fault, channel, model, model_url)}

    graph = StateGraph(State)
    graph.add_node("plan", plan)
    graph.add_node("audit_amounts", audit_amounts)
    graph.add_node("audit_policy", audit_policy)
    graph.add_node("browser_worker", browser_worker)
    graph.add_node("judge", judge)
    graph.add_node("manager_review", manager_review)
    graph.add_edge(START, "plan")
    for worker in ("audit_amounts", "audit_policy", "browser_worker"):
        graph.add_edge("plan", worker)
    # The fan-in fires after all three workers finish. It cannot judge partial evidence.
    graph.add_edge(["audit_amounts", "audit_policy", "browser_worker"], "judge")
    graph.add_conditional_edges("judge", review_route, {"manager_review": "manager_review", "done": END})
    graph.add_edge("manager_review", END)
    return graph.compile(checkpointer=checkpointer)


@contextmanager
def checkpoint_access(db: Path):
    # The checkpointer commits internally. Lock a companion database so the
    # read-check-resume sequence is exclusive without blocking checkpoint writes.
    lock_db = db.with_name(f"{db.name}.lock.sqlite3")
    with closing(sqlite3.connect(lock_db, timeout=5)) as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise RuntimeError("the checkpoint is busy; retry after the active command finishes") from error
            raise
        try:
            yield
        finally:
            connection.rollback()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--invoice", choices=INVOICES, default="INV-104")
    parser.add_argument("--db", type=Path, default=Path("checkpoints.sqlite3"))
    parser.add_argument("--thread", required=True)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--resume", action="store_true", help="retry unfinished workers or replay a packet")
    actions.add_argument("--status", action="store_true", help="print the last checkpoint without running workers")
    actions.add_argument("--history", action="store_true", help="show saved checkpoints in execution order")
    actions.add_argument("--decision", choices=("approve", "reject"), help="record a pending manager review")
    parser.add_argument("--require-review", action="store_true", help="pause for manager review when policy requires it")
    parser.add_argument("--reviewer", help="name to record with a review decision")
    parser.add_argument("--reason", help="reason to record with a review decision")
    parser.add_argument("--expect-evidence", help="only decide on a packet with this evidence ID")
    faults = parser.add_mutually_exclusive_group()
    faults.add_argument("--fail-browser", dest="portal_fault", action="store_const",
                        const="missing-total", help="hide the invoice total to trigger a browser timeout")
    faults.add_argument("--misreport-browser-total", dest="portal_fault", action="store_const",
                        const="wrong-total", help="display a portal total one cent above the invoice")
    parser.add_argument("--channel", help="use an installed browser channel, e.g. chrome")
    parser.add_argument("--model", help="use an Ollama model for browser link selection")
    parser.add_argument("--model-url", default="http://localhost:11434")
    args = parser.parse_args()

    existing_action = args.resume or args.status or args.history or args.decision is not None
    if args.require_review and existing_action:
        parser.error("--require-review applies when starting a new thread")
    if args.decision and not all(value and value.strip() for value in (args.reviewer, args.reason)):
        parser.error("--decision requires a nonempty --reviewer and --reason")
    if not args.decision and (args.reviewer is not None or args.reason is not None):
        parser.error("--reviewer and --reason require --decision")
    if args.expect_evidence is not None and (
        not args.decision or not re.fullmatch(r"[0-9a-f]{64}", args.expect_evidence)
    ):
        parser.error("--expect-evidence requires --decision and a 64-character lowercase hex ID")

    db = args.db.resolve()
    try:
        with checkpoint_access(db), SqliteSaver.from_conn_string(str(db)) as saver:
            graph = build_graph(args.portal_fault, args.channel, args.model, args.model_url, saver)
            config = {"configurable": {"thread_id": args.thread}}
            snapshot = graph.get_state(config)
            if existing_action and not snapshot.values:
                parser.error("no checkpoint for that thread")
            if not existing_action and snapshot.values:
                parser.error("that thread already exists; inspect or resume it")
            if args.status:
                print(json.dumps({
                    "thread": args.thread,
                    "next": list(snapshot.next),
                    "awaiting_review": bool(snapshot.interrupts),
                    "packet": snapshot.values.get("packet"),
                }, indent=2))
                return
            if args.history:
                print(json.dumps({
                    "thread": args.thread,
                    "checkpoints": checkpoint_history(graph.get_state_history(config)),
                }, indent=2))
                return
            if args.decision:
                if snapshot.next != ("manager_review",) or len(snapshot.interrupts) != 1:
                    parser.error("this thread has no pending manager review")
                response: ReviewerResponse = {
                    "decision": args.decision,
                    "reviewer": args.reviewer.strip(),
                    "reason": args.reason.strip(),
                    "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "evidence_id": review_evidence_id(snapshot.values["packet"], args.expect_evidence),
                }
                invocation = Command(resume={snapshot.interrupts[0].id: response})
            elif args.resume:
                if snapshot.interrupts:
                    parser.error("manager review is pending; use --decision with --reviewer and --reason")
                invocation = None
            else:
                invocation = {"invoice": args.invoice, "require_review": args.require_review}
            result = graph.invoke(invocation, config)
    except Exception as error:
        parser.exit(1, f"Workflow stopped: {error}\n")
    print(json.dumps(result["packet"], indent=2))


if __name__ == "__main__":
    main()
