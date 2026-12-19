"""Saved-output publication owner and bounded automatic native checkpoint handoff."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import zipfile
from datetime import date
from pathlib import Path, PurePosixPath

from intel import delivery, failure_status, local_model_worker as native, pipeline, update_ledger

WORKFLOW = '.github/workflows/recover-daily-saved-output.yml'
MAX_ARCHIVE = 10_000_000
REQUIRED = {'request.json', 'raw.jsonl', 'generation-attempt.json', 'failure-status.json'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decode_input(wire):
    require(isinstance(wire, str) and len(native.encoded({'ref':'main','inputs':{'recovery':wire}}).encode()) <= native.MAX_DISPATCH,
            'recovery dispatch exceeds aggregate limit')
    payload = json.loads(wire)
    require(isinstance(payload, dict) and set(payload) == {'result','request_id','result_sha256','provenance'}, 'invalid recovery input')
    native.decode_dispatch(payload['result'])
    return payload


def validate_identity(run, *, recovery=False):
    require(isinstance(run, dict) and run.get('repository', {}).get('full_name') == native.REPO
            and run.get('path') == (WORKFLOW if recovery else native.WORKFLOW)
            and run.get('head_branch') == 'main' and run.get('event') == 'workflow_dispatch'
            and type(run.get('id')) is int and run['id'] > 0
            and type(run.get('run_attempt')) is int and run['run_attempt'] > 0
            and re.fullmatch('[0-9a-f]{40}', str(run.get('head_sha','')))
            and run.get('status') == ('in_progress' if recovery else 'completed')
            and (recovery or run.get('conclusion') in {'failure','timed_out','cancelled'}), 'unapproved run identity')


def download_artifact(gh, source, name, required):
    listing = gh.api(f"repos/{native.REPO}/actions/runs/{source['id']}/artifacts?per_page=100")
    require(type(listing.get('total_count')) is int and listing['total_count'] <= 100
            and listing['total_count'] == len(listing['artifacts']), 'ambiguous artifact listing')
    matches = [a for a in listing['artifacts'] if a.get('name') == name]
    require(len(matches) == 1, 'missing or ambiguous exact artifact')
    artifact = matches[0]; origin = artifact.get('workflow_run', {})
    require(type(artifact.get('id')) is int and artifact['id'] > 0 and artifact.get('expired') is False
            and type(artifact.get('size_in_bytes')) is int and 0 < artifact['size_in_bytes'] <= MAX_ARCHIVE
            and origin.get('id') == source['id'] and origin.get('head_sha') == source['head_sha']
            and origin.get('head_branch') == 'main', 'artifact identity/expiry mismatch')
    blob = gh.api(f"repos/{native.REPO}/actions/artifacts/{artifact['id']}/zip", binary=True)
    require(len(blob) <= MAX_ARCHIVE and artifact.get('digest') == 'sha256:' + sha(blob), 'artifact digest mismatch')
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        infos = archive.infolist(); names = [i.filename for i in infos]
        require(len(names) == len(set(names)) and all(
            not PurePosixPath(n).is_absolute() and '..' not in PurePosixPath(n).parts and '\\' not in n
            for n in names), 'unsafe archive entries')
        require(sum(i.file_size for i in infos) <= MAX_ARCHIVE and required <= set(names), 'incomplete or oversize archive')
        # Never extract files, execute archive code, or propagate unselected diagnostic logs.
        files = {n:archive.read(n) for n in required | ({'result.json'} & set(names))}
    return files, {k:artifact[k] for k in ('id','name','digest')}


def validate_original(request_id, source, files, request_bytes):
    """Authenticate historical material BEFORE authorizing any additional inference."""
    validate_identity(source)
    require(REQUIRED <= set(files) and files['request.json'] == request_bytes, 'historical request artifact mismatch')
    req = json.loads(request_bytes)
    require(isinstance(req, dict) and set(req) == native.REQUEST_KEYS
            and len(native.encoded(req).encode()) <= native.MAX_REQUEST
            and type(req['schema_version']) is int and req['schema_version'] in {1,2}, 'invalid historical request schema')
    require(req['repository'] == native.REPO and req['run_id'] == str(source['id'])
            and type(req['run_attempt']) is int and req['run_attempt'] == source['run_attempt']
            and req['head_sha'] == source['head_sha']
            and req['request_hash'] == native.digest({k:v for k,v in req.items() if k != 'request_hash'}), 'historical request binding mismatch')
    d = date.fromisoformat(req['report_date'])
    require(req['report_date'] == d.isoformat() and d.weekday() < 5
            and type(req['deadline_unix']) is int and req['deadline_unix'] > 0
            and isinstance(req['ledger'],list), 'invalid historical date/context')
    pipeline.pacific_report_interval(d)
    update_ledger.validate_durable_registry(req['registry'])
    require(isinstance(req['raw'],list), 'invalid raw corpus')
    ids = []
    for row in req['raw']:
        require(isinstance(row,dict) and not (set(row) - {'id','title','source','source_url','published_date','text','fetch_method'})
                and all(isinstance(v,str) for v in row.values())
                and all(row.get(k) for k in ('id','title','source','source_url'))
                and re.fullmatch('[0-9a-f]{16}',row['id']), 'invalid raw candidate')
        ids.append(row['id'])
    require(len(ids) == len(set(ids)), 'duplicate raw identity')
    raw = [json.loads(line) for line in files['raw.jsonl'].decode().splitlines() if line.strip()]
    require(raw == req['raw'], 'raw corpus mismatch')
    marker = json.loads(files['generation-attempt.json'])
    require(isinstance(request_id,str) and re.fullmatch('[A-Za-z0-9_-]{1,160}',request_id)
            and marker == dict(brief_date=req['report_date'],workflow_run_id=req['run_id'],request_id=request_id)
            and source.get('display_title') == 'Industry News Pulse ' + request_id, 'original dispatch marker mismatch')
    require(failure_status.valid_receipt(json.loads(files['failure-status.json']), req['report_date'], req['run_id']), 'original failure receipt mismatch')
    if 'result.json' in files:
        original_result = json.loads(files['result.json'])
        require(original_result.get('status') == 'failed', 'unexpected original saved result')
        native.validate_result(req,original_result)
    return req


def validate_saved(payload, source, actual, files, request_bytes, *, artifacts=None):
    payload = decode_input(native.encoded(payload))
    validate_identity(actual, recovery=True)
    require(actual['id'] != source['id'], 'recovery cannot impersonate original run')
    req = validate_original(payload['request_id'], source, files, request_bytes)
    result = native.decode_dispatch(payload['result'])
    require(all(type(result[k]) is type(v) and result[k] == v for k,v in native.envelope(req).items()),
            'saved historical envelope type/value mismatch')
    require(result.get('status') == 'succeeded' and payload['result_sha256'] == native.digest(result), 'saved result is not complete succeeded evidence')
    # Deliberately no live validate_request: historical schema/deadline remain unchanged.
    native.validate_result(req, result)
    p = payload['provenance']
    if isinstance(p,dict) and p.get('kind') == 'automatic_checkpoint_recovery':
        validate_automatic_provenance(p, req, result, source, files, artifacts)
        return dict(request=req,result=result,source_run=source,recovery_run=actual,files=files,provenance=p)
    require(isinstance(p,dict) and set(p) == {'kind','receipt_id','receipt_sha256','source_revision','request_hash',
            'result_sha256','provider','models','tools','evidence_sha256','source_files'}, 'invalid safe diagnostic provenance')
    require(p['kind'] == 'local_native_reproduction' and isinstance(p['receipt_id'],str)
            and re.fullmatch('[A-Za-z0-9_.:-]{1,200}',p['receipt_id'])
            and re.fullmatch('[0-9a-f]{64}',str(p['receipt_sha256']))
            and re.fullmatch('[0-9a-f]{40}',str(p['source_revision']))
            and p['request_hash'] == req['request_hash'] and p['result_sha256'] == native.digest(result)
            and p['provider'] == 'openai-codex' and p['models'] == native.MODELS and p['tools'] == []
            and isinstance(p['source_files'],dict)
            and set(p['source_files']) == {'intel/local_model_worker.py','intel/codex_inference.py'}
            and all(re.fullmatch('[0-9a-f]{64}',str(v)) for v in p['source_files'].values())
            and isinstance(p['evidence_sha256'],dict) and p['evidence_sha256']
            and set(p['evidence_sha256']) <= {'native_execution','classification','synthesis','topics'}
            and all(re.fullmatch('[0-9a-f]{64}',str(v)) for v in p['evidence_sha256'].values()), 'diagnostic provenance binding mismatch')
    return dict(request=req,result=result,source_run=source,recovery_run=actual,files=files,provenance=p)


def automatic_receipt_id(req):
    return 'checkpoint-' + req['run_id'] + '-' + req['request_hash']


def automatic_provenance(record, req, source, files, artifacts, checkpoint):
    """Data derived from the actual local receipt and authenticated Actions evidence."""
    result = record['result']
    proof = {k:v for k,v in record.items() if k not in {'result','publication'}}
    proof.update(checkpoint=checkpoint, source_run={k:source[k] for k in ('id','run_attempt','head_sha','path')},
                 original_files={n:sha(b) for n,b in sorted(files.items())}, artifacts=artifacts)
    evidence = dict(native_execution=native.digest(checkpoint), classification=native.digest(result['output']['triaged']),
                    synthesis=sha(result['output']['brief'].encode()), topics=native.digest(result['output']['topics']))
    return dict(kind='automatic_checkpoint_recovery', receipt_id=automatic_receipt_id(req),
        receipt_sha256=native.digest(proof), source_revision=record['source_revision'],
        request_hash=req['request_hash'],result_sha256=native.digest(result),provider='openai-codex',
        models=native.MODELS,tools=[],source_files=record['source_files'], evidence_sha256=evidence,receipt=proof)


def validate_automatic_provenance(p, req, result, source, files, artifacts):
    keys = {'kind','receipt_id','receipt_sha256','source_revision','request_hash','result_sha256',
            'provider','models','tools','source_files','evidence_sha256','receipt'}
    require(set(p) == keys and isinstance(p.get('receipt'),dict), 'invalid automatic provenance schema')
    proof = p['receipt']
    base = {'policy','request_hash','checkpoint_sha256','original_deadline_unix','reserved_at_unix',
            'recovery_deadline_unix','status','inference_attempts','provider','models','tools',
            'source_revision','source_files','result_sha256','checkpoint','source_run','original_files','artifacts'}
    extra = {'native_request_sha256','native_response_sha256'} if proof.get('inference_attempts') == 1 else set()
    require(set(proof) == base | extra, 'invalid automatic receipt schema')
    checkpoint = proof['checkpoint']
    require(isinstance(checkpoint,dict) and set(checkpoint) == {'identity','files'}
            and checkpoint['identity'] == native.envelope(req) and isinstance(checkpoint['files'],dict)
            and {'request.json','brief.md','triaged.jsonl','synthesis-dispositions.json'} <= set(checkpoint['files'])
            and all(re.fullmatch('[0-9a-f]{64}',str(v)) for v in checkpoint['files'].values())
            and checkpoint['files']['request.json'] == sha(files['request.json']), 'automatic checkpoint binding mismatch')
    native.validate_extra_receipt({**proof,'result':result},req,checkpoint)
    require(proof['status'] == 'complete' and artifacts is not None and proof['artifacts'] == artifacts
            and proof['source_run'] == {k:source[k] for k in ('id','run_attempt','head_sha','path')}
            and proof['original_files'] == {n:sha(b) for n,b in sorted(files.items())}
            and all(re.fullmatch('[0-9a-f]{64}',str(proof[k])) for k in extra), 'automatic original evidence mismatch')
    expected = automatic_provenance({k:v for k,v in proof.items() if k not in
        {'checkpoint','source_run','original_files','artifacts'}} | {'result':result},req,source,files,artifacts,checkpoint)
    require(p == expected, 'automatic receipt/result provenance mismatch')


def verify_automatic_source(provenance, root, actual):
    if provenance['kind'] != 'automatic_checkpoint_recovery': return
    revision = provenance['source_revision']
    # Reviewed worker bytes must be in the publication checkout's actual history.
    git(root,'merge-base','--is-ancestor',revision,actual['head_sha'])
    for name, expected in provenance['source_files'].items():
        require(sha(git(root,'show',revision + ':' + name)) == expected, 'automatic source code digest mismatch')


def verify_publication(gh, checked, package, manifest):
    """Rebuild the immutable publication with its owners, then verify real commit bytes."""
    req=checked['request'];actual=checked['recovery_run'];day=req['report_date'];base='intel/'+day
    require(actual.get('status')=='completed' and actual.get('conclusion')=='success', 'publication is not terminal success')
    validate_identity({**actual,'status':'in_progress'},recovery=True)
    workspace=package.get('destinations',{}).get('slack',{}).get('workspace_id')
    require(isinstance(workspace,str) and bool(workspace), 'publication workspace identity missing')
    # Use the real publication-time registry, not today's mutable registry or a
    # caller-supplied manifest digest. Nothing here writes canonical/live files.
    registry=json.loads(gh.recovery_file(actual['head_sha'],'intel/event_registry.json'))
    update_ledger.validate_durable_registry(registry)
    with tempfile.TemporaryDirectory(prefix='publication-readback-') as temporary:
        root=Path(temporary);out=root/base;out.mkdir(parents=True)
        for name in ('generation-attempt.json','failure-status.json'):
            (out/name).write_bytes(checked['files'][name])
            require(gh.recovery_file('main',base+'/'+name)==checked['files'][name], 'root original evidence changed')
        (root/'intel/event_registry.json').write_text(native.encoded(registry))
        materialize(checked,root,workspace)
        expected_package=json.loads((out/'delivery.json').read_text())
        expected_manifest=json.loads((out/'recovery/manifest.json').read_text())
    expected_manifest['verifier_sha256']=sha(gh.recovery_file(actual['head_sha'],'intel/daily_saved_output_recovery.py'))
    require(native.encoded(manifest)==native.encoded(expected_manifest), 'complete immutable manifest mismatch')
    require(set(package)==set(expected_package)|{'producer_receipt'}, 'incomplete or extended publication package')
    mutable={'destinations','status','producer_receipt'}
    require(native.encoded({k:v for k,v in package.items() if k not in mutable}) ==
            native.encoded({k:v for k,v in expected_package.items() if k not in mutable}), 'immutable package identity mismatch')
    require(set(package['destinations'])==set(expected_package['destinations'])
            and all(package['destinations']['slack'].get(k)==expected_package['destinations']['slack'][k]
                for k in ('workspace_id','channel_id','client_msg_id')), 'immutable destination identity mismatch')
    delivery.validate_industry_pulse_delivery(package,package['canonical_body'])
    refreshed=json.loads(native.encoded(package));delivery._refresh_status(refreshed)
    require(refreshed['status']==package['status'], 'publication delivery status mismatch')
    committed_package=delivery.validate_repository_receipt(package,base+'/delivery.json',gh.recovery_file)
    require(native.encoded(committed_package)==native.encoded(expected_package), 'artifact commit package mismatch')
    commit=package['producer_receipt']['repository_commit'];metadata=gh.recovery_commit(commit)
    parents=metadata.get('parents')
    require(metadata.get('sha')==commit and isinstance(parents,list) and len(parents)==1
            and parents[0].get('sha')==actual['head_sha'],
            'producer commit does not descend directly from publication revision')
    require(native.encoded(json.loads(gh.recovery_file(commit,base+'/recovery/manifest.json')))==native.encoded(expected_manifest),
            'artifact commit manifest mismatch')
    for name,expected in expected_manifest['materialized_files'].items():
        require(sha(gh.recovery_file(commit,name))==expected and sha(gh.recovery_file('main',name))==expected,
                'publication immutable evidence readback mismatch')
    from intel.local_scheduler import recovery_package_binding
    return dict(source_run_id=req['run_id'],publication_run_id=str(actual['id']),
                manifest_sha256=native.digest(manifest),package_identity_sha256=recovery_package_binding(package))


def automatic_recovery(gh, state, run_id, day, *, complete=None):
    """Existing owner: authenticate -> one checkpoint recovery -> one publication dispatch/readback."""
    complete = native.hermes_completion if complete is None else complete
    require(re.fullmatch('[1-9][0-9]*',str(run_id)) is not None, 'invalid recovery run id')
    gh.recovery_contract(native.recovery_code_identity())
    source = gh.get_run(run_id); validate_identity(source)
    request_files, request_artifact = download_artifact(gh, source,
        f"pulse-request-{source['id']}-{source['run_attempt']}", {'request.json'})
    files, intel_artifact = download_artifact(gh, source, 'intel-' + day, REQUIRED)
    marker = json.loads(files['generation-attempt.json'])
    req = validate_original(marker.get('request_id'),source,files,request_files['request.json'])
    require(req['report_date'] == day, 'recovery report date mismatch')
    state = Path(state); work = state/'runs'/f"{req['run_id']}-{req['request_hash']}"
    require(not work.is_symlink() and (work/'request.json').read_bytes() == request_files['request.json'],
            'authenticated request differs from local checkpoint')
    artifacts = [request_artifact,intel_artifact]
    # Reconcile the publication owner before inference too: never race an already
    # running publication or treat an unowned remote run as fresh permission.
    title = 'Daily saved-output recovery ' + automatic_receipt_id(req)
    runs = gh.recovery_runs()
    matches = [r for r in runs if r.get('display_title') == title]
    require(len(matches) <= 1, 'ambiguous duplicate recovery publication runs')
    existing_receipt = state/'recoveries'/(req['run_id'] + '.json')
    if matches: require(existing_receipt.is_file(), 'unowned publication run; reconcile before inference')
    if any(r.get('status') != 'completed' and r.get('display_title') != title for r in runs):
        return dict(stage='recovery_publication_wait')
    if not existing_receipt.exists():
        require(not gh.pending(), 'another original inference owner is active')
    result = native.recover_checkpoint(req,source,state,complete,extra=True)
    with native.recovery_lock(state,req['run_id']) as receipt:
        require(not receipt.is_symlink(), 'recovery receipt symlink forbidden')
        record = json.loads(receipt.read_text()); checkpoint = json.loads((work/'checkpoint.json').read_text())
        native.validate_extra_receipt(record,req,checkpoint)
        provenance = automatic_provenance(record,req,source,files,artifacts,checkpoint)
        payload = dict(result=native.encode_dispatch(result),request_id=marker['request_id'],
                       result_sha256=native.digest(result),provenance=provenance)
        wire = native.encoded(payload); decode_input(wire)
        validate_automatic_provenance(provenance,req,result,source,files,artifacts)
        title = 'Daily saved-output recovery ' + provenance['receipt_id']
        runs = gh.recovery_runs()
        matches = [r for r in runs if r.get('display_title') == title]
        require(len(matches) <= 1, 'ambiguous duplicate recovery publication runs')
        submission = record.get('publication')
        if submission is not None:
            require(isinstance(submission,dict) and submission.get('payload_sha256') == sha(wire.encode())
                    and submission.get('outcome') in {'reserved','submitted','published','failed'},
                    'invalid or changed publication reservation')
        if matches:
            observed = gh.get_run(matches[0]['id'])
            require(observed.get('path') == WORKFLOW and observed.get('head_branch') == 'main'
                    and observed.get('event') == 'workflow_dispatch' and observed.get('display_title') == title
                    and observed.get('repository',{}).get('full_name') == native.REPO,
                    'publication readback identity mismatch')
            require(submission is not None, 'unowned publication run; reconcile before dispatch')
            if observed['status'] != 'completed': return dict(stage='recovery_publication_wait',run_id=str(observed['id']))
            if observed.get('conclusion') != 'success':
                native.atomic_json(receipt,{**record,'publication':{**submission,'outcome':'failed','run_id':str(observed['id'])}})
                return dict(stage='human_recovery',reason='saved-output publication failed; inference allowance remains consumed')
            package, manifest = gh.recovery_publication(day)
            # Reproduce the exact wire-decoded representation materialized by Actions;
            # JSONL evidence locks depend on serialization order, not just JSON equality.
            checked=dict(request=req,result=native.decode_dispatch(payload['result']),source_run=source,recovery_run=observed,
                         files=files,provenance=provenance,artifacts=artifacts)
            binding=verify_publication(gh,checked,package,manifest)
            native.atomic_json(receipt,{**record,'publication':{**submission,'outcome':'published',
                'run_id':str(observed['id']),'identity':binding}})
            return dict(stage='recovery_published',run_id=str(observed['id']),publication_identity=binding)
        if submission is not None:
            return dict(stage='recovery_publication_unknown' if submission['outcome'] == 'reserved'
                        else 'recovery_publication_wait')  # NEVER repeat a lost/accepted POST.
        # Fsync publication intent in SAME recovery receipt before authenticated dispatch.
        submission = dict(payload_sha256=sha(wire.encode()),outcome='reserved')
        native.atomic_json(receipt,{**record,'publication':submission})
        gh.dispatch_recovery(wire)
        native.atomic_json(receipt,{**record,'publication':{**submission,'outcome':'submitted'}})
        return dict(stage='recovery_publication_wait')


def identity(checked):
    req=checked['request']; files=checked['files']; result=checked['result']
    return dict(verifier_contract='daily-saved-output-v1',request_hash=req['request_hash'],
                historical_schema=req['schema_version'],source_run={k:checked['source_run'][k] for k in ('id','run_attempt','head_sha','path')},
                original_files={n:sha(b) for n,b in sorted(files.items())},
                raw_sha256=native.digest(req['raw']),ledger_sha256=native.digest(req['ledger']),registry_sha256=native.digest(req['registry']),
                result_sha256=native.digest(result),brief_sha256=sha(result['output']['brief'].encode()),
                topics_sha256=native.digest(result['output']['topics']),provenance=checked['provenance'],
                artifacts=checked.get('artifacts',[]))


def materialize(checked, root, workspace):
    root=Path(root); req=checked['request']; day=req['report_date']; out=root/'intel'/day
    files=checked['files']; result=checked['result']; key=identity(checked)
    # Check current root history before staging or replacing any canonical bytes.
    for name in ('generation-attempt.json','failure-status.json'):
        require((out/name).is_file() and (out/name).read_bytes() == files[name], 'root historical evidence conflict')
    manifest_file=out/'recovery/manifest.json'; package_file=out/'delivery.json'
    if manifest_file.exists() or package_file.exists():
        require(manifest_file.is_file() and package_file.is_file(), 'incomplete existing recovery/package conflict')
        manifest=json.loads(manifest_file.read_text()); package=json.loads(package_file.read_text())
        require(all(manifest.get(k) == v for k,v in key.items()), 'immutable recovery manifest conflict')
        require(sha((out/'brief.md').read_bytes()) == key['brief_sha256']
                and package.get('canonical_body') == delivery.canonical_body(result['output']['brief'])
                and package.get('workflow_run_id') == str(manifest['publication_run']['id'])
                and package.get('destinations',{}).get('slack',{}).get('workspace_id') == workspace,
                'immutable recovery package conflict')
        # Existing owner checks the entire immutable package identity, preserving receipts.
        start,end=pipeline.pacific_report_interval(date.fromisoformat(day))
        delivery.create_package(out/'brief.md',package_file,brief_date=day,cadence='weekday_daily',workspace_id=workspace,
            workflow_run_id=str(manifest['publication_run']['id']),interval={'start':start.isoformat(),'end':end.isoformat()})
        with tempfile.TemporaryDirectory(prefix='daily-recovery-check-') as tmp:
            stage=Path(tmp); native.accept_result(req,result,stage)
            expected_locks={f'intel/{day}/{p.name}':sha(p.read_bytes()) for p in stage.iterdir()}
        expected_locks[f'intel/{day}/raw.jsonl']=sha(files['raw.jsonl'])
        expected_locks.update({f"intel/{day}/recovery/original-{req['run_id']}/{name}":sha(body) for name,body in files.items()})
        require(manifest.get('materialized_files') == expected_locks, 'immutable materialized evidence locks conflict')
        for name,expected in expected_locks.items():
            require((root/name).is_file() and sha((root/name).read_bytes()) == expected, 'immutable materialized evidence conflict')
        return 'replay'
    require(bool(workspace), 'workspace identity required')
    current_registry=root/'intel/event_registry.json'
    registry=json.loads(current_registry.read_text()) if current_registry.exists() else req['registry']
    update_ledger.validate_durable_registry(registry)
    durable=update_ledger.merge_durable_registry(registry,result['output']['topics'],day)
    ledger=update_ledger.derive_recent_ledger(durable,day)
    with tempfile.TemporaryDirectory(prefix='daily-recovery-') as tmp:
        stage=Path(tmp); native.accept_result(req,result,stage)
        (stage/'raw.jsonl').write_bytes(files['raw.jsonl'])
        (stage/'ledger.json').write_text(native.encoded(ledger)+'\n')
        start,end=pipeline.pacific_report_interval(date.fromisoformat(day))
        package=delivery.create_package(stage/'brief.md',stage/'delivery.json',brief_date=day,cadence='weekday_daily',
            workspace_id=workspace,workflow_run_id=str(checked['recovery_run']['id']),
            interval={'start':start.isoformat(),'end':end.isoformat()})
        package['source_repository_path']=f'intel/{day}/brief.md'
        (stage/'delivery.json').write_text(native.encoded(package)+'\n')
        for name,body in files.items():
            archived=stage/'recovery'/f"original-{req['run_id']}"/name
            archived.parent.mkdir(parents=True,exist_ok=True);archived.write_bytes(body)
        generated={f'intel/{day}/{p.relative_to(stage)}':p.read_bytes() for p in stage.rglob('*') if p.is_file()}
        # Mutable ledger and delivery receipts are deliberately not replay hash locks.
        locked={name:sha(body) for name,body in generated.items() if not name.endswith(('/delivery.json','/ledger.json'))}
        manifest={**key, 'publication_run':{k:checked['recovery_run'][k] for k in ('id','run_attempt','head_sha','path')},
                  'verifier_sha256':sha(Path(__file__).read_bytes()),'publication_registry_sha256':native.digest(registry),
                  'provenance_authority':('authenticated native checkpoint automation; local subscription receipt hashes, '
                      'original Actions artifacts and pinned source revision verified; no human attestation'
                      if checked['provenance']['kind'] == 'automatic_checkpoint_recovery' else
                      'operator-attested local receipt; not an original successful generation or diagnostic Actions run'),
                  'materialized_files':locked}
        generated[f'intel/{day}/recovery/manifest.json']=(native.encoded(manifest)+'\n').encode()
        for name,body in generated.items():
            target=root/name
            require(not target.exists() or target.read_bytes() == body, 'existing canonical output conflict')
        # All input/output validation and conflicts resolved before canonical writes.
        for name,body in generated.items():
            target=root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(body)
        current_registry.parent.mkdir(parents=True,exist_ok=True)
        current_registry.write_text(native.encoded(durable)+'\n')
    return 'created'


def git(root, *args):
    p=subprocess.run(['git','-C',str(root),*args],capture_output=True,check=False)
    if p.returncode:raise RuntimeError('recovery git operation failed: '+args[0])
    return p.stdout


def remote_readback(root, paths):
    git(root,'fetch','origin','main')
    for name in paths:
        require(git(root,'show',f'origin/main:{name}') == (root/name).read_bytes(), 'remote publication readback mismatch')


def publish(checked, root, workspace):
    root=Path(root);day=checked['request']['report_date'];base=f'intel/{day}'
    require(not git(root,'status','--porcelain').strip(), 'publication requires clean checkout')
    mode=materialize(checked,root,workspace)
    manifest=json.loads((root/base/'recovery/manifest.json').read_text())
    package_path=root/base/'delivery.json'
    package=json.loads(package_path.read_text())
    paths=sorted(set(manifest['materialized_files']) | {base+'/delivery.json',base+'/ledger.json',base+'/recovery/manifest.json','intel/event_registry.json'})
    git(root,'config','user.name','asa-intel-bot');git(root,'config','user.email','asa-intel-bot@users.noreply.github.com')
    if mode == 'created':
        git(root,'add','--',*paths)
        git(root,'commit','-m',f'intel: recover saved daily output {day}')
        commit=git(root,'rev-parse','HEAD').decode().strip()
        git(root,'push','origin','HEAD:main');remote_readback(root,paths)
    elif package.get('producer_receipt'):
        # Never bind an existing producer receipt to this newer recovery execution.
        commit=package['producer_receipt']['repository_commit']
        remote_readback(root,[base+'/delivery.json',base+'/brief.md',base+'/recovery/manifest.json'])
    else:
        # Artifact commit succeeded but receipt commit may have failed: use the actual
        # package-creating commit, not a later arbitrary HEAD or this recovery run.
        commit=git(root,'log','--diff-filter=A','--format=%H','--',base+'/delivery.json').decode().strip()
        require(bool(re.fullmatch('[0-9a-f]{40}',commit)), 'cannot resolve unique original artifact commit')
        remote_readback(root,[base+'/delivery.json',base+'/brief.md',base+'/recovery/manifest.json'])
    delivery.mark_repository(package_path,commit,repo_root=root)
    if git(root,'diff','--',base+'/delivery.json').strip():
        git(root,'add','--',base+'/delivery.json')
        git(root,'commit','-m',f'intel: recovered daily repository receipt {day}')
        git(root,'push','origin','HEAD:main')
    remote_readback(root,[base+'/delivery.json',base+'/brief.md',base+'/recovery/manifest.json'])


def main():
    payload=decode_input(os.environ['PULSE_RECOVERY'])
    result=native.decode_dispatch(payload['result']); gh=native.GitHub()
    source=gh.get_run(result['run_id']);actual=gh.get_run(os.environ['GITHUB_RUN_ID'])
    validate_identity(source);validate_identity(actual,recovery=True)
    require(str(actual['id']) == os.environ['GITHUB_RUN_ID']
            and str(actual['run_attempt']) == os.environ['GITHUB_RUN_ATTEMPT']
            and actual['head_sha'] == os.environ['GITHUB_SHA']
            and os.environ.get('GITHUB_REPOSITORY') == native.REPO, 'recovery environment identity mismatch')
    request_files,request_artifact=download_artifact(gh,source,f"pulse-request-{source['id']}-{source['run_attempt']}",{'request.json'})
    files,intel_artifact=download_artifact(gh,source,f"intel-{result['report_date']}",REQUIRED)
    checked=validate_saved(payload,source,actual,files,request_files['request.json'],
                           artifacts=[request_artifact,intel_artifact])
    checked['artifacts']=[request_artifact,intel_artifact]
    root=Path.cwd()
    require(git(root,'rev-parse','HEAD').decode().strip() == actual['head_sha'], 'checkout does not match approved recovery revision')
    verify_automatic_source(checked['provenance'],root,actual)
    publish(checked,root,os.environ['SLACK_TEAM_ID'])


if __name__ == '__main__':
    main()
