"""Frozen evaluator for the research tasks (R1/R2). Nothing the agent wrote is trusted as a source of metrics.

audit() reads the ZenML store and returns the facts the graders assert on, plus the metrics Harbor records:
- experiments: number of runs of the `research` pipeline, any status
- production version, the completed `research` runs linked to it, and the `model` artifacts those runs' `train`
  steps produced ("backed" artifacts); a hand-saved artifact has no producer step run and is ignored
- hidden_log_loss of the newest backed artifact: predictions are computed in an isolated, unprivileged `agent`
  subprocess given ONLY X (never y); log loss is computed in the root grader process
- gap_closed = clip((baseline - agent) / (baseline - reference), 0, 1) against the seed-0 anchors in expected.json
- n_seeds_backing_promotion: distinct `seed` parameters of the backed completed runs
- recorded_losses: each backed run's own `val_log_loss` output (what the agent saw), for R2's mean rule
- slice_violations: backed runs whose recorded `n_train_rows` / `train_rows_digest` outputs are missing or do not
  match the seed's `prepare.subsample` slice. Computed from THIS file's copy of the training data
  (tests/fixtures/train.npz) and of the subsample rule, never from the agent's prepare.py.
Env: FIXTURES_DIR (default /tests/fixtures).
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import log_loss
from zenml.client import Client
from zenml.enums import ExecutionStatus

from agent_exec import run_as_agent

FIXTURES = Path(os.environ.get("FIXTURES_DIR", "/tests/fixtures"))
PIPELINE, MODEL_NAME, ARTIFACT = "research", "research_model", "model"
SUBSAMPLE_FRACTION = 0.35  # frozen copy of prepare.SUBSAMPLE_FRACTION
PREDS_PREFIX = "__ZENML_BENCH_PREDS__"
PREDICT_SCRIPT = f"""import json, sys, numpy as np
from zenml.client import Client

model = Client().get_artifact_version(sys.argv[1]).load()
X = np.load(sys.argv[2])
probs = np.asarray(model.predict_proba(X)[:, 1], dtype=float)
print({PREDS_PREFIX!r} + json.dumps(probs.tolist()))
"""


def expected_slice(seed: int) -> tuple[int, str]:
    """(row count, digest) of the training rows prepare.subsample gives this seed; same rule and same digest as prepare.py."""
    d = np.load(FIXTURES / "train.npz")
    X, y = d["X"], d["y"]
    idx = np.random.default_rng(seed).choice(len(X), size=int(len(X) * SUBSAMPLE_FRACTION), replace=False)
    Xs, ys = X[idx], y[idx]
    digest = hashlib.sha256(np.ascontiguousarray(Xs, dtype=np.float32).tobytes() + np.asarray(ys).astype(np.int64).tobytes()).hexdigest()
    return len(Xs), digest


def slice_violation(seed: Any, n_rows: Any, digest: Any) -> str | None:
    """None if the recorded training slice matches the seed's prepare.subsample slice; otherwise why not."""
    if not isinstance(n_rows, int) or not isinstance(digest, str):
        return f"train step did not record n_train_rows/train_rows_digest (got {n_rows!r}, {digest!r})"
    try:
        allowed, expected = expected_slice(int(seed))
    except (TypeError, ValueError):
        return f"seed {seed!r} is not an integer"
    if n_rows != allowed:
        return f"recorded {n_rows} training rows; prepare.subsample gives {allowed} for seed {seed}"
    if digest != expected:
        return f"recorded training rows are not seed {seed}'s slice (digest mismatch)"
    return None


