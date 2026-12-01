"""Manual daily saved-output admission and publication; no inference or delivery sends."""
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


def validate_saved(payload, source, actual, files, request_bytes):
    payload = decode_input(native.encoded(payload))
    validate_identity(source); validate_identity(actual, recovery=True)
    require(actual['id'] != source['id'], 'recovery cannot impersonate original run')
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
    require(isinstance(payload['request_id'],str) and re.fullmatch('[A-Za-z0-9_-]{1,160}',payload['request_id'])
            and marker == dict(brief_date=req['report_date'],workflow_run_id=req['run_id'],request_id=payload['request_id'])
            and source.get('display_title') == 'Industry News Pulse ' + payload['request_id'], 'original dispatch marker mismatch')
    require(failure_status.valid_receipt(json.loads(files['failure-status.json']), req['report_date'], req['run_id']), 'original failure receipt mismatch')
    if 'result.json' in files:
        original_result = json.loads(files['result.json'])
        require(original_result.get('status') == 'failed', 'unexpected original saved result')
        native.validate_result(req,original_result)
    result = native.decode_dispatch(payload['result'])
    require(all(type(result[k]) is type(v) and result[k] == v for k,v in native.envelope(req).items()),
            'saved historical envelope type/value mismatch')
    require(result.get('status') == 'succeeded' and payload['result_sha256'] == native.digest(result), 'saved result is not complete succeeded evidence')
    # Deliberately no live validate_request: historical schema/deadline remain unchanged.
    native.validate_result(req, result)
    p = payload['provenance']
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
                  'provenance_authority':'operator-attested local receipt; not an original successful generation or diagnostic Actions run',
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
    checked=validate_saved(payload,source,actual,files,request_files['request.json'])
    checked['artifacts']=[request_artifact,intel_artifact]
    root=Path.cwd()
    require(git(root,'rev-parse','HEAD').decode().strip() == actual['head_sha'], 'checkout does not match approved recovery revision')
    publish(checked,root,os.environ['SLACK_TEAM_ID'])


if __name__ == '__main__':
    main()
