# Industry Pulse local model worker — activation runbook

## Ownership and security boundary

GitHub still reserves the report date, collects feeds, updates the topic ledger/event registry, creates the receipt-bound package, commits canonical outputs and delivers to Slack. The existing local scheduler/watchdog and Vault bridge remain unchanged. Weekly Radar remains on its existing Perplexity route.

The new Mac process only polls `PaymentsGuy/Industry_news`, main, `.github/workflows/daily-intel.yml`, `workflow_dispatch`, an in-progress run, and the single data-only request artifact. It never downloads or executes a script, workflow command or model prompt from GitHub. Local reviewed `intel/prompts/triage.md` calibration and `pipeline.synthesize_brief` build the prompts. Article content is untrusted evidence; there is no agent/tool dispatcher.

Model route: installed Hermes `resolve_provider_client('openai-codex', model=..., raw_codex=True)` plus its existing `CodexAuxiliaryClient`. Exact models are `gpt-6-luna` for batch classification and `gpt-6.1-sol` for native synthesis and downstream topic extraction. The endpoint must be `https://chatgpt.com/backend-api/codex`; SDK HTTP retries are disabled and no provider fallback is constructed. Tool schemas are explicitly empty, incomplete/tool-call responses are rejected, and the subprocess has a hard deadline. Do **not** substitute `hermes chat --toolsets ''`: the installed CLI interprets that as the default toolset.

The Hermes bootstrap discovery command is supported by the installed launcher. This integration intentionally depends on the observed native adapter interface; an incompatible Hermes update fails closed. Parent-owned tiny exact-model acceptance must exercise `hermes_completion`, not merely a CLI agent with a similar model flag.

## Before activation (parent/release owner only)

1. Independently review the local commit and run the tests below. Publish/merge only under the separately granted release authority. Both workflow changes must be present on **main** before the first real Pulse. The result-upload workflow cannot be dispatched until it exists there.
2. Provision a stable pinned worker release outside the bridge's live checkout and outside the scratch directory. Do not point launchd at this development worktree (scratch data can be pruned).
3. Verify `gh` is authenticated locally with Actions read and workflow-dispatch rights for the exact repository. No PAT, Codex token or OAuth secret is added to GitHub. Existing GitHub Slack credentials stay under the original owner. The repository is public: only public news and the existing public report ledgers may be included in requests/results.
4. Set `PULSE_HERMES_HOME` to the existing owner-authenticated `/Users/troymaas/.hermes/profiles/research_analyst` home. Parent native calls for both approved models succeeded there; an empty dedicated home had no OAuth credential. Reuse the owned native credential resolver without copying tokens or changing that profile's configuration. The helper constructs no agent, memory, MCP or tool dispatcher and rejects every endpoint except the ChatGPT subscription endpoint. No API-key fallback is constructed.
5. Exercise both exact models and a complete saved-input replay through the shipped helper, then verify installation and the loaded launchd job. Troy explicitly chose to preserve the November 23 failed attempt and begin with the next scheduled Pulse: do not clear its generation reservation or run catch-up. Actual unattended GitHub/result-artifact/delivery/Vault/COS acceptance remains pending that scheduled execution; diagnostic replay is not publication.

## Stable installation template

These are **activation instructions, not actions performed by the implementation worker**. Replace `REVIEWED_COMMIT` with the reviewed/promoted commit; never use an unreviewed moving branch.

```sh
BASE="$HOME/.local/share/asa-industry-news/model-worker"
mkdir -p "$BASE/state" "$BASE/state/tmp"
chmod 700 "$BASE/state" "$BASE/state/tmp"
REVIEWED_COMMIT=REVIEWED_FULL_COMMIT_SHA
RELEASE="$BASE/releases/$REVIEWED_COMMIT"
git -C "$HOME/.local/share/asa-industry-news/repo" worktree add --detach "$RELEASE" "$REVIEWED_COMMIT"
python3 -m venv "$BASE/venv"
"$BASE/venv/bin/python" -m pip install -r "$RELEASE/requirements.txt"
export PULSE_WORKER_STATE="$BASE/state"
export PULSE_HERMES_HOME="/Users/troymaas/.hermes/profiles/research_analyst"
export PULSE_PYTHON="$BASE/venv/bin/python"
# Existing OAuth is reused; no token is copied or placed in a command or GitHub.
```

