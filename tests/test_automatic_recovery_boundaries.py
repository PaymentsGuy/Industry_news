"""Hard failure boundaries around the cohesive automatic recovery path."""
import copy
import json
import os

import pytest
from intel import local_model_worker as native, daily_saved_output_recovery as publication
from test_automatic_checkpoint_recovery import failed, extra, automatic, AuthenticatedGH, terminal
from test_pulse_reliability import TOPICS


def test_subscription_dispatch_rechecks_deadline_after_runtime_bootstrap(tmp_path,monkeypatch):
    from types import SimpleNamespace
    home=tmp_path/'subscription-home';home.mkdir();(home/'config.yaml').write_text('# inert fixture')
    clock=[1];calls=[]
    monkeypatch.setattr(native.time,'time',lambda:clock[0])
    def run(argv,**kw):
        calls.append(argv)
        assert len(calls)==1, 'expired extra must not reach the subscription adapter'
        clock[0]=100
        terminal="runpy.run_module('runpy', run_name='__main__', alter_sys=True)"
        return SimpleNamespace(returncode=0,stdout=json.dumps(['python','-I','-c',terminal]))
    monkeypatch.setattr(native.subprocess,'run',run)
    with pytest.raises(TimeoutError):
        native.hermes_completion(model=native.MODELS['synthesize'],messages=[],home=home,deadline=50)
    assert len(calls)==1


def test_extra_receipt_and_ancestor_directories_are_fsynced_before_dispatch(failed,monkeypatch):
    synced=[];real=native.os.fsync
    def fsync(fd):
        stat=os.fstat(fd);synced.append((stat.st_dev,stat.st_ino));real(fd)
    monkeypatch.setattr(native.os,'fsync',fsync)
    def complete(**kw):
        for path in (failed[1]/'recoveries/123.json',failed[1]/'recoveries',failed[1]):
            stat=path.stat();assert (stat.st_dev,stat.st_ino) in synced
        return TOPICS
    assert extra(failed,complete)['status']=='succeeded'


@pytest.mark.parametrize('damage',['orphan_request','orphan_response','completed_request','completed_response','count','deadline','result'])
def test_corrupt_native_evidence_or_allowance_never_authorizes_more_inference(failed,damage):
    state=failed[1];root=state/'recoveries'
    if damage.startswith('orphan'):
        root.mkdir();(root/('123-extra-'+('request' if damage.endswith('request') else 'response')+'.json')).write_text('{}')
    else:
        extra(failed,lambda **_:TOPICS)
        if damage.startswith('completed'):
            (root/('123-extra-'+('request' if damage.endswith('request') else 'response')+'.json')).write_text('{}')
        else:
            receipt=root/'123.json';record=json.loads(receipt.read_text())
            if damage=='count':record['inference_attempts']=2
            if damage=='deadline':record['recovery_deadline_unix']+=1
            if damage=='result':record['result_sha256']='f'*64
            native.atomic_json(receipt,record)
    with pytest.raises(ValueError):extra(failed,lambda **_:pytest.fail('corrupt state replay'))


def test_separate_deadline_can_expire_during_admission_without_changing_original(failed,monkeypatch):
    req,state,before=failed;original=native.recovery_code_identity
    def delayed():
        identity=original();monkeypatch.setattr(native.time,'time',lambda:req['deadline_unix']+10000);return identity
    monkeypatch.setattr(native,'recovery_code_identity',delayed)
    with pytest.raises(TimeoutError):extra(failed,lambda **_:pytest.fail('expired recovery'))
    with pytest.raises(ValueError):extra(failed,lambda **_:pytest.fail('expired reservation replay'))
    assert {p:p.read_bytes() for p in before}==before


def test_checkpoint_rechecked_immediately_before_dispatch(failed,monkeypatch):
    req,state,_=failed;original=native.recovery_code_identity
    def staged_change():
        identity=original();(state/'runs'/f"123-{req['request_hash']}"/'brief.md').write_text('changed after staging');return identity
    monkeypatch.setattr(native,'recovery_code_identity',staged_change)
    with pytest.raises(ValueError,match='checkpoint changed'):
        extra(failed,lambda **_:pytest.fail('changed staged checkpoint'))


