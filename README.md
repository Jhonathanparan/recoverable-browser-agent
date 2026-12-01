# Recoverable Browser Agent

[![Browser recovery checks](https://github.com/Jhonathanparan/recoverable-browser-agent/actions/workflows/recovery.yml/badge.svg)](https://github.com/Jhonathanparan/recoverable-browser-agent/actions/workflows/recovery.yml)

Prepare an invoice review packet from three independent checks. A Playwright browser worker navigates a fictional accounts-payable portal. Two other workers calculate the submitted total and load the approval rule. LangGraph and SQLite preserve progress across crashes and manager handoffs.

> **Verified recovery** — removing the invoice total from the portal makes the browser worker time out. Restoring the page and resuming the same run reruns the browser worker only. The completed specialists' work is retained, and a currency or amount mismatch stops review before a packet is marked ready.

## Run the recovery demo

Use Python 3.11 or later.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
python workflow.py --thread demo --fail-browser
python workflow.py --thread demo --resume
```

The first invocation exits with a timeout. The second produces a packet for invoice `INV-104`, with a verified total of $67.25, the browser navigation path, and a manager-review decision. Use a fresh thread name to run it again. Pass `--channel chrome` on both invocations to use installed Chrome in a temporary profile.

## Try a manager handoff

```bash
python workflow.py --thread approval-demo --require-review
python workflow.py --thread approval-demo --status
evidence_id="$(python workflow.py --thread approval-demo --status | python -c 'import json, sys; print(json.load(sys.stdin)["packet"]["evidence_id"])')"
python workflow.py --thread approval-demo --decision approve \
  --reviewer "Demo Manager" --reason "Verified the synthetic invoice." \
  --expect-evidence "$evidence_id"
python workflow.py --thread approval-demo --history
```

Start with a fresh thread name. The first call pauses the matching $67.25 invoice at manager review. The inspection command returns the saved evidence and pending state. The approval records the reviewer, reason and UTC time alongside the original policy decision and evidence. Pass `--expect-evidence` with the ID you reviewed to reject a decision if its target differs from the current packet. Use `reject` to record a rejection on a separate pending thread. This local demo records a reviewer name supplied by the operator. In a deployment that name would come from an authenticated identity.

`--history` reads saved checkpoints without rerunning workers. A recovered browser task can show both an earlier error and a saved result. The history shows decision states and evidence IDs and omits raw errors and review notes so it is easier to share and inspect.

## Verify the review decisions

`python verify_recovery.py` runs the following checks against a temporary database in a real browser. Add `--channel chrome` to use installed Chrome.

| Scenario | Expected result |
| --- | --- |
| Invoice total disappears | The browser times out. A restart resumes only that worker and routes the verified $67.25 invoice to manager review. |
| Completed checkpoint replays | The packet is identical and all three workers are skipped. |
| Portal and invoice both show $50.00 | The packet is ready for operator review. |
| Portal reports $67.26 for a $67.25 invoice | The packet records both totals and reports an evidence mismatch. |
| Manager review is pending across processes | Status shows the saved packet, and a plain resume is refused until a decision is provided. |
| Manager approves or rejects | The recorded decision preserves the original evidence. A completed decision cannot be replaced. |
| Approval targets a different evidence ID | The approval is refused and the pending checkpoint is preserved. |
| Checkpoint history is inspected | It shows the recovered browser result and the pending-to-approved transition without raw errors or reviewer details. |
| Two commands try to decide at once | One decision is persisted and the other command reports that review has already ended. |

To reproduce the discrepancy directly, run `python workflow.py --thread mismatch --misreport-browser-total`.

## Architecture

```mermaid
flowchart LR
    P[Planner] --> B[Browser worker]
    P --> A[Amount worker]
    P --> R[Policy worker]
    B --> J[Evidence reviewer]
    A --> J
    R --> J
    J -->|No manager pause| O[Review packet]
    J -->|When enabled and required| H[Pause for manager]
    H --> O
```

The browser worker owns navigation and evidence capture. The reviewer compares invoice identity, currency, and integer amounts before applying the approval threshold. The graph pauses only after all checks finish and the policy calls for review. A companion SQLite lock protects the check-and-resume sequence from competing local writers using the same checkpoint database.

- [Browser adapter](browser_worker.py) captures the portal evidence and bounds model navigation.
- [Review rules](review.py) reconcile the evidence and record the manager's decision.
- [Workflow](workflow.py) connects the workers, persists state, and handles execution from the CLI.
- [History](history.py) presents the saved checkpoints as a reviewable trace.

The browser works from the current page heading and visible links. Default link selection uses repeatable rules. With a running [Ollama](https://docs.ollama.com/api/chat) server, `--model qwen2.5:3b` delegates each link selection to a model. The worker validates each proposed index, rejects loops, and has a fixed step budget. Playwright serves fixture pages in memory and blocks traffic to other origins. The workflow emits a review packet.

The model-driven run completed in Chrome using the path `/` → `/vendors` → `/vendors/cedar` → `/invoices/INV-104`. The automatic recovery check uses the default rules so the timeout is repeatable.

[LangGraph graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) · [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) · [Playwright library](https://playwright.dev/python/docs/library)