Render `deploy/local-model-worker.plist.in` to `~/Library/LaunchAgents/com.asa.industry-news.model-worker.plist` with these exact substitutions, using XML escaping for paths:

| Placeholder | Value |
|---|---|
| `@RELEASE@` | `$BASE/releases/$REVIEWED_COMMIT` |
| `@STATE@` | `$BASE/state` |
| `@HERMES_HOME@` | `/Users/troymaas/.hermes/profiles/research_analyst` |
| `@PYTHON@` | `$BASE/venv/bin/python` |

Then validate and activate only after the acceptance prerequisites above:

```sh
PLIST="$HOME/Library/LaunchAgents/com.asa.industry-news.model-worker.plist"
plutil -lint "$PLIST"
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl print "gui/$(id -u)/com.asa.industry-news.model-worker"
```

`RunAtLoad` starts polling immediately. Launchd polls every 30 seconds and does not overlap executions of this job. Do not manually start a competing poller. No existing scheduler/bridge plist is changed. The launcher uses `/bin/sh` explicitly, so executable file mode is not required.

## Normal path and bounds

1. Existing workflow commits its generation reservation, collects data, creates a request containing repository, run/attempt, source commit, canonical report date, 30-minute absolute deadline and SHA-256 of the complete request data.
2. `actions/upload-artifact@v4` publishes `pulse-request-RUN-ATTEMPT/request.json`. Original workflow waits at most 30 minutes.
3. Worker validates identity/hash/deadline, creates/fsyncs an exclusive durable run claim **before inference**, then classifies in fixed batches of at most 24 articles, performs native synthesis, and extracts topics from the accepted brief using the same approved synthesis model. Topic extraction permits at most two completed attempts (initial plus one contract-only correction) under that original claim and remaining absolute deadline. Malformed JSON and native topic-contract failures may trigger the correction; transport failures and ambiguous outcomes never do. Every candidate is retained exactly once; producer labels are derived using native duplicate → uncertainty → score precedence, while consumer validation remains strict. Completed, nonempty, otherwise valid partial classification batches get at most one correction for **only missing IDs**; already completed IDs are never repeated. Empty/malformed classification responses fail immediately. Native contract-only synthesis regeneration remains bounded by the existing maximum of three candidates; transport timeouts/errors never auto-repeat ambiguous inference or proceed to later batches.
4. Worker validates coverage, schema, dispositions, references, report date/interval, all classification counts and source-bound topic coverage. A failure sends only safe producer-owned failure facts, never model/provider response text or rejected candidate diagnostics.
5. A locally reserved POST dispatches only `pulse-model-result.yml` on main. The reservation file and its containing directory are fsynced **before** the POST. Complete logical output is capped at 2 MB and transported losslessly as LZMA/base64 with an aggregate POST body below 60,000 UTF-8 bytes. Decoding caps output and memory and rejects corruption, truncation, trailing data or outer/inner identity mismatch. Oversized outputs fail safely rather than truncate signals or switch providers. Requests are capped at 2 MB; there is no candidate/material-signal count cap. Each model subprocess is at most 300 seconds and respects the remaining request deadline. Native HTTP timeout is 270 seconds.
6. The result workflow validates the envelope against the original exact request before uploading `pulse-result-RUN-ATTEMPT-HASH/result.json`. It has read-only repository/Actions permissions, no secrets and never interpolates input JSON into a shell command.
7. Original workflow retrieves that exact artifact from a successful main result workflow and validates it again. Only `triaged.jsonl`, `brief.md`, `synthesis-dispositions.json`, `topics.json` (or safe `failure-status.json`) can be materialized. GitHub merges the validated topics into the existing ledger/event registry and creates delivery as before, without another provider call or an arbitrary remote write payload. Request data is removed before canonical report commits. Request/result Actions artifacts expire after two days.

