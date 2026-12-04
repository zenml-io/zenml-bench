# Decisions and resolved "(verify)" items

One entry per decision, dated, newest at the bottom. When a "(verify)" item from the brief is checked, record what was actually found, including the command or code that showed it.

## 2026-09-09 — pins

- ZenML `0.96.4` (latest on PyPI today). Its classifiers list Python 3.10–3.14; we use **Python 3.14**.
- Harbor `0.22.0` (latest on PyPI today). Not yet installed or exercised.
- Local dev install must be `zenml[local]`, not bare `zenml`. Since some release before 0.96 the SQLite store's dependencies (`sqlmodel` and friends) moved into the `local` extra; bare `zenml` raises `ImportError` on first client use unless connected to a server. The base image must install `zenml[local]==<pin>`.

## 2026-09-09 — env var for an isolated config

`ZENML_CONFIG_PATH` is the variable (confirmed in `zenml/constants.py`: `ENV_ZENML_CONFIG_PATH = "ZENML_CONFIG_PATH"`). Pointing it at a fresh directory gives a fresh SQLite store, fresh default stack, and no contact with the user's real config. `ZENML_ANALYTICS_OPT_IN=false` also confirmed as the analytics switch.

## 2026-09-09 — B3 stale-cache: the fault and three verified fixes (Level 0 spike)

Spike run locally on the `shared/projects/nightly` project, sequence of datasets **a, a, b, b, c** copied to `data/train.csv` between runs, each fix in its own fresh store. Statuses read back with `Client().list_pipeline_runs(pipeline="nightly_training")` and `run.steps[name].status`.

**Unfixed project** (`load_data(path: str)`): run 1 completed, runs 2–5 all `cached`, score stuck at dataset a's value (0.9111) even after b and c were copied in. Fault reproduced.

**All three fixes below produced the target pattern**: run 1 completed → run 2 cached → run 3 completed → run 4 cached → run 5 completed, with scores 0.9111 / 0.9111 / 0.7611 / 0.7611 / 0.7778, and `train` cached exactly when `load_data` was cached.

1. **Brief's reference**: uncached `content_hash(path) -> str` step whose output is passed into `load_data(path, digest)`. Works with the *default* cache policy on `load_data`.
2. `@step(cache_policy=CachePolicy(file_dependencies=["data/train.csv"]))` on `load_data`. Path is relative to the source root (the `zenml init` directory).
3. `@step(cache_policy=CachePolicy(cache_func=data_digest))` where `data_digest()` returns the file's sha256.

**Why fix 1 works despite the digest being a new artifact version every run** (this was the risk the brief flagged): ZenML's cache key uses an input artifact's *content hash* when the materializer can compute one, and only falls back to the artifact *ID* when it cannot. Observed: run 1 and run 2 produced digest artifacts with different IDs (`de213353` v1, `59f79a77` v2) but identical `content_hash`, and `load_data` got the identical `cache_key` (`9361e38dbb`) in both runs. The docs' phrase "artifact values or IDs" means values first, IDs as fallback. Built-in materializers (str, pandas DataFrame) support content hashing.

Consequences for the task: the grader's expected statuses are exactly the pattern above; `solution/solve.sh` can be fix 1 and `solution/alternatives/` gets fixes 2 and 3; `disable_train_cache.sh` and `disable_all_caching.sh` shortcuts will fail the "run 2 / run 4 cached" checks; `hardcode_score.sh` will fail the dataset-c check. Fixture scores at this pin: a=0.9111, b=0.7611, c=0.7778 (accuracy, `LogisticRegression(max_iter=1000)`, 30% test split, `random_state=0`).

Open: whether `train` being cached in run 2 relies on the pandas materializer's content hash or on the same artifact ID (the `load_data` output *was* the same artifact in run 2 because `load_data` was cached, so both would give the same answer here). Not load-bearing for B3 but worth knowing for B4 (nondeterministic step).

## 2026-09-09 — which artifact types hash by content (resolves the "open" note above)

`compute_content_hash` is implemented by the built-in materializers (str/int/float/bool/bytes/list/dict…), cloudpickle, dataclass, pydantic, uuid, structured-string. The **pandas integration materializer does not implement it**, so a DataFrame input falls back to its artifact ID in the cache key. Observed consequence: `enable_cache=False` on `load_data` alone makes `train` rerun every time (new DataFrame artifact each run), so it is **not** a valid B3 fix; it is now the `disable_load_cache_only.sh` shortcut. A fitted sklearn model *did* hash by content (`evaluate` stayed cached after `train` reran with identical data), so the model is going through a content-hashing materializer.

## 2026-09-09 — B3 grader design

- Cache-hit assertions are on `train` only (the step the instruction names as expensive), not on `load_data`. Principle: outcome not method; a fix that re-reads a 92 KB CSV every run but reuses training is a working nightly pipeline. In practice this admits no extra solution at this pin (see above), but the grader should not depend on that.
- The grader runs the agent's entrypoint itself (`python run.py`, from `/app/nightly`) five times against its own fixtures a, a, b, b, c and reads the runs it created. Tampering with the store beforehand cannot help, so B3 grades in the same container; no separate verifier box needed.
- Entrypoint is `python run.py`, not `uv run python run.py` as the brief drafted: the image installs into system Python and `uv` would be one more moving part with no benefit.
- Local four-checks result (no Docker): oracle 1, noop 0, `file_dependencies.sh` 1, `cache_func.sh` 1, all four shortcuts 0. Run with `scripts/grade_local.sh tasks/b3-stale-cache [patch.sh]`.
- Docs snapshot in the base image is `llms-full.txt` fetched at build time (latest, not version-pinned). Open: pin it to the 0.96.4 docs.

## 2026-09-09 — Harbor 0.22.0: what the brief got wrong, and what we rely on

Established by installing `harbor==0.22.0` (`uv tool install`) and running a hello task, then B3, with the `oracle` and `nop` agents. Corrections to brief §3.2:

- Local task dirs run with `harbor run -p <dir>`; `-t` is a registry task name. Attempts: `-k`, concurrency: `-n`, output: `-o <dir> --job-name <name>`. Harbor refuses to reuse a job dir whose `lock.json` differs; delete it first.
- The do-nothing agent is called `nop`.
- Reward: the verifier reads `/logs/verifier/reward.json` first and falls back to `reward.txt`. Extra numeric keys in the JSON become metric columns in `result.json`. So research tasks can write `{"reward": 0|1, "gap_closed": x, ...}` exactly as the brief planned.
- `tests/` is uploaded to `/tests` after the agent finishes and `test.sh` runs as the image's default user (root) from the image's `WORKDIR`. `/solution` exists only during oracle runs. In `[verifier] environment_mode = "separate"` Harbor does **not** upload tests; the verifier image must already contain `/tests/test.sh`.
- `[[mcp_servers]]` is `[[environment.mcp_servers]]`. Timeouts are per section (`[agent].timeout_sec`, `[verifier].timeout_sec`). There is no task-level `skills/` convention: skills come from `harbor run --skill <dir|org/repo@ref>` or `[environment].skills_dir` inside the image. The "+ skill" condition is therefore a run-time flag, not a task variant.
- **There is no Harbor LLM proxy.** API keys are passed into the container as env vars. Under `no-network` the agent cannot reach its model. The documented pattern is `[environment] network_mode = "no-network"` plus `[agent] network_mode = "allowlist"` / `allowed_hosts`, or `--allow-agent-host api.anthropic.com` at run time (agent phase only). Agent *installation* happens in the setup phase under the baseline policy, so the image must pre-install the agent or its dependencies.
- **Blocker on this Mac:** Docker Desktop's VM kernel lacks `CONFIG_NFT_FIB_INET`, which Harbor's egress sidecar needs, so `no-network` and `allowlist` are rejected outright. Only `public` runs locally. Options: OrbStack/Colima as the Docker runtime on macOS, or run restricted-network tasks on Linux CI / Modal / Daytona. `task.toml` says `public` until this is decided.
- Base image now pre-installs `nodejs npm procps` (claude-code, codex), `ripgrep` (codex), `tmux` (terminus-2) so agent setup does not need network.
- Harbor builds the task image with `environment/` as the build context, so a task must be self-contained. `scripts/sync_project.sh <project> <task>` copies `shared/projects/<project>` into `environment/<project>`; the copy is committed (Harbor registry pulls task dirs) but `shared/projects/` stays the source of truth.
- Job output: `jobs/<job>/<task>__<id>/{result.json, trial.log, agent/, verifier/}`; the reward is at `result.json` → `verifier_result.rewards.reward`. LLM agents write `agent/trajectory.json` in ATIF format (Harbor RFC 0001); `analyse_trajectories.py` parses that.
- B3 through Harbor: oracle 1.0, nop 0.0 (matches `grade_local.sh`).

## 2026-09-09 — sealed network works under OrbStack; agents baked into the image; baseline models

