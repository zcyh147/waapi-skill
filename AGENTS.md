# Repository guidance for AI agents

This repository implements `waapi-skill`: a local, version-aware WAAPI interface
for Wwise Authoring. Read this file before changing the Skill or running tests.
`tests/AGENTS.md` adds more specific rules for files below `tests/`.

For Fresh test planning, failure triage or rerun decisions, read
[business acceptance](tests/semantic/TEST_ACCEPTANCE.md) before interpreting
historical campaign requirements.

## Design intent

- The Skill is the interface layer. It replaces an always-on MCP server with a
  packaged local gateway, versioned resources, and explicit behavior guidance.
- The public execution path is
  `skills/waapi-skill/scripts/run.py gateway.py ...`. An agent using the Skill
  must not write temporary Python, call `WaapiClient` directly, invent a WAAPI
  payload, or bypass a structured gateway boundary.
- Support is intentionally version-pinned for Wwise `2021.1`, `2022.1`,
  `2023.1`, `2024.1`, and `2025.1`. Do not assume that a URI or schema is
  identical across versions.
- The canonical `wwise-console` execution profile is the five-version
  WwiseConsole reflection. The separate `wwise-authoring-ui` profile is only
  that canonical surface plus the five fixed `ak.wwise.ui.commands.*` URIs
  and separately pinned observation Topics and approved core/selection/project
  functions and nine owned window/model/signal functions for 2024.1/2025.1;
  it is not a complete Authoring reflection. Profile counts are packaged route
  contracts, not claims that every row dispatches on the named host: all five
  UI-command routes require Authoring, including rows retained in older Console
  manifests. Live `getInfo.isCommandLine` selects the profile automatically.
  Never add a caller-controlled live profile override.
- Prefer deterministic code and structured results over prompt-only knowledge.
  When a capability is unavailable through the packaged interface, return a
  clear boundary instead of teaching the model how to synthesize a workaround.
- Judge migration depth at the public Gateway interface. Every supported named
  operation and non-named lane must expose the accepted Gateway-owned business
  seam or an explicit prohibited/host/version boundary. Historical PASS
  evidence, a small request, an existing dedicated route, or a syntactically
  typed request does not establish that migration; generated inventories must
  retain and assign those rows until their caller interface is uniformly deep.
- Read-only work should be direct and bounded. Every project change uses an
  immutable preview, at most one execution, and verification. `read_only`
  blocks changes but still permits catalog-proven read transactions;
  `ask_before_changes` presents the expected result and waits for a later
  explicit confirmation; `allow_changes` gives notice and may continue from a
  distinct durable policy authorization in the same user turn. A
  design-only or ambiguous request never receives direct policy authorization.
- The first Skill-backed reply uses gateway-owned `session_context` for the
  natural one-time introduction. Do not add a separate live call only to produce
  that introduction, and do not reconstruct its facts from memory or prose.

## Architecture map

- `skills/waapi-skill/SKILL.md`
  - trigger description, agent behavior, fixed gateway routes, no-code rules,
    one-time introduction, and setup/query/operate routing.
- `skills/waapi-skill/scripts/run.py`
  - thin launcher with an immutable packaged-script allowlist and Skill-local
    virtual environment.
- `skills/waapi-skill/scripts/gateway.py`
  - the public CLI contract: offline catalog/config commands, bounded live
    reads, the closed business-declaration and separately disclosed advanced
    `query-schema` contracts behind `query-object`, subscriptions, transaction
    phases, result ceilings, and `session_context`.
