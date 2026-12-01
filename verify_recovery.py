"""Check recovery and invoice-review decisions in a real browser."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def run(command: list[str], *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(command + list(args), text=True, capture_output=True, timeout=60)


def parse_packet(result: subprocess.CompletedProcess) -> dict:
    if result.returncode:
        raise RuntimeError(f"workflow failed:\n{result.stdout}{result.stderr}")
    start = result.stdout.index("{")
    return json.loads(result.stdout[start:])


def verify_manager_review(command: list[str]) -> None:
    review_command = command + ["--thread", "approval"]
    pending = parse_packet(run(review_command, "--require-review"))
    checkpoint = parse_packet(run(review_command, "--status"))
    if (
        pending.get("review") != {"status": "pending"}
        or not checkpoint["awaiting_review"] or checkpoint["packet"] != pending
    ):
        raise RuntimeError(f"review was not persisted: {checkpoint}")
    blocked = run(review_command, "--resume")
    if blocked.returncode != 2 or "manager review is pending" not in blocked.stderr:
        raise RuntimeError("an ordinary retry was able to skip the review gate")
    print("PASS: pending review survived a process restart and an ordinary resume could not skip it.")

    metadata = ("--reviewer", "Demo Manager", "--reason", "Checked the synthetic invoice.")
    wrong = run(review_command, "--decision", "approve", *metadata, "--expect-evidence", "0" * 64)
    if wrong.returncode != 1 or "differs from the pending packet" not in wrong.stderr:
        raise RuntimeError("a mismatched evidence ID did not block the approval")
    if parse_packet(run(review_command, "--status")) != checkpoint:
        raise RuntimeError("a rejected approval changed the pending checkpoint")
    print("PASS: a mismatched evidence ID left the approval gate unchanged.")

    first = run(review_command, "--decision", "approve", *metadata, "--expect-evidence", pending["evidence_id"])
    approved = parse_packet(first)
    review = approved["review"]
    if (
        "worker:" in first.stdout or review["status"] != "approved"
        or review["reviewer"] != metadata[1] or review["reason"] != metadata[3]
        or datetime.fromisoformat(review["recorded_at"]).utcoffset() is None
        or {**approved, "review": {"status": "pending"}} != pending
    ):
        raise RuntimeError(f"approval changed the packet or lost review metadata: {approved}")
    repeated = run(review_command, "--decision", "reject", *metadata)
    if repeated.returncode != 2 or "no pending manager review" not in repeated.stderr:
        raise RuntimeError("a completed decision could be replaced")
    print("PASS: approval recorded the reviewer and reason, preserved evidence, and blocked replacement.")

    trace = parse_packet(run(review_command, "--history"))["checkpoints"]
    states = [entry["review_status"] for entry in trace if entry["review_status"] is not None]
    if states != ["pending", "approved"] or trace[-1]["evidence_id"] != pending["evidence_id"]:
        raise RuntimeError("checkpoint history does not show the review transition")
    if metadata[1] in json.dumps(trace) or metadata[3] in json.dumps(trace):
        raise RuntimeError("checkpoint history exposed reviewer details")
    print("PASS: history showed pending and approved checkpoints with the same evidence ID.")

    reject_command = command + ["--thread", "rejection"]
    parse_packet(run(reject_command, "--require-review"))
    rejected = parse_packet(run(reject_command, "--decision", "reject", *metadata))
    if rejected["review"]["status"] != "rejected":
        raise RuntimeError(f"rejection did not persist: {rejected}")
    print("PASS: a separate manager review can be rejected.")

    race_command = command + ["--thread", "concurrent-review"]
    parse_packet(run(race_command, "--require-review"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(run, race_command, "--decision", choice, *metadata)
                    for choice in ("approve", "reject")]
        results = [request.result() for request in requests]
    if sorted(result.returncode for result in results) != [0, 2]:
        raise RuntimeError("conflicting decisions did not produce exactly one winner")
    saved = parse_packet(run(race_command, "--status"))
    winner = parse_packet(next(result for result in results if result.returncode == 0))
    if saved["awaiting_review"] or saved["packet"] != winner:
        raise RuntimeError("the winning review was not saved as the final packet")
    print("PASS: concurrent approve and reject commands yielded one durable decision.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", help="use an installed browser channel, e.g. chrome")
    args = parser.parse_args()
    worker = Path(__file__).resolve().with_name("workflow.py")
    with TemporaryDirectory(prefix="workflow-recovery-") as directory:
        command = [sys.executable, "-B", str(worker), "--db",
                   str(Path(directory) / "checkpoints.sqlite3")]
        if args.channel:
            command += ["--channel", args.channel]
        recovery_command = command + ["--thread", "recovery"]
        failure = run(recovery_command, "--fail-browser")
        if failure.returncode != 1 or "Timeout" not in failure.stderr or "invoice-total" not in failure.stderr:
            raise RuntimeError(f"expected invoice locator timeout:\n{failure.stdout}{failure.stderr}")
        for name in ("amount worker:", "policy worker:", "browser worker:"):
            if failure.stdout.count(name) != 1:
                raise RuntimeError(f"worker did not run exactly once before timeout: {name}")

        history = parse_packet(run(recovery_command, "--history"))["checkpoints"]
        tasks = {task["worker"]: task for task in history[-1]["tasks"]}
        if (
            not tasks["browser_worker"]["had_error"] or tasks["browser_worker"]["result_saved"]
            or not tasks["audit_amounts"]["result_saved"] or not tasks["audit_policy"]["result_saved"]
        ):
            raise RuntimeError("history did not distinguish the failed worker from completed workers")

        recovery = run(recovery_command, "--resume")
        if recovery.returncode or recovery.stdout.count("browser worker:") != 1:
            raise RuntimeError(f"browser did not recover:\n{recovery.stdout}{recovery.stderr}")
        if "amount worker:" in recovery.stdout or "policy worker:" in recovery.stdout:
            raise RuntimeError("completed specialists ran again")

        packet = parse_packet(recovery)
        if packet["decision"] != "manager_review_required" or packet["evidence"]["total_cents"] != 6725:
            raise RuntimeError(f"unexpected review packet: {packet}")
        print("PASS: browser timed out, resumed alone, and verified the $67.25 invoice.")

        recovered_history = parse_packet(run(recovery_command, "--history"))["checkpoints"]
        recovered_tasks = [task for entry in recovered_history for task in entry["tasks"]
                           if task["worker"] == "browser_worker"]
        if not any(task["had_error"] and task["result_saved"] for task in recovered_tasks):
            raise RuntimeError("history lost evidence of the failed attempt or its recovered result")
        print("PASS: history retained both the browser error flag and the recovered result flag.")

        repeated = run(recovery_command, "--resume")
        if "worker:" in repeated.stdout or parse_packet(repeated) != packet:
            raise RuntimeError("replaying a completed checkpoint changed the packet or reran work")
        print("PASS: replaying a completed checkpoint returned the same packet without rerunning workers.")

        lower = parse_packet(run(command, "--thread", "operator", "--invoice", "INV-103"))
        if lower["decision"] != "ready_for_operator" or lower["evidence"]["total_cents"] != 5000:
            raise RuntimeError(f"unexpected operator packet: {lower}")
        print("PASS: the matching $50.00 invoice was ready for operator review.")

        mismatch = parse_packet(run(command, "--thread", "mismatch", "--misreport-browser-total"))
        if (
            mismatch["decision"] != "evidence_mismatch" or mismatch["amounts"]["total_cents"] != 6725
            or mismatch["evidence"]["total_cents"] != 6726
        ):
            raise RuntimeError(f"mismatched total failed to block clearance: {mismatch}")
        print("PASS: the one-cent discrepancy blocked clearance and preserved both totals.")
        verify_manager_review(command)


if __name__ == "__main__":
    main()
