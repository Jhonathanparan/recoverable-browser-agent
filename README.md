# Recoverable Browser Agent

Prepare an invoice review packet using a planner, three parallel workers, and an independent reviewer. The browser worker navigates a synthetic accounts-payable portal in Chromium. Two other workers check the invoice arithmetic and approval threshold. LangGraph saves progress in SQLite.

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

## Verify the review decisions

`python verify_recovery.py` runs four checks against a temporary database in a real browser. Add `--channel chrome` to use installed Chrome.

| Scenario | Expected result |
| --- | --- |
| Invoice total disappears | The browser times out. A restart resumes only that worker and routes the verified $67.25 invoice to manager review. |
| Completed checkpoint replays | The packet is identical and all three workers are skipped. |
| Portal and invoice both show $50.00 | The packet is ready for operator review. |
| Portal reports $67.26 for a $67.25 invoice | The packet records both totals and reports an evidence mismatch. |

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
    J --> O[Review packet]
```

The browser works from the current page heading and visible links. Default link selection uses repeatable rules. With a running [Ollama](https://docs.ollama.com/api/chat) server, `--model qwen2.5:3b` delegates each link selection to a model. The worker validates each proposed index, rejects loops, and has a fixed step budget. Playwright serves fixture pages in memory and blocks traffic to other origins. The workflow emits a review packet.

The model-driven run completed in Chrome using the path `/` → `/vendors` → `/vendors/cedar` → `/invoices/INV-104`. The automatic recovery check uses the default rules so the timeout is repeatable.

[LangGraph graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) · [Playwright library](https://playwright.dev/python/docs/library)