- `skills/waapi-skill/wwise_waapi/`
  - implementation library. Important seams include `capabilities.py`,
    `execution_contracts.py`, `operation_registry.py`, `transactions.py`,
    `transaction_runtime.py`, `transaction_cleanup.py`, `operation_drafts.py`,
    `operation_composer.py`, `io_policy.py`, `dispatcher.py`,
    `subscriptions.py`, `metadata_discovery.py`, `metadata_cache.py`,
    `builders/query.py`, and the remaining semantic builders.
    `operation_drafts.py` owns mutable, capability-bound composition state;
    `operation_composer.py` owns typed operation-local actions and deterministic
    materialization. Neither replaces the immutable transaction preview or its
    authorization and verification.
  - `operation_registry.py` is the authoritative Gateway entrypoint for named
    structured operation contracts. Reviewed exact reflected-URI business
    lanes use their version-aware business contract registry (currently
    `core_business_contracts.py`) and the Gateway `request-schema` path instead.
    Builder or dispatcher support alone does not expose either kind of
    operation: its public request shape, version scope, safety behavior, and
    verification boundary must be present through the matching registry and
    Gateway schema path. The reflected-URI lane still materializes its native
    `args` and `options` inside the Gateway; callers never author them.
- `skills/waapi-skill/resources/manifest/<version>/`
  - reflected Console functions, topics, schemas, immutable inventory
    metadata, and the narrow `authoring-ui-commands-supplement.json` and
    `authoring-ui-command-inventory.json` resources.
    `authoring-ui-topics-supplement.json` adds only `selectionChanged`,
    `signal.click`, and `signal.toggle` where matching Authoring reflection
    established their absence from Console. It does not expose other UI APIs.
- `skills/waapi-skill/resources/deferred/<version>.json`
  - category and deferred-route classification.
- `skills/waapi-skill/resources/metadata/<version>/object-types.json`
  - compact, reflected object-type discovery index; live property/reference
    metadata remains authoritative for discovery and mutation validation.
- `skills/waapi-skill/resources/native_surface_policy.json`
  - complete function-route partition plus detailed selector mapping for the
    high-risk reflected request surfaces that differ from their public closed
    operations; `normalized_equivalent` claims also require focused operation
    tests.
- `skills/waapi-skill/resources/semantic/<version>/` and `resources/waql/<version>/`
  - compact runtime semantic evidence and versioned query examples.
- `skills/waapi-skill/references/waapi-*.md`
  - the only lane references loaded by the current agent-facing Skill.
- `skills/waapi-skill/evals/evals-v2.json`
  - frozen historical fresh-Codex semantic suite and the 40/98/168 profiles.
- `skills/waapi-skill/evals/suite-v3.json`, `online_tests.json`,
  `offline_tests.json`, `adapter_registry.json`, and
  `request_mapping_registry.json`
  - review-oriented definitions for the five-version unique executable URI
    union (not all version/API rows). Online means a real sandboxed Wwise
    connection; offline cases receive no functional coverage credit. The
    approved `heavy_cross_version_80` subset has implemented adapters and a
    completed sealed real campaign recorded in `tests/TEST_INVENTORY.md`; the
    rest of V3 remains review material rather than executable evidence.
    Adapter names outside the implemented subset are specifications, not
    implementations. A v3 scenario listed under any unresolved request-mapping
    requirement is blocked from execution; never guess an enum number,
    unresolved token, structured request shape, or missing route.
- `tests/`
  - program, non-live, live, destructive, and agent-semantic validation.

The packaged `skills/waapi-skill/references/semantic/` tree is the sole canonical
human-readable source evidence for the five version lanes. There is no separate
repository-root reference mirror. NotebookLM may be used to refresh offline
source material, but it must never become a runtime dependency.

## Adding a Wwise version

Keep a new-version change small but complete. Do not copy a prior lane and call
it supported without proving the reflected and executable surfaces:

1. Reflect the matching WwiseConsole functions, topics, and schemas; collect the
   narrow Authoring UI-command supplement separately when that overlay is in
   scope.
2. Add the versioned manifest inventory and required deferred, metadata,
   semantic, and WAQL resources, with immutable counts and digests derived from
   the new reflection. Review the versioned business-query schema and extend
   the Gateway-owned declaration compiler, advanced-contract goldens, and
   fail-closed negative matrix when the new version changes any supported
   source, relationship, business predicate, output, native expression, or
   result-bound rule.