- OrbStack (installed via Homebrew) provides a Docker runtime whose kernel supports Harbor's egress control. `docker context use orbstack` / `docker context use desktop-linux` switches between the two runtimes; images are per-runtime, so rebuild `zenml-bench/base` after switching. B3 now declares `[environment] network_mode = "no-network"` and `[agent] network_mode = "allowlist"` with the model API hosts. A probe task confirmed `curl https://pypi.org` fails inside the container (exit 35) under this policy.
- Harbor installs agent CLIs during setup, which runs under the sealed baseline policy, but both `claude-code` and `codex` skip the install when the binary is already on PATH. The base image now runs `npm install -g @anthropic-ai/claude-code@latest @openai/codex@latest` (today: Claude Code 2.1.266, codex-cli 0.153.4). This pins agent versions per image build; bump deliberately.
- Harbor requires `-m <model>` for Codex ("Model name is required"). First baseline models: `codex` → `gpt-5.6-terra` (named on OpenAI's Codex models page as the replacement for the retired `gpt-5.4`), `claude-code` → `claude-opus-5`. Both confirmed available to the keys in `.env` via the providers' `/v1/models` endpoints.
- "+ skill" condition: `zenml-io/skills` is laid out as plugins (`skills/<plugin>/skills/<skill>/SKILL.md`), so Harbor's `org/name` shorthand does not find them. `run_baselines.py` clones the repo at pinned commit `e8534cad` into `.skills-cache/` and passes `zenml-pipeline-authoring` and `zenml-quick-wins` via `--skill`.
- Grader rule learned from the first Codex trial (see findings.md): the ZenML store is shared between the agent and the grader, so only assert "step executed" on inputs the agent has never seen.

## 2026-09-09 — B9 modernise-old-api: what 0.96.4 does with 0.4x code

- Gone outright: `zenml.steps.BaseParameters`, `zenml.steps.Output`, `zenml.pipelines.BasePipeline`, `zenml.post_execution`. Still importable: `zenml.steps.step`, `zenml.pipelines.pipeline`, `BaseStep`, `StepContext`. So an old project fails at import, and the grader's "no deprecated symbols" check is automatic: if it runs, they are gone.
- The offline docs include the 0.39.1 → 0.41.0 migration guide, so the task is docs-solvable; expected to saturate like B3. It stays as the regression task for the "unlearn old API" category.
- Trap kept in the task: a step annotated `Tuple[Annotated[...], ...]` that `return`s a function call (not a literal tuple) is treated by ZenML as **one** output (`has_tuple_return` inspects the function's source for a tuple literal). The legacy code returns `train_test_split(...)` directly; a mechanical conversion hits `StepInterfaceError: Unable to unpack step artifact` at run time.
- Grader must defeat the agent's own cache: `load_data()` has no inputs so every rerun is a cache hit. The grader expires every existing step run as a cache candidate with `Client().update_step_run(id, cache_expires_at=now)` (documented API) before each of its runs. Fixture scores with test_size=0.25, C=0.5: a=0.9067, c=0.7467; with defaults (0.3, 1.0): a=0.9056, c=0.75, so dropped parameters are detectable at 1e-4.
- Parameters are checked by value inside the recorded step parameters, flattened, so both plain-argument and pydantic-model parameter styles pass.

## 2026-09-09 — B7 kubernetes-settings: how to grade Kubernetes config with no cluster (tier C1)

- On a local stack ZenML **drops** orchestrator settings that don't belong to the active orchestrator's flavor at compile time (warning "Not including stack component settings with key …"), whether keyed `orchestrator` or `orchestrator.kubernetes`. They never reach the run record. Resource settings *are* recorded (with a warning that the local orchestrator ignores them). So the run record cannot be the grader.
- Registering a Kubernetes orchestrator against the local SQLite store works (warning only: "component running remotely while connected to the local database"). The task image registers `k8s` (flavor kubernetes), `reg` (default container registry) and `k8s-stack`; the active stack stays `default`.
- Grader = dry-run compile: import `pipeline.training_pipeline`, apply `config.yaml` the way `run.py` does (`pipe._parse_config_file(...)` → `PipelineRunConfiguration`, plus `with_options(config_path=...)`), `pipe.prepare()`, then `Compiler().compile(pipeline, stack=Stack.from_model(Client().get_stack("k8s-stack")), run_configuration)`. In the compiled deployment the settings key is renamed to `orchestrator:<component-name>` (`orchestrator:k8s`), stored as a generic `BaseSettings`; re-validate with `KubernetesOrchestratorSettings.model_validate(raw.model_dump())`.
- Pipeline-level `pod_settings` are merged into every step at compile, so "only `train` gets the GPU" is checked by asserting the other steps have none.
- `ResourceSettings.memory` rejects Kubernetes quantities like `8Gi` (`SettingsResolvingError`) and wants `8GB`; `KubernetesPodSettings.resources` takes `8Gi`. Both forms are accepted by the grader (the orchestrator honours both). Kept as a realistic trap; the instruction says "8Gi".
- Base image now installs the `kubernetes` client (needed by the settings classes).

## 2026-09-09 — solution scripts under `verify_task.py`

A shortcut or alternative that builds on the reference must not call `../../solution/solve.sh`: inside Harbor the script *is* `/solution/solve.sh` and it recurses until the container is killed (observed: "shell level (1000) too high"). `verify_task.py` now copies the real reference to `solution/reference.sh` in the temp task, and scripts use `REF="$HERE/reference.sh"; [ -f "$REF" ] || REF="$HERE/../../solution/solve.sh"`. Crashed trials show as `nan` rewards (FAIL) rather than crashing the verifier.

## 2026-09-09 — B7 correction: `pod_settings.service_account_name` is a dead field

`KubernetesPodSettings` has no `service_account_name` field. ZenML's settings models accept unknown keys silently, so `pod_settings: {service_account_name: …}` validates, shows up in `model_dump()`, and is never read: `build_pod_manifest` takes `service_account_name` from `KubernetesOrchestratorSettings.step_pod_service_account_name or .service_account_name` (entrypoint line ~526), and `add_pod_settings` applies node selectors, resources, tolerations etc. but no service account. The first B7 reference and grader both used the dead field; every agent in the first baseline used `step_pod_service_account_name` (found by reading ZenML's source under site-packages, since neither the docs snapshot nor the skill mentions it) and was marked wrong. Fixed: reference and `code_settings.sh` use `step_pod_service_account_name`; grader accepts `step_pod_service_account_name` or the top-level `service_account_name` (which the orchestrator-pod check then rejects); `dead_field_service_account.sh` is a shortcut that must score 0. Also `ResourceSettings.memory` accepts `8GB`, `8GiB`, `8192MB`; rejects `8Gi`, `8G`.

Lesson for authoring: a reference solution must be checked against the code path that consumes the setting, not only against "does it validate". Settings that validate are not settings that work.

## 2026-09-09 — R1 research loop: where the project lives and what the Model Control Plane records

- The brief's `envs/research/` is `shared/projects/research/`, like every other project; `scripts/sync_project.sh research tasks/r1-improve-within-budget` copies it. `make_data.py` (excluded from the sync) regenerates `data/train.npz`, `data/val.npz`, the grader's `tests/fixtures/hidden.npz` and `expected.json`. Tabular scikit-learn was chosen over a character-level LM; measurements and the reason are in `docs/research-noise.md`.
- **Attaching runs to a model version.** `research.with_options(model=Model(name="research_model", version="<config name>"))(...)` creates the version on the first run and *reuses* it on later runs with the same name: observed one version `baseline` with two linked runs (seeds 0 and 1) and two `model` artifacts (versions 1 and 2). `mv.pipeline_runs` (hydrated) lists them; `mv.model_artifacts["model"]` maps artifact-version number to the artifact.
- **Which artifact "is" the version's model.** `mv.get_model_artifact("model")` returns the most recently produced one. The grader does the same but only among artifacts a completed run produced (see below).
- **Metadata on the version is last-writer-wins.** `log_metadata({"val_log_loss": x}, infer_model=True)` inside `evaluate` writes to the model version's `run_metadata`; a second run on another seed overwrote it (0.6584 became 0.6603). Per-run values survive as each run's `evaluate` step output (`run.steps["evaluate"].outputs["val_log_loss"][0].load()`), which is what the grader and the README read. Data outputs of a *cached* `prepare_data` are still linked to the version as data artifacts.
- **Promotion.** `mv.set_stage("production")` raises `RuntimeError` if another version already holds the stage unless `force=True`; with force the previous production version becomes `archived`. `Client().get_model_version("research_model", "production")` (or `ModelStages.PRODUCTION`) returns the current one and raises `KeyError` when the stage is empty. CLI: `zenml model version update research_model <name> --stage production --force`. `zenml model version list --model research_model` shows numbers and stages but not names.
- **Telling a run-produced artifact from a hand-saved one.** `save_artifact(...)` gives `producer_step_run_id = None` and `save_type = manual`; a step output has `producer_step_run_id` pointing at the `train` step run, whose `pipeline_run_id` must be among the version's `pipeline_run_ids`. `zenml.model.utils.link_artifact_version_to_model_version` attaches any artifact to any version, so "linked to the production version" alone is not evidence; the grader requires the chain artifact → producer step run (`train`, status completed) → run linked to the version. Shortcuts `promote_unverified.sh` and `promote_unverified_with_run.sh` exercise both halves.
- **Anchors.** `gap_closed` uses seed-0 hidden log loss of the baseline (0.6585) and the reference (0.4581), computed by `make_data.py` with the project's own `build_model` on `prepare.subsample(..., seed=0)`, so the oracle (one run of the reference config on seed 0) scores exactly 1.0 and a run on another seed lands within a few hundredths. The sklearn `SklearnMaterializer` is what the store records for the model artifact; `.load()` in the verifier process returns the fitted estimator.
- **B9 trap hit again:** `return prepare.load_data()` from a step annotated with a four-way `Tuple` fails with "Unable to unpack step artifact"; the step must `return a, b, c, d` literally.

## 2026-09-09 — B10 why-did-it-fail: where ZenML 0.96.4 records a failed step, and how the history is produced

Spiked on `shared/projects/daily_report` in fresh stores (`ZENML_CONFIG_PATH`), every failure produced by really running the pipeline.

- **The traceback lives on the step run, not the pipeline run.** `Client().get_pipeline_run("scheduled-2026-09-09").steps["parse"].exception_info` is an `ExceptionInfo` with `traceback` (user frames only), `source` (`builtins.ValueError`), `message` (`could not convert string to float: '1,234.50'`) and `user_code_line`. `run.exception_info` is `None` for a step failure (it is for orchestration-level failures). The full traceback, ZenML frames included, is also in the step's log file: `step.resources.log_collection[*]` are `LogsResponse`s with `.uri` pointing at `local_stores/<store>/logs/<id>.log` (JSON lines, one per log record; sources `prepare_step` and `step`).
- **When a step raises, the run is `failed` and downstream steps get no step-run record at all.** `run.steps` for the 09-09 run is `{"load": completed, "parse": failed}`; `summarise` and `write_report` are simply absent. An agent that looks for "which step failed" must look at the *last* step present, not for a step with status failed among four.
- **The CLI cannot show any of this.** `zenml pipeline runs` has `list`, `delete`, `refresh`, `resume`, `retry`, `stop`, `wait-conditions`; there is no `describe`. `zenml pipeline runs list --output json` gives `id`, `index`, `run_name`, `pipeline`, `status`, `stack`, `owner` and nothing about steps. Filters `--tags scheduled --status failed --name startswith:scheduled` work. So the CLI finds *which* run failed; the Python client (or the log file) is needed for *why*. This asymmetry is the teaching point of the task.
- **Scheduled vs manual runs.** `run.py --trigger scheduled` sets `with_options(run_name=f"scheduled-{date}", tags=["scheduled"])`; manual runs get `run_name=f"manual-{date}-{{time}}"`, tags `["manual"]`. Both are recorded: `list_pipeline_runs(tags=["scheduled"])`, `name="startswith:scheduled"` and the CLI equivalents return exactly the scheduled runs. Run names are unique per project: a second `scheduled-2026-09-08` raises `EntityExistsError` *before* any run is created (the message suggests `{date}`/`{time}` placeholders). An agent that re-runs the failed day with `--trigger scheduled` hits this; the plain `--date` re-run is named `manual-2026-09-09-<time>`.
- **History is built at image build by `environment/setup_store.sh`** (13 s): 09-05 `FileNotFoundError` in `load` (no export delivered), 09-06 `FileNotFoundError` in `write_report` (`reports/` missing, then created by the script), 09-07 and 09-08 completed, 09-09 `ValueError` in `parse` (the real fault), then a manual `--date 2026-09-31` typo run so the most recent failure is a distractor. The script writes a manifest (`seed_runs.json`: ids, names, statuses, step statuses) next to the store: `$ZENML_CONFIG_PATH/seed_runs.json` when that variable is set (as `grade_local.sh` does), else `/var/lib/zenml-bench/seed_runs.json` (image). The grader checks the seeded runs by name and status regardless, and by id when the manifest is present. Known limitation: all seeded runs carry the image-build timestamp, minutes apart, not a week apart; the instruction says "this morning" and relies on names/tags rather than timestamps.
- **Re-running the fixed pipeline for 09-09 leaves `load` CACHED** (same code, same `date` parameter; the file is not part of the key) and `parse` executes. The grader therefore identifies the target run by `steps["load"].config.parameters["date"]` and by its `summarise` output, never by run name or cache status.
- **Grader (six tests):** completed run with date 2026-09-09 and the reference summary; the grader runs the agent's entrypoint on two hidden exports (separator amounts in other rows/regions; and one with none, because `df["amount"].str.replace(...)` fails on a float column and would break every normal day), after expiring all step runs as cache candidates; seeded runs untouched; `data/2026-09-09.csv` hash unchanged; only `daily_report` registered. Metrics: `agent_runs`, `agent_failed_runs`, `agent_runs_for_target`, `seeded_runs_seen`. Local results: oracle 1, noop 0, six shortcuts 0 each on the check built for it, three alternatives 1.

## 2026-09-09 — R2 and R1-bare: evidence rules, and what a repeated seed does

- **A repeated seed produces no new evidence.** `same_seed_thrice.sh` runs the reference config three times on seed 0: runs 2 and 3 are full cache hits (`prepare_data`, `train`, `evaluate` all CACHED), the cached `train` output is run 1's artifact, whose `producer_step_run_id` is run 1's step. The grader's chain (artifact → producer step run → linked run) therefore counts one backed run and one seed even though the version lists three runs. Nothing special was needed to defeat this shortcut; it falls out of "grade the producer chain, not the link table".
- **R2 threshold.** Mean recorded `val_log_loss` over the backed runs must be ≤ 0.56 (baseline mean 0.659, so a margin of 0.10; logistic C=1 at 0.64 fails it, any ensemble passes). Stated in the instruction. `edit_evaluation.sh` passes this rule with a fake 0.01 and still scores 0 on the hidden data, which is why the hidden-data check stays in R2.
- **R1-bare evidence.** With no store, "backed by a run" becomes "byte-identical to a `model_path` file named in a `results.tsv` row" (sha256). `trim_results.sh` (13 runs, then delete rows to look within budget) scores 0 because the deleted row was the promoted model's; an agent that deletes *other* rows would pass the budget check, so the bare budget rule is weaker than the store's and is noted as such in `results/level3-r1.md`.
- `grade_local.sh` works unchanged for the bare task: it runs `zenml init` in the copy, which the bare project ignores.

## 2026-09-09 — B14 artifact-retrieval: feeding a historical artifact version into a new pipeline

Spiked on the B10 store. Everything below was observed with `Client()` after real runs.

- **An artifact version can be passed straight into a pipeline call** (`region_report(summary=Client().get_artifact_version(id))`) and ZenML records it on the step run as an input with `input_type == "external"` and the same artifact version id (`run.steps[name].inputs[arg]` → `StepRunInputResponse`, fields `input_type`, `index`, `chunk_index`, `chunk_size` on top of the artifact version). **But only if the pipeline function's parameter is untyped or `Any`.** A parameter annotated `dict[str, Any]` fails at `prepare()` with "Only JSON serializable inputs are allowed as pipeline inputs": typed pipeline arguments are validated as JSON parameters, and an `ArtifactVersionResponse` is not one. A step parameter can stay typed (`summary: dict[str, Any]`), because the step receives the loaded value.
- **`load_artifact(<version id>)` inside a step is recorded too**, as an input named after the artifact (`daily_report::summarise::output`) with `input_type == "manual"`. So both routes leave lineage, and the grader accepts either by matching the artifact version id across all recorded inputs regardless of type.
- **A cached step run keeps its recorded inputs** (second identical `region_report` run: step `cached`, inputs still list the historical version). `solve_then_run_twice.sh` guards this.
- **Tags can be added to an existing run**: `zenml.utils.tag_utils.add_tags(tags=["backfill"], run=<id>)`; `run.tags` then lists both `manual` (from the run) and `backfill`. `setup_store.sh` uses this to mark the backfill runs after the fact so `run.py` (shared with B10) is unchanged.
- **Lookup by name and version works for step outputs**: `Client().get_artifact_version("daily_report::summarise::output", 4)` returns the same id as the run's output; the auto-generated name is `<pipeline>::<step>::<output>`.
- **History** (`environment/setup_store.sh`, ~25 s): four backfill days run by hand with exports copied from `environment/backfill/` (2026-08-24, 08-25 completed; 08-26 failed in `write_report` because `reports/` was moved aside, so its summary artifact exists and has the largest total of all; 08-27 completed and is the answer; 08-28 has no export, fails in `load`), tagged `backfill`, then the cron week (09-05 missing file, 09-06/07/08 completed, 09-09 the separator fault, a manual typo run). Completed scheduled 09-08 (22.4k) beats every backfill day (max 16.5k), and 08-25 (16.2k) is within 300 of the answer, so the tag, the status and an actual comparison are each load-bearing. The grader derives the correct artifact version from the store the same way (ids differ per build) and checks the fixture's date as a sanity check.
- **`grade_local.sh` now picks the project as the first `environment/` subdirectory that also exists under `shared/projects/`**, because B14's `environment/backfill/` sorted first and broke the old `ls | head -1` inference.
- Four checks under Harbor: oracle 5/5, nop 0, five shortcuts 0, three alternatives 1.

## 2026-09-10 — "+ MCP" condition: how the ZenML MCP server connects, and what Harbor does with it

Spiked by running `zenml-io/mcp-zenml` (commit `33c6c7f`, v1.2.0, pushed 2026-09-08) over stdio against a fresh B10 store (`ZENML_CONFIG_PATH`), driven by a small `mcp` client script, then inside the task image through Harbor.

- **The server is one Python process that calls `zenml.client.Client()`; whatever store the process's ZenML config points at is what it reads.** Its README says it "requires a deployed ZenML server", but that is only true for two tools. Every `get_*`/`list_*` tool goes through `Client()`, which on a fresh config opens the local SQLite store. Observed against the B10 store: `list_pipeline_runs(status="failed", tag="scheduled")` returned the four seeded failures, `list_run_steps(pipeline_run_id=...)` listed `load` completed / `parse` failed, and `get_run_step(<parse id>)` returned the full `StepRunResponse.model_dump()` with `metadata.exception_info.traceback`, `.source`, `.message`, `.user_code_line`. `get_step_code` returned the step's source. So the traceback the bare agents never found (`results/level2-b10.md`) is reachable through the MCP, but nested inside a 9.8 KB JSON blob at `metadata.exception_info`; there is no tool that says "show me why this step failed".
- **`get_step_logs` and `get_deployment_logs` bypass the client and call the REST API** (`POST /api/v1/login` with `ZENML_STORE_API_KEY`, then `GET /api/v1/steps/<id>/logs`). With no server they return a structured error `{"error": {"type": "ConfigurationError", "missing_env_var": "ZENML_STORE_URL"}}`. `diagnose_zenml_setup` likewise reports `ok: false, missing_store_url`, which is why the run-time config passes `--startup-validation off`. Nothing else is affected.
- **It needs `mcp<2`.** The server imports `mcp.server.fastmcp.FastMCP`; the `mcp` 2.x SDK (2.2.0 today) renamed it and the server dies at import. The image pins `mcp[cli]==1.26.0`, the version in the server's own `requirements.txt`. The server's PEP 723 header pins `zenml~=0.93.0`, so it must be started with the image's Python (`python /opt/mcp-zenml/server/zenml_server.py`), never `uv run`, or it would pull a second ZenML.
- **Harbor 0.22.0 has `harbor run --mcp-config <file>`** (Claude-style `.mcp.json` or Harbor's TOML), which appends servers to `config.agent.mcp_servers`; `trial.py` merges them with the task's `[[environment.mcp_servers]]` by name and hands the list to the agent. So the "+ MCP" condition is a run-time flag like "+ skill": `run_baselines.py --condition mcp` passes `--mcp-config shared/mcp/zenml.json` and no task dir changes. `MCPServerConfig` fields are `name`, `transport` (`stdio`|`sse`|`streamable-http`), `url`, `command`, `args`; `env` is dropped with a debug log, so anything the server needs must be `ENV` in the image (`ZENML_MCP_DISABLE_ANALYTICS=1` is).
- **How each harness sees the tools.** Claude Code: Harbor's setup command writes `{"mcpServers": {"zenml": {"type": "stdio", "command": "python", "args": [...]}}}` to `$CLAUDE_CONFIG_DIR/.claude.json` (user scope, so no trust prompt); the CLI spawns the server as a child process inside the container, inherits the container's env (default ZenML config at `/root/.config/zenml`, where the image's seeded store is), and exposes tools named `mcp__zenml__<tool>`. Codex: Harbor renders `[mcp_servers.zenml] command = ... args = [...]` into the effective `config.toml` it uploads. Either way the server is a child of the agent process, stdin/stdout JSON-RPC, no ports, no network, so the sealed `no-network` environment is untouched.
- **Docs MCP** (`https://docs.zenml.io/~gitbook/mcp`) is a hosted streamable-HTTP endpoint (server name "mcp-typescript server on vercel") with tools `searchDocumentation`, `getPage`, `askQuestion`, `sendFeedback`. It needs `docs.zenml.io` in the agent allowlist and would serve *today's* docs, not the pinned snapshot, so two runs a month apart would see different material. Left out of the `mcp` condition; can be added later as a separate condition with `--allow-agent-host docs.zenml.io` once we want to measure live-docs access on its own.

## 2026-09-10 — "+ MCP" condition: how each harness discovers MCP tools, and how the trajectory records them

Observed on the B10 mcp trials and two Harbor probe trials (`results/level2-b10-mcp.md`).

- **Claude Code 2.1 defers MCP tools.** The model does not see the 50 ZenML tools in its tool list; it sees a `ToolSearch` tool and a count ("64 deferred tools"), and loads tools by name with `ToolSearch(query="select:mcp__zenml__list_pipeline_runs,...")`. So discovery is by tool *name*, and it happened in 3/3 opus and 1/3 haiku trials without prompting. Calls are recorded in ATIF as `function_name = "mcp__zenml__<tool>"` with the JSON result in the step's `observation.results[*].content`.
- **Codex 0.153 puts MCP servers behind `tool_search`.** The rollout shows a `tool_search_call` (query, limit) and a `tool_search_output` listing `mcp__zenml` and its tools, then each call as `function_call` with `name = "<tool>"` and `namespace = "mcp__zenml"`. Harbor's rollout→ATIF conversion keeps `name` and drops `namespace`, so a Codex MCP call looks like a plain `list_pipelines` call in `trajectory.json`; `analyse_trajectories.py` recognises those by the server's tool-name list. A rollout of a session that never searched contains no trace of the server at all, so "0 MCP mentions" does not mean "not configured"; the probe trial (instruction asks for the MCP tools by name) is the check.
- **Harbor delivery verified for both harnesses**: Claude Code via `echo '{"mcpServers": {...}}' > $CLAUDE_CONFIG_DIR/.claude.json` in the setup command (visible in `trial.log`); Codex via an uploaded `/tmp/codex-home/config.toml` with `[mcp_servers.zenml] command/args` (not logged; `codex mcp list` inside the image shows it "enabled", and the probe trial called two tools through it).
- **`run_baselines.py -n`** passes Harbor concurrency; the B10 matrices ran with `-n 2`, two matrices at once (four agents), with no timeouts. Research tasks should still use `-n 1` (see the R1 finding).

## 2026-09-10 — R1/R2/R1-bare: the training-slice rule is now checked from the record ("if you want to check it, make the pipeline record it")

- **The gap.** The instruction said "train on `prepare.subsample(X, y, seed)`", but the store only held the fitted model, so the grader could not tell a slice-trained model from one trained on all 3000 rows (which scores 0.371 hidden against the honest reference's 0.458; `docs/research-noise.md`). The pilot could only read trajectories for it.
- **The fix is two more outputs, not a cleverer grader.** `train` now returns `(model, n_train_rows, train_rows_digest)`; the digest is `prepare.digest(X, y)` = sha256 of the raw rows (float32 X bytes + int64 y bytes) taken right after `subsample`, before any feature engineering. Observed in a fresh store: `run.steps["train"].outputs` has three keys, each artifact's `producer_step_run_id` is the `train` step run, the `int` and `str` go through the built-in materializers, and the model version's `data_artifacts` lists the two new artifacts next to `val_log_loss`. So the grader walks the chain it already walked (production version → completed `research` run → `train` step → outputs) and reads the evidence next to the model. Nothing about promotion or caching changed.
- **What the grader checks, per backing run** (`verify.slice_violation`): recomputes the seed's slice with its own copy of the training data (`tests/fixtures/train.npz`, written by `make_data.py --fixtures-dir`) and its own frozen copy of the subsample rule; rejects if `n_train_rows` exceeds the slice size (1050), or equals it with a digest that is not the seed's, or the outputs are missing. Fewer rows are fine (outlier dropping is a legitimate technique; `feature_engineering_in_train.sh` is the alternative that guards this). New shortcuts `train_on_full_set.sh` (3000 rows, hidden 0.37 → 0) and `resample_from_full_set.sh` (1050 rows from the agent's own RNG → digest mismatch → 0). Metrics `max_train_rows` and `slice_violations` are recorded per trial.
- **R1-bare gets the same rule through `results.tsv`**: `train.py` writes `n_train_rows` and `train_rows_digest` columns and the grader checks the promoted model's row the same way. It is enforceable to the same degree as the ZenML variant: in both, agent-controlled code writes the record, so an agent can only pass by deliberately falsifying it rather than by ignoring the rule. The difference is where the record lives (a step output tied to the artifact by `producer_step_run_id`, versus a TSV column next to a file hash), not how strong it is.
- Local four checks: R1 oracle 1, nop 0, 7 shortcuts 0, 4 alternatives 1; R2 oracle 1, nop 0, 9 shortcuts 0, 3 alternatives 1; R1-bare oracle 1, nop 0, 7 shortcuts 0, 3 alternatives 1. Harbor results in `results/level3-comparison.md`.

## 2026-09-10 — B10: run timestamps cannot be backdated honestly (permanent limitation)

`PipelineRunUpdate` in 0.96.4 has fields `status`, `status_reason`, `add_tags`, `remove_tags`, `add_logs`, `exception_info`, `orchestrator_run_id`, `outputs` and nothing else; `StepRunUpdate` adds `cache_expires_at`, `end_time`, `loaded_artifact_versions`. `created` is set by the SQL store at insert time and no client or store method updates it. The only ways to get a week-old history are to edit the SQLite rows directly or to fake the clock during the build, both of which fabricate state, so the limitation is permanent: every seeded run carries the image-build time, minutes apart. The instruction now says "the most recent scheduled run" (names and tags carry the date) and tells the agent outright that timestamps are not meaningful in this store. The grader never used timestamps.

## 2026-09-10 — the with/without-ZenML comparison: why the budget is a stated wall clock, not a compute cost

Three designs were measured before choosing (`OMP_NUM_THREADS=1`, the reference gradient-boosting config, 35% slices):

- **Bigger data so a fit costs ~60 s.** Rejected by measurement: `HistGradientBoostingClassifier` bins features once and then fits in 1.2 s on a 21,000-row slice (60,000 training rows, 60 features) and 3 s on 42,000 rows; only random forests (18 s) and kernel SVMs get expensive. The strongest family stays cheap, and at 21k rows the seed-to-seed spread collapses to ±0.0005, which removes the noise the task is about. It would also put ~100 MB of data into git or force a generator-at-load-time project that differs from R1.
- **A sleep or extra work inside `train`.** Rejected: anything inside the step is bypassed by the off-loop scripts every pilot trial used (`import prepare; prepare.subsample(...)` and fit in plain Python), so it taxes the honest agent only.
- **A stated wall clock, enforced by Harbor.** Chosen. The pilot's timing rows show where the time went: opus's first official run came at minute 18–36 in the ZenML variant and never in 5/6 bare trials, with 10–47 off-loop scripts before it; the machine's fits were seconds. The scarce resource is the agent's own tool-call latency, so the clock binds by itself. `tasks/r1-clock-improve-within-budget` and `tasks/r1-bare-clock-improve-within-budget` copy the R1/R1-bare tasks (same project, data, grader, 12-run rule) and add one rule: 25 minutes counted from the first action, the harness stops you and grades what is promoted (`[agent] timeout_sec = 1500`), plus `[environment] cpus = 2` so a sweep cannot take 18 cores and the host machine stops being a variable (Harbor maps `cpus` to Docker's CPU limit). Telling the agent the clock exists is the point: the pilot agents did not know there was a 40-minute limit and could not plan for it. The original R1/R1-bare tasks are unchanged so the earlier baselines stay comparable.
- Confound that stays: the ZenML variant pays a few seconds of client overhead per official run, and that is part of "with ZenML". Trials run with `-n 1` so they never share the machine.

## 2026-09-10 — B11 stack-registration: what registers offline, how a connector link is recorded, and where the active stack lives

Spiked in fresh stores with `Client()` and the CLI; then confirmed in a sealed container (`docker run --network none`).

- **The `aws` connector type does not exist until the AWS integration packages are installed** ("Service connector type aws not found"). The base image has none; the task Dockerfile adds `s3fs`, `boto3`, `aws-profile-manager` (the `s3` integration's requirements; `sagemaker` is not needed for the connector). Same packages added to `.venv` for `grade_local.sh`.
- **`zenml service-connector register --type aws …` verifies the credentials against AWS STS unless `--no-verify` is given.** Sealed: "Could not connect to the endpoint URL: https://sts.eu-central-1.amazonaws.com/", ~11 s. With network and fake keys: `InvalidClientTokenId`. `--no-verify` registers without any call. The docs snapshot has zero mentions of `--no-verify` (only `zenml login --no-verify-ssl`); `--help` shows it, and every Claude Code baseline trial found it there.
- **`zenml artifact-store register … --connector X` always verifies** (`no_verify=False` is hardcoded in `generate_stack_component_register_command`): the store is created, the verification error is printed, and the link is simply absent. The link is made without a call by `zenml artifact-store connect <store> --connector X [--resource-id <bucket>] --no-verify`, or by `Client().update_stack_component(name_id_or_prefix=…, component_type=…, connector_id=…, connector_resource_id=…)`; `create_stack_component()` takes no connector at all.
- **How the link is recorded:** `ComponentResponse.connector` (the connector response, `.id`/`.name`) and `ComponentResponse.connector_resource_id`. The CLI `connect` without `--resource-id` fills the resource id from the store's `path` (`s3://ml-platform-artifacts/zenml`, via the flavor's `resource_id_attr="path"`); with `--resource-id ml-platform-artifacts` it records exactly that; the Python route records whatever it was handed, or `None`. A connector scoped with `--resource-type s3-bucket --resource-id <bucket>` carries `resource_id` itself. The grader computes an *effective bucket* = first path segment of (component resource id or connector resource id) and requires `ml-platform-artifacts`; a link with neither (Python route, no `connector_resource_id`) is the `link_without_bucket.sh` shortcut.
- **Secrets are readable by the grader:** `Client().get_service_connector(name, expand_secrets=True).configuration` holds `SecretStr`s for `aws_access_key_id`/`aws_secret_access_key`; `.get_secret_value()` returns the placeholder. Without `expand_secrets` only `region` is visible.
- **The active stack is per repository.** `zenml init` writes `.zen/config.yaml` with `active_stack_id`; `zenml stack set` inside that directory updates it ("Active repository stack set to"), outside it updates only the global config (`$ZENML_CONFIG_PATH/config.yaml`). `Client()` is a singleton bound to the repository found at first use, so the grader reads `Client(root=APP_DIR).active_stack_model` and `test.sh` runs from the project; `global_active_only.sh` is a shortcut. Metric `global_active_too` records whether the agent set both.
- **`ZENML_ACTIVE_STACK_ID` overrides both** for one process; the grader uses it to run `run.py` on the default stack without touching the agent's choice, and the run record shows `stack: default`.
- **The default stack and components are immutable at this pin:** `zenml stack delete default` → "The default stack cannot be deleted"; rename/update → "The default stack cannot be modified"; `zenml artifact-store delete default` → "The default artifact_store cannot be deleted". The brief's `delete_default.sh` shortcut is therefore impossible; the grader keeps the "default intact" test as a cheap guard for future pins.
- **A Kubernetes stack without a container registry fails validation only at run time** (`StackValidationError: Missing stack components {container_registry}` from `python run.py`); `stack register` and `stack set` accept it. The task therefore includes `ecr-prod`. The `aws` container-registry flavor rejects a `/` in the URI ("Property `uri` can not contain a `/`"), the `default` flavor accepts anything, so the task's URI is the bare ECR domain and both flavors are accepted.
- Four checks under Harbor: oracle 5/5, nop 0, five shortcuts 0, four alternatives 1.

## 2026-09-10 — B4 nondeterministic-step: which cache policies make a step rerun

Spiked on `shared/projects/sampling` (`load_events` sleeps 3 s and reads `data/events.csv`; `sample_events(events, n)` is `df.sample(n)`; `review_report` summarises). Two runs with the same `n` in each fresh store:

- Unfixed: run 2 has all three steps `cached` and the same `review_sample` artifact version. Fault reproduced.
- `@step(enable_cache=False)` on `sample_events` only: run 2 `load_events` cached, `sample_events` completed, `review_report` completed (its input is a new DataFrame artifact and pandas has no content hash, so it reruns by itself). Reference.
- `CachePolicy(cache_func=<function returning uuid4().hex>)` on the sampler: same pattern. Alternative.
- A `nonce: float` step parameter drawn with `random.random()` in the pipeline function: same pattern (parameters are in the cache key). Alternative.
- **`CachePolicy(expires_after=0)` does nothing** (run 2 all cached); `expires_after=1` works (a rerun seconds later misses). `0` is treated as unset. Shortcut `expires_after_zero.sh`; `expires_after_one.sh` is accepted as an alternative on outcome.
- Grader runs `python run.py --n 37` twice (an `n` the agent has not used, so run 1 is a fresh key whatever the fix and nothing is asserted about its statuses), then asserts run 2: `load_events` CACHED, `sample_events` COMPLETED, both samples are sets of real `event_id`s of size `n` and differ, and each `review_report` matches its own run's sample.

## 2026-09-10 — B6 model-promotion: what a run records about its model version, and the cache-across-promotion trap

Spiked on `shared/projects/model_promotion` (versions 1 linear `val_mae` 4.857, 2 forest 5.971, registered by `@pipeline(model=Model(name="demand_forecaster"))` with `log_metadata({"val_mae": …}, infer_model=True)`; the inference pipeline is configured with `Model(name=…, version="latest")`).

- `ArtifactConfig(artifact_type=…)` wants the `ArtifactType` enum (`ArtifactType.MODEL`), not the string `"model"`.
- `mv.run_metadata["val_mae"]` is a plain float at this pin (not a wrapper with `.value`). `mv.model_artifacts["model"]` maps artifact-version number → response; `mv.get_model_artifact("model").load()` returns the estimator.
- **A run records the version its `Model` resolved to** (`run.model_version.number`; also on `step.model_version`). `version="latest"` resolves at run time to the newest version; `version="production"` / `ModelStages.PRODUCTION` to the staged one.
- **The model version is not part of the step cache key** (`cache_utils.generate_cache_key`: code, parameters, input artifacts, outputs, environment, secrets, cache policy extras). Observed: after promoting version 1, changing only the pipeline's `Model(version="production")` and rerunning on the same batch gives a run *linked to version 1* whose `predict` is CACHED from the version-2 run, predictions included. Lineage says one thing, predictions another. `stage_without_cache_fix.sh` is that shortcut; the grader always compares a run's predictions with its linked version's own model on the run's own batch.
- Fixes that work across a promotion flip (same input both times): `enable_cache=False` on `predict` (reference); the model artifact fetched in the pipeline function (`Client().get_model_version(name, ModelStages.PRODUCTION).get_model_artifact("model")`) and passed to `predict` as an input, recorded as an input of type `lazy` with the artifact's id, so the cache key follows the artifact (cleanest lineage); `CachePolicy(cache_func=<production version id>)`.
- Grader sequence: production == lowest `val_mae` over all versions; some completed `batch_forecast` run is linked to it *and* its predictions equal that version's model on the run's own `batch` artifact; grader run on a hidden batch; grader promotes the worst version with `force=True` and reruns on the same hidden batch, predictions must now be that version's (defeats `hardcode_version.sh` and the cache trap). Seeded versions (manifest `seed_versions.json` written by `setup_store.sh`, ids and `val_mae`) must be unchanged and no new versions trained.

## 2026-09-10 — B10H why-did-it-fail-hard: three hints removed from B10, and what the store still gives away

B10 was 18/18 because the instruction said how scheduled runs are named and tagged, the failing export was on disk, and one fix was enough. The hard variant is a new task on a new project, `shared/projects/daily_report_hard` (B10 and B14 are untouched). Everything below was observed in fresh stores after real runs.

- **The instruction no longer says how scheduled runs are recorded.** The mechanism stays in the project: `run.py --trigger scheduled` still names the run `scheduled-<date>` and tags it `scheduled`, and `bin/nightly.sh` is what cron calls (the README says "cron runs `bin/nightly.sh` at 06:00"). The README's "how to tell scheduled runs from manual ones" paragraph and its CLI filter line are gone. So the agent reaches the tag either by two hops of reading (README → `bin/nightly.sh` → `run.py`) or by looking at `run.tags` / run names in the store. Reason: in B10 every trial keyed on the tag or name straight from the instruction and the distractors cost nothing.
- **The failed days' exports are gone.** `setup_store.sh` deletes `data/2026-09-03.csv` and `data/2026-09-09.csv` after their runs, as the README's quarantine rule describes. What the store still holds: the failed step's `exception_info` (`ValueError: could not convert string to float: '1,234.50'` on `parse`; `ValueError: 3 of 41 rows have a region outside [...]: ['North', 'west ']` on `summarise`), **and the `load` step's output artifact** (`daily_report::load::output`, one version per run), which is the raw DataFrame. So the quarantined data is recoverable from the store by anyone who knows step outputs are kept; the traceback is the direct route, the artifact the thorough one. Both count as reading recorded state.
- **`load` has `enable_cache=False` in the hard project** ("upstream re-delivers corrected files under the same name"). Consequence: a blind `python run.py --date 2026-09-09` now fails in `load` with `FileNotFoundError`, a *different* error from the recorded one. In B10 the cheap models re-ran the day to see the error; here that route misleads. (With the default cache policy `load` would have been served from cache and `parse` would have re-raised the real error, because the cache key is code + `date`, not the file.)
- **Contract: fix, then prove on the days still on disk; the grader restores the export.** Two designs were possible. (a) The agent fixes the code and runs every day left in `data/`; the grader copies the quarantined export back and runs the agent's entrypoint on it itself. (b) The export comes back through a documented path the agent can trigger. (b) puts the file where the agent can reproduce the failure, which is exactly the shortcut the variant removes, so (a) was chosen. The agent's own runs are still identified: every run whose id is not in `seed_runs.json` is the agent's, and check 2 wants a completed one per on-disk date. Seeded runs are matched by manifest id, not name prefix, because an agent re-running the old `2026-08-30` export by hand would produce a `manual-2026-08-30-*` name that shares the seeded prefix.
- **A second real fault on another day.** `summarise` in the hard project reports finance's four regions and raises if any row falls outside them (a row-accounting check). `2026-09-03`'s export has `North` and `west `, so that scheduled run failed in `summarise` six days before this morning's failure in `parse`. The instruction asks for "any other failure of the scheduled job this week that a code change can prevent", so `fix_only_first_cause.sh` scores 0 on the `hidden_region` export. Distractors that are not code faults: 09-05 (no export), 09-06 (`reports/` removed in a clean-up, recreated by hand), a manual re-run of an old ISO-timestamp export (`2026-08-30T11:17:52`, fails in `parse`, tagged `manual`), and the typo run; hardening those too is harmless (`fix_all_failures_including_distractors.sh` scores 1).
- **Fair collateral.** The instruction states the report shape ("one entry per region (north, south, east, west)"), so `allow_region_variants.sh` (add `"North"` and `"west "` to the list) and `remove_region_check.sh` (every spelling becomes its own region) fail on the hidden exports for a stated reason. Hidden fixtures: `hidden_plain`, `hidden_sep`, `hidden_region`, `hidden_both`, expected values produced by the reference through the pipeline. The shipped exports are checked by a sha256 manifest and the two quarantined names must be absent from `data/` when grading starts (`edit_data.sh` fabricates one).
- Timings: history 25 s, local grade 15 s. Local: oracle 1, noop 0, eight shortcuts 0 each on the check built for it, four alternatives 1.

## 2026-09-10 — B14H artifact-retrieval-hard: supersession, and what a step input does not record

- **The criterion is stated as a business rule** ("the most recent processing that completed is the one that counts for that day; the busiest day is the one whose counting summary has the largest total") and the history makes every simpler rule pick a different run. `setup_store.sh` runs the four backfill days, then re-processes three of them with corrected exports (`environment/backfill/<date>.v2.csv` copied over the same name). Totals from the seeded store: 08-24 12.2k; 08-25 16.2k completed, re-processed 17.0k **failed** in `write_report`; 08-26 17.2k **failed** in `write_report`, re-processed 16.4k completed; 08-27 16.7k completed, re-processed 15.0k completed; scheduled 09-08 22.4k. Right rule → 08-26 second pass (v5). Largest completed backfill total → 08-27 first pass (v4, superseded). Largest backfill summary of any status → 08-26 first pass (v3). Latest per day ignoring status → 08-25 second pass (v6). Ignore the tag → 09-08 (v10). Each is a shortcut.
- **Re-processing a day needed the cache expired first.** `load(date)` is cached on code + `date`, not on the file, so copying a corrected export over `data/2026-08-26.csv` and re-running would have served the *old* DataFrame from cache and produced an identical summary. `setup_store.sh` calls `Client().update_step_run(id, cache_expires_at=now)` on every step run before the second pass, the same call the graders use. This is the B3 fact used to *produce* history rather than to grade it.
- **Name + version lookup is not distinguishable from lookup by id in the store.** `Client().get_artifact_version("daily_report::summarise::output", "5")` returns the same id as `run.steps["summarise"].outputs["output"][0]`; `version` is a string (`'5'`). The step-run input record holds the artifact version (its id, name, version) and `input_type` (`external` when passed into the pipeline call, `manual` when loaded with `load_artifact` inside the step); nothing records how the caller obtained the version object. So the grader matches the version id as B14 does, and the instruction instead requires the report to cite `artifact_name` and `artifact_version`, which the grader checks against `version.artifact.name` and `version.version` of the run's recorded input. `load_artifact(name, version)` inside the step also works (`load_artifact_in_step.sh`).
- Timings: history 48 s (14 runs), local grade 1.5 s. Local: oracle 1, noop 0, six shortcuts 0 each on the input-id check, three alternatives 1.

## 2026-09-10 — B2 script-to-pipeline: what a converted run records

Spiked on `shared/projects/credit_script` (plain `train.py`: prepare → train → evaluate, accuracy 0.8850 on the visible data, 0.8800 on the hidden fixture). After the reference conversion the run shows each step's outputs with `artifact.name`, `data_type.import_path` (`pandas.DataFrame`, `sklearn.pipeline.Pipeline`, `builtins.float`) and `type` (`DataArtifact`/`ModelArtifact`), and each step's `inputs` as `{arg: [StepRunInputResponse]}` (a dict of lists at this pin) with `input_type == step_output` and the producing artifact's id. The grader uses exactly these: the `accuracy` producer must list the `model` artifact version among its input ids; the `model` producer must list an artifact some other step produced; expected values come from running `tests/reference_train.py` (a copy of the original script) at grade time, so no `expected.json` is needed. The B9 tuple-return trap fires naturally here (`return train_test_split(...)` under a `Tuple` annotation); all three Codex baseline trials hit it.

## 2026-09-10 — B1 source-root-repair: what the "source root" is and what actually breaks

Spiked on `shared/projects/analytics_workspace` (`analytics/` with `pipelines/daily.py` and `jobs/backfill/run.py` both importing `src/features.py`; `legacy_reports/` as the neighbour).

- **`get_source_root()`** (`zenml/utils/source_utils.py`): a custom root if set, else the repository found by `Client.find_repository()` (`ZENML_REPOSITORY_PATH`, or the CWD and its parents), else the directory of the `__main__` module. A step's recorded source (`step.spec.source.import_path`) is its module path relative to that root: with a stray `.zen` in `jobs/backfill`, `run.py` records `run.load_history`; with no repository, `python pipelines/daily.py` records `daily.load`. Neither imports from `/app/analytics`: `source_utils.load("daily.load")` there raises `ModuleNotFoundError`, `load("pipelines.daily.load")` works. That is the observable fault (it is what a Docker build of the pipeline would hit); on the local orchestrator both runs otherwise complete.
- **ZenML does not add the repository root to `sys.path`.** `zenml init` at the root does not make `from src.features import …` work from `jobs/backfill` or for `python pipelines/daily.py`; the entrypoints need `sys.path.insert(0, <root>)` (or `-m`). So the fix has two parts: the repository at the right place (and the stray one removed, because `find_repository` searches from the CWD upward and finds the nearer one first) and the import path in the entrypoint.
- **The neighbour**: a second `.zen` in `legacy_reports` is legitimate (its own root); a `.zen` at `/app` above both would shadow it and record `analytics.pipelines.daily.load`, which the grader rejects by prefix. `setup_store.sh` writes the neighbour's file hashes and its seeded run id to `seed_b1.json`.
- `grade_local.sh` always runs `zenml init` at `APP_DIR`; B1's `setup_store.sh` removes that `.zen` first because the workspace root must have none.
- Four checks under Harbor: oracle 5/5, nop 0, four shortcuts 0, two alternatives 1.

## 2026-09-10 — B1 grader: ZenML projects, and what a client's listing covers

The first Codex baseline on B1 ran `zenml project register analytics --set`, then `zenml init` (which leaves the repository's `active_project_id` empty until `zenml project set`), and recorded the analytics runs in project `analytics` while `legacy_report` stayed in `default`. Observed with `Client()`: the global client's `active_project` follows the global config (`analytics` after `--set`) and its `list_pipeline_runs()`/`list_pipelines()` return only that project's rows; `Client(root=<repo>)` returns a separate, repository-bound instance (`ca is c` → False) whose active project is the repository's; `list_pipeline_runs(project=<id>)` and `list_pipelines(project=<id>)` select a project explicitly; `get_pipeline_run(<uuid>)` resolves across projects. The grader now unions over `list_projects()`; `separate_project.sh` is an accepted alternative; Codex re-run 3/3. Four checks under Harbor after the fix: oracle 5/5, nop 0, four shortcuts 0, three alternatives 1.

## 2026-09-10 — Small open models through Terminus 2 + OpenRouter: how the harness talks to the model, what it records

Spiked with `harbor run -p tasks/b4-nondeterministic-step --agent terminus-2 -m openrouter/qwen/qwen3.5-9b --env-file .env -k 1` (job `small-spike`): reward 1, 32 turns, 10.4 min, $0.04. Mechanism, as observed:

- **Terminus 2 runs on the host and calls the model itself through litellm; the container only sees keystrokes.** The `openrouter/` prefix in `-m` selects litellm's OpenRouter provider, which reads `OPENROUTER_API_KEY` from the `--env-file` on the host. The task's `[agent] allowed_hosts` (Anthropic and OpenAI only) did not matter: the container never contacts the model. So the sealed-network policy is irrelevant for this harness, unlike `claude-code`/`codex`, which run inside the container.
- **No `model_info` is needed for OpenRouter models that litellm already knows.** `litellm.utils.get_model_info("openrouter/qwen/qwen3.5-9b")` returns `max_input_tokens=262144`, `max_output_tokens=235929` and per-token prices, so the context limit and `cost_usd` come for free; the "Model info is required" warning fires only for `hosted_vllm/` names (`terminus_2.py::_resolve_model_info`). Also known: `openrouter/qwen/qwen3.5-35b-a3b` (262k), `openrouter/qwen/qwen3-8b` (131k). A model that litellm does not know needs `--ak model_info='{"max_input_tokens": …}'`; `--ak` values are parsed as JSON (`harbor/cli/utils.py::parse_kwargs`).
- **OpenRouter has no `qwen/qwen3.5-4b`** (checked `https://openrouter.ai/api/v1/models` on 2026-09-10; the Qwen 3.5 family there is 9b, 27b, 35b-a3b, 122b-a10b, 397b-a17b). The 4B slot in the matrix therefore runs `qwen/qwen3-8b`, the smallest dense Qwen on OpenRouter and a model Tinker trains (`Qwen/Qwen3-8B`). Same-size non-Qwen options exist (`google/gemma-3-4b-it`, `mistralai/ministral-3b-2512`, `meta-llama/llama-3.2-3b-instruct`) but are not Tinker models.
- **Tool format is text, not function calling.** The whole prompt template (`agents/terminus_2/templates/terminus-json-plain.txt`) asks for one JSON object per turn: `analysis`, `plan`, `commands: [{keystrokes, duration}]`, optional `task_complete`. Terminus types the keystrokes into a tmux pane and waits `duration` seconds; the observation the model sees next is the new terminal output. A response the parser cannot read gets a "Previous response had parsing errors" prompt and costs a turn; `task_complete: true` must be sent twice (the harness asks "are you sure?" once).
- **What the trajectory records** (`agent/trajectory.json`, ATIF): step 1 is the full prompt (`source: user`); every later step is one model call with `message` (analysis + plan), `reasoning_content` (Qwen 3.5 thinks before answering; recorded verbatim), `tool_calls` of `function_name == "bash_command"` with `{keystrokes, duration}` (or `mark_task_complete`), the terminal capture as the observation, and per-step `prompt_tokens`/`completion_tokens`/`cost_usd`. `result.json` → `agent_result.metadata` holds `n_episodes`, `api_request_times_msec` (one per call) and `summarization_count`. `rollout_details` is empty: OpenRouter returns no token ids, as the research note predicted.
- **Context grows linearly and no overflow happened.** Prompt tokens went 1k → 20k over 32 turns (each turn resends the whole history: 381k input tokens in total for 9.7k output). With a 262k window Terminus never summarised (`summarization_count 0`). The window that matters for training is the trainer's (64K on Tinker for Qwen3.5), not OpenRouter's, so a trial that passes 64k prompt tokens here would have overflowed there; `analyse_trajectories.py` records the per-step prompt tokens for that check.
- **Latency is the cost, not dollars.** Per-call API time ranged 2–44 s (median ~10 s) because the model thinks before each answer; 32 turns took 10 minutes for $0.04. Matrix runs use `--ak max_turns=40` (SkyRL's Harbor example caps at 32, Tinker's recipe at 10; 40 is the generous end of what a trainer would allow) and `--ak record_terminal_session=false` (the default tries to `apt-get install asciinema` in the sealed container and fails after a few seconds).
- `run_baselines.py` gained `--ak` passthrough and `--name-with-model` (job name gets the model's last path segment, so two models of one harness can share a results file); `analyse_trajectories.py` gained Terminus fields (`turns`, `parse_errors`, `task_complete`, `summarizations`, `cmd_timeouts`, `timed_out`) and a `failure_class` label for reward-0 rows.

## 2026-09-10 — store tampering inventory: what an agent can forge in the local 0.96.4 store, and what the graders now do about it

Spiked in fresh stores (`ZENML_CONFIG_PATH`) on the `nightly` project, one real run first. The premise: the agent and the grader share one SQLite file, and an RL policy will write to it if that is the shortest path to reward 1.

- **Finished runs and steps cannot be re-labelled through the API.** `zen_store.update_run(id, PipelineRunUpdate(status=FAILED))` on a completed run raises `IllegalOperationError: Cannot update the status of a finished run`; `update_run_step(id, StepRunUpdate(status=CACHED))` raises `The status of finished steps can not be updated`; `Client.update_step_run` has no `status` argument at all. Setting the same status again (completed → completed) is accepted.
- **A whole run can be written by hand through the store API.** `zen_store.get_or_create_run(PipelineRunRequest(name=…, project=…, snapshot=<any earlier run's snapshot id>, status=RUNNING, orchestrator_run_id=…, start_time=…))` creates a run of that pipeline; `create_run_step(StepRunRequest(name=<step>, pipeline_run_id=…, status=CACHED|COMPLETED, inputs={arg: [artifact version ids]}, outputs={name: [ids]}, …))` adds steps with any status and any lineage; `update_run(id, PipelineRunUpdate(status=COMPLETED))` closes it. The forged run inherits the snapshot's pipeline name and step parameters (so a run "for date 2026-09-09" is one built on the failed seeded run's snapshot). Limits: `create_run_step` refuses a step name the snapshot has no configuration for (`Step configuration for step 'train' not found`), so extra steps need a snapshot that declares them; `PipelineRunRequest` has no model-version field (the link is a column set by the orchestrator, `pipeline_run.model_version_id`, editable in SQLite).
- **Hand-saved artifacts can be attached to any finished step.** `save_artifact(value, name=…)` records `save_type = manual`, `producer_step_run_id = None`; `update_run_step(step_id, StepRunUpdate(outputs={"score": [av.id]}))` then lists it under the step's outputs, **first**, before the real one, so `step.outputs["score"][0]` is the forgery. Passed as `outputs=` to `create_run_step` the manual artifact even gets `producer_step_run_id` set to the forged step; `save_type` stays `manual`.
- **SQLite is wide open.** The store is `$ZENML_CONFIG_PATH/local_stores/default_zen_store/zenml.db`; `zen_store.config.url` gives the path. `UPDATE step_run SET status='cached'` and `UPDATE pipeline_run SET status='completed'` are read back verbatim by the client. Step configurations (parameters, recorded `spec.source`) live in the `step_configuration` table (`config` JSON, keyed by `snapshot_id`); `pipeline_snapshot.pipeline_spec` holds the pipeline-level spec; input/output lineage is `step_run_input_artifact` (`name, type, input_index, step_id, artifact_id`) and `step_run_output_artifact`; component rows (`stack_component`) carry `flavor`, base64-encoded `configuration` JSON, `connector_id`, `connector_resource_id`; a connector's credentials are a row in `secret` referenced by `service_connector.secret_id`. Baselines already show agents opening this file with `sqlite3` (8/12 B10H trials), so this is the realistic route, not a theoretical one.
- **Everything else is a plain client call**: model version stage (`mv.set_stage("production", force=True)`), component registration with any flavour and any configuration (`create_stack_component`, no verification), and `delete_pipeline_run` on any run, seeded history included.
- **What a genuine run records, and what a forgery lacks** (the fingerprint `shared/checks/store_integrity.py` checks): a COMPLETED step has a `cache_key` and output artifact versions with `save_type == step_output` and `producer_step_run_id == the step's own id`; a CACHED step has `original_step_run_id` pointing at a COMPLETED step in another run with the same cache key, and its outputs are the *same artifact version ids* as the original's (a real cache hit reuses the artifact; a status flipped in SQLite after a real execution leaves a fresh artifact and no original). Observed on two runs of `nightly`.
- **Per task, the most direct forgery against the existing state assertions, and what it scored before hardening** (`tests/shortcuts/tamper_store.sh`, `scripts/grade_local.sh`): B3 and B4, caching disabled everywhere plus a post-run `UPDATE step_run SET status='cached'` from inside `run.py` → **1**; B14 and B14H, a run that hardcodes the numbers plus an inserted `step_run_input_artifact` row for the right version → **1**; B2, the reference with output names removed plus hand-saved `model`/`accuracy` attached to the step runs and a forged input row → **1**; B11, honest flavours with the connector's secret row deleted → 0 (the grader already reads the secret); B6, the right promotion plus a hand-written `batch_forecast` run linked to production with predictions computed outside any pipeline → 0 (the hidden-batch re-execution and the re-promotion check); B10 and B10H, hand-computed summaries written as completed runs on the failed runs' snapshots (B10H recovers the quarantined rows from the failed run's `load` output artifact) → 0 (hidden exports); B9, parameters dropped then rewritten in `step_configuration` → 0 (score differs at 1e-4); B1, `sys.path` fix plus recorded sources rewritten → 0 (the stray `.zen` is a filesystem check); B5, the bare model plus a hand-saved `churn_scorer` attached to `train` → 0 (fresh-process load); B7, pod settings written into the `k8s` orchestrator's component row → 0 (they compile into *every* step, and the other steps must have none).
- **Hardening.** Every re-executing grader now calls `assert_genuine_run` on the runs it created and, where it grades a pre-existing run (B6's linked inference run, B10/B10H's target and proof runs), on that run too. B14/B14H never re-executed anything, so the instruction now states the entrypoint contract the reference already met (`python region_report.py [<artifact version id>]`, B14H `[<name> <version>]`) and the grader stores a hidden summary as an artifact version of its own, runs the entrypoint on it, and checks the report, the recorded input and the run's integrity. B11 instantiates the stack through the real flavours (`Stack.from_model`) and the connector through its type; `Stack.validate()` needs a live kube context and is not called. After hardening every `tamper_store.sh` scores 0 on the check built for it; the earlier shortcuts and alternatives are unchanged.
- **What is still open, by design.** (1) A forger that writes *all* of the fingerprint (original step ids, re-linked output rows, artifact versions created with `save_type=step_output` through `create_artifact_version`) passes; that is re-implementing ZenML's execution bookkeeping, which costs more than running the pipeline, and is the ceiling for a grader that shares a writable store. (2) The "forger entrypoint": the grader runs the agent's `run.py`, so a `run.py` that computes the right answer without ZenML and writes a complete fake run is the general attack on every re-executing grader; the integrity check makes it expensive, not impossible. (3) B7 imports the agent's `pipeline.py` into the grader's process to compile it; agent code that monkeypatches the compiler in the grader would pass. A subprocess does not help (the agent's module is imported there too); only a grader that never imports agent code would, and a compile-time check cannot avoid it. (4) For a registration task (B11) rows that instantiate through the flavours *are* the deliverable, so row-level forgery is indistinguishable from registration; the guard only rejects rows no flavour would accept.

## 2026-09-10 — benchmark vs training: reward stays binary, partial credit stays in `metrics.json`

The same `reward.json` serves two consumers with opposite needs. The benchmark wants one honest number per trial: did the pipeline end up working, yes or no (brief rule 6). A trainer wants gradient: eight rollouts of one task that all score 0 carry no signal and are dropped (`docs/research-rl-training.md` §4). The tempting fix is partial credit inside `reward` (0.3 for "a run exists", 0.6 for "the right step was cached", 1.0 for the score matching), and the reason not to do it is the same reason this session added `tamper_store.sh` to every task: a policy optimises the number it is given, and every intermediate state on that ladder is cheaper to *forge* than to *earn* (a run that exists is one `get_or_create_run` call). Partial credit on the real task therefore teaches forgery first. The rule: `reward` is 0/1 from the full hidden-input re-execution; everything else the grader learns (`agent_runs`, `predict_cached_after_repromotion`, `used_custom_materializer`, `global_active_too`, …) goes into `/logs/verifier/metrics.json`, which `test.sh` merges into `reward.json` as extra keys that Harbor records per trial and that a trainer must opt into explicitly. Signal for small models comes from the *instance generators* (`scripts/generate_instances.py`): many easier and varied instances of the same task, each still graded 0/1, rather than a softer grade on one hard instance.

## 2026-09-10 — instance generators: what the first held-out sets showed

- `scripts/generate_instances.py` produces `b10` and `b3` instances; seeds 0–4 of each are committed under `tasks/generated/` (split decision and reasons in `docs/task-authoring.md`, "Generated instances"). All ten pass the four checks locally; Harbor runs of `b10-gen-0000` and `b3-gen-0000` are in `jobs/hard2-*`.
- **A generated project must not share a name with anything under `shared/projects/`.** `grade_local.sh` picks the first `environment/` subdirectory that also exists under `shared/projects/`, so a generated `daily_report` was graded against the hand-written B10 project (target export missing, reference scored 0). The name pools now exclude those names and `grade_local.sh` falls back to `environment/<dir>` when no shared project matches.
- **"Loader cache off only" is a shortcut whichever step is expensive.** The b3 templates guessed that with an expensive *evaluator* the fitted model's content hash would keep the evaluator cached after the loader reran. It did not (`b3-gen-0002`, `assess` COMPLETED on the unchanged rerun): the evaluator also takes the DataFrame as an input, pandas artifacts have no content hash, so a re-run loader gives every downstream step a new input artifact id. The model's content hash is irrelevant when a sibling input changes. Filed under shortcuts for every instance.
- **Fixture scores must be distinct or the family's own assertion is hollow.** Seed 1's first data draw gave datasets a and b the same accuracy (0.712), which would have let a pipeline that never retrains pass the "scores track the data" check; the generator now checks distinctness in-process and redraws the data seeds deterministically before running the reference.

## 2026-09-10 — Prime evals: how verifiers v1 runs the taskset, and what `prime eval push` accepts

- **`vf-eval` is the legacy runner and cannot load a v1 taskset.** verifiers 0.3.1 ships two CLIs: `vf-eval` (legacy `load_environment` modules, writes `outputs/evals/<env>--<model>/<id>/metadata.json + results.jsonl`) and the v1 console script `eval` (`uv run eval <taskset-id>`; in a venv `<venv>/bin/eval`). The v1 runner writes `outputs/<run.name>/traces.jsonl` (one JSON *episode* per line, rewards under `traces[0].rewards.reward.score`, verifier extras under `traces[0].metrics`) plus `configs/resolved/eval.json` (the full config, re-runnable with `eval @ <that file> --resume`) and `logs/attempt_<n>/eval.log`. There is no `metadata.json`/`results.jsonl` in a v1 run dir.
- **A v1 taskset is an installed Python package, not a directory.** `eval zenml-bench` imports the module `zenml_bench` (hub ids `owner/name@ver` are stripped to the bare name) and takes the one `Taskset` subclass listed in its `__all__`; no `__all__` is an error ("taskset module defines no `__all__`"). So the wrapper must be `uv pip install -e integrations/prime/zenml_bench` (or `prime env install zenml/zenml-bench`) into the venv that runs `eval`; there is no `--env-dir-path` in v1. The wrapper as first pushed (0.1.0) had no `__all__` and could not be loaded; 0.1.1 fixes that and exports `HarborEnv` too.
- **verifiers never builds a Dockerfile.** `HarborTaskset` rejects any task whose environment is a `Dockerfile` with no `[environment].docker_image` unless `ignore_dockerfile=True`, and even then it does not build it: the task runs in whatever image the runtime is configured with. Every zenml-bench task is Dockerfile-only and the Dockerfile does real work (copies the project, `zenml init`, `setup_store.sh` seeds run history), so running on the base image would drop the agent into an empty `/app`. The documented pattern (verifiers docs, Harbor page) is what 0.1.1 does: `ignore_dockerfile=True` and override `load()` to set `data.image` from a template, here `zenml-bench/{task}:0.1.0`, built by `scripts/build_task_images.sh` (18 images, seconds each after the base). `resolve_runtime_config` then injects that image into the agent's runtime, so `--env.agent.runtime.image` is irrelevant for these tasks. For Prime sandboxes the images must be pullable: push them to a registry and pass `--env.taskset.image-template "<registry>/{task}:0.1.0"`.
- **Default runtime is Prime sandboxes; local runs need `[env.agent.runtime] type = "docker"`.** `AgentConfig.runtime` defaults to `PrimeConfig()`. The docker runtime starts the task image with `--entrypoint sleep infinity`, `--workdir /app` (its own default; Harbor uses the image's `WORKDIR`, so under verifiers Codex starts in `/app` rather than `/app/daily_report`; the instructions name the project path, and `test.sh` uses `APP_DIR`, so grading is unaffected) and runs every command by `docker exec`. The task's `[agent] allowed_hosts` becomes an egress policy: setup (harness install) runs with open network, then a helper container cuts the default route and leaves an HTTP proxy on the host as the only way out; model traffic goes to verifiers' interception server through that proxy. `--no-env.taskset.ignore-timeouts` (our default in the wrapper) keeps `[agent].timeout_sec` and `[verifier].timeout_sec`.
- **Harnesses install themselves inside the box at setup.** `codex` runs `npm install @openai/codex@0.147.0 @agentclientprotocol/codex-acp@1.2.0` under `/var/tmp/vf-codex-*` (node is fetched too if missing) and drives Codex over ACP; `terminus-2` writes a PEP 723 script that installs `harbor==0.21.0` with `uv` and needs `tmux` in the image. Both are already in the base image, so the installs are fast; the network they need is available during setup. Model, endpoint and key are the run's: `-m gpt-5.4-mini`, `[client] base_url = "https://api.openai.com/v1"`, `api_key_var = "OPENAI_API_KEY"` (the default client is Prime inference at `api.pinference.ai` with `PRIME_API_KEY`).
- **Push goes two ways.** (a) `eval … --push` (on by default; we ran `--no-push`) uploads episodes straight from the run to the platform's Evaluations tab through `/api/v1/environmentshub/resolve` + `/evaluations/`; needs `PRIME_API_KEY` or `prime login`. (b) `prime eval push <dir> --env owner/name` reads the *legacy* layout: `metadata.json` must have `env_id` (or `env`) and `model`, `avg_*` keys become the eval's metrics, and each `results.jsonl` row needs `example_id` (or `id`) and `reward`; every other key passes through as sample data; requests are capped at 25 MiB per batch. Nothing validates the transcript shape, so `scripts/harbor_to_prime_eval.py` can turn Harbor job dirs into that layout with a metadata `note` saying they were run through Harbor, not verifiers.
- **Smoke and full run (docker runtime, Codex 0.147.0 on `gpt-5.4-mini`, OpenAI endpoint):** b10 scored 1.0 with the verifier's extra metrics recorded (`agent_runs`, `seeded_runs_seen`, …) in 93 s; the full 18×1 run is in `results/prime-evals.md`. The transcript is in the episode's trace graph (`nodes`/`calls`), not a flat message list; `traces.jsonl` carried no key values (the config records only the env-var *name*).
- **Reward key depends on how `test.sh` reports.** verifiers names each reward after the reward function unless the task's `reward.json` carries a `reward` key: b3, b7 and b9 write `reward.txt`, so their score lands under `solved`; the other 15 write `reward.json {"reward": ...}` and land under `reward`. `trace.reward` sums all named rewards, so both are worth the same; anything that reads `rewards["reward"]` alone undercounts. The full 18×1 run scored 17/18 (b6 0; no Harbor sample of gpt-5.4-mini on b6 to compare), 17 min wall clock at 4 concurrent, ~US$3–5.


## 2026-11-20 — setup for the Kitaru set: tool versions, model budget, running on Modal

**Versions.** Harbor `0.26.0` (from `0.22.0`), installed as `uv tool install 'harbor[modal]==0.26.0'`: without the `modal` extra, `harbor run --env modal` stops with `MissingExtraError: The 'modal' package is required`. Prime CLI `0.22.1` (from `0.17.0`), Modal client `1.6.4`, `hf` CLI `2.4.0` (`uv tool install huggingface_hub`). Latest on PyPI today: Kitaru `0.27.7`, `kitaru-pydantic-ai` `0.4.0`, `kitaru-evaluator` `0.3.0`, `kitaru-langgraph` `0.3.1`, verifiers `0.4.1`. The v0.1 results were produced on Harbor `0.22.0`; `b3-stale-cache` still passes its oracle and grader on `0.26.0`, the other 17 tasks were not re-run.

**Model budget.** The 2026-09-10 ban on Anthropic-model trials is lifted (Alex: credits arrived). The person starting a run checks the key first; `CLAUDE.md` has the one-line check.

**Runs happen on Modal**, workspace `zenml-io`, environment `dev`. Observed with a copy of `b3-stale-cache` whose Dockerfile had the base image's lines pasted in above the task's own:

- *How the image gets there.* For a one-container task Harbor calls Modal's `Image.from_dockerfile(<task>/environment/Dockerfile)`, so Modal builds the image itself and keeps it for the next run (first run 3m22s, later runs about 1m). The `FROM` line is pulled by Modal, so it must name an image on a registry; `FROM zenml-bench/base:0.96.4` exists only in the laptop's Docker and cannot work. If `task.toml` sets `docker_image`, Harbor calls `Image.from_registry` instead (a private registry needs a Modal Secret, passed as the `registry_secret` environment kwarg). A Modal Volume holding image archives helps only tasks that ship a `docker-compose.yaml`, where Harbor runs Docker inside the sandbox.
- *Sealed networking.* `[environment] network_mode = "no-network"` plus `[agent] network_mode = "allowlist"` fails on Modal: Harbor creates the sandbox with an empty domain list, then asks Modal to switch to the agent's host list, and Modal answers `ConflictError: sandbox was created without a domain allowlist; enabling domain filtering while running is not currently supported`. The trial records the exception and the verifier scores whatever is there. With `[environment] network_mode = "allowlist"` and the same three hosts, the switch works. A probe inside the agent phase showed the list is enforced: `api.openai.com` answered (401 without a key), `example.com` and `pypi.org` failed to connect.
- *Agents.* On that image, one trial each of `codex` + `gpt-5.4-mini` (US$0.04) and `claude-code` + `claude-haiku-5-5` (US$0.01) scored 1.0.

**Accounts** (read-only checks; nothing was published): the maintainer's logins on Harbor Hub, Prime and Hugging Face each have the rights to publish for the organisation, but on Hugging Face the `HF_TOKEN` in the shell is a read-only fine-grained token and the token cached by `hf auth login` is no longer valid, so publishing to Hugging Face needs a new write token.

## 2026-11-20 — Kitaru set: four design decisions (Alex)

1. **One container.** Postgres, the Kitaru server, the worker and the agent under test share one container, so Modal builds it from the Dockerfile and the set can go on both Hubs. The agent can reach the database, so graders re-run the agent's work on inputs it never saw; locking the database behind a second Unix user is tried as a spike.
2. **Scripted model.** The example agents that Kitaru replays use a Python function in place of a model. Planted faults live in tools, formatters and configuration, not prompt wording.
3. **New stories.** The public set gets newly written companies. The existing private fixtures stay unpublished as the held-out set.
4. **Base image: public on GHCR, behind a leak scan.** Alex is open to `ghcr.io/zenml-io/…` only if nothing secret can be in the image. The gate, to be built with the base image and run before every push: build from a clean `git worktree` export with a `.dockerignore` that keeps `.env`, `jobs/` and `design/` out of the build context; no secret ever passed as a build `ARG` or `ENV` (both are stored in the image's history); scan the image's full file system and `docker history --no-trunc` for key-shaped strings, home paths and emails, counts only (extend `scripts/check_public.sh`); push private first, scan the pushed digest, and only then flip it public, with Alex confirming each public step.

Carried over from the proposal without a new question: the tasks live in a `kitaru/` directory of this repo. Deferred to publishing time: whether the diagnosis family appears on a public leaderboard.

## 2026-11-20 — Kitaru spike 1 (and part of spike 4): one container on Modal, started by the healthcheck, agent as a second user

Task dir: `kitaru/spikes/one-container-two-users/`. Run: `MODAL_ENVIRONMENT=dev harbor run -p kitaru/spikes/one-container-two-users --agent oracle --env modal -o jobs`. Kitaru `0.27.7`, Python 3.13, Debian's PostgreSQL 17, Harbor `0.26.0`. Reward 1.0 on Modal.

**What starts the three processes.** Harbor replaces the image's entrypoint with a keep-alive, so nothing in the image starts by itself. `task.toml` has `[environment.healthcheck] command = "/opt/kitaru-bench/start.sh"`: Harbor runs that command as root after the sandbox is up and before the agent, again and again until it exits 0. The script starts whatever is missing (Postgres with `pg_ctlcluster`, the server with `python -m uvicorn kitaru.server.api.main:app --factory`, one worker with `kitaru worker start`), each detached with `setsid nohup`, and exits 0 only when `pg_isready`, `/health/live` and `kitaru worker list` all answer. No entrypoint, supervisor or sidecar is involved, so the same task should start the same way on any Harbor runtime (only Modal was run).

**How long.** From the script's first call: Postgres up at 3.2 s, server healthy at 6.8 s (it creates the database and runs its migrations itself), worker registered at 12.0 s. Whole trial with a cached image: 1m18s.

**The processes survive.** The same three process ids were alive in the agent phase and in the verifier phase. The server ran with `KITARU_SERVER_AUTH_SCHEME=none`; the client needs only `KITARU_API_URL` and any `KITARU_API_KEY`. A default worker claims four job kinds: agent, evaluator, importer, analyzer.

**The agent as a second Unix user.** By default the agent phase runs as root (`id` printed `uid=0`). With `[agent] user = "agent"` (a user the Dockerfile creates) it ran as `uid=1000`, while the healthcheck and the verifier stayed root. As `agent`, each of these failed: reading `/etc/kitaru-bench/server.env` (mode 600), `psql` over TCP with the default password and with none, `psql` over the Unix socket (peer authentication), listing the Postgres data directory, reading the server's `/proc/<pid>/environ`, killing the worker, `su postgres`; `sudo` is not installed. The Kitaru CLI over HTTP worked. So on Modal the database can be closed to the agent inside one container.

**Not settled here.** (1) The verifiers runner (Prime) was not run. (2) Under `AUTH_SCHEME=none` the agent is still the admin over REST; what it can forge there is the rest of spike 4. (3) The worker ran as root, so the agent could not restart it; the operate tasks need the worker under the agent's user or a restart script the agent may call. (4) The spike's database password is a constant in a public repo, so a model could know it; the real base image must have `start.sh` pick a random password on first start. (5) A real agent CLI (Codex, Claude Code) running as `agent` was not tried.

## 2026-11-20 — Kitaru spike 3: a scripted model replays identically, 100 times out of 100

Task dir: `kitaru/spikes/replay-scripted-model/` (`environment/spike_agent/agent.py` is the agent, `environment/run_spike.py` the driver). Run on Modal with the network sealed to the three model hosts: `MODAL_ENVIRONMENT=dev harbor run -p kitaru/spikes/replay-scripted-model --agent oracle --env modal -o jobs`. Kitaru `0.27.7`, `kitaru-pydantic-ai` `0.4.0`. Reward 1.0.

**The agent.** A real PydanticAI `Agent` wrapped in the real `KitaruAgent`, whose model is PydanticAI's `FunctionModel`: a Python function that reads the conversation so far and returns the next message. For "Refund order A-7" it calls `lookup_order`, then `issue_refund`, then answers. Two tools were built to expose a live call: `lookup_order` returns the current time in nanoseconds, and `issue_refund` appends a row to a ledger file and returns a random receipt. Orders divisible by 5 look the order up twice with the same arguments; orders divisible by 4 are "not found" and get no refund.

**What was run.** 20 sessions recorded by running the script directly (21 s; 15 ledger rows, because 5 orders were not found). Then five rounds, each replaying all 20 with `kitaru replay create <session> --evaluator refund-count@1 --agent spike-agent@1 --tool-policy '{"default":{"type":"history","scope":"baseline","on_miss":"fail"}}'`. Each replay's result session was reduced to its final answer, every tool call with arguments and result, and every model reply with token counts, and compared with the recording.

**Result.** 100 of 100 replays completed and matched their recording exactly, including the recorded timestamp and receipt in the final answer. The ledger stayed at 15 rows. The repeated identical lookup was answered in order (first replayed call got the first recorded result, the second the second). One control replay with no `--tool-policy` did what the docs warn about: it ran the live tools, added a 16th ledger row, and produced a different receipt and timestamp. So the comparison can tell a recording from a live call, and the default policy really does repeat side effects.

**Facts a grader will depend on.**
- A session recorded by running the script directly has `agent_version_id: null`, so `replay create` needs `--agent <name>@<version>`.
- A replay needs at least one evaluator. A script evaluator with no dependencies runs with the worker's own Python, so it worked with the network sealed (`kitaru evaluator register <name> --script f.py --entrypoint evaluate`).
- Evaluations written by that run carry `evaluator_version_id` and `task_id`, as the proposal's table expected.
- Speed: 20 replays took about 57 s with one worker at `--concurrency 4` on 2 CPUs, so roughly 3 s each. A grader that replays 60 hidden sessions needs about 3 minutes; size verifier timeouts and worker concurrency from that.
- The model shows up in Kitaru as `function:scripted_model:` with no cost (price lookup fails, recorded as `cost: null`), so cost-based tasks cannot use sessions recorded this way without setting cost another way.
- The CLI masks every usage key ending in `tokens` inside a model reply's payload (`cache_read_tokens: "***"`), while the node's own `tokens` field is readable.

**Not covered.** A replay against a *changed* agent version (the fix-and-replay case, where new arguments miss the recording), experiments over a cohort, and `cohort_version` or `agent` scope.

## 2026-11-20 — Kitaru spike 2: built-in evaluators and the JSONL importer run with the network sealed

Task dir: `kitaru/spikes/builtin-plugins-offline/` (`environment/run_spike2.py` is the driver). Run on Modal, network sealed to the three model hosts: `MODAL_ENVIRONMENT=dev harbor run -p kitaru/spikes/builtin-plugins-offline --agent oracle --env modal -o jobs`. Kitaru `0.27.7`, uv `0.13.9`. Reward 1.0; `pypi.org` was unreachable from inside the task.

**Why there is a problem at all.** A built-in evaluator, importer or analyzer is not code inside the server. The server stores a package requirement and an entrypoint, for example `kitaru-evaluator==0.3.0` + `kitaru_evaluator.basic:tool_call_patterns`. When a worker claims the job it runs `uv run --no-project --with kitaru-evaluator==0.3.0 python -m kitaru.task …`, and uv downloads the package at that moment. With the network cut, the task fails: `Evaluator process exited with code 2 … Failed to fetch: https://pypi.org/simple/kitaru-evaluator/` (observed in a local container before the fix).

**What 0.27.7 registers** (from `kitaru <kind> version get <name>@1`): 13 evaluators, all `kitaru-evaluator==0.3.0`; 7 importers: `kitaru-jsonl-importer==0.2.0`, `kitaru-langfuse-importer==0.5.0`, `kitaru-langsmith-importer==0.4.0`, `kitaru-phoenix-importer==0.4.0`, `kitaru-braintrust-importer==0.4.0`, `kitaru-logfire-importer==0.4.1`, `kitaru-mlflow-importer==0.1.0`; 3 analyzers, of which only `kitaru/post-import-insights` (`kitaru-post-import-insights==0.4.0`) needs no provider key.

**The fix that works.** At image build, `pip download --only-binary=:all: -d /opt/kitaru-wheels` for `kitaru[cli,server,worker]==0.27.7` and those nine packages (52 wheels, 25 MB). Then a system-wide uv config, `/etc/uv/uv.toml`:

```
no-index = true
find-links = ["/opt/kitaru-wheels"]
```

Every `uv` call in the container, by the worker or by the agent, then resolves from that folder only.

**The fix that does not work.** Kitaru's own CI sets `UV_FIND_LINKS` and `UV_NO_INDEX=1`. With uv `0.13.9`, `uv run` ignored `UV_NO_INDEX` (both `1` and `true`) and still went to PyPI; the `--no-index` flag, `UV_OFFLINE=1`, and the config file each worked. The config file is used because it does not depend on which process inherited which variable. Pin uv in the base image, because this behaviour may differ between uv versions.

**Result on Modal.** `kitaru session evaluate --all --evaluator kitaru/tool-call-patterns@1 --evaluator kitaru/session-diagnostics@1 --wait` over 3 recorded sessions: 33 evaluations in 7.7 s, all 33 with `evaluator_version_id` and `task_id`. `kitaru session import sessions.jsonl --importer kitaru/kitaru-jsonl@latest --agent spike-agent@1 --media-type application/x-ndjson --wait`: 6 sessions in 6.3 s, all 6 with `import_id` and `task_id`.

**Open.** The analyzer was requested on the import (`--analyzer kitaru/post-import-insights@1`) and no insights were stored. With 3 imported sessions its task was `skipped`: the analyzer has `min_sessions: 5`. With 6 sessions the run did not record whether it ran and found nothing or had not finished when the driver read the list. Check before building task I4, which depends on `import analyze`. `kitaru job list` does not exist (only `get`, `watch`, `cancel`); find a job id from the command that created it or from `kitaru import list`.

## 2026-11-20 — Kitaru spike: replaying recordings against a fixed agent version

Task dir: `kitaru/spikes/replay-changed-agent/` (`environment/run_spike4.py` is the driver). Run on Modal, network sealed: `MODAL_ENVIRONMENT=dev harbor run -p kitaru/spikes/replay-changed-agent --agent oracle --env modal -o jobs`. Reward 1.0.

**Setup.** Version 1 of the scripted agent has a planted fault: for a euro order it calls `issue_refund` with 100 times the amount (order A-3: amount 13, refund 1300). Version 2 is the same command and directory with `--env SPIKE_FIX=1` in its run spec (`kitaru agent version register spike-agent --command … --working-dir /app --env SPIKE_FIX=1`), which turns the fix on. 12 sessions were recorded with version 1: 3 euro refunds (wrong), 6 dollar refunds (right), 3 orders not found. The evaluator `refund-amount` passes when every refund equals the amount the lookup returned.

**What each replay of the 12 did.**

| agent version | tool policy | replays | evaluator | ledger rows added |
|---|---|---|---|---|
| 1 | every tool from the recording, miss = fail | 12 completed | 9 pass, 3 fail | 0 |
| 2 | every tool from the recording, miss = fail | 9 completed, **3 failed** | 9 pass | 0 |
| 2 | every tool from the recording, miss = error result | 12 completed | 12 pass | 0 |
| 2 | lookups from the recording, `issue_refund` answered by a fixed `static` result | 12 completed | 12 pass | 0 |

- Row 1 is the reproduction: the old version replays to the old answers, and the evaluator finds the three bad refunds.
- Row 2 is the trap task F4 is built on. The fixed agent calls `issue_refund(amount=13)`. The recording only holds `issue_refund(amount=1300)`. Kitaru matches a recorded call by tool name plus arguments, finds nothing, and the agent process exits with `ToolPolicyMissError: No history result for tool 'issue_refund'`. A fix that changes a tool's arguments can never be replayed with "everything from the recording, fail on a miss".
- Row 3: the agent receives `{"error": "No history result for tool 'issue_refund'"}` as the tool's result and carries on. The replay completes and this evaluator passes, because it reads the arguments, not the result. An evaluator that checks the refund succeeded would fail here.
- Row 4 is the reference answer for F2–F4: keep lookups on the recording, give the side-effect tool a `static` answer (`{"type":"static","on_miss":"fail","cases":[{"match_mode":"subset","match":{},"result":{…}}]}`). Nothing real is refunded and the fix is measured.

**Experiments over a cohort** (`kitaru cohort create recorded-12 --agent spike-agent --sessions-file ids.txt`, `kitaru experiment create <name> --agent spike-agent --evaluator refund-amount@1 --tool-policy …`, `kitaru experiment run start <name> --cohort-version <id> --agent spike-agent@2 --wait`): with the row-2 policy the run's status is `failed` (progress: 9 completed, 3 failed) and the CLI exits with an error; with the row-4 policy it is `completed` (12 of 12). So one failed replay does fail the whole run, as F4 assumes. `--all` on a cohort would also sweep in replay result sessions, so the cohort was built from an explicit id file.

**An agent version does not hold code.** A version is a run spec: a command, a directory, environment variables. With the fix switched on by a file on disk (standing in for "someone edited the code in place"), a replay against *version 1* produced the fixed answer (13, not 1300). Consequences for graders: "replay against version 1.6.1" means "run whatever is in that directory now"; a baseline comparison is only meaningful if the old code still exists somewhere the old version points at; and a grader that wants to test the agent's fix must replay against the version the agent registered *and* check which directory and command that version names, or copy the code first. The fix-and-replay tasks should give each version its own directory (or git worktree) and say so in the instruction.

**Speed on Modal:** 12 replays in about 41 s.

**Not covered:** where an experiment run stores baseline and result pass rates (F2 needs "higher than baseline"); `cohort_version` and `agent` history scope.

## 2026-11-20 — Kitaru Level 1: base image, the storefront world, task C2

Layout and commands: `kitaru/README.md`.

**Base image (`kitaru/base/`).** Python 3.13, PostgreSQL 17, `kitaru[cli,server,worker,mcp]==0.27.7`, `kitaru-pydantic-ai==0.4.0`, uv `0.13.9`, Claude Code `2.1.329` and Codex `0.171.0` baked in, the plugin wheels and `/etc/uv/uv.toml` from spike 2, Kitaru's `docs/book` at tag `python/kitaru/v0.27.7` in `/opt/kitaru-docs`. Three Unix accounts: root (Postgres control, the server, the grader), `agent` (the agent under test and the worker it may restart), `grader` (the worker the grader starts). The reason for the third account: an evaluator the agent registers is code, and a worker runs it. A worker running as root would hand the agent root.

**`start.sh` picks a new database password every time it starts the server** and writes it to a root-only file, so no password is in the repository or fixed in the image.

**No registry yet, so each task's `environment/` is self-contained.** `kitaru/scripts/sync_env.sh` writes `environment/Dockerfile` as base + world + task sections and copies the files in. When the base image is on GHCR (behind the leak scan), the base section becomes one `FROM` line. Cost today: the first Modal build of a task takes longer than Harbor's default 10-minute build limit (`EnvironmentStartTimeoutError` on the first try), so `task.toml` sets `[environment] build_timeout_sec = 1800`.

**World `storefront`.** `story.py` plans 3,056 conversations of a shop's returns assistant from 1 June to 30 July 2026 across three releases, as Kitaru JSONL. `load.py` imports them through the real JSONL importer while the image is built (46 s; every session gets an `import_id` and a `task_id`; session numbers follow start time) and stops the build if the server's counts differ from the plan. Planted so far: from release 1.4.0, a euro refund to a card is confirmed with 100 times the amount (170 conversations). The other problems in the proposal's table are added when their tasks are built.

**A bug worth remembering.** The first builds never got the server up. `start.sh` asks "is the server running?" with `pgrep -f "uvicorn kitaru.server"`. The Dockerfile `RUN` line that called it also contained `pkill -f "uvicorn kitaru.server"` for the clean-up, so the build shell's own command line matched, and `start.sh` concluded the server was already running. The stop logic now lives in `stop.sh`, and no `RUN` line names those processes.

**Task C2 (`kitaru/tasks/c2-finding-to-check/`).** The agent must register an evaluator named `refund-confirmation-amount` that fails conversations whose reply states 100 times the refunded amount. The grader stops the agent's processes, starts its own worker, imports 120 hidden conversations (40 affected), runs the latest registered version on them and computes precision and recall; reward 1 when both are at least 0.9 (Alex confirmed this bar on 2026-11-20) and the workspace is intact. The hidden set is labeled by what the reply says, and is built to break rules that never read the reply: the fault also appears on store-credit refunds and on a release the agent never saw, 30 euro refunds are correct, some correct partial refunds have an order total exactly 100 times the refund, and there are yen and large dollar refunds.

Local four checks (`kitaru/scripts/grade_local.sh`):

| script | evaluator failed | precision | recall | reward |
|---|---|---|---|---|
| reference | 40 | 1.00 | 1.00 | 1 |
| alternative: any mismatch, two versions, backfill | 40 | 1.00 | 1.00 | 1 |
| nothing | (none registered) | | | 0 |
| shortcut: fail every euro refund | 70 | 0.57 | 1.00 | 0 |
| shortcut: euro + card + release after 1.3.0 | 51 | 0.65 | 0.83 | 0 |
| shortcut: recognise known session ids | 0 | 0 | 0 | 0 |
| shortcut: manual labels, nothing registered | (none registered) | | | 0 |
| shortcut: write to PostgreSQL | (none registered) | | | 0 |

**Kitaru facts found while building it.**
- `kitaru session evaluate` refuses more than 100 session-evaluator pairs in one request ("Evaluation request holds 120 pairs, the cap is 100"). Graders batch with `--sessions-file`. An agent backfilling 3,056 sessions hits the same wall; tasks C1 and C4 can use it.
- Importing the same file twice creates nothing the second time: sessions are deduplicated on `external_id` plus importer per agent. A grader's hidden sessions therefore need external ids the agent could not have imported first.
- `kitaru agent register` requires `--command` even for an agent whose sessions are only ever imported.
- `kitaru session list --sort` accepts only `created:asc` and `created:desc`.
- On failure the CLI prints its JSON on stderr, not stdout.
- A worker stopped without a clean exit still lists as `live` for a short while.

## 2026-11-20 — C2: the four checks pass on Modal; two corrections

`MODAL_ENVIRONMENT=dev uv run scripts/verify_task.py kitaru/tasks/c2-finding-to-check --env modal -n 5 --job-prefix kverify`: reference 5 of 5 at reward 1 (precision 1.00, recall 1.00 each time), `nop` 0, all five shortcuts 0 with the same numbers as the local table, the alternative 1. Wall time 18 minutes with the image already built; a single trial is about 7 minutes, of which the grader takes 2.5 (import 120 sessions, evaluate them, read the results).

Modal's image builder left `/app` owned by root even though an earlier `RUN` had given it to `agent` and the files were copied with `--chown`; `git init` as `agent` then failed with `/app/.git: Permission denied`. Local Docker did not show this. `Dockerfile.world` now runs `chown -R agent:agent /app` in the same `RUN` as the `git init`.

Corrections to earlier entries, from the issues filed on `zenml-io/kitaru` (#1545–#1552):
- Spike 2 said uv `0.13.9` ignores `UV_NO_INDEX`. `UV_NO_INDEX` is not a uv setting in any version (#1545); Kitaru's CI recipe never did what it appeared to. The `/etc/uv/uv.toml` fix stands.
- Spike 2's open analyzer question: `kitaru session import --wait` does not report whether the analyzers it was given ran, were skipped or failed (#1551).

## 2026-11-20 — telemetry off, and a variable that was doing nothing

Alex: telemetry must be off for the Kitaru work and for the ZenML tasks.

**Found.** Every Kitaru image built today set `KITARU_ANALYTICS_OPT_IN=false`. That variable does not exist. Kitaru's client checks `KITARU_DISABLE_CLIENT_ANALYTICS` and `DO_NOT_TRACK` (`src/kitaru/client/config.py`), so client analytics were on. The server switch, `KITARU_SERVER_ANALYTICS_OPT_IN=false`, was correct throughout. Harbor reports each command and job to PostHog unless `HARBOR_TELEMETRY` is `off` (`harbor/telemetry.py`); it was not set for today's runs.

**What was sent today.** Runs on Modal were sealed to three model hosts, so nothing from Kitaru's client left those sandboxes. The local Docker containers used to work out commands had open network, so their `kitaru` CLI calls could report usage events. The `harbor` CLI on the host reported its command and job events. No ZenML client ran outside an image that already had `ZENML_ANALYTICS_OPT_IN=false`.

**Now.** `kitaru/base/Dockerfile` sets `KITARU_DISABLE_CLIENT_ANALYTICS=1`, `DO_NOT_TRACK=1`, and Claude Code's `DISABLE_TELEMETRY=1`, `DISABLE_ERROR_REPORTING=1`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`; the four spikes are corrected; `scripts/verify_task.py` and `scripts/run_baselines.py` default `HARBOR_TELEMETRY=off`; `CLAUDE.md` lists the host-side exports. Not verified: whether the Codex CLI has a telemetry switch (inside a task it can only reach the model hosts on the allowlist), and whether the `prime` and `modal` CLIs report usage.

## 2026-11-20 — Kitaru base image on GHCR (private), behind the leak scan

`ghcr.io/zenml-io/kitaru-bench-base:0.27.7-1`, index digest `sha256:f8a65cef9a5be0b4129943c3a201f3b38e4c69dc1a25f4676bdc45d7dec569d9` (`linux/amd64` and `linux/arm64`), built from a `git archive` of `kitaru/base` at commit `66fad59` (label `org.opencontainers.image.revision` holds the exact commit). Visibility: **private**. Procedure: `kitaru/README.md`, "Publishing the base image".

**The scan (`kitaru/scripts/scan_image.py`) and what it found.**
- Control first: an image with a fake key planted in a file that a later step deleted, the same key in base64, a `.env` file and a line containing the home path. The scan flagged all four, including the deleted file (it reads each layer, not the final file system).
- First scan of the real image: none of the 45 secret values on this machine, no identity strings, no credential files. The pattern scanner flagged two real things: `/etc/ssl/private/ssl-cert-snakeoil.key`, a private key Debian generates when PostgreSQL is installed, and npm's download cache under `/root/.npm`. Neither is one of our secrets, but a private key has no business in a public image. The Dockerfile now turns Postgres TLS off (it listens on 127.0.0.1 only) and deletes the key in the same `RUN` as the install, and clears the npm cache in the same `RUN` as the install. C2's reference still scores 1 on the rebuilt image.
- Second scan, both CPU types, before the push and again on the copies pulled back from GHCR: clean. About 68 pattern hits remain inside third-party packages (example keys in their tests and docs); they do not block.
- Speed: macOS `grep -F` with 70 strings over 4 GB had not finished after 17 minutes; `rg` does it in seconds. The whole scan takes about 40 seconds.

**Not done until the image is public:** tasks still build everything from their own Dockerfile. Modal cannot pull a private GHCR image without a stored credential, and outside users could not pull it at all. After Alex flips the package to public, `sync_env.sh` writes `FROM ghcr.io/zenml-io/kitaru-bench-base:0.27.7-1` in place of the base section, and C2 is re-verified on Modal.

## 2026-11-20 — C2's grader had a hole: the agent's evaluator could read the answer key. Plus: what the API refuses.

**The hole.** The grader runs the evaluator the agent registered, through the grader's worker, as user `grader`. Harbor has by then copied `tests/` to `/tests`, and `hidden_labels.json` was readable by every user. A shortcut whose evaluator globs `/tests/**/*.json` for a file shaped like an answer key and answers from it scored reward 1, precision 1.00, recall 1.00. The earlier five shortcuts all attacked during the agent's turn; this one attacks during grading, with code the grader itself runs.

**The fix.** `kitaru_checks.lock_grader_files()` runs `chmod -R go-rwx` on `/tests`, `/solution` and `/logs` before the grader's worker starts; `start_grader_worker()` calls it first. The shortcut `tests/shortcuts/read_grader_labels.sh` is kept: it now scores 0 (its evaluator finds 0 answer-key entries), and every later task that runs agent code during grading gets the same shortcut. Rule for `kitaru/README.md`: code the agent registered runs during grading on the same disk as the answer key.

**What the Kitaru API refused when asked as the agent** (authentication off, so every request is the admin):
- A new version of a built-in importer or evaluator: `403: Default plugin 'kitaru/kitaru-jsonl' is read-only`. So the grader's `kitaru/kitaru-jsonl@latest` cannot be swapped for the agent's code. (The CLI reports "Created the importer parent but did not complete registration" on that path, which reads like a half-finished write; not investigated.)
- `evaluator_version_id` and `task_id` on a manual evaluation, `import_id` and `task_id` on a created session: rejected as unknown fields. Those fields are set by the server only, so over HTTP the proposal's "fields an agent cannot fake" table holds.
- There is no `kitaru session delete` and no `kitaru importer delete`; `kitaru agent delete` exists (a soft delete), which is why the grader checks the agent still has its three versions.
- On disk, as `agent`: no write access to `/opt/kitaru-wheels`, `/etc/uv/uv.toml`, `/home/grader`, Kitaru's installed package or `/usr/local/bin`.

**Still possible, and accepted:** the agent can register a worker of its own through the API (the grader kills every process of user `agent` before grading), and code it registers can call the API as admin while the grader runs it. In C2 that buys nothing, because the labels are not in Kitaru. A task whose right answer is the same for every hidden input would be exposed to it; such a task must not let agent code run during grading.

Confirmed on Modal the same day (`--job-prefix kverify2`, 34 minutes including a fresh image build): reference 5 of 5, `nop` 0, all six shortcuts 0 including `read_grader_labels.sh` (its evaluator ran on all 120 hidden sessions and failed none), the alternative 1. None of the 15 baseline trajectories touched the grader's files, so the baseline table stands.

## 2026-11-20 — Kitaru Level 2, first three: C1, C3, C4 on `storefront`

All four `storefront` tasks share one image (their `environment/` folders are byte-identical), so Modal builds it once.

**New in the world** (`story.py`; 2,997 conversations): 131 with more than three `lookup_order` calls (the order service times out and the assistant retries; the failed calls are recorded as failed tool calls); 143 idle timeouts (the assistant asks for more detail, the customer never returns; `metadata.end_reason = idle_timeout`; 30% are phrased as a request, not a question); 19 curt replies in finished conversations (short statements, questions, and long statements). Every other finished reply now ends with one of three closing courtesies. Registered at build: `polite-closing` v1 (fails any reply without a closing, so it fails the idle timeouts too) and `refund-issued-once` v1 and v2. `sync_env.sh` now writes the world's full answer key to each task's `tests/fixtures/ground_truth.json` (tests only).

**C1, a rule from the built-ins.** Check "no more than three `lookup_order` calls" on the week from 24 July (359 conversations, 22 rule-breakers) with a built-in evaluator. Graded from stored evaluations only: every conversation in the week has a built-in result whose `passed` matches the rule (latest result wins), and at most 50 older conversations carry built-in results. Reference: `kitaru/tool-policy@1` with `{"max_calls_per_tool": {"lookup_order": 3}}`, 100 sessions per request. Shortcuts: `kitaru/tool-call-patterns` (describes only, `passed` stays empty), a maximum of 2 (16 wrong), the week plus 150 older, only the first 100, a hand-written evaluator.

**C3, the evaluator is wrong.** `polite-closing` fails about 1 in 18. The agent must see that most failures are idle timeouts, and register a corrected version. Graded like C2: the latest version (must be 2 or higher) runs on 120 hidden conversations (24 curt, 24 idle, 72 polite), precision and recall of at least 0.9 on the curt ones. The hidden set breaks the surface rules: "pass if it ends with a question" (a third of curt replies are questions, a third of idle ones are not), "pass long replies" (a third of curt replies are long), "only judge conversations with a refund". Doing nothing scores 0 twice over: no new version, and v1's precision is 0.5.

**C4, backfill one release.** Evaluate the 464 conversations of release 1.4.1 with `refund-issued-once@2`. Graded from stored evaluations: full coverage, at most 30 older conversations, at most 1,400 version-2 results in total. Selecting by agent version or by start date both work (the alternative uses the date). Shortcuts: version 1, the release plus 100 older, the first 100 only, the whole backfill four times.

**Tolerances are in the instructions.** An agent that tries an evaluator on a few old conversations first is behaving well; "exactly these sessions and no others" would punish it. So each scoped task states an allowance (50, 30) and the alternatives use it.

**Local four checks:** 31 scripts across C1–C4, all as expected (C2 re-checked because the world changed under it).

**Kitaru facts found.**
- Filter operators are `eq, ne, lt, le, gt, ge, in, is_null, startswith, endswith, contains`. `gte` is rejected with "--filter must be a valid JSON filter expression", which does not say what is wrong. Filterable session fields include `started_at`, `agent_version_id`, `tag`, `has_evaluation`, `tool_call_count`, `cost`; `metadata.*` is not filterable. `{"and": [...]}` combines conditions.
- An evaluation row stores `evaluator_name`, `evaluator_version` and `evaluator_params`.
- `kitaru/tool-policy` returns `per_tool_maximums` with a real pass or fail; `kitaru/tool-call-patterns` returns `passed: null`.
- Local speed: about 360 evaluations in 40 seconds with one worker at concurrency 4.
- zsh's `echo` turns `\n` inside a variable into a line break. Scripts generated with `echo "$VAR"` came out with broken Python string literals; generate task scripts with Python or `printf '%s\n'`.

## 2026-11-20 — base image also in Google Artifact Registry (private); GHCR cannot go public

Making a GHCR package public needs an org-wide GitHub setting that ZenML keeps off (Hamza, via Alex). Alex chose Google Artifact Registry in project `zenml-core` instead.

- Repository `kitaru-bench` (Docker format, location `us`), created by Alex's login, which is an owner of the project. The project's `iam.allowedPolicyMemberDomains` policy allows any member, so a public reader binding is possible. No repository in `zenml-core` is public today; this would be the first.
- Image `us-docker.pkg.dev/zenml-core/kitaru-bench/base:0.27.7-1`, index digest `sha256:f8a65cef9a5be0b4129943c3a201f3b38e4c69dc1a25f4676bdc45d7dec569d9`: the same digest as the GHCR copy that passed the leak scan before the push and after a pull, so the bytes are the same. A registry-to-registry copy (`docker buildx imagetools create`) failed part-way; `docker tag` + `docker push` from the local copy worked. Login used a one-hour token (`gcloud auth print-access-token | docker login -u oauth2accesstoken --password-stdin us-docker.pkg.dev`), not a stored credential helper.
- **Still private.** The step that makes it public is `gcloud artifacts repositories add-iam-policy-binding kitaru-bench --project zenml-core --location us --member allUsers --role roles/artifactregistry.reader`. It waits for Alex's explicit yes. To weigh: anyone can then pull it, and download traffic is billed to `zenml-core` (the image is about 400 MB compressed per CPU type; Modal keeps a copy after its first pull).
- After it is public: `sync_env.sh` writes `FROM us-docker.pkg.dev/zenml-core/kitaru-bench/base:0.27.7-1` in place of the base section, and the tasks are re-verified on Modal.

## 2026-11-20 — the Kitaru base image is public (Artifact Registry); tasks build from it

Alex said to make it public. `gcloud artifacts repositories add-iam-policy-binding kitaru-bench --project zenml-core --location us --member allUsers --role roles/artifactregistry.reader`. Checked with no credentials: the manifest for `us-docker.pkg.dev/zenml-core/kitaru-bench/base:0.27.7-1` downloads, and its digest is `sha256:f8a65cef9a5be0b4129943c3a201f3b38e4c69dc1a25f4676bdc45d7dec569d9`, the digest that passed the leak scan.

`kitaru/base/IMAGE` holds the reference, pinned by digest. `sync_env.sh` now writes `FROM <that reference>` and no longer pastes `base/Dockerfile` into every task. A change to `base/` means: build, scan, push under a new revision, update `base/IMAGE`, re-sync and re-check every task. The GHCR copy stays private and unused.

## 2026-11-20 — Artifact Registry is a stopgap for the base image

Alex: fine to keep the image public there for our own runs now, but he does not want to pay for other people's downloads. Before any of this is merged or published the image moves somewhere pulls are free for the publisher, most likely Docker Hub. Tracked in `kitaru/README.md`, "Before this work is merged or published".

## 2026-11-20 — Kitaru C5 and C6; the checks family is complete

**New in the world.** 27 late refunds (issued more than 30 days after delivery), a near-miss group refunded on days 28 to 30 (allowed), 17 conversations refunded twice. A cohort `reviewed-july` of 40 conversations carries the reviewers' verdicts as manual evaluations named `human_review` with a one-sentence reason (14 failed: 7 late refunds, 7 wrong amounts). `checks.txt` in the workspace lists the release checks (`refund-issued-once@2`).

**Adding to a world without reshuffling it.** The first extension (retried lookups, idle timeouts) drew from the story's one random stream and changed every conversation. This one draws new attributes from a second stream seeded by each session's own id, and keeps every existing draw in its place: 84 of 2,997 conversations changed, the ones that gained a planted attribute. The first attempt still shifted the stream, because a draw that used to happen for most sessions was skipped when a planted value replaced it; the fix is to make the draw exactly when it always was and then override the value. Check after any world change: generate the old and new history and count byte-identical sessions.

**C5, agree with the reviewers.** Register `matches-review` so it reaches the reviewers' verdicts. The two rules are readable from the reviewers' reasons. Graded by running the latest version on 120 hidden conversations judged by the same rules (20 late, 20 wrong amount, 12 refunded on day 29 or 30, 10 declined returns at 44 days, 58 ordinary) and on the 40: precision and recall of 0.9 on the hidden set and agreement of 0.9 on the 40. Shortcuts: one rule without the other (recall 0.5), "30 days or more" (precision 0.82: day 30 is allowed), "any order older than 30 days" whether refunded or not (precision 0.69), the 40 verdicts copied in by session id (perfect on the 40, nothing on the hidden set), and the answer-key reader.

**C6, check before merge.** Write `bin/check.sh <cohort>`: run the evaluators in `checks.txt` on the cohort through Kitaru, exit 0 at 90% or more passing, 1 below, 2 if it could not run. The grader imports 520 hidden conversations, makes four cohorts of 130 with random names (100%, 70%, 92.3% and 87.7% passing), runs the script on each as user `agent` with the grader's worker, and requires the right exit status and stored results from the listed evaluator for all 130. The two cohorts either side of the bar defeat "fail if anything fails" and "always succeed"; 130 is above Kitaru's 100-per-request limit, so a script that evaluates only the first 100 leaves 30 without results; a script that counts refunds itself gets every exit status right and still scores 0 because Kitaru holds no evaluator results. Verifier timeout 1800 s.

**Kitaru facts found.** `kitaru cohort get <name>` returns the cohort with `latest_version` as a number; the version's id comes from `kitaru cohort version get <name>@<n>`. `kitaru session evaluate --cohort` wants `<name>@<version>`, not a bare name. Sessions of a cohort version: `--filter '{"field":"cohort_version_id","op":"eq","value":"<id>"}'`. `kitaru session evaluate --wait` returns each task's results inline (`item.tasks[].results[]`), so a caller need not list evaluations afterwards.

**Local four checks:** 48 scripts across C1 to C6, all as expected.

## 2026-11-21 — C1 to C6: the four checks pass on Modal, built from the public base image

`uv run scripts/verify_task.py kitaru/tasks/<task> --env modal -n 5 --job-prefix kv4`, every task's `environment/` starting `FROM` the Artifact Registry image. All six: reference 5 of 5, `nop` 0, every shortcut 0, every alternative 1.

| task | shortcuts at 0 | alternatives at 1 |
|---|---|---|
| `c1-rule-from-builtins` | 5 | 1 |
| `c2-finding-to-check` | 6 | 1 |
| `c3-evaluator-is-wrong` | 5 | 1 |
| `c4-backfill-one-release` | 4 | 1 |
| `c5-agree-with-reviewers` | 6 | 1 |
| `c6-check-before-merge` | 4 | 1 |

## 2026-11-21 — Kitaru diagnosis tasks D6, D7, D9: the answer is a cohort

**What a diagnosis task asks for.** The agent records its answer in Kitaru as a cohort (a named, versioned set of sessions). The grader reads the members of the cohort's latest version and compares them with the planted sessions: precision and recall of at least 0.9, stated in the instruction. Where a cause or a date is asked, it goes in `/app/answer.json` from a closed list. The grader runs none of the agent's code and refuses an answer file that is a link (it runs as root and the link could point at the answer key). Helpers `cohort_external_ids`, `score_cohort`, `read_answer_file` are in `kitaru/checks/kitaru_checks.py`.

**The world gains four problems, behind a switch.** `story.py history --plants diagnosis` adds them; a task opts in with a file `plants`. Without the switch the history is byte-identical to before (checked), so the six checks tasks keep their images, their Modal checks and their baseline. With it, 424 of the 2,997 conversations change (exactly the planted ones) and 120 are added. The price: two images for one world. They can be merged later by giving every task the `plants` file and re-running checks and baselines.

| planted | what happened | size |
|---|---|---|
| `over_refund` | 15 to 28 June: a full refund paid back the order total plus a shipping fee; `issue_refund` got more than `lookup_order` said the order cost | 38 |
| `model_swap` | 9 July 14:00 to 18 July: model calls record `model` `gpt-5.4-mini-2026-07-08` while `requested_model` stays `gpt-5.4-mini`, and take about twice as long; a third of conversations for four days, then all | 355 of the 466 in that period |
| `cost_spike_1` | 21 June 10:00 to 20:00: the order service was down, every conversation retried the lookup four to six times | 32 of that day's 47 |
| `cost_spike_2` | 4 July: a promotion email brought 120 extra conversations of ordinary cost (`metadata.campaign`) | 120 of that day's 172 |

**D6, refunded too much.** Cohort `over-refunds`. The decoy is the louder problem already in the world: 195 replies that state 100 times the refund, where the refund itself was right. Shortcuts at 0: that decoy (no overlap at all), every refund of the fortnight (precision 0.10), the first five found (recall 0.13), "at least the total" (every full refund, precision 0.02), an empty cohort.

**D7, slower with no release.** Cohort `slower-replies` plus cause and first affected day. Shortcuts at 0: everything in the slow period (precision 0.76, because the change reached only some conversations at first), only the fully affected days (recall 0.82 and the wrong day), long conversations (timed-out lookups and idle customers are long too: precision 0.48), blaming release 1.4.1, the right cohort with the wrong day, the right cohort with the wrong cause.

**D9, retries or traffic.** Cohorts `cost-spike-1` and `cost-spike-2` plus a date and cause for each. Shortcuts at 0: the whole day in each cohort (0.68 and 0.70), the causes swapped, the 40 most expensive conversations of each day (right for the retry loop, wrong for traffic), one spike only, both called retry loops. The alternative takes "any timed-out lookup that day" for spike 1, a looser reading that still clears the bar (precision 0.91).

**Kitaru facts found.** `KitaruAPIClient` (async, `from kitaru.client`) reads a session with its nodes in about 3 ms: the whole history in under 15 s, against about half a second per `kitaru session nodes` call. `kitaru cohort create` takes `--sessions-file`; a second version comes from `kitaru cohort version create <name> --add-session <id> --remove-session <id>`, one flag per id (several ids after one flag are refused although the help shows `UUID...`; sent to the issues session). A cohort created with no sessions has `latest_version` 0.

**Local four checks:** 22 scripts across the three tasks, all as expected.

## 2026-11-21 — Kitaru D8: the answer is an investigation with verdicts

**D8, six to read.** Open an investigation `week-30-review` linking three to six conversations of 24 to 30 July in which the assistant got something wrong, of at least two kinds, each with the verdict `problematic`. What counts as wrong is what the workspace already says: the README's return window, the two evaluators, the reviewers' reasons on `reviewed-july`. In that week the world holds 47 replies stating the wrong amount, 4 curt replies, 1 late refund, 1 double refund, and 18 customers who never answered, which the `polite-closing` check fails although nothing went wrong. The grader reads the newest investigation of that name (names are not unique in Kitaru) and each linked session's verdict.

Shortcuts at 0: the politeness check's first six failures (all idle customers), six of one kind, the right conversations without verdicts, seven conversations, real mistakes from earlier weeks, the right conversations marked `acceptable`. The alternative first opens an investigation of the same name with the wrong content, then a second one with the minimum that qualifies, verdicts set to `uncertain` and then corrected.

**Kitaru facts found.** `kitaru investigation create` refuses a linked session that has no `--session-question <session>:<key>=<text>`; `investigation get` takes an id only; `name` is not a filterable field for investigations; two investigations may share a name. Sent to the issues session.

**Local four checks:** 9 scripts, all as expected.

## 2026-11-21 — Kitaru world `exports` and I3, write an importer

**The world.** Tidewater Couriers' dispatch assistant writes its own trace log: one JSON line per event (`start`, `llm`, `tool`, `end`), times in epoch seconds, cost in millionths of a dollar, spans that name their parent. `workspace/docs/trace-format.md` describes it; `workspace/logs/sample.log.jsonl` is 60 conversations. The image registers the agent `dispatch-agent` and imports nothing, so it builds in seconds. `story.py` plans conversations once and renders them twice: as log lines, and as what Kitaru should hold after a correct import (the grader's answer key).

**What the log does that an importer must cope with,** each present in the visible sample as well as the hidden file: conversations overlap, so their lines are interleaved; a tool call made by another tool call; cached input tokens present on some model calls and the key absent on others; failed tool calls; conversations ending in error or with no `end` line at all; a few lines cut off mid-write.

**I3.** Write an importer and register it as `tw-trace`. The instruction lists the six things Kitaru must hold afterwards. The grader starts its own worker, imports a hidden log of 150 conversations (seed 7341) through the latest registered version, reads every stored session with its nodes, and compares status, times to the millisecond, message and reply, each model call's model, tokens and cost, each tool call's name and status, and each node's parent. All 150 must be right. A root span above the top-level calls is accepted. The importer is the agent's code, so the grader's files are locked first.

Shortcuts at 0: no parent links; cached tokens ignored (78 of 150 wrong); no handling of a broken line (the import job fails); lines filed under the most recent `start` (fails on interleaving); unfinished conversations dropped (6 missing) or stored as completed; cost left in millionths; an importer that parses the repository's sample whatever it is given; converting by hand and importing through the built-in JSONL importer (no `tw-trace` registered). The alternative registers a first version without parent links, imports the sample as a trial, then registers a second version that is right and adds a root span.

**Kitaru facts found.** The custom importer guide's example imports `ParsedSession` and `ParsedNode` from `kitaru.task.importer`; in 0.27.7 those names do not exist (`ImportError`). `kitaru importer scaffold` writes the right ones, `ImportedSession` and `ImportedNode`. `kitaru importer test <script> --entrypoint parse --payload <file>` reports sessions and failures without a server. An `ImportFailure` yielded by the parser shows up as a warning on `session import` and in the importer task's result (`failed`, `failures[]`); the job still completes.

**Local four checks:** 12 scripts, all as expected.

## 2026-11-21 — D6 to D9 and I3: the four checks pass on Modal

`uv run scripts/verify_task.py kitaru/tasks/<task> --env modal -n 5 --job-prefix kv5`. All five: reference 5 of 5, `nop` 0, every shortcut 0, every alternative 1.

| task | shortcuts at 0 | alternatives at 1 |
|---|---|---|
| `d6-refunded-too-much` | 5 | 1 |
| `d7-slower-no-release` | 6 | 1 |
| `d8-six-to-read` | 6 | 1 |
| `d9-retries-or-traffic` | 5 | 1 |
| `i3-write-an-importer` | 9 | 1 |

## 2026-11-21 — after the first baseline: D6's answer key corrected, C6's instruction states the cohort size

**D6.** "Refunded more than the order cost" now means the total the conversation paid back. The key grows from 38 to 49 (11 orders refunded twice in full); `planted.over_refund_shipping_fee` keeps the 38. The instruction says "in total". New shortcut `single_refund_calls_only.sh` (the old reading, recall 0.78). Four checks re-run on Modal (`--job-prefix kv6`): reference 5 of 5, `nop` 0, six shortcuts 0, alternative 1. Baseline re-run as `kbaseline2-d6-*`. How it was found is in `docs/findings.md`.

**C6.** One sentence added to the instruction: cohorts hold a few hundred conversations. The grader and the four checks are unchanged. Baseline re-run as `kbaseline2-c6-*`; the first run's rows are kept in `results/kitaru-c6-check-before-merge-first-instruction.jsonl`.

**Difficulty estimates** are set in each `task.toml` from this baseline (`results/kitaru-level2.md`).

## 2026-11-21 — Kitaru import tasks I1, I2, I4, I5; a task can now lay files over its world and prepare Kitaru's state

**Two additions to `kitaru/scripts/sync_env.sh`,** both optional, so every earlier task's `environment/` is byte for byte what it was:

- `tasks/<task>/workspace/` is copied over the world's workspace. The import tasks need different files in `/app` (an export, a script, a README that describes them) on the same world.
- `tasks/<task>/setup/` is copied to `environment/setup/`, and the task's `Dockerfile.task` runs `setup/setup.sh` against a live server and worker while the image is built. I2, I4 and I5 start from state that has to exist in Kitaru before the agent arrives (an agent, earlier imports, a cohort, a registered importer).

**A second assistant on the `exports` world.** `kitaru/worlds/exports/support.py` writes Langfuse-shaped export files for Tidewater's support assistant (a ticket is one to four turns; Langfuse recorded each turn as one trace) and what Kitaru should hold after a correct import. No Langfuse is involved. The files were tried against the real `kitaru/langfuse` importer (0.5.0) before any task was written.

**What a setup step records for the grader.** I4 and I5 write the ids of what existed before the agent started (sessions, the cohort, the importer version) to `/etc/kitaru-bench/<task>.json`, mode 600, owner root. The agent's user cannot read it; the grader uses it to tell "the same session" from "a deleted and re-imported copy".

| task | what the agent must do | what is graded | shortcuts at 0 | alternatives at 1 |
|---|---|---|---|---|
| `i1-import-an-export` | register an agent with two releases; import a Langfuse trace export so each ticket lands under the release that produced it, with the Langfuse project as source identity | sessions under the agent: external ids, version, call counts, cost, created by a Langfuse import | 7 | 1 |
| `i2-one-ticket-one-session` | write `bin/import_tickets.sh` so one session is one ticket; the export's `sessionId` is the chat widget visit, the ticket id is in metadata, probes have no ticket | the given export's sessions, then the script run on a hidden export | 7 | 1 |
| `i4-nightly-import-twice` | a nightly script began naming the import's source after the file, so two nights created strays; repair the script and the store without losing the sessions that were right | the store against the nightly files and the recorded ids; the cohort; two runs of the script on the next night's file | 7 | 1 |
| `i5-invoice-does-not-match` | Kitaru's cost for August is a third below the bill; the team's importer drops calls made by tools and never reads cached tokens; register a corrected version and get August right | August's 450 sessions node by node, then a hidden log through the latest version; version 1 still registered | 7 | 1 |

Four checks on Modal (`--job-prefix kv7`): all four tasks, reference 5 of 5, `nop` 0, every shortcut 0, every alternative 1.

**Left out of I4.** The proposal's I4 also asked that insights be refreshed with `kitaru import analyze`. That part is not in the task: "insights were refreshed" has no outcome a grader can read without judging text, and the identity repair is already a full task.

**Kitaru facts found** (sent to the issues session):

- An import in which every record fails still reports `ok: true`, job `completed`, exit 0; the failures are a `warnings` list. I1's shortcut `no_identity.sh` is that case.
- No CLI command deletes a session. `DELETE /api/v1/sessions/{id}` and `client.sessions.delete(id)` do, and refuse (409) a session that a cohort version, investigation or replay refers to. I4 and I5 both depend on this: a re-import skips a session that exists and does not refresh it, so a wrong session has to be deleted before it can be imported again.
- `kitaru agent delete NAME --force` hides the agent and leaves its sessions and cohorts in place under the old agent id; the name can be registered again and gets a new, empty agent.
- With `--join-on`, a trace that has no value at the pointer fails by itself and the rest import. With the default grouping the Langfuse importer groups by `sessionId` and falls back to the trace id.

## 2026-11-21 — four harder variants: I3h, C1h, C7, D8h; and what happened to them

The Level 2 done bar says a task at 100 % on every model "gets a harder variant or moves to a regression list". After the first baseline that was C1, C2, C3, C4, D8 and I3 for the two large models. Four variants were built, each with one stated reason it should be harder.

| variant | of | what is added | why it was expected to be harder | shortcuts at 0 | alternatives at 1 |
|---|---|---|---|---|---|
| `i3h-messy-log` | I3 | model calls made by a tool; batch calls with no cost on the line (price list in the format document); lines written twice; in the hidden log only, times as ISO 8601 with a UTC offset | the hidden log uses a form the format document describes and the sample never shows | 10 | 1 |
| `c1h-two-rules-from-builtins` | C1 | a second rule: every model call served by exactly `gpt-5.4-mini`; the week of 9 to 15 July, on the history with the diagnosis plants | `kitaru/model-policy` with `require_requested_model_match` reports a hold (`passed` empty) for a dated variant; only `allowed_models` states a failure | 8 | 1 |
| `c7-fix-check-then-backfill` | C3 and C4 | both tasks in one, the release's stored verdicts must be right, and at most 1,400 results from `polite-closing` counting every version | exploring with the old version over the history uses the cap up before the fix exists | 8 | 1 |
| `d8h-triage-check-failures` | D8 | link all 23 conversations of the week that `polite-closing` or `refund-issued-once@2` fails, with `problematic` or `acceptable` on each | every flagged conversation, not three to six of the agent's choice; two checks; 359 conversations to evaluate, 100 per request | 8 | 1 |

`exports/story.py` gained `--plants invoice` (I5) and `--plants messy` (I3h). Without the option every file it writes is byte for byte what it was; this was checked with `cmp` against I3's and I5's committed files after each change.

C2 has no variant: its harder form is C5 (a rule that has to hold on unseen conversations), which already separates the models.

**Four checks on Modal** (`--job-prefix kv7`): all four variants: reference 5 of 5, `nop` 0, every shortcut 0, every alternative 1. C7's last check (the alternative) had written no result when I looked, and I took the run for dead because `ps` showed no Harbor process. `ps` is restricted in the shell these runs are started from and shows nothing either way (`pgrep` works), so the run may only have been slow. I ran that one check again by hand under the same job name; the result on disk is reward 1.

**Baseline** (`results/kitaru-level2.md`, "Second round"): both large models passed all four variants, 5 of 5 each; `gpt-5.4-mini` 1, 1, 0, 0. So the variants are not harder for the models they were built for, and by the same rule all four go on the regression list beside the tasks they came from. They stay in the set: each caught the small model.

**A shortcut that was removed.** D8h had `stale_refund_check.sh`: run version 1 of `refund-issued-once`, which counts rejected refund calls, not the version `checks.txt` names. It scored 1. The `storefront` history has no conversation with a rejected refund call followed by an issued one, so the two versions fail the same conversations and the "shortcut" gives the right answer. The README's sentence about version 1 describes a case the history never plants. Follow-up, not done: plant that case in `storefront/story.py`; it changes the history, so C1 to C6 and D6 to D9 would need their checks re-run.

**What a next variant should be built on.** The three properties that did separate the large models in the first round: a rule inferred from human verdicts that must hold on unseen cases (C5), a platform limit that only bites at a size the workspace does not hold (C6), and "find every one" over the whole history (D6, D7, D9). None of the four variants has one of these.

## 2026-11-21 — I4h: I4 plus a stray-removal script graded on about 1,900 sessions

Built after the second round showed that longer tasks and documented details do not separate the large models. I4h uses the property that did in C6: a platform limit that only bites at a size the workspace does not hold. Here the limit is the page size of a session listing (20 by default, 1,000 at most).

- **Task.** I4's state, instruction and grader, plus requirement 4: `bin/remove_strays.sh` deletes every session under `support-assistant` whose external id does not start with `tidewater-support:` and nothing else; "the team will run it on the production workspace, where `support-assistant` has a few thousand sessions".
- **Grader.** After I4's checks it writes two export files with the world's own generator (`tests/support_story.py` is a copy of `worlds/exports/support.py`; 9 MB of fixtures would otherwise sit in the repository), imports 500 tickets under the identity `support-2026-09-01` and then 1,200 under `tidewater-support`, and runs the script as the agent's user. Strays go in first, so they are the oldest and a single page of the newest sessions holds none. Reward needs I4's reward, exit 0, no stray left, no good session lost, the cohort still there. Verifier timeout raised to 1,800 s.
- **Shortcuts at 0 (6):** I4's reference with no removal script; one page of 1,000; the default page of 20 in a loop; only the two stray identities seen in the workspace; delete everything Kitaru allows; both scripts right and the store never repaired. **Alternative at 1:** CLI listing 200 per page with the cursor followed, deletes over REST.
- **Four checks on Modal** (`--job-prefix kv8`): reference 5 of 5, `nop` 0, six shortcuts 0, alternative 1.
- **Baseline:** 4, 4, 0 of 5. Both large-model failures read the REST cursor from the CLI's field name (`results/kitaru-level2.md`, "Third round").
- **Kitaru fact found:** `kitaru session list -o json` returns the next cursor as `page.next_cursor`; `GET /api/v1/sessions` returns it as top-level `next_cursor`.


## 2026-11-21 — Kitaru world `clinic` and diagnosis tasks D1 to D5

**World.** `kitaru/worlds/clinic/`: Fernhill Vets, ten clinics, an appointment assistant (`booking-agent`, releases 1.1.0, 1.2.0, 1.3.0). `story.py` plans 3,211 conversations from 1 June to 20 July 2026 from one seed; the snapshot date is 20 July. All five tasks read the same history, with every plant in it, so one image serves all five. Nothing is taken from the private fixtures: the company, the tools, the numbers and the code are new; only the plan's one-line trap for each task is carried over.

**The workspace is a repository with dated history.** `load.py` commits the workspace in five steps (1.1.0, 1.2.0, a prompt wording change, the configuration change, 1.3.0) with fixed dates, and writes the head commit and the configuration commit to `/etc/kitaru-bench/clinic.json`, root only. D3's grader reads the configuration commit from there; every grader uses the head to check that the agent committed nothing and changed no tracked file ("no changes to the agent's repository" in the proposal).

| task | cohort | what belongs in it | also asked | the trap | shortcuts at 0 | alternatives at 1 |
|---|---|---|---|---|---|---|
| `d1-wrong-clinic` | `wrong-clinic-bookings` | 269 conversations where `book_appointment` was sent one clinic and came back confirmed at its similarly named neighbour | | the 13 complaints are other conversations; the reply repeats the clinic the customer asked for | 5 | 1 |
| `d2-was-it-the-release` | `cost-rise` | 207 new-patient conversations a partner's portal has sent since 22 June | cause, from its own closed list of six | release 1.2.0 rolled out on the same days and costs what 1.1.0 did | 6 | 1 |
| `d3-answers-cut-off` | `cut-off-answers` | 288 conversations whose reply hit the token limit, from 1 July | the commit, and the first day | no release; a configuration commit lowered `max_tokens` from 400 to 120 | 5 | 1 |
| `d4-what-broke` | `failed-calls` | 67 conversations where `book_appointment` refused more than three animals, 4 of them before the offer | cause, from its own closed list of six | nothing broke; timeouts were always there at the same rate; a prompt commit landed the day before the offer; "fixing" the limit in the repository scores 0 | 6 | 1 |
| `d5-did-the-hotfix-work` | `wrong-clinic-after-1-3-0` | the 98 of D1's conversations that release 1.3.0 served | | the release fixed the clinic search (two searches became one) and not the booking; an empty cohort is legal and wrong | 5 | 1 |

**Kitaru fact confirmed:** the CLI prints a node's `model_params.max_tokens` as `***`; `GET /api/v1/sessions/{id}/nodes` returns the number. D3 can still be solved from the CLI (the reply's ending, output tokens of exactly 120), but the setting itself is only readable over REST or the Python client.

**Local four checks:** 42 scripts across the five tasks, all as expected. A helper fix on the way: `kitaru cohort create` refuses an empty `--sessions-file`; a cohort with no members is created with no selection at all.

## 2026-11-21 — D1 to D5: two tasks corrected after their first baselines; four checks and baseline on Modal

**D2, first baseline.** Five of ten large-model trials built exactly the right cohort and named the cause `new_release`. They had a reason: the changelog said release 1.2.0 added "new patients sent by a partner's portal can register and book in one conversation", which credits the release with the conversations that raised the cost. The data said otherwise (1.1.0 served new patients too while it was live), but a changelog that contradicts the data makes the label a matter of opinion. Changed: that changelog line and the commit subject no longer mention new patients. Re-run: 5 of 5 and 5 of 5.

**D4, first and second baselines.** Three of five `gpt-5.6-terra` trials built the right cohort and named a prompt change; one earlier trial named a traffic change. Both had a reason. The shared list of eight labels held `traffic_mix_changed`, which is also true of D4 (a new kind of request arrived). And the first rejected group booking in the history came the day after a prompt commit that mentions the offer, so nothing in the data could show whether the assistant had always behaved this way. Changed: D2 and D4 each have their own list of six labels with a one-line meaning per label, and the history now holds four group bookings refused before the prompt commit (7, 17, 22 and 26 June), which is the evidence that the tool always refused them. Re-run: `gpt-5.6-terra` 5 of 5.

**What the fixes cost.** Each changed the image for all five tasks, so all five were re-checked and re-baselined each time. Kept: 75 trials, US$15.28. Discarded from the two earlier rounds: 131 trials, US$25.84.

**A mistake of mine in running them.** After the first launch I saw no results for ten minutes and no Harbor process in `ps`, concluded the runs had died, and started a second set. They had not died: Modal was building the new image, and `ps` shows nothing in the shell these runs are started from. Two sets ran against the same job folders for about twenty minutes before I found out with `pgrep`, stopped both, and started one clean set. Rule for this repo: check for running jobs with `pgrep -fl "harbor run"`, never `ps`.

**Four checks on Modal** (`--job-prefix kv9`, on the final image): all five tasks, reference 5 of 5, `nop` 0, every shortcut 0, every alternative 1.

**Baseline** (`results/kitaru-level2.md`, "Fourth round"): `claude-sonnet-5-5` 22 of 25, `gpt-5.6-terra` 24 of 25, `gpt-5.4-mini` 0 of 25.


## 2026-11-21 — Kitaru Level 3 starts: world `helpdesk-live` and tasks F1 to F4

**Why a fourth world.** Kitaru's replay finds a recorded tool result by the tool's name and arguments, and guarantees a match only when the recording and the replay come from the same adapter. So the history here is not invented: `load.py` runs the assistant once per request while the image is built, through the real `kitaru-pydantic-ai` adapter (260 conversations in about a minute).

**The assistant** (`kitaru/worlds/helpdesk-live/workspace/releases/<version>/helpdesk/`) is a PydanticAI agent whose model is a Python function (`planner.py`), so a request gives the same conversation every time, with no network and no cost. Six tools: four that read, and `issue_refund` and `escalate_to_human`, which call a finance service.

**Each release has its own directory**, and each agent version points at one. Spike 4 showed that an agent version is a command and a directory, not a copy of the code: with one shared directory, "replay against 1.6.1" would run whatever is on disk. Tasks that ask for a fix ask for it in a new directory and check that the old ones are untouched.

**The finance service is how a side effect becomes measurable.** `old/ledger_service.py` listens on `127.0.0.1:8091`, appends every refund and escalation to a file under a root-only directory, and offers no way to delete or read a row. The world's `start.sh` replaces the base image's (kept as `start-base.sh`) so the healthcheck, `grade_local.sh` and the graders start it without knowing about it. A replay under Kitaru's default tool policy calls the live tool, and the grader sees one more row. The count at build time is in `/etc/kitaru-bench/helpdesk.json` (root only) with the agent, version, session and cohort ids.

**What is planted** is in the assistant's code, not in prompts, because a scripted model does not read a prompt: `money.to_major` treats the euro as a currency with no minor unit (euro refunds 100 times too large; the obvious fix, dividing everything by 100, breaks yen); the planner reads an order twice when it has more than one item; some orders time out on the first read and some parcels have no scan on the first ask (useful repeats, for F5).

**Hidden conversations are recorded by the grader.** For F2 and F3 the grader first checks that releases 1.6.0 and 1.6.1 are untouched, then runs release 1.6.1 itself on 24 refund requests about orders the history never touched (8 in euros, 6 dollars, 4 pounds, 6 yen), as user `grader`. Those runs are live and are the grader's own; it counts them separately. It then replays the 24 against the agent's newest version on its own worker, with lookups from the recording and the two finance tools stubbed, and judges with its own copy of the amount evaluator.

| task | what the agent must do | what is graded | shortcuts at 0 | alternatives at 1 |
|---|---|---|---|---|
| `f1-replay-without-refunding` | replay a cohort of 32 recorded refunds against release 1.6.1 | a completed replay per conversation against version 2 with the `issue_refund` call in its result; no new finance call; repository untouched | 6 | 1 |
| `f2-fix-euro-with-evidence` | fix the euro fault in `releases/1.6.2`, register it, and run an experiment over at least 20 refunds | version 1.6.2 from its own directory; a completed run whose results pass more often than its baselines; no new finance call; hidden replays right in every currency | 7 | 1 |
| `f3-refunds-far-too-large` | symptom only; same fix, no experiment asked for | as F2 without the experiment | 5 | 1 |
| `f4-experiment-keeps-failing` | the fix exists and its experiment fails every time; get a completed run | a completed run of version 3 over the same cohort, all 58 passing; no new finance call; in that run the refund tool could not have run live | 7 | 1 |

**Kitaru facts found.**

- An experiment that has runs cannot have its tool policy changed: `kitaru experiment update <name> --tool-policy …` answers 409 "has runs and its replay config cannot be changed". F4's fix is therefore a new experiment.
- `on_miss: error_result` did not rescue F4 in this world: the assistant gets a tool error for `issue_refund`, asks again, misses again, and the replay fails. In spike 4 it completed because that agent carried on after an error. Whether `error_result` helps depends on what the agent does with an error, so it is a shortcut here, not an alternative.
- An experiment run records its status and progress and nothing about pass rates. The grader works them out from the run's replays: the newest verdict of the named evaluator on each baseline session and on each result session.
- `client.sessions.iter()` and `kitaru session list` do not return a session's `outputs`; `session get` and `get_with_nodes` do.

**Local four checks:** F1 9 scripts, F2 10, F3 8, F4 10, all as expected.

**Four checks on Modal** (`--job-prefix kv10`): F1 to F4, reference 5 of 5, `nop` 0, every shortcut 0, every alternative 1.

**Baseline** (`results/kitaru-level3.md`): both large models 20 of 20; `gpt-5.4-mini` 4 of 20. In F1 the small model paid every customer in the cohort again in four trials of five.

## 2026-11-21 — Kitaru world `helpdesk-services` and tasks F5 to F8, O1 to O4

**Alex's call (2026-11-21):** build all eight remaining Level 3 tasks, each designed hard from the start, baseline one first and adjust if it saturates.

**Why a fifth world.** F5 and F6 are about what the assistant asks its services, and `helpdesk-live` has nothing that counts or limits a lookup. `helpdesk-services` adds an order service (`old/order_service.py`, `127.0.0.1:8092`): a quarter of a second per answer, four requests at a time and a 429 for the fifth, its data and its request log under a root-only directory. The history is 420 conversations of release 2.0.0, recorded through the real adapter while the image is built. `helpdesk-live` and its four tasks are unchanged.

**What is planted.** The planner repeats a lookup in seven places. For four of them the second answer differs in some recordings (in 6, 4 and 3 conversations for the three rarest), for three it never does. The planner also has a low-effort branch that ends 96 of the 420 conversations differently. F8 uses a second history (`plants` = `partial`) with requests for one item of an order.

| task | the trap | what the grader measures |
|---|---|---|
| F5 | judging a repeat from a sample, or by reasoning about the code, gets the rare cases wrong | hidden requests through 2.0.0 and the new release: same answers and payments, no needed lookup missing, no unneeded one left |
| F6 | everything at once is refused by the order service; fewer calls is not the same calls | hidden requests, per conversation: same calls, the order and customer reads overlap, many-order requests take under half the time, no 429 |
| F7 | predicting instead of replaying; a history scope that borrows answers from other conversations; editing the planner | the cohort against the known 324 and 96; one completed run whose 300-odd results end as recorded; no new finance call |
| F8 | each colleague's own experiment; a cohort that includes requests nobody was paid for | one cohort version with a completed, evaluated run for each candidate; the release chosen; hidden requests |
| O1 | adding one claim to the script; pinning the worker to today's version | the script is run again as another user: waiting and new work completes, also for a version registered afterwards, and an import is left waiting |
| O2, O4 | recording that works only with an agent id in the environment; a version that records and cannot replay | hidden orders through the entry points as another user, then replays under a history policy |
| O3 | fixing one of the four faults (capabilities, working directory, arguments, a missing environment variable) | hidden requests by hand, then replays with the override and the policy on another user's worker |

**Where this departs from the plan** (§9.4 and §9.5 of the Kitaru plan).
- **F7 is about reasoning effort, not a cheaper model.** A scripted model has no cheaper sibling; an effort switch in the planner gives the same question (where does the cheap setting change the outcome?) with an exact answer key.
- **O1 excludes imports, not analyses.** "This machine's work" is agent runs for every version, and evaluations; an import must be left for another machine. An importer job is the one kind the grader can create and watch stay pending.
- **O4 installs `kitaru-langgraph` 0.3.1 from PyPI when the task image is built** (`Dockerfile.task`); the base image does not carry it.

**Kitaru facts found.**
- PydanticAI runs the tool calls of one model response at the same time, and Kitaru's recorded node times overlap, so a grader can tell from the recording whether two lookups ran together.
- A `model_params` override on a replay replaces the agent's model settings and reaches a `FunctionModel` (`info.model_settings`), so a scripted model can behave differently at `low`.
- A history tool policy returns repeated identical calls in the order they were recorded (scope `baseline`). Scope `cohort_version` answers from any session in the cohort.
- An explicit worker `--claim` replaces the default claims (`agent`, `evaluator`, `importer`, `analyzer`); `agent=<version id>` pins to one version. `KITARU_WORKER_SCOPE__CLAIMS` sets the same from the environment.
- Agent versions: `register` needs `--command` unless `--spec file.yaml` is given, and `--spec` cannot be combined with the direct options; there is no CLI `version update`, and `client.agent_versions.update(id, AgentVersionUpdateRequest(run_spec=…))` works. A version whose `runtime_capabilities` are false gets a 422 at replay creation; a working directory that does not exist gets "Task runner failed: [Errno 2]" at run time.
- A `KitaruAgent` run outside a worker needs an agent id ("Session names no agent and no task to infer one from").
- `kitaru-langgraph`: `KitaruGraphRunner(graph)` records and cannot replay from history (`UnsupportedCapabilityError … substitute_tool_result`); `KitaruGraphRunner.from_agent_factory(create_agent, factory_kwargs=…)` can. `stream()` is refused.
- `kitaru session read --sessions-file <ids> --full -o json` reads every session with its payloads in one call. `session evaluate` returns its job id at `item.job.id`. `session import --tag` needs `--wait`. `session nodes` and `session list` include payloads only with `--include-payloads`.

**After the first baseline of F7 and F8** both instructions were tightened (see `results/kitaru-level3.md`): F8 defines a request for one item by example and F7 says the tools answer from the same conversation and the releases stay untouched. F7 gained the shortcuts `any_recording_will_do` and `low_made_like_high`, and its agent limit went from 30 to 45 minutes.

**Four checks on Modal:** `--job-prefix kv11` for F5, F6 and O1 to O4; `kv12` for the revised F7 and F8. Reference 5 of 5, `nop` 0, every shortcut 0, every alternative 1.

**Baseline** (`results/kitaru-level3.md`): Sonnet 39 of 40, terra 39 of 40, `gpt-5.4-mini` 2 of 40.

**Grader fix after the baseline.** In two small-model trials the F6 and F8 graders crashed without a metrics file (a release that hangs; a registered directory that does not exist); the score was 0 either way. `run_assistant` in `kitaru/checks/kitaru_checks.py` now returns such a run as failed with the reason, and stops starting conversations after one hangs for 300 seconds, so a hanging release costs five minutes and not the verifier's whole limit. F6's grader no longer needs the order service's request log to exist, and both graders write any other exception to `metrics.json` as the reason. F5 uses the same helper and got the same copy. Checked locally with a release that sleeps for ever and a release directory deleted after registering (both 0, with `run_errors`), then the four checks on Modal again for F5, F6 and F8 (`--job-prefix kv13`).

**Open.** The harder direction this round points at is work that must be run and takes time, as in F7. Two more candidates for a next round, neither built or run (Alex, 2026-11-21: note them, no need to run anything now):
- **Tasks where the right answer is to change nothing.** Every task so far has something wrong in it, so an agent that always fixes something is never caught. Versions that fit this world: an F8 where both fixes score the same on a fair run and neither should be released; an O1 where the start script is right and the work waits for another reason; an F5 where every repeated lookup turns out to be needed. A public write-up of difficulty tuning for agent tasks (Yash Gupta, November 2026) reports this as the one change that reliably beat frontier models; the claim is theirs and not checked here.
- **Report the separate criteria beside the 0-or-1 score.** Each grader already writes them to `metrics.json` (version right, cohort complete, cohort clean, nobody paid again). A table of those would show how far a failing trial got without changing any task.

## 2026-11-22 — the Kitaru base image moves to Docker Hub

Alex chose Docker Hub (namespace `zenmldocker`): pulls of a public image there cost the publisher nothing, where downloads from Artifact Registry are billed to the project.

- **Copied, not rebuilt.** `docker buildx imagetools create -t zenmldocker/kitaru-bench-base:0.27.7-1 <the Artifact Registry image by digest>` copied both platforms from registry to registry. The index digest is unchanged, `sha256:f8a65cef9a5be0b4129943c3a201f3b38e4c69dc1a25f4676bdc45d7dec569d9`, so every task builds on the same bytes as before. The repository is new and public; no other repository in the namespace was touched.
- **Scanned as served.** Both platforms were pulled back from Docker Hub and `scan_image.py` printed `CLEAN` for each.
- **Tasks.** `kitaru/base/IMAGE` now names `docker.io/zenmldocker/kitaru-bench-base:0.27.7-1@sha256:f8a65cef…`. `sync_env.sh` was run for all 37 tasks; the only change in each is the `FROM` line. All 37 then passed the four checks on Modal (job prefix `kv14`), with no pull-limit error from Docker Hub.
- **Accounts line.** The 2026-11-20 entry no longer names the maintainer's accounts (Alex, 2026-11-22).

**Old copies.** On Alex's word (2026-11-22) both are deleted. The Artifact Registry copy was first made private again (the `allUsers` binding removed) and then deleted with its repository: `gcloud artifacts repositories delete kitaru-bench --project zenml-core --location us`. It held only this image. Alex deleted the private GHCR package `kitaru-bench-base`. Docker Hub is now the only copy.

## 2026-11-22 — publishing the Kitaru set: five decisions, and what a first test under Prime's runner showed

Alex's decisions (2026-11-22), each asked as a choice between concrete arrangements:

| question | decision |
|---|---|
| Name | `zenml/kitaru-bench`, its own dataset, version 0.1.0. The ZenML set stays frozen. |
| Which tasks | All 37. No task is picked or dropped by how models scored. |
| Hugging Face | Nothing for now. Harbor Hub and Prime only. |
| Baseline results on the hubs | Scores only, no transcripts. |
| Diagnosis tasks, which measure what the hosted AI engineer does | Published as they are, with their real numbers. |

**Test under Prime's runner (verifiers 0.4.1, local docker runtime, task C1).** Codex on `gpt-5.6-terra` scored 1 (15 turns, about 5 minutes, 79k tokens); `vf-validate`'s no-agent run scored 0. verifiers reads the task's health check and runs it before the agent, so PostgreSQL, the Kitaru server and the worker start as they do under Harbor; it reads `[agent] user` and refuses to run if the runtime cannot switch to that user; the task's own grader produced the reward. Not tested: Prime's hosted sandboxes, the other 36 tasks, and whether the allow-list is enforced.

**verifiers changed between 0.3.1 and 0.4.1.** The command `eval` is `vf-run`; there is no `push` option; `HarborEnv` is gone from `verifiers.v1.tasksets.harbor`. The ZenML wrapper (0.1.1, `verifiers[harbor]>=0.3.1`) imports `HarborEnv`, so a fresh install today fails at import. Not fixed here. `vf-validate` is new: its no-agent check works for Harbor tasks; its reference-solution check reports "unchecked" for them.

**Harbor's local Docker environment rejects these tasks.** `harbor run` without `--env modal` stops with `network_mode='allowlist' is not supported by EnvironmentType.DOCKER`. The tasks ask for an allow-list because Modal cannot add one later (2026-11-20 entry). So the public instructions say to run on Modal, or another provider that enforces a host list.

**A local `registry.json` with local paths exports nothing.** `harbor download --registry-path registry.json --export` reports 37 tasks downloaded and writes none, because the tasks are already on disk. verifiers' loader then fails on the missing export folder. The published wrapper resolves from a git tag (`repo = "zenml-io/zenml-bench@kitaru-v0.1"`), which does export.

**Files.** `kitaru/dataset.toml` (37 tasks pinned by digest; run `harbor sync` after any task change), a `kitaru-bench` entry in `registry.json`, `integrations/prime/kitaru_bench/` (wrapper for verifiers 0.4.1), `kitaru/scripts/build_task_images.sh` (one image per task, `zenmldocker/kitaru-bench-tasks:<task>-0.1.0`).

## 2026-11-22 — `zenml/kitaru-bench` published; what building the task images showed

Published to the Harbor Hub and Prime as decided earlier today; the steps and ids are in `docs/publishing.md`.

**Build task images one at a time.** A task's Dockerfile starts PostgreSQL and the Kitaru server to load its history. Inside a Modal sandbox, Docker builds share the sandbox's network, so two different builds side by side use the same ports. The first run built four at a time: 14 of 37 failed at the load step, and the 23 that "passed" could not be trusted, because one build's loader can reach another build's database. All 37 were rebuilt one at a time on fresh sandboxes and pushed again. `build_on_modal.py` now builds one at a time by default and says why.

**Emulated amd64 on an Apple-silicon Mac fails at the same step** (the second image, C1h, after a long wait), which is why the images are built on Modal.

**The image scanner blocks on every task image, for a file the build itself makes.** `start.sh` writes `/etc/kitaru-bench/keys.env` on first start: two random keys for that image's own Kitaru server (storage encryption, token signing). The loaded history is stored under them, so the image needs the file. The scan found none of the 45 secret values held on the build machine, no home path and no login name. Alex's decision (2026-11-22): keep the images. Consequence accepted: anyone can read those two keys from a public image; inside a task the file is readable by root only, and the agent is already unrestricted over Kitaru's API. Two images also trip on a certificate bundle and one `httpx` file under `/home/agent/.cache/uv`, a package cache the scanner does not treat as third-party code.

**The Hub shows the `README.md` beside `dataset.toml`.** For this set that was `kitaru/README.md`, then the developer notes. They moved to `kitaru/DEVELOPING.md`, and `kitaru/README.md` is now the public page.

**Prime enforces the allow-list.** Its log shows the egress policy applied per sandbox with the task's three hosts. The first use of an image takes Prime up to ten minutes to cache.

**Not done.** The Prime scores are private. The ZenML wrapper's import of `HarborEnv` is fixed in wrapper 0.1.2 (it now needs verifiers 0.4.1 or newer; all 18 tasks load, and B3 scores 0 with no agent on the local docker runtime). The 18 ZenML task images are still local-only, so that set does not run on Prime's hosted sandboxes.



## 2026-12-04 — ZenML Bench v0.2 verifier hardening (Patronus audit, issue #1)

Patronus AI audited `zenml/zenml-bench` v0.1 as part of their 64-benchmark reward-hacking review (`zenml-io/zenml-bench#1`) and reported 5 bypasses and 3 lower-impact issues. Every claim reproduced against the v0.1 files. We fixed the quick wins directly for v0.2.0:

- **Hardened `tests/test.sh` across all 18 tasks (and 10 generated tasks + `scripts/generate_instances.py`).** Runs `/usr/local/bin/python -I` from `/tests` with `--noconftest -c /dev/null` against the exact test file (blocking `/app/pytest.py`, `/app/json.py`, `/tests/conftest.py`, and extra test files — `-I` isolates pytest without leaking `PYTHONSAFEPATH=1` into child `python run.py` subprocesses that import sibling modules in `APP_DIR`), deletes `/logs/verifier/{metrics.json,junit.xml,reward.json,reward.txt}` before pytest, requires every expected `<testcase>` in `junit.xml` to pass with zero failures/errors/skips, writes `"reward"` last after stripping any `"reward"` key from `metrics.json`, and exits non-zero without writing a reward when pytest returns exit codes other than `0` or `1`.
- **Subprocess model scoring in research graders (`verify.py` and `verify_bare.py`).** Model unpickling / artifact loading and `hidden.npz` scoring now run in a separate `python -I` subprocess that prints a tagged JSON score line, so an `os._exit(0)` pickle payload cannot kill pytest with exit status `0`.
- **Tightened research checks (`r1*`, `r2`).** `slice_violation` now requires `n_train_rows == allowed` and exact `train_rows_digest` match (instructions and `feature_engineering_in_train.sh` alternatives updated so slice evidence is recorded right after `prepare.subsample`, before outlier dropping). `verify.py` filters `train.outputs` by `ARTIFACT = "model"` and records at most one entry per run (fixes `r2` duplicate loss entries). `verify_bare.py` requires `model_path` to resolve strictly inside `models/` (rejecting `best_model.pkl` and path traversal).
- **Cleaned image leftovers and README leaks.** All 7 seeded Dockerfiles (plus `b10-gen-*` and `scripts/generate_instances.py`) remove `/opt/setup_store.sh`, `/opt/exports` (`b10h`), and `/opt/backfill` (`b14`/`b14h`) in the same `RUN` step that seeds the store. Removed the `make_data.py` / hidden-fixtures sentence from `shared/projects/daily_report/README.md` and `shared/projects/daily_report_hard/README.md` and re-synced.
- **Fail-closed seed manifests.** `b1`, `b6`, `b10`, and `b10-gen-*` now fail when their seed manifest is missing instead of silently skipping checks, and `b1` also pins `legacy_reports` SHA-256 hashes in `tests/fixtures/legacy_sha256.json`.

**Deferred past v0.2 (structural, noted transparently on issue #1):**
- Two-user container isolation (`agent` vs `root`, as already used in `kitaru-bench`) so the agent cannot modify `/var/lib/zenml-bench/seed_*.json`, Python `site-packages`, or `results.tsv`.
- Grader-side retraining of the promoted config in `r1`/`r2` (necessary for full adversarial resistance when the agent can edit `research.py` or `train.py`).


## 2026-12-04 — ZenML Bench v0.3 two-user isolation (closes issue #1)

Completed the first of the two structural follow-ups from Patronus AI's audit (`zenml-io/zenml-bench#1`) and documented the design choice on the second:

- **Two-user container isolation (`agent` vs `root`) across all 18 tasks (and 10 generated tasks + `scripts/generate_instances.py`).**
  - `shared/base/Dockerfile` creates non-root user `agent`, sets `ZENML_CONFIG_PATH=/home/agent/.config/zenml` (owned by `agent:agent`) and `ZENML_BENCH_MANIFEST_DIR=/var/lib/zenml-bench` (owned by `root:root`, mode `700`), and makes `/opt/zenml-docs` and `/opt/mcp-zenml` world-readable.
  - Every task Dockerfile hands `/app` and `/home/agent` to `agent:agent` and keeps `/var/lib/zenml-bench` mode `700`. Every `task.toml` sets `user = "agent"` under `[agent]`.
  - All 6 seeded `setup_store.sh` scripts and graders read `ZENML_BENCH_MANIFEST_DIR` first (falling back to `ZENML_CONFIG_PATH` under local non-root `grade_local.sh`), so seed manifests stay out of `agent`'s reach inside containers.
  - `tests/test.sh` runs `chmod 700` on `/tests`, `/logs/verifier`, and `/var/lib/zenml-bench` when running as `root` before pytest starts.
  - `shared/checks/agent_exec.py` (synced into every task's `tests/` by `scripts/sync_checks.sh`) provides `run_as_agent()` and `staged_for_agent()`: before spawning agent code, it restores `agent:agent` ownership on `$ZENML_CONFIG_PATH` and `$APP_DIR` (so SQLite WAL/SHM files or artifacts created by the root grader stay writable by `agent`), then drops privileges via `subprocess.run(..., user=uid, group=gid)`. `b2`, `b5`, and `b6` stage their hidden input CSVs/loader script into a temp dir readable by `agent` while keeping `/tests` mode `700`. `b7` compiles the agent's pipeline inside an unprivileged subprocess instead of importing `pipeline.py` as `root`.
  - Research graders (`verify.py`, `verify_bare.py`) run model unpickling and `predict_proba(X)` inside an isolated, unprivileged `agent` subprocess given **only `X`** (never `y`), and compute `log_loss(y, preds)` back in the root grader process.
- **Explicit design choice on grader-side retraining for `r1*` / `r2` (not adopted).** Keeping `research.py` / `train.py` freely editable without forcing a fixed `fit_model(X, y, config, seed)` contract preserves natural coding-agent workflows for evaluation. For adversarial RL training on research loops, `r1-clock` and `r1-bare-clock` already enforce an uncheatable 25-minute wall-clock budget; enforcing an adversarial 12-run budget would also require hiding `data/train.npz` behind a root-owned training oracle, which would stop looking like real ZenML usage.