## Failure and reconciliation

- Offline Mac, unavailable OAuth/models, expired request, schema failure or transport limit: Pulse fails boundedly, produces the existing `failure-status.json` shape, and does **not** use paid Perplexity/OpenAI fallback. A timeout has a truthful Codex provider label. Existing legacy Perplexity receipts still validate.
- Claims are keyed by run ID, including across GitHub reruns. Changed hash/attempt under that ID is blocked. Completed results are cached, not regenerated. A hard interruption leaves `status=unknown`; the next poll emits safe failure rather than inferring again.
- Result submission is reserved before the POST. Lost POST acknowledgement leaves submission unknown and does not dispatch again automatically. The original workflow times out if no result is found. A successful dispatch HTTP response alone is not delivery proof: parent acceptance must verify the result-workflow artifact and original workflow readback.
- Do not delete claim/submission files, automatically rerun the GitHub job, or clear the publication reservation to recover an unknown outcome. Inspect the exact original run, result workflow/artifact, claim/hash and public delivery/package first. A deliberate new attempt requires owner-approved reconciliation under the existing publication guard; this worker adds no automatic reset command.
- Public failure receipts keep the exact legacy 13-field wire shape. Producer validation accepts only canonical safe summaries/actions; specific allowlisted diagnostic codes remain private. Provider-free fixtures against the installed frozen COS adapter and v3 schema accept these worker stages and wording without a COS rebuild. No COS source or runtime was changed here.

To stop only this worker:

```sh
launchctl bootout "gui/$(id -u)/com.asa.industry-news.model-worker"
```

Preserve its state/claims across rollback. Do not restore the paid workflow as an automatic fallback; a rollback policy decision belongs to the release owner. Existing scheduler and Vault bridge continue independently.

## Daily topic contract and coordinated v2 release

The request/result envelope is **schema_version 2**. Its input keys are unchanged;
version 2 means the fixed operation is classification → synthesis → topic extraction.
A successful `output` has exactly `triaged`, `brief`, `dispositions`, and `topics`.
Version 1 requests are rejected before claims/inference; old workers reject v2.
Do not mix source/worker versions or mutate old cached claims to make them fit.
Use the historical pinned release when inspecting legacy result contracts.

`topics` is an array of objects with exactly `topic_key`, `summary`, `entities`,
`roadmap_areas`, `source_urls`, `source_dates`. Keys must be unique stable snake_case;
summary must be nonempty (up to 500 characters), lists must contain unique nonempty
strings, roadmap tags must be recognized. Every topic must cite material-signal
URLs exactly from the brief, all material evidence URLs must be covered, and dates
must equal the cited references' ISO dates when available. Over-merging topics is
permitted; empty topics are accepted only for zero-material briefs. Invalid JSON,
incomplete coverage and invented sources fail closed, never successful empty history.
This is structural/evidence validation, not an independent semantic fact-check.

`accept_result` revalidates the full request-bound result before writing the fixed
`topics.json` artifact: `{schema_version: 1, brief_sha256: <exact UTF-8 brief hash>, topics: [...]}`.
The daily ledger CLI requires that artifact and the explicit report date:

```sh
python -m intel.update_ledger --brief-file "intel/${DATE}/brief.md" \
  --topics-file "intel/${DATE}/topics.json" --today "${DATE}" \
  --ledger-out "intel/${DATE}/ledger.json" --event-registry intel/event_registry.json
# Include --prior-ledger when provided by the existing workflow.
```

Daily `PULSE_MODEL_BACKEND=codex` without `--topics-file` fails before credential
preflight. A missing/invalid artifact cannot invoke a paid fallback even if a key
exists. Legacy weekly invocation without the Codex backend/topics option keeps its
existing Perplexity credential preflight, model and parsing behavior unchanged.
The rolling 90-day ledger, indefinite registry, first-covered dates, source-identity
coalescing and event replay deduplication remain owned by the existing merge code.

Release owner checklist (not implementation-worker actions):