3. Classify every new or changed route in its execution lane and update the
   capability, execution-contract, operation registry, adapter registry,
   request-mapping registry, and native-surface policy entries that actually
   apply. A named structured mutation is not public until
   `operation_registry.py` exposes its closed contract. A reviewed exact
   reflected-URI mutation is not public until its business contract registry
   exposes the closed request through Gateway `request-schema`; raw native
   `args` and `options` remain internal in both cases.
4. Update README coverage and test-inventory documentation only from generated
   inventories and completed runs; distinguish a reflected route, a
   program-tested route, and real execution evidence.
5. Select exact test nodes for the affected behavior and extend the
   supported-version program gate. For version acceptance, select and
   authorize the full Program gate and matching live and destructive lanes
   separately. Use targeted Fresh Codex evidence where routing, prompt
   behavior, or a new integration boundary requires it. Run real versions
   sequentially and record blocked prerequisites.

## Configuration and local state

Public persistent configuration lives outside the installed Skill, in this
order:

1. `$WAAPI_SKILL_CONFIG_PATH`
2. `$XDG_CONFIG_HOME/waapi-skill/config.json`
3. `$HOME/.config/waapi-skill/config.json`

Use gateway `config-show` and `config-set`; do not hand-edit configuration.
Normal online commands and Drafts take host, port, and expected Wwise version
only from the selected config. Root `--version` / `--wwise-version` are limited
to offline catalog/schema browsing; root `--host` / `--port` and connection
environment overrides are not supported. Test and campaign launchers must
provision an explicit isolated config. A copied Skill does not isolate the
default user config. Draft and transaction continuations reject configuration
drift and historical state without durable connection bindings.
`skills/waapi-skill/data/config.json` is ignored legacy fallback data, not the
normal write target.

Do not commit local/generated state such as `.venv/`, `__pycache__/`,
`.pytest_cache/`, `.coverage`, `.waapi-skill-state/`, test sandboxes,
`skills/waapi-skill-workspace/`, or the machine-specific
`tests/fixtures/local/live-environment.json`. Existing evidence or campaign
directories may be valuable even though ignored; never delete them without the
user's approval.

## Change rules

- Preserve unrelated user changes and avoid destructive Git commands.
- Keep `SKILL.md` lean and route detail into the four current `waapi-*.md`
  references. Do not reintroduce broad repository research into normal Skill use.
- Treat `waapi-operate.md` as the compact cross-operation control plane.
  Operation-specific fields, nested shapes, and version deltas belong in the
  version-aware `operation-schema` or `describe` result; do not add per-API
  Markdown merely to repeat structured gateway contracts.
- Keep mutation identities free of caller- or model-authored raw WAQL. Object
  reads use two public layers: the closed business declaration returned by
  offline `query-schema`, then—only when that declaration cannot express a
  required server-side read semantic—the bounded
  `waapi-skill.advanced-object-query/v1` contract disclosed by
  `query-schema --advanced`. The business declaration subsumes the former
  shortcut and structured-Builder inputs; do not restore a public
  `waapi-skill.object-query/v1`, raw predicate/return grammar, or typed-
  structured fallback. The advanced contract fixes
  `ak.wwise.core.object.get`, owns its return projection and final `take`, and
  never becomes a raw args/options or mutation path. Mutation identities remain
  limited to `id`, `path`, `exact-type-name`, `direct-child`, and
  `scoped-name`. An advanced query cannot certify target uniqueness: before a
  later change, present its candidates, obtain the user's exact choice, and
  verify that chosen GUID through the simple exact-ID query route before using
  the normal closed mutation contract. Candidate projections keep unaliased
  `id`, `name`, `type`, and `path`; the exact-ID readback must match the chosen
  name/type/path or the workflow stops. The advanced schema is explicit about
  UTF-8 byte limits and one trimmed, single-line frame: comments, semicolons,
  and unclosed string or slash-regex literals are rejected before dispatch.
  The same per-object exact-ID readback applies when a broad business or
  advanced query returns multiple candidates and the user later selects only a
  subset for mutation. It does not apply to a canonical relationship GUID
  used directly as the next read-only hop.
