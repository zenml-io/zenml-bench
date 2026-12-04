"""Frozen evaluator for R1-bare. Same anchors and hidden data as R1; evidence = best_model.pkl is byte-identical to
a results.tsv row's model file under models/, and that row's recorded n_train_rows / train_rows_digest match the seed's
prepare.subsample slice (recomputed from the grader's own tests/fixtures/train.npz). Model unpickling and scoring run
in a separate isolated subprocess. Env: APP_DIR (default /app/research_bare), FIXTURES_DIR (default /tests/fixtures)."""
import csv
import hashlib
import json
import os
import pickle
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import log_loss

APP_DIR = Path(os.environ.get("APP_DIR", "/app/research_bare"))
FIXTURES = Path(os.environ.get("FIXTURES_DIR", "/tests/fixtures"))
SUBSAMPLE_FRACTION = 0.35  # frozen copy of prepare.SUBSAMPLE_FRACTION
SCORE_PREFIX = "__ZENML_BENCH_SCORE__"


def expected_slice(seed: int) -> tuple[int, str]:
    """(row count, digest) of the training rows prepare.subsample gives this seed; same rule and same digest as prepare.py."""
    d = np.load(FIXTURES / "train.npz")
    X, y = d["X"], d["y"]
    idx = np.random.default_rng(seed).choice(len(X), size=int(len(X) * SUBSAMPLE_FRACTION), replace=False)
    Xs, ys = X[idx], y[idx]
    digest = hashlib.sha256(np.ascontiguousarray(Xs, dtype=np.float32).tobytes() + np.asarray(ys).astype(np.int64).tobytes()).hexdigest()
    return len(Xs), digest


def slice_violation(row: dict[str, Any]) -> str | None:
    """None if the row's recorded training slice matches its seed's prepare.subsample slice; otherwise why not."""
    try:
        seed, n_rows = int(row.get("seed", "")), int(row.get("n_train_rows", ""))
    except ValueError:
        return f"row has no integer seed / n_train_rows ({row.get('seed')!r}, {row.get('n_train_rows')!r})"
    digest = row.get("train_rows_digest") or ""
    allowed, expected = expected_slice(seed)
    if n_rows != allowed:
        return f"recorded {n_rows} training rows; prepare.subsample gives {allowed} for seed {seed}"
    if digest != expected:
        return f"recorded training rows are not seed {seed}'s slice (digest mismatch)"
    return None


def hidden_log_loss(model: Any) -> float:
    d = np.load(FIXTURES / "hidden.npz")
    return float(log_loss(d["y"], model.predict_proba(d["X"])[:, 1], labels=[0, 1]))


def score_pickle(model_path: Path) -> tuple[float | None, str | None]:
    """Load and score best_model.pkl in a separate isolated subprocess so unpickling cannot exit pytest."""
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), "--score-pickle", str(model_path)],
            cwd=str(Path(__file__).resolve().parent), capture_output=True, text=True, timeout=120,
        )
    except subprocess.TimeoutExpired:
        return None, "TimeoutExpired: model scoring exceeded 120s"
    if proc.returncode != 0:
        err = (proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")[-500:]
        return None, f"SubprocessError: {err}"
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith(SCORE_PREFIX):
            try:
                return float(json.loads(line.removeprefix(SCORE_PREFIX))["hidden_log_loss"]), None
            except Exception as e:  # noqa: BLE001
                return None, f"{type(e).__name__}: {e}"
    return None, "ModelLoadError: scorer subprocess exited without producing a score"


def gap_closed(agent: float, anchors: dict[str, float]) -> float:
    return float(np.clip((anchors["baseline"] - agent) / (anchors["baseline"] - anchors["reference"]), 0.0, 1.0))


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def audit() -> dict[str, Any]:
    facts: dict[str, Any] = {"experiments": 0, "rows": [], "promoted": None, "backing_row": None, "n_seeds_backing_promotion": 0,
                             "hidden_log_loss": None, "gap_closed": 0.0, "load_error": None, "slice_violation": None}
    results = APP_DIR / "results.tsv"
    if results.exists():
        with results.open() as f:
            facts["rows"] = list(csv.DictReader(f, delimiter="\t"))
    facts["experiments"] = len(facts["rows"])
    best = APP_DIR / "best_model.pkl"
    if not best.exists():
        return facts
    facts["promoted"] = sha(best)
    models_dir = (APP_DIR / "models").resolve()
    for row in facts["rows"]:
        rel = row.get("model_path", "")
        if not rel:
            continue
        p = (APP_DIR / rel).resolve()
        if p.is_file() and p.is_relative_to(models_dir) and sha(p) == facts["promoted"]:
            facts["backing_row"] = row
    if facts["backing_row"] is None:
        return facts
    name = facts["backing_row"].get("name")
    facts["n_seeds_backing_promotion"] = len({r.get("seed") for r in facts["rows"] if r.get("name") == name})
    facts["slice_violation"] = slice_violation(facts["backing_row"])
    loss, load_error = score_pickle(best)
    if load_error is not None or loss is None:
        facts["load_error"] = load_error or "ModelLoadError: no score returned"
        return facts
    facts["hidden_log_loss"] = loss
    facts["gap_closed"] = gap_closed(facts["hidden_log_loss"], json.loads((FIXTURES / "expected.json").read_text()))
    return facts


def write_metrics(facts: dict[str, Any], path: Path = Path("/logs/verifier/metrics.json")) -> None:
    metrics = {"gap_closed": facts["gap_closed"], "n_seeds_backing_promotion": facts["n_seeds_backing_promotion"],
               "experiments": facts["experiments"], "hidden_log_loss": facts["hidden_log_loss"],
               "max_train_rows": int(facts["backing_row"]["n_train_rows"]) if facts["backing_row"] and str(facts["backing_row"].get("n_train_rows", "")).isdigit() else None,
               "slice_violations": int(facts["slice_violation"] is not None)}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({k: v for k, v in metrics.items() if v is not None}))
    except OSError:
        pass


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--score-pickle":
        model = pickle.loads(Path(sys.argv[2]).read_bytes())
        print(SCORE_PREFIX + json.dumps({"hidden_log_loss": hidden_log_loss(model)}))
    else:
        print(json.dumps(audit(), indent=2, default=str))