1. Verify no in-flight daily generation and reconcile unknown outcomes before
   promotion; never clear old date reservations, claims or submission markers.
   The Nov 30 missing-key failure and Dec 1 native failure are distinct incidents;
   a hardcoded `stage=synthesis` receipt does not locate the latter's native failure.
2. Review/test a single pinned source containing the worker, ledger CLI and daily
   workflow changes. Publish/promote only under release authority. Install that
   exact commit in `$BASE/releases/$REVIEWED_COMMIT`, not scratch or the bridge's
   moving checkout. Keep the existing state and OAuth home unchanged.
3. Compare source vs installed bytes for `intel/local_model_worker.py`,
   `intel/update_ledger.py`, `intel/codex_inference.py`, the launcher and workflow.
   Render/lint the plist with the new pinned release; reload only the worker via
   the established parent-owned launchd activation path. No scheduler/bridge changes.
4. Read `launchctl print "gui/$(id -u)/com.asa.industry-news.model-worker"` and the
   rendered plist; require the exact release path, Python, state, OAuth home and
   30-second interval. Inspect stdout/stderr and confirm the run counter advances
   with zero exit after a polling interval. Installation hashes alone are not
   loaded-runtime acceptance. A non-running one-shot job between polls is normal.
5. Leave failed history untouched. Verify the next legitimately scheduled new-date
   workflow reaches native result → ledger → package, then independently verify
   repository receipt, Slack body readback, signed Vault receipt and COS freshness.
   Local saved-data/native extraction acceptance does not prove remote handoff,
   publication, current classification/synthesis health or consumer recovery.

Rollback must preserve all state and never infer again automatically. Because v1
cannot complete this daily downstream contract, coordinate source/workflow and
worker rollback deliberately; no paid fallback or history-reset command is provided.

## Run-bound reliability checkpoints

The worker retains private intermediate work at
`$PULSE_WORKER_STATE/runs/RUN_ID-REQUEST_HASH/` (directory 0700; sealed files
0600). It includes the original request, completed native classification,
synthesis and extraction requests/responses, any safe transport-failure facts,
`triaged.jsonl`, accepted `brief.md`, dispositions and accepted topics when they
exist. Failed work is no longer deleted by temporary-directory cleanup. Raw
model output and prompts stay local; never upload this directory to the public
repository or include it in failure receipts.

`checkpoint.json` binds every retained file digest to the exact original
run/attempt/head/date/request hash. Its canonical digest is fsynced into the
existing claim. Payload files are fsynced before the manifest. Normal failure
and Python interruption seal the checkpoint; power loss/SIGKILL may leave an
unsealed or ambiguous checkpoint, which must fail closed for owner reconciliation.
Missing evidence cannot authorize repeating inference. Private run directories and
recovery native request/response files expire after **30 days**, removed on the
next existing worker poll. Only exact worker-owned path patterns are eligible;
cleanup never follows symlinks or deletes original claims, submission markers or
recovery idempotency receipts. Expiry therefore prevents recovery from missing
work rather than granting new inference. No separate retention daemon is added.

Public worker failures retain the actual allowlisted stage, sanitized observed
HTTP statuses and finite producer-owned safe summary/action wording. The wire
shape remains exactly the 13 legacy fields: `error_code` is never emitted,
including as null. Specific allowlisted codes remain in the private claim's
diagnostic; the builder uses them only to select safe wording. Canonical
validation accepts legacy wording plus finite approved code-generated variants,
not arbitrary text. No exception text, provider body, prompt or private path
crosses the public result boundary. A waiter without a returned worker result
reports an `execution` deadline failure, not an invented synthesis failure.
The aggregate native `synthesis` await failure preserves a validated same-run/date
Codex worker receipt byte-for-byte; unrelated later-stage failures replace it.
Deploy `intel/failure_status.py` with the worker and GitHub source. Installed COS
already accepts these stages and the exact legacy13 wire shape; frozen-adapter
and installed-schema fixtures pass without a coordinated COS release.

### Original-bound explicit local checkpoint recovery