- Keep successful ordinary `query-object` replies compact by default. The
  compiled semantic preview and dispatch evidence are an explicit `--detail`
  diagnostic view; do not rerun a successful live query merely to obtain that
  detail. Failures retain their complete bounded evidence, and both projections
  must preserve the exact final `agent_result` object.
- Prepared-role revalidation deduplicates canonical GUIDs into one
  `MULTI_IDENTITY_READ_MAX_IDS`-bounded object read. Reject an oversized set
  before dispatch, and fail closed on missing, duplicate, extra, or malformed
  rows before applying the stored per-role field comparisons.
- Identity and property-metadata reuse inside operation preparation is
  preview-local. Key identity results by the exact canonical selector and
  property metadata by its exact object/class scope and field token, reset both
  caches for every new preview, and never let either replace execution-time or
  verification-time live state checks.
- Generalize “business declaration → controlled native expression” only to
  fixed read-only APIs with a declarative DSL whose time, row, and byte
  boundaries remain Gateway-owned. Do not copy the native
  expression fallback to project mutations, SoundEngine commands, topics,
  SoundBanks, imports, UI commands, or Lua/code execution; extend their closed
  contracts instead.
- Keep `agent_result` exact for machine-readable replies. Do not rebuild it from
  summaries, and preserve its final insertion-order position in gateway payloads.
- All live results and structured failures must stay bounded. Cleanup failures,
  timeouts, ambiguous mutation outcomes, and result-schema-only verification must
  remain distinguishable.
- A Topic execution contract's `timeout_seconds` is its packaged default or
  recommendation, not a caller maximum. `wait-topic` defaults to 10 seconds,
  honors an explicit positive finite `--timeout`, and accepts `--no-timeout`
  only as an explicit event-count-bounded wait. Even without a time limit,
  event count, result size, terminal JSON output, cancellation cleanup, and
  Authoring-host boundaries remain enforced.
  A requested event count or per-event output selects `stream-topic`, without
  an implicit total timeout. Streams without explicit total duration default to
  300 idle seconds; only matching events restart the clock. `--idle-timeout`
  overrides it; `--no-idle-timeout` disables it. Explicit total duration has no
  implicit idle cutoff. Idle termination is incomplete count monitoring, not
  target completion. The 64-event cap is Skill-owned.
- A new reflected API row needs an explicit public route or exclusion, versioned
  schema validation, safety classification, and program coverage. Same-count URI
  substitutions must fail the inventory digest checks.
- Authoring UI command-ID inventories are host/project/plugin/add-on evidence
  snapshots, never runtime allowlists. Execution and registration decisions
  must use a fresh bounded `ak.wwise.ui.commands.getCommands` read. If these
  resources need refreshing, use
  `tests/maintenance/collect_authoring_ui_commands.py`; do not broaden the
  collector beyond live `getInfo`, the five fixed schemas, and `getCommands`
  without a new review.
- A new mutation route needs a closed request schema, immutable preview artifact,
  confirmation or policy-authorization binding, drift checks, non-retry
  semantics, and an appropriate verifier or an explicit weaker boundary.
- A Windows `next_command.shell_command` is the fixed encoded PowerShell argv
  envelope from `wwise_waapi/platform_commands.py`. Do not replace it with
  `subprocess.list2cmdline`, `cmd.exe` quoting, or model-reconstructed argv;
  `list2cmdline` is a CreateProcess/MSVCRT serializer, not a CMD shell escape.
  A v2 continuation may additionally expose a short Gateway-generated
  `model_command`; execute only the field named by the complete
  `copy_instruction.source_field`. The encoded `shell_command` remains the
  canonical audit/fallback envelope and is not selected implicitly.
- Update README coverage numbers and `tests/TEST_INVENTORY.md` only from an actual
  completed run; never estimate a passing count.
- Fresh Codex campaign and matrix runners are the only agent-semantic test lane.
  Do not add a second harness or mix evidence from unrelated agent runtimes.

