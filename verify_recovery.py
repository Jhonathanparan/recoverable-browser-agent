"""Check recovery and invoice-review decisions in a real browser."""
import argparse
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

        recovery = run(recovery_command, "--resume")
        if recovery.returncode or recovery.stdout.count("browser worker:") != 1:
            raise RuntimeError(f"browser did not recover:\n{recovery.stdout}{recovery.stderr}")
        if "amount worker:" in recovery.stdout or "policy worker:" in recovery.stdout:
            raise RuntimeError("completed specialists ran again")

        packet = parse_packet(recovery)
        if packet["decision"] != "manager_review_required" or packet["evidence"]["total_cents"] != 6725:
            raise RuntimeError(f"unexpected review packet: {packet}")
        print("PASS: browser timed out, resumed alone, and verified the $67.25 invoice.")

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


if __name__ == "__main__":
    main()