@pytest.mark.parametrize('other',['active_original','unowned_recovery','duplicate_recovery','other_active_publication'])
def test_competing_owners_are_reconciled_before_inference(failed,other):
    gh=AuthenticatedGH(failed)
    if other=='active_original':gh.pending=lambda:[terminal()]
    elif other=='unowned_recovery':gh.run_rows=[gh.get_run(456)]
    elif other=='duplicate_recovery':gh.run_rows=[gh.get_run(456),gh.get_run(456)]
    else:gh.run_rows=[{**gh.get_run(456),'display_title':'other recovery'}]
    if other=='other_active_publication':assert automatic(failed,gh,lambda **_:pytest.fail('competing owner'))['stage']=='recovery_publication_wait'
    else:
        with pytest.raises(ValueError):automatic(failed,gh,lambda **_:pytest.fail('competing owner'))
    assert not gh.dispatched and not (failed[1]/'recoveries/123.json').exists()


@pytest.mark.parametrize('field',['receipt_sha256','source_files','artifacts','checkpoint','tools','result_sha256'])
def test_automatic_provenance_rejects_tampering_before_materialization(failed,field,tmp_path):
    gh=AuthenticatedGH(failed);automatic(failed,gh)
    payload=copy.deepcopy(gh.payload);p=payload['provenance'];proof=p['receipt']
    if field=='receipt_sha256':p[field]='f'*64
    if field=='source_files':p[field][next(iter(p[field]))]='f'*64
    if field=='artifacts':proof[field][0]['id']=999
    if field=='checkpoint':proof[field]['files']['brief.md']='f'*64
    if field=='tools':proof[field]=['shell']
    if field=='result_sha256':proof[field]='f'*64
    actual={**gh.get_run(456),'status':'in_progress','conclusion':None}
    with pytest.raises(ValueError):publication.validate_saved(payload,terminal(),actual,gh.files,gh.files['request.json'],
        artifacts=[{k:a[k] for k in ('id','name','digest')} for a in gh.artifacts])
    assert not (tmp_path/'canonical').exists()


def test_real_cli_coordinator_and_materializer_are_exercised_without_provider(failed,monkeypatch,capsys,tmp_path):
    gh=AuthenticatedGH(failed);req,state,_=failed;calls=[]
    monkeypatch.setattr(native,'GitHub',lambda:gh)
    monkeypatch.setattr(native,'hermes_completion',lambda **kw:(calls.append(kw) or TOPICS))
    monkeypatch.setattr('sys.argv',['worker','recover','--state',str(state),'--run-id','123','--report-date',req['report_date']])
    native.main();assert json.loads(capsys.readouterr().out)['stage']=='recovery_publication_wait'
    native.main();assert json.loads(capsys.readouterr().out)['stage']=='recovery_publication_wait'
    assert len(calls)==1 and len(gh.dispatched)==1
    actual={**gh.get_run(456),'status':'in_progress','conclusion':None}
    artifacts=[{k:a[k] for k in ('id','name','digest')} for a in gh.artifacts]
    checked=publication.validate_saved(gh.payload,terminal(),actual,gh.files,gh.files['request.json'],artifacts=artifacts)
    root=tmp_path/'canonical';out=root/'intel'/req['report_date'];out.mkdir(parents=True)
    for name in ('generation-attempt.json','failure-status.json'):(out/name).write_bytes(gh.files[name])
    assert publication.materialize(checked,root,'TFIXTURE')=='created'
    manifest=json.loads((out/'recovery/manifest.json').read_text())
    assert 'no human attestation' in manifest['provenance_authority']
    assert manifest['provenance']==gh.payload['provenance']
    assert (out/'failure-status.json').read_bytes()==gh.files['failure-status.json']
    assert publication.materialize(checked,root,'TFIXTURE')=='replay'


def test_automatic_pinned_source_verification_checks_history_and_all_bytes(failed,monkeypatch,tmp_path):
    gh=AuthenticatedGH(failed);automatic(failed,gh);p=copy.deepcopy(gh.payload['provenance']);calls=[]
    bodies={name:('fixture '+name).encode() for name in p['source_files']}
    p['source_files']={name:publication.sha(body) for name,body in bodies.items()}
    def git(root,*args):
        calls.append(args)
        return b'' if args[0]=='merge-base' else bodies[args[1].split(':',1)[1]]
    monkeypatch.setattr(publication,'git',git)
    publication.verify_automatic_source(p,tmp_path,gh.get_run(456))
    assert calls[0]==('merge-base','--is-ancestor',p['source_revision'],gh.get_run(456)['head_sha'])
    assert len(calls)==1+len(native.RECOVERY_SOURCE_FILES)
    p['source_files'][next(iter(p['source_files']))]='f'*64
    with pytest.raises(ValueError):publication.verify_automatic_source(p,tmp_path,gh.get_run(456))