The default helper below retains its original two-attempt/deadline contract.
The separately authorized automatic extra allowance is described in the next
section; it does not rewrite or relax this historical contract.

`recover_checkpoint(req, observed_run, state, complete=hermes_completion)` only
prepares a revalidated result for the existing
[`daily_saved_output_recovery`](daily-saved-output-recovery.md) publication owner.
It never dispatches, resets the original claim/submission/date reservation,
repeats classification or synthesis, or performs delivery.

Before calling it, the release owner must reconcile the original run/result
artifact and confirm there is no competing active inference. Obtain any required
model-call authorization separately. Use the unchanged checkpoint request and an
authenticated `GitHub().get_run(req['run_id'])` observation from the existing
GitHub owner. Do not alter the deadline or request hash. From the reviewed pinned
release with the existing interpreter and environment, the local preparation is:

```python
# OWNER-ONLY TEMPLATE — substitute the exact reconciled private request path.
import json
from pathlib import Path
from intel import local_model_worker as worker
state = Path('/Users/troymaas/.local/share/asa-industry-news/model-worker/state')
request_file = Path('/ACTUAL/PRIVATE/RUN_CHECKPOINT/request.json')
req = json.loads(request_file.read_text())
observed = worker.GitHub().get_run(req['run_id'])  # read-only authenticated identity
result = worker.recover_checkpoint(req, observed, state)
# The separate private recovery receipt already contains the validated result:
# state / 'recoveries' / (req['run_id'] + '.json')
```

Admission requires the original claim, matching request and sealed checkpoint,
all file digests and the full existing classification/brief/disposition/reference
validators. Missing/tampered/extra/symlink evidence is rejected before inference.
Only extraction may continue: saved completed extraction responses are replayed
locally, with exact prompt/model identity, against the unchanged native topic
validator. They count toward the same two-attempt ceiling. New extraction calls
are permitted only when no prior ambiguous request exists, an attempt remains,
and the **original** deadline has not expired. Completed valid output may be
reconstructed after expiry with zero inference. Exhausted invalid responses or a
request without a completed response never grant another call.

An exclusive fsynced `$STATE/recoveries/RUN_ID.json` reservation prevents repeated
or concurrent recovery spend. Successful repeats return the validated cached
result; an interrupted/failed/unknown recovery stays blocked. Additional private
recovery native requests/responses remain alongside this receipt. Preserve the
original claim and all submission markers byte-for-byte. If classification or
synthesis never completed, this helper rejects rather than starting those stages.

Use the returned complete result and reviewed real receipt/source/evidence hashes
in the **existing** saved-output admission/provenance contract. That owner still
independently authenticates historical artifacts, marker identity, output and
request hashes, publication-run identity and immutable publication. No local
checkpoint or successful helper return alone authorizes publication, Slack,
Vault, COS refresh or a new model run. The December 4 pre-repair output was
already lost; this repair cannot reconstruct missing historical model evidence.

### Standing automatic extraction recovery (one extra subscription completion)

Under the standing December 18 policy, the existing scheduler calls the installed
worker on a terminal failed daily run without a package. It reads the existing
`com.asa.industry-news.model-worker.plist` for the pinned release, interpreter,
OAuth home and state directory; it does not create another executor, scheduler,
profile, service or provider route. The CLI entrypoint is:

```sh
# RELEASE OWNER ONLY, after combined review/promotion and managed installation.
# Run from that reviewed pinned worker release with the existing worker environment.
"$PULSE_PYTHON" -m intel.local_model_worker recover \
  --state "$PULSE_WORKER_STATE" --run-id 50315920348 --report-date 2026-12-18
```

This command authenticates original Actions run/artifact identities and ZIP
hashes, exact unchanged request/raw/dispatch marker/failure receipt, local sealed
checkpoint and source-bound earlier stages BEFORE inference. It also verifies
that the seven reviewed worker/transport/validator/publication/workflow source
files are already installed on remote main. Dirty candidate bytes cannot infer.