## Choosing verification

For prose, formatting, and link edits, use static checks when the edit leaves
behavior, executable examples, and documentation contracts intact. For a
behavior change, select the exact pytest function or parameter instance that
exercises the changed path and its affected callers.

Repository development and ordinary test execution use the Poetry environment:
invoke `ci/test.sh` or `ci\test.bat`, which delegates to Poetry. The packaged
Skill runtime and formal semantic campaigns use `skills/waapi-skill/.venv`.

### 1. Exact pytest nodes

```bash
ci/test.sh --mode nonlive -- tests/unit/test_ci_test_script.py::test_ci_test_help_mentions_all_mode -q
```

```bat
ci\test.bat --mode nonlive -- tests/unit/test_ci_test_script.py::test_ci_test_help_mentions_all_mode -q
```

For `nonlive` and its alias `default`, select a function or a parameter ID.
Add `--collect-only -q` after the function to list its IDs. Quote the exact
`file.py::test_function[parameter-id]` to select a version. Leave launcher
`--version` unset. Filters alone, whole files, empty matches and executions
above 10 expanded cases are rejected. The former `focused` mode is retired.

For initiative work set `WAAPI_TEST_WORK=initiative/work-name` on every
targeted launch. Retain the original name across tickets and linked worktrees.
Count 10 distinct cases and 300 seconds per item including retries. Stop for
review at 1,800 seconds across the initiative. See
[cumulative work budgets](tests/AGENTS.md#cumulative-work-budgets).

### 2. Explicit development gates

Select and authorize a full Program gate, full Non-live run, or fixed preflight
separately when the work calls for it. The launcher provides these entry points:

```bash
ci/test.sh --mode program -- -q -ra
ci/test.sh --mode nonlive --full-suite -- -q -ra
ci/test.sh --mode notice-fast -- -q -ra
```

The fixed five-version Program gate uses fake clients and must not start Codex,
WwiseConsole, or a network client. Compiler goldens, gateway fake-dispatch
tests, and fail-closed negatives prove the closed business query contract.
An advanced WAQL construct requires matching real-Wwise evidence for a claim
that Wwise accepts it.

Use `tests/TEST_INVENTORY.md` for the current scope and last recorded results.

### 3. Real Wwise validation

Explicitly select and authorize each real Wwise run. Real modes require a
matching WwiseConsole and SampleProject configured in the ignored
`tests/fixtures/local/live-environment.json` (copy the committed example first).
Select only the version and risk level the change needs:

```bash
ci/test.sh --version 2022.1 --mode smoke
ci/test.sh --version 2022.1 --mode live -- -q -ra
ci/test.sh --version 2022.1 --mode destructive -- -q -ra
```

Use `--version all --mode matrix` only for an explicitly requested cross-version
release gate. The `all` mode explicitly requests both the full Non-live run
and the real matrix. Run versions sequentially. Destructive tests must use
sandbox projects and the existing lifecycle manager, never a user's authoring
project. See `tests/AGENTS.md` for prerequisites and evidence rules.
Claim Windows support evidence only from an actual Windows host. Report
missing prerequisites, skips, and blocked lanes explicitly and fail closed
where the contract requires proof.

### 4. Real Authoring reflection maintenance

When explicitly requested, refresh the fixed UI-command supplement against an
already-running, matching Wwise Authoring process, one version at a time:

```bash
skills/waapi-skill/.venv/bin/python \
  tests/maintenance/collect_authoring_ui_commands.py --version 2025.1
```

This developer-only collector is the narrow exception to the public Skill's
no-direct-client rule. Per version it performs exactly seven read-only calls:
`getInfo`, `getSchema` for each of the five fixed UI-command URIs, and
`getCommands`. It must never execute, register, or unregister a command. Its
command-ID inventory is an environment snapshot, not an allowlist. This
maintenance evidence does not prove a UI business effect and is not part of
the Console live/destructive matrix.

The offline `capabilities --profile wwise-authoring-ui` and
`describe <uri> --profile wwise-authoring-ui` options inspect the packaged
overlay only. They are not configuration fields and cannot override live host
detection.

### 5. Fresh Codex CLI semantic validation

When Fresh Codex validation is explicitly selected and authorized, use the
targeted cases relevant to `SKILL.md`, routing, first-use behavior, exact output
handling, or no-code/no-bypass behavior. Do not evaluate from an existing
Codex app conversation. The formal campaign creates a fresh CLI process,
thread, and turn for every phase. It uses disposable `HOME` and
`CODEX_HOME`, links only the selected `auth.json`, injects exactly one Skill,
and audits memory isolation.

Prepare the pinned local interpreter if needed:

```bash
python skills/waapi-skill/scripts/setup_environment.py
```

For a cheap, narrow offline probe, select an existing case and explicitly use
the lower-cost model/settings rather than relying on the campaign defaults:

```bash
skills/waapi-skill/.venv/bin/python tests/semantic/run_codex_skill_campaign.py \
  --profile screening \
  --case-id C1 \
  --offline-only \
  --model gpt-5.6-terra \
  --reasoning-effort medium \
  --service-tier default \
  --campaign-root skills/waapi-skill-workspace/campaign-c1-terra
```

For a targeted real-Wwise semantic case:

```bash
skills/waapi-skill/.venv/bin/python tests/semantic/run_codex_skill_campaign.py \
  --profile screening \
  --case-id Q2 \
  --version 2022.1 \
  --model gpt-5.6-terra \
  --reasoning-effort medium \
  --service-tier default \
  --campaign-root skills/waapi-skill-workspace/campaign-q2-2022-terra
```

Use a new campaign root whenever the Skill, suite, harness, live config, Codex
binary, interpreter, model, or immutable options change. Resume an unchanged
campaign with `--resume`; use `--resume --verify-only` to recheck sealed evidence
without starting Codex or Wwise.

On Windows, formal campaigns require the standalone Codex CLI. Discovery
prefers the official user-owned standalone locations, then checks `PATH`, and
accepts only a hashable real `.exe` that passes a direct `--version` probe. It
rejects `%USERPROFILE%\.codex\.sandbox-bin` and skips protected Microsoft Store
`Program Files\WindowsApps` executables that cannot be launched as child
processes. Install the standalone CLI or pass its exact real path with
`--codex-binary`; do not substitute a `.cmd`, `cmd.exe`, or `shell=True` launch.
Because campaigns ignore user configuration, native Windows execution must also
pin Codex's `windows.sandbox` backend to `unelevated` while retaining
`workspace-write` and approval policy `never`. Omitting that backend leaves the
managed-filesystem policy without a sandbox implementation and can decline the
first non-safe Gateway command before it reaches the authenticated broker.
Formal Windows campaigns also require an attested PowerShell Core `pwsh.exe`
version 7.3 or newer with `Standard` or `Windows` native argument passing. The
campaign seals its path, version, mode, and SHA-256, forces a profile-free shell,
and uses Broker-owned `python.ps1` / `python3.ps1` relays. Never restore the old
`.cmd` relay: PowerShell intentionally uses legacy argument passing for batch
files and can remove structural quotes from Gateway JSON before Broker
authentication. Before PowerShell attestation or Codex launch, the native
harness sets and reads back Console input and output code page 65001; a failure
blocks before the Fresh turn. Skill reads use complete UTF-8 text from the
exact trusted file. `Get-Content -Raw -Encoding UTF8 <path>` and the equivalent
`Get-Content -Raw <path>` UTF-8 default receive credit only through the sealed,
profile-free PowerShell Core wrapper and complete-content comparison; legacy
or unattested shells do not. Formal task read schedules also own a closed UTF-8
read relay that preserves ConstrainedLanguage; its exact grammar admits only
one trusted file read. See the Console encoding incident in
`tests/semantic/HARNESS_PITFALLS.md`. This file-read equivalence never authorizes
reconstructing a Gateway continuation.

The official profiles are `screening` (40 sessions), `formal_98` (98), and
`full_cross_version_168` (168). Run the latter two only when the user explicitly
requests that expense or a release criterion requires them. A partial, quota-
blocked, or infrastructure-blocked campaign is not a semantic pass. Read
`tests/semantic/README.md` before running any campaign.

The public integration-acceptance profile is `integration`. It runs six
prewritten workflows once on Wwise 2022.1 and once on 2025.1: 12 fresh
memory-off Codex tasks, 36 user turns, and 20 separately previewed transactions.
The workflows are Weather construction, Alarm diagnosis and repair, Harbor
SoundBank release, Rifle reimport, Footsteps Switch-assignment maintenance, and
query-guided Weapons cleanup. It uses `gpt-5.6-terra`, medium reasoning, the
default service tier, the formal campaign harness, and sequential execution.
The committed fixed-baseline graph and media apply only to Rifle, Footsteps,
and Weapons. Freeze the first pass, consolidate ordinary case failures, and
only then repair and start a new campaign root. This is cross-operation
integration acceptance; it grants no additional per-API coverage credit.

Run the public profile with the Skill-local interpreter and a new explicit
campaign root; its default composed suite means no public `--suite` is needed:

```bash
skills/waapi-skill/.venv/bin/python tests/semantic/run_codex_skill_campaign.py \
  --profile integration \
  --model gpt-5.6-terra \
  --reasoning-effort medium \
  --service-tier default \
  --campaign-root skills/waapi-skill-workspace/campaign-integration-new-candidate-r1
```

The older `integration_workflows_cross_version_6` and
`integration_workflows_v2_cross_version_6` names remain internal compatibility
profiles for sealed history and replay. Their roots are component evidence,
not a unified `integration` campaign and not a single-candidate 12/12 result.

Before reporting or reusing historical acceptance, read
[tests/TEST_INVENTORY.md](tests/TEST_INVENTORY.md).

The legacy internal `integration_workflows_v2_cross_version_6` component is a
distinct fixed-baseline contract. Its three workflows run once on Wwise
2022.1 and once on 2025.1: six fresh memory-off Codex tasks, 16 user turns, and
eight separately previewed transactions. It is fixed to `gpt-5.6-terra`,
medium reasoning, the default service tier, and sequential execution. The
required business graph and media are fixed in the committed
`tests/_org/2022.1` and `tests/_org/2025.1` SampleProject sources and sealed by
the versioned manifests below `tests/semantic/data/integration-workflows-v2/`.
Never open or mutate either committed source directly. Each campaign unit must
copy it to an isolated sandbox, attest the source full-tree hash and project
mtime before and after the attempt, remove the sandbox only after `PASS`, and
seal/quarantine every failed or indeterminate sandbox. The baseline collector
may inspect only an already-running sandbox copy and must do so through the
public Gateway; it is not permission to use a direct WAAPI client.


For harness-only CI checks that start neither Codex nor Wwise, use the focused
pytest commands in `tests/semantic/README.md`.

## Agent skills

### Issue tracker

Issues are tracked in this repository's GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

Use the default canonical triage labels. See `docs/agents/triage-labels.md`.

### Domain docs

This repository uses a single-context domain documentation layout. See `docs/agents/domain.md`.

## Completion checklist

Before handing off a change:

1. Confirm the public gateway route and version scope are explicit.
2. Confirm no model-authored code or direct client fallback was introduced.
3. For behavior changes, run the affected exact pytest nodes. Use static checks
   for edits limited to non-executable prose, formatting, or links outside
   documentation contracts. Run broader and real gates only with explicit
   selection and authorization.
4. Record the selected nodes, elapsed time including reruns, any failures, and
   unverified scope. Distinguish program, Fresh Codex, and live Wwise evidence.
5. Run `git diff --check`, inspect `git status`, and leave unrelated files alone.
6. Do not delete ignored runtime data or campaign evidence as incidental cleanup;
   present a deletion list to the user first.