def test_recovery_run_pagination_is_complete_and_identity_bound(monkeypatch):
    gh=native.GitHub();calls=[]
    def api(suffix):
        calls.append(suffix);page=int(suffix.rsplit('=',1)[1])
        return dict(total_count=2,workflow_runs=[dict(id=page,path=publication.WORKFLOW,head_branch='main',event='workflow_dispatch')])
    monkeypatch.setattr(gh,'api',api)
    assert [r['id'] for r in gh.recovery_runs()]==[1,2] and len(calls)==2
    monkeypatch.setattr(gh,'api',lambda _:dict(total_count=2,workflow_runs=[dict(id=1,path=publication.WORKFLOW,head_branch='main',event='workflow_dispatch')]))
    with pytest.raises(ValueError):gh.recovery_runs()


def test_actual_captured_exhausted_checkpoint_admits_one_provider_free_extra(tmp_path,monkeypatch):
    import shutil
    from pathlib import Path
    selected=os.environ.get('INDUSTRY_FAILED_CHECKPOINT')
    if not selected:pytest.skip('private original checkpoint not selected')
    original=Path(selected);req=json.loads((original/'request.json').read_text())
    before={p:publication.sha(p.read_bytes()) for p in original.rglob('*') if p.is_file()}
    state=tmp_path/'private-state';work=state/'runs'/original.name
    work.parent.mkdir(parents=True);shutil.copytree(original,work)
    (state/'claims').mkdir()
    shutil.copy2(original.parents[1]/'claims'/(req['run_id']+'.json'),state/'claims'/(req['run_id']+'.json'))
    monkeypatch.setattr(native.time,'time',lambda:req['deadline_unix']+1)
    monkeypatch.setattr(native,'recovery_code_identity',lambda:dict(source_revision='a'*40,source_files={n:'b'*64 for n in native.RECOVERY_SOURCE_FILES}))
    brief=(work/'brief.md').read_text();captured=json.loads(json.loads((work/'native/0022-response.json').read_text())['text'])
    from intel.routing_contract import extract_daily_pulse_metadata
    _,signals=extract_daily_pulse_metadata(brief,'fixture')
    allowed={url for signal in signals for url in signal['evidence_links']}
    # Explicitly synthetic oracle; no rejected original response is rewritten.
    oracle=[{**topic,'source_urls':[u for u in topic['source_urls'] if u in allowed]} for topic in captured]
    native.validate_daily_topics(oracle,brief);calls=[]
    def complete(**kw):calls.append(kw);return json.dumps(oracle)
    observed={**terminal(),'id':int(req['run_id']),'head_sha':req['head_sha'],'run_attempt':req['run_attempt']}
    result=native.recover_checkpoint(req,observed,state,complete,extra=True)
    assert result['output']['topics']==oracle and len(calls)==1
    assert native.recover_checkpoint(req,observed,state,lambda **_:pytest.fail('private-capture repeat'),extra=True)==result
    record=json.loads((state/'recoveries'/(req['run_id']+'.json')).read_text())
    # Shape/aggregate transport test only: artifact metadata below is a fixture,
    # never presented as authenticated live provenance or a publishable receipt.
    files={'request.json':(work/'request.json').read_bytes(),
        'raw.jsonl':(''.join(json.dumps(r)+'\n' for r in req['raw'])).encode(),
        'generation-attempt.json':json.dumps(dict(brief_date=req['report_date'],workflow_run_id=req['run_id'],request_id='fixture')).encode(),
        'failure-status.json':json.dumps(json.loads((state/'claims'/(req['run_id']+'.json')).read_text())['result']['failure']).encode()}
    proof=publication.automatic_provenance(record,req,observed,files,
        [dict(id=999999999999999999999999999999,name=name,digest='sha256:'+'f'*64)
         for name in (f"pulse-request-{req['run_id']}-{req['run_attempt']}",'intel-'+req['report_date'])],
        json.loads((work/'checkpoint.json').read_text()))
    payload=dict(result=native.encode_dispatch(result),request_id='fixture',result_sha256=native.digest(result),provenance=proof)
    publication.decode_input(native.encoded(payload))  # Actual captured result plus full safe proof fits 60KB.
    assert {p:publication.sha(p.read_bytes()) for p in before}==before