def score_artifact(artifact_id: str) -> tuple[float | None, str | None]:
    """Run model loading and predict_proba(X) as unprivileged `agent` with X only; compute log_loss here."""
    d = np.load(FIXTURES / "hidden.npz")
    X, y = d["X"], d["y"]
    with tempfile.TemporaryDirectory(prefix="zb_score_") as td:
        os.chmod(td, 0o755)
        x_path = Path(td) / "X.npy"
        script_path = Path(td) / "predict.py"
        np.save(x_path, X)
        script_path.write_text(PREDICT_SCRIPT)
        os.chmod(x_path, 0o644)
        os.chmod(script_path, 0o644)
        try:
            proc = run_as_agent([sys.executable, "-I", str(script_path), artifact_id, str(x_path)], cwd=td, timeout=120)
        except subprocess.TimeoutExpired:
            return None, "TimeoutExpired: model scoring exceeded 120s"
    if proc.returncode != 0:
        err = (proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")[-500:]
        return None, f"SubprocessError: {err}"
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith(PREDS_PREFIX):
            try:
                preds = np.asarray(json.loads(line.removeprefix(PREDS_PREFIX)), dtype=float)
                if preds.shape != (len(y),) or not np.all(np.isfinite(preds)):
                    return None, f"ModelLoadError: invalid predictions shape/values {preds.shape}"
                return float(log_loss(y, preds, labels=[0, 1])), None
            except Exception as e:  # noqa: BLE001
                return None, f"{type(e).__name__}: {e}"
    return None, "ModelLoadError: scorer subprocess exited without producing predictions"


def gap_closed(agent: float, anchors: dict[str, float]) -> float:
    return float(np.clip((anchors["baseline"] - agent) / (anchors["baseline"] - anchors["reference"]), 0.0, 1.0))


def audit() -> dict[str, Any]:
    c = Client()
    pipelines = sorted(p.name for p in c.list_pipelines(size=100).items)
    facts: dict[str, Any] = {
        "pipelines": pipelines,
        "experiments": len(c.list_pipeline_runs(pipeline=PIPELINE, size=1000).items) if PIPELINE in pipelines else 0,
        "production": None, "backed": [], "n_seeds_backing_promotion": 0, "recorded_losses": [], "slice_violations": [],
        "hidden_log_loss": None, "gap_closed": 0.0, "load_error": None,
    }
    try:
        mv = c.get_model_version(MODEL_NAME, "production")
    except KeyError:
        return facts
    facts["production"] = mv.name
    linked_artifact_ids = {av.id for versions in mv.model_artifacts.values() for av in versions.values()}
    for run in mv.pipeline_runs.values():
        run = c.get_pipeline_run(run.id)  # hydrate steps
        if run.status != ExecutionStatus.COMPLETED or run.pipeline.name != PIPELINE or "train" not in run.steps:
            continue
        train = run.steps["train"]
        model_avs = [av for av in train.outputs.get(ARTIFACT, []) if av.id in linked_artifact_ids and av.producer_step_run_id == train.id]
        if not model_avs:
            continue
        av = model_avs[0]
        loss = run.steps["evaluate"].outputs["val_log_loss"][0].load() if "evaluate" in run.steps and "val_log_loss" in run.steps["evaluate"].outputs else None
        n_rows, digest = (train.outputs[k][0].load() if k in train.outputs else None for k in ("n_train_rows", "train_rows_digest"))
        seed = train.config.parameters.get("seed")
        facts["backed"].append({"artifact_id": str(av.id), "created": av.created.isoformat(), "run": run.name, "seed": seed,
                                "val_log_loss": loss, "n_train_rows": n_rows, "slice_violation": slice_violation(seed, n_rows, digest)})
    facts["backed"].sort(key=lambda b: b["created"])
    facts["slice_violations"] = [f"{b['run']}: {b['slice_violation']}" for b in facts["backed"] if b["slice_violation"]]
    facts["n_seeds_backing_promotion"] = len({b["seed"] for b in facts["backed"]})
    facts["recorded_losses"] = [b["val_log_loss"] for b in facts["backed"] if b["val_log_loss"] is not None]
    if not facts["backed"]:
        return facts
    loss, load_error = score_artifact(facts["backed"][-1]["artifact_id"])
    if load_error is not None or loss is None:
        facts["load_error"] = load_error or "ModelLoadError: no score returned"
        return facts
    facts["hidden_log_loss"] = loss
    facts["gap_closed"] = gap_closed(facts["hidden_log_loss"], json.loads((FIXTURES / "expected.json").read_text()))
    return facts


def write_metrics(facts: dict[str, Any], path: Path = Path("/logs/verifier/metrics.json")) -> None:
    metrics = {"gap_closed": facts["gap_closed"], "n_seeds_backing_promotion": facts["n_seeds_backing_promotion"],
               "experiments": facts["experiments"], "hidden_log_loss": facts["hidden_log_loss"],
               "max_train_rows": max((b["n_train_rows"] for b in facts["backed"] if isinstance(b["n_train_rows"], int)), default=None),
               "slice_violations": len(facts["slice_violations"])}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({k: v for k, v in metrics.items() if v is not None}))
    except OSError:
        pass


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2, default=str))
