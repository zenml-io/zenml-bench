#!/usr/bin/env bash
# Verifier entrypoint. Runs pytest from /tests in isolated mode, validates junit.xml, and writes reward.json.
set -uo pipefail
TESTS_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="${VERIFIER_LOG_DIR:-/logs/verifier}"
mkdir -p "$LOG_DIR"
if [ "$(id -u)" -eq 0 ]; then
  chmod 700 "$TESTS_DIR" "$LOG_DIR"
  [ -d /var/lib/zenml-bench ] && chmod 700 /var/lib/zenml-bench
fi
rm -f "$LOG_DIR/metrics.json" "$LOG_DIR/junit.xml" "$LOG_DIR/reward.json" "$LOG_DIR/reward.txt"
PY="/usr/local/bin/python"
[ -x "$PY" ] || PY="$(command -v python)"
cd "$TESTS_DIR"
"$PY" -I -m pytest --noconftest -c /dev/null -q "$TESTS_DIR/test_artifact_retrieval_hard.py" -p no:cacheprovider --junitxml="$LOG_DIR/junit.xml" 2>&1 | tee "$LOG_DIR/pytest.log"
status=${PIPESTATUS[0]}
if [ "$status" -ne 0 ] && [ "$status" -ne 1 ]; then
  exit "$status"
fi
"$PY" -I - "$status" 5 "$LOG_DIR" <<'PY'
import json, sys, xml.etree.ElementTree as ET
from pathlib import Path

status, expected = int(sys.argv[1]), int(sys.argv[2])
log_dir = Path(sys.argv[3])

def junit_all_passed(path: Path, expected_count: int) -> bool:
    if not path.is_file():
        return False
    try:
        root = ET.fromstring(path.read_text())
    except Exception:
        return False
    cases = root.findall(".//testcase")
    return len(cases) == expected_count and all(
        c.find("failure") is None and c.find("error") is None and c.find("skipped") is None
        for c in cases
    )

reward = 1 if (status == 0 and junit_all_passed(log_dir / "junit.xml", expected)) else 0
metrics = {}
try:
    raw = json.loads((log_dir / "metrics.json").read_text())
    if isinstance(raw, dict):
        metrics = {k: v for k, v in raw.items() if k != "reward"}
except Exception:
    pass
(log_dir / "reward.json").write_text(json.dumps({**metrics, "reward": reward}))
PY
exit 0
