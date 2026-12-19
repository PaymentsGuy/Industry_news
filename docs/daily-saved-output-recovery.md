# Daily saved-output recovery

This **publication-only** lane admits saved output for a terminal failed daily run. It supports the original operator-attested payload and the standing automatic checkpoint payload below. Publication itself does not retry generation, reset claims/reservations, run the weekly route, send Slack, write Vault, or refresh COS. Existing scheduler delivery-only, bridge and COS owners remain responsible after repository verification.

## Automatic checkpoint handoff

The existing scheduler invokes `intel.local_model_worker recover` through the installed pinned worker binding. `automatic_recovery` authenticates original artifact/run/marker/raw/failure identity and the already-promoted code contract before calling `recover_checkpoint(..., extra=True)`. That owner can spend ONE separately reserved additional subscription extraction completion, with a separate 600-second deadline and unchanged original claims/request/deadline/output. It never adds paid API inference. See [standing automatic recovery](local-model-worker.md#standing-automatic-extraction-recovery-one-extra-subscription-completion) for admission and invocation.

The same four top-level input keys are used. Automatic provenance has kind `automatic_checkpoint_recovery` and adds a strict `receipt` proof derived from the actual fsynced local receipt, sealed checkpoint manifest, original authenticated artifact IDs/digests/file hashes, pinned seven-file source inventory, completed output and native request/response hashes. No raw prompts/provider text or invented human attestation is added. `receipt_sha256` covers that exact proof. Both local preparation and this Actions owner independently validate original/output bindings; Actions verifies worker source revision ancestry and all seven source byte hashes before publication.

The trust boundary remains the existing local native-worker plus authenticated repository workflow-dispatch authority; this is not an independent provider-signed certificate. A self-consistent arbitrary JSON summary alone is not proof that a provider executed. The automatic builder must run from committed reviewed bytes, and its recorded private execution evidence must be retained.

One publication POST is fsynced into `state/recoveries/RUN_ID.json` before sending. Deterministic title `Daily saved-output recovery checkpoint-RUN-HASH` permits run reconciliation and exact package/manifest readback without repeating an accepted/uncertain POST or inference. Root original failed receipts are preserved; the immutable manifest explicitly records automatic rather than operator-attested authority. Full delivery still requires existing Slack/Vault/COS verification.

## Recovery publication reconciliation (H1/M2)

A package appearing on main is not itself publication completion. On every package-present scheduler tick, the existing native gateway authenticates its actual workflow run and recovery manifest, derives the original failed source identity, and reconciles the SAME durable worker publication receipt. This applies to CLI-initiated recovery and absent/pre-upgrade scheduler state; an old `recovery_publication_verified` flag cannot bypass it. `recovery_published` now returns an exact source/publication/manifest/immutable-package binding; the scheduler compares that binding against its own package/manifest snapshot before any delivery, Vault or COS work.

The readback rebuilds expected output using the actual publication-time registry and wire-decoded result through the existing materialization/delivery owners. It compares the entire immutable package and manifest, validates the real producer/repository receipt and deterministic receipt ID through `delivery.validate_repository_receipt`, checks the actual artifact commit and its publication-head parent, and compares every evidence lock against both that commit and authenticated main bytes. Root original marker/failure bytes remain locked too. Mutable downstream delivery progress is not rewritten. The reviewed source inventory includes `intel/delivery.py` and `intel/local_scheduler.py` (seven files total). Skeletal packages/status strings, missing/mismatched receipts, pending/failed/ambiguous publication runs or changed immutable evidence cannot satisfy this gate.

## Legacy operator-attested evidence contract

One Actions string input, `recovery`, contains JSON with exactly:

- `result`: `intel.local_model_worker.encode_dispatch(result)` for a complete, separately saved succeeded result. Retain the **original** schema version, run/attempt/head/date/request hash. Output must contain `triaged`, `brief`, `dispositions`, `topics`; existing native validators enforce exact raw coverage, source dispositions, references, metadata and brief-bound topics. A schema-1 request remains schema 1, with its original expired deadline. Supplemental topics belong to this separately reproduced output, not the historical request or failed result.
- `request_id`: the exact original generation marker dispatch identity.
- `result_sha256`: `intel.local_model_worker.digest(result)` (canonical JSON digest).
- `provenance`: this exact safe, operator-attested receipt summary:

```json
{
  "kind": "local_native_reproduction",
  "receipt_id": "ACTUAL-LOCAL-RECEIPT-IDENTIFIER",
  "receipt_sha256": "SHA256-OF-ORIGINAL-PRIVATE-DIAGNOSTIC-RECEIPT",
  "source_revision": "ACTUAL-40-HEX-SOURCE-REVISION",
  "request_hash": "UNCHANGED-ORIGINAL-REQUEST-HASH",
  "result_sha256": "CANONICAL-COMPLETE-RESULT-DIGEST",
  "provider": "openai-codex",
  "models": {"classify": "gpt-6-luna", "synthesize": "gpt-6.1-sol"},
  "tools": [],
  "source_files": {
    "intel/local_model_worker.py": "SHA256-OF-ACTUAL-EXECUTED-WORKER-SOURCE",
    "intel/codex_inference.py": "SHA256-OF-ACTUAL-EXECUTED-ADAPTER-SOURCE"
  },
  "evidence_sha256": {"native_execution": "SHA256-OF-RETAINED-NATIVE-EVIDENCE"}
}
```

The illustrative placeholders above are **not executable values**. Evidence digest keys allowed: `native_execution`, `classification`, `synthesis`, `topics`. Use only actual diagnostic-owner evidence and execution identifiers. Do not invent a diagnostic Actions run, infer provider/model/no-tools execution from output validation, or paste raw native logs, prompts, tokens or secrets. The summary is explicitly **operator attestation** linked to retained private evidence hashes, not a cryptographic attestation by the model provider. A successful validator does not prove inference provenance. Parent must inspect the actual diagnostic receipt before constructing this summary. Unknown extra fields fail closed.

The entire serialized `{"ref":"main","inputs":{"recovery":...}}` dispatch must fit 60,000 UTF-8 bytes; complete decompressed result must fit 2,000,000 bytes. Existing LZMA/base64 codec is reused. There is no arbitrary-URL or local-file upload fallback. If the actual result plus provenance does not fit, stop and request an authenticated artifact transport contract; never truncate or dispatch only a partial classification set.

## Admission and publication

The verifier reads both original and recovery runs using authenticated GitHub API endpoints. The original must be terminal failed/timed-out/cancelled, original daily workflow, main, manual dispatch, exact run/attempt/head; original display title must match the marker request identity. Recovery must independently be this manual workflow, main, in progress, and match the real Actions environment and checkout SHA.

It requires exactly one unexpired artifact for each exact name:

- `pulse-request-RUN-ATTEMPT` with `request.json`;
- `intel-DATE` with matching byte-identical `request.json`, `raw.jsonl`, `generation-attempt.json`, `failure-status.json`.

Run-owned artifact metadata ID/head/branch and GitHub SHA256 archive digest are checked. Missing, expired, multiple, unsafe, oversized or inconsistent archives fail closed; no local evidence substitutes for authenticated original artifacts. Request digest is recomputed without changing schema/deadline/fields; full raw rows/order and context are pinned. Optional original failed `result.json` is validated and archived too. Original artifacts expiring is an activation blocker, not permission to impersonate a historical run.

All saved-output validation precedes canonical writes. Root original failure and generation marker must match authenticated artifacts and remain unchanged. Selected original evidence is archived byte-for-byte under `intel/DATE/recovery/original-RUN/`; the immutable manifest pins historical envelope, corpus, ledger/registry snapshots, output/topics hashes, safe diagnostic provenance, actual recovery run/attempt/head, artifact identities and verifier hash.

Existing ledger merge/derive owners merge topics into the **current** durable registry without replacing it with the historical snapshot. Existing delivery owner creates the daily package with the real recovery run. No new delivery schema fields are introduced. Publication stages an explicit allowlist, pushes the canonical artifact commit, and reads back exact remote bytes before binding the existing repository receipt owner. The receipt commit is then pushed and remotely read back. Non-fast-forward pushes fail, not force-push. A failure never replaces the root original failed receipt.

An exact replay keeps the first publication run, package, producer receipt and all verified/uncertain destinations. It does not recreate/reset delivery or bind the receipt to the replay run. An artifact-only interrupted publication resolves the actual package-creating commit before receipt binding. Conflicting saved output, root evidence, manifest, canonical files or package is rejected. If a receipt push was rejected, the next clean main checkout uses the existing artifact commit; no claim reset is needed.

## Local verification (no activation)

```sh
TMPDIR="$PWD/.ledger-evidence/tmp" .venv/bin/python -m pytest tests/test_daily_saved_output_recovery.py --basetemp="$PWD/.ledger-evidence/daily-recovery-tests" -q
```

Parent owns integrated test collection after the upstream native writer finishes; do not concurrently collect its tests while shared source is changing.

## Prepare actual dispatch, without sending it

From this repository, with the diagnostic-owner accepted `result.json` and **reviewed safe** `provenance.json` already present in a private directory, run the following Python using existing `.venv/bin/python`. Substitute the actual private paths; do not use placeholder evidence.

```python
import json
from pathlib import Path
from intel import local_model_worker as native
from intel.daily_saved_output_recovery import decode_input

result = json.loads(Path('/ACTUAL/PRIVATE/result.json').read_text())
provenance = json.loads(Path('/ACTUAL/PRIVATE/provenance.json').read_text())
payload = dict(result=native.encode_dispatch(result),
               request_id='a206b963-ebe5-473f-be6a-ba409087f543',
               result_sha256=native.digest(result), provenance=provenance)
wire = native.encoded(payload)
decode_input(wire)  # actual aggregate bound, including safe provenance
body = native.encoded(dict(ref='main', inputs=dict(recovery=wire)))
Path('/ACTUAL/PRIVATE/recovery-dispatch.json').write_text(body)
print('dispatch_bytes', len(body.encode()))
```

This does not authenticate artifacts or publish anything; the actual Actions verifier does that. Dec 1 original identity: run `46668129930`, attempt `1`, head `b33ebef826b7f3c4eb45ea4ac0e0989da2a411b7`, schema `1`, request hash `da78363d5c851121063447c35b74d699abf716cf72a868802db5ff6e8d509e9f`, 423 raw rows. No deadline/hash updates are permitted.

## Activation / dispatch commands — NOT EXECUTED

After parent integrates both writers, passes integrated verification, reviews the exact source/provenance and obtains the applicable source-publication authority, promote those reviewed source files through the existing repository release process to `main`. This worker does not commit, push, activate, or dispatch.

Read-only activation checks after that promotion:

```sh
gh api repos/PaymentsGuy/Industry_news/actions/workflows/recover-daily-saved-output.yml --jq '{path,state}'
gh api repos/PaymentsGuy/Industry_news/actions/runs/46668129930 --jq '{id,path,head_sha,run_attempt,status,conclusion}'
gh api repos/PaymentsGuy/Industry_news/actions/runs/46668129930/artifacts --jq '.artifacts[] | {id,name,expired,digest}'
```

Exact dispatch command, **only at parent-authorized execution gate**, with the previously validated private body path:

```sh
gh api --method POST repos/PaymentsGuy/Industry_news/actions/workflows/recover-daily-saved-output.yml/dispatches --input /ACTUAL/PRIVATE/recovery-dispatch.json
```

Do not execute `resume-slack` here or manually dispatch a competing delivery. A green recovery run establishes repository publication only. Completion still requires existing scheduler delivery lane, Slack exact readback, signed bridge/Vault verification and current COS readback.