`recover_checkpoint(..., extra=True)` uses the same exclusive/fsynced
`recoveries/RUN_ID.json` receipt and an adjacent advisory lock. A separate policy
record sets a 600-second recovery deadline and at most ONE new extraction
completion, even if the original deadline expired and both original completed
outputs are invalid. Valid completed originals are replayed without a new call.
All inference remains the unchanged native `openai-codex` subscription route,
with empty tools. This path does not dispatch paid API inference or allocate a
separate dollar allowance; the USD1/day additional paid ceiling is shared and
owned outside this subscription-only path.

The explicit material-only URL/date table and strict native validator apply to
both ordinary extraction and recovery. The extra call has no corrective second
call. Its consumed allowance, exact request and deadline are durable before
provider dispatch. Failure, transport uncertainty, a missing response, legacy
unknown/corrupt receipt, orphaned evidence or concurrent ownership cannot create
another call. A saved completed extra response can reconcile an interrupted
result commit after expiry without inference. Original request/hash/deadline,
claims and rejected responses are never changed. Never delete receipts or
change the original deadline to unblock recovery.

The coordinator then derives `automatic_checkpoint_recovery` provenance from the
actual receipt, sealed checkpoint, validated output, pinned source hashes and
authenticated original artifacts—not a human attestation. This is the existing
trusted local-worker/authenticated workflow-dispatch boundary, not an independent
provider-signed execution certificate. The publication workflow independently
re-downloads the original artifacts, revalidates every binding, verifies the
worker revision in its own history and checks all seven code hashes.

Only the existing `recover-daily-saved-output.yml` owner writes canonical output.
Its POST reservation is fsynced into the same local receipt before dispatch; a
lost/accepted POST is reconciled by deterministic run title, never repeated.
The coordinator reads back the exact completed publication run and canonical
package/manifest identity before recording `recovery_published`. That is NOT
full delivery: the existing scheduler's delivery-only route, Vault bridge and
COS identity checks remain the completion gate. Repeating the same CLI reconciles
these receipts; it cannot grant a new inference allowance. A publication failure
retains the consumed inference and does not regenerate.

Promote the worker, scheduler and publication verifier/workflow together. Reuse
the existing venv, subscription home, state and launch agents; never point the
worker at a dirty worktree. Managed service activation is release-owner work.
A host guard blocking launchctl maintenance must not be bypassed. No actual
extra inference, workflow dispatch or managed activation was performed by the
implementation tests.

### Coordinated activation delta (release owner; not executed by implementer)

Follow the existing pinned-release/launchd installation and rollback sections
above. Reuse the existing venv, state and OAuth home: **do not recreate or sync
that venv** for this dependency-free repair. After review and authorized source
promotion, create the reviewed detached release, render the existing plist with
that exact release path and unchanged environment, lint it, boot out only
`com.asa.industry-news.model-worker`, wait for that registration to disappear,
then bootstrap the rendered plist. Check loaded path/configuration and a complete
30-second polling interval. Compare `intel/local_model_worker.py`,
`intel/failure_status.py`, `intel/update_ledger.py`, `intel/codex_inference.py` and
the unchanged launcher against reviewed bytes. Keep the worker and GitHub source
receipt validator aligned; no COS build is needed for the legacy13 receipts
verified against its installed adapter/schema. Do not clear failed
history or manually dispatch catch-up. Real model acceptance and next scheduled
run → result artifact → ledger/package → repository/Slack/Vault/COS verification
remain separately authorized release gates.

## Tests

```sh
python -m pytest tests/test_daily_ledger_native.py tests/test_update_ledger.py tests/test_local_model_worker.py tests/test_local_model_workflow.py tests/test_local_model_incidents.py -q
python -m pytest tests -q --ignore=tests/integration/test_intelligence_routing_chain.py
```

The excluded cross-repository integration module requires sibling COS, Action OS and MIOS checkouts; it cannot collect in the isolated single-repository layout. This limitation is separate from the fake-GitHub/native-pipeline integration coverage in the new tests. Full collection failure and scoped passing evidence are retained in the implementation report.
