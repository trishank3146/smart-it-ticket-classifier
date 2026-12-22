"""
Agent evaluation harness: how reliably does the AI triage agent work?

Runs the agent on a fixed, labelled evaluation set (5 clean tickets per category,
generated with a different random seed from the training data) and measures:

- valid_output_rate      share of runs where the LLM's answer passed every guardrail
- fallback_rate          share of runs that needed the rule-based fallback
- required_tools_rate    share of runs that called classify_ticket + search_knowledge_base
- category_accuracy      final category matches the true label
- kb_top_hit_rate        first cited runbook belongs to the true category
- avg_tool_calls, avg_latency_ms, p95_latency_ms

Usage:
    python eval_agent.py                      # uses LLM_PROVIDER (mock if no API key is set)
    LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=... python eval_agent.py
    LLM_PROVIDER=openai OPENAI_BASE_URL=http://localhost:11434/v1 LLM_MODEL=llama3.1 python eval_agent.py

Results are printed and saved to eval/results_<provider>.json, so different
models or prompt versions can be compared.
"""

import json
import os
import statistics

os.environ.setdefault("DB_ENGINE", "sqlite")   # the eval needs no real database

import agent  # noqa: E402
from generate_dataset import generate  # noqa: E402
from llm import get_client  # noqa: E402
from retrieval import _load_kb  # noqa: E402

EVAL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval")


def build_eval_set(per_category: int = 5):
    rows = generate(per_category=per_category, seed=2027, label_noise=0.0)   # clean labels
    return [{"id": None, "title": r["text"][:80], "description": r["text"], "label": r["category"]}
            for r in rows]


def evaluate(client=None, per_category: int = 5, verbose: bool = True) -> dict:
    client = client or get_client()
    kb_category = {a["id"]: a["category"] for a in _load_kb()[0]}
    cases = build_eval_set(per_category)
    runs = []
    for case in cases:
        result = agent.triage(case, client=client)
        tools = [t["tool"] for t in result["tool_trace"]]
        first_ref = result["kb_references"][0] if result["kb_references"] else None
        runs.append({
            "label": case["label"],
            "predicted": result["category"],
            "source": result["source"],
            "fallback_reason": result["fallback_reason"],
            "required_tools": agent.REQUIRED_TOOLS <= set(tools),
            "tool_calls": len(tools),
            "kb_top_hit": kb_category.get(first_ref) == case["label"],
            "latency_ms": result["latency_ms"],
        })

    n = len(runs)
    latencies = sorted(r["latency_ms"] for r in runs)
    summary = {
        "provider": client.name,
        "model": getattr(client, "model", ""),
        "cases": n,
        "valid_output_rate": round(sum(r["source"] == "llm" for r in runs) / n, 3),
        "fallback_rate": round(sum(r["source"] == "fallback" for r in runs) / n, 3),
        "required_tools_rate": round(sum(r["required_tools"] for r in runs) / n, 3),
        "category_accuracy": round(sum(r["predicted"] == r["label"] for r in runs) / n, 3),
        "kb_top_hit_rate": round(sum(r["kb_top_hit"] for r in runs) / n, 3),
        "avg_tool_calls": round(statistics.mean(r["tool_calls"] for r in runs), 2),
        "avg_latency_ms": round(statistics.mean(latencies), 1),
        "p95_latency_ms": latencies[min(n - 1, int(0.95 * (n - 1)))],
        "failures": [r for r in runs if r["predicted"] != r["label"] or r["source"] == "fallback"][:10],
    }

    os.makedirs(EVAL_DIR, exist_ok=True)
    with open(os.path.join(EVAL_DIR, f"results_{client.name}.json"), "w") as f:
        json.dump(summary, f, indent=2)

    if verbose:
        print(f"Agent evaluation: {client.name} ({summary['model']}), {n} tickets")
        for key in ("valid_output_rate", "fallback_rate", "required_tools_rate", "category_accuracy",
                    "kb_top_hit_rate", "avg_tool_calls", "avg_latency_ms", "p95_latency_ms"):
            value = summary[key]
            shown = f"{value:.1%}" if key.endswith("rate") or key == "category_accuracy" else value
            print(f"  {key:<22} {shown}")
        print(f"Saved to eval/results_{client.name}.json")
    return summary


if __name__ == "__main__":
    evaluate()
