"""One additional recovery, all external seams provider-free and authenticated fixtures."""
import copy
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from intel import local_model_worker as native, daily_saved_output_recovery as publication
from test_local_model_worker import request, run
from test_pulse_reliability import completion, TOPICS


def terminal():
    return {**run(), 'status':'completed', 'conclusion':'failure',
            'display_title':'Industry News Pulse original-dispatch'}


@pytest.fixture
def failed(tmp_path, monkeypatch):
    req = request(); calls = []
    native.process(req, run(), tmp_path, lambda r,w:native.execute_request(r,w,completion(calls)))
    work = tmp_path/'runs'/f"123-{req['request_hash']}"
    snapshot = {p:p.read_bytes() for p in work.rglob('*') if p.is_file()}
    snapshot[tmp_path/'claims/123.json'] = (tmp_path/'claims/123.json').read_bytes()
    monkeypatch.setattr(native.time, 'time', lambda:req['deadline_unix'] + 1)
    monkeypatch.setattr(native, 'recovery_code_identity', lambda:dict(source_revision='a'*40,
        source_files={n:'b'*64 for n in native.RECOVERY_SOURCE_FILES}), raising=False)
    return req, tmp_path, snapshot


def extra(failed, complete):
    req, state, _ = failed
    return native.recover_checkpoint(req, terminal(), state, complete, extra=True)


def test_expired_exhausted_original_gets_exactly_one_reserved_subscription_call(failed):
    req,state,before = failed; calls = []
    def complete(**kw):
        receipt = json.loads((state/'recoveries/123.json').read_text())
        assert receipt['status'] == 'dispatching' and receipt['inference_attempts'] == 1
        assert receipt['recovery_deadline_unix'] > req['deadline_unix']
        assert receipt['original_deadline_unix'] == req['deadline_unix']
        assert kw['deadline'] == receipt['recovery_deadline_unix']
        assert 'ALLOWED MATERIAL EVIDENCE JSON:' in kw['messages'][0]['content']
        calls.append(kw); return TOPICS
    result = extra(failed, complete)
    assert result['status'] == 'succeeded' and len(calls) == 1
    assert extra(failed, lambda **_:pytest.fail('duplicate inference')) == result
    assert {p:p.read_bytes() for p in before} == before


@pytest.mark.parametrize('outcome', ['invalid','timeout','crash'])
def test_failed_or_unknown_extra_is_consumed_across_restart(failed, outcome):
    calls = []
    def complete(**kw):
        calls.append(kw)
        if outcome == 'timeout': raise TimeoutError('private')
        if outcome == 'crash': raise KeyboardInterrupt()
        return '[]'
    with pytest.raises((ValueError,TimeoutError,KeyboardInterrupt)): extra(failed,complete)
    with pytest.raises(ValueError): extra(failed,lambda **_:pytest.fail('replay'))
    assert len(calls) == 1


def test_completed_response_after_crash_reconciles_without_replay(failed, monkeypatch):
    original = native.validate_daily_topics
    def crash(topics,brief):
        if topics == json.loads(TOPICS): raise KeyboardInterrupt()
        return original(topics,brief)
    monkeypatch.setattr(native,'validate_daily_topics',crash)
    with pytest.raises(KeyboardInterrupt): extra(failed,lambda **_:TOPICS)
    monkeypatch.setattr(native,'validate_daily_topics',original)
    req,_,_ = failed
    monkeypatch.setattr(native.time,'time',lambda:req['deadline_unix'] + 10000)
    assert extra(failed,lambda **_:pytest.fail('completed unknown must reconcile'))['status'] == 'succeeded'


def test_concurrent_extra_does_not_infer_twice(failed):
    entered,release = Event(),Event(); calls=[]
    def complete(**kw):
        calls.append(kw); entered.set(); assert release.wait(5); return TOPICS
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(extra,failed,complete)
        try:
            assert entered.wait(5)
            with pytest.raises(ValueError): extra(failed,lambda **_:pytest.fail('concurrent'))
        finally: release.set()
        assert future.result(timeout=5)['status'] == 'succeeded'
    assert len(calls) == 1


@pytest.mark.parametrize('damage',['corrupt','legacy_unknown','wrong_hash','symlink'])
def test_existing_ambiguous_or_corrupt_receipt_is_not_permission(failed,damage):
    req,state,_ = failed; root=state/'recoveries';root.mkdir()
    receipt=root/'123.json'
    if damage == 'corrupt':receipt.write_text('{')
    elif damage == 'symlink':receipt.symlink_to(state/'claims/123.json')
    else:receipt.write_text(json.dumps(dict(status='unknown',request_hash='f'*64 if damage=='wrong_hash' else req['request_hash'])))
    with pytest.raises(ValueError):extra(failed,lambda **_:pytest.fail('bad receipt'))


def test_changed_checkpoint_during_extra_cannot_publish(failed):
    req,state,_=failed
    def complete(**kw):
        (state/'runs'/f"123-{req['request_hash']}"/'brief.md').write_text('changed')
        return TOPICS
    with pytest.raises(ValueError):extra(failed,complete)
    receipt=json.loads((state/'recoveries/123.json').read_text())
    assert receipt['status'] != 'complete'


class AuthenticatedGH:
    """API fixture serves real ZIP digests and original request/checkpoint shapes."""
    def __init__(self, failed):
        from test_daily_saved_output_recovery import archive
        req,state,_ = failed
        self.req,self.state = req,state
        work=state/'runs'/f"123-{req['request_hash']}"
        claim=json.loads((state/'claims/123.json').read_text())
        self.files={'request.json':(work/'request.json').read_bytes(),
            'raw.jsonl':(''.join(json.dumps(row)+'\n' for row in req['raw'])).encode(),
            'generation-attempt.json':json.dumps(dict(brief_date=req['report_date'],workflow_run_id='123',request_id='original-dispatch')).encode(),
            'failure-status.json':json.dumps(claim['result']['failure']).encode()}
        self.blobs={1:archive({'request.json':self.files['request.json']}),2:archive(self.files)}
        self.artifacts=[dict(id=n,name=f'pulse-request-123-1' if n==1 else 'intel-'+req['report_date'],
            digest='sha256:'+publication.sha(blob),expired=False,size_in_bytes=len(blob),
            workflow_run=dict(id=123,head_sha=req['head_sha'],head_branch='main')) for n,blob in self.blobs.items()]
        self.dispatched=[];self.run_rows=[];self.outcome=None;self.payload=None;self.bad_readback=False
        # A real disposable publication tree, not a skeletal status-string oracle.
        import os
        from pathlib import Path
        self.repo=state/'publication-fixture';self.repo.mkdir()
        self.git_env=dict(os.environ,HOME=str(self.repo),GIT_AUTHOR_NAME='Fixture',GIT_AUTHOR_EMAIL='fixture@example.invalid',
            GIT_COMMITTER_NAME='Fixture',GIT_COMMITTER_EMAIL='fixture@example.invalid',GIT_CONFIG_NOSYSTEM='1')
        out=self.repo/'intel'/req['report_date'];out.mkdir(parents=True)
        for name in ('generation-attempt.json','failure-status.json'):(out/name).write_bytes(self.files[name])
        (self.repo/'intel/event_registry.json').write_text(json.dumps(req['registry']))
        (self.repo/'intel/daily_saved_output_recovery.py').write_bytes(Path(publication.__file__).read_bytes())
        self.git('init','-q');self.git('add','.');self.git('commit','-qm','fixture original source')
        self.publication_head=self.git('rev-parse','HEAD').decode().strip()
        self.artifact_commit=None
    def git(self,*args):
        import subprocess
        return subprocess.run(['git','-C',str(self.repo),*args],env=self.git_env,capture_output=True,check=True).stdout
    def pending(self):return []
    def recovery_contract(self,code): assert code == native.recovery_code_identity()
    def api(self,suffix,**kw):
        if '/artifacts?' in suffix:return dict(total_count=2,artifacts=self.artifacts)
        if suffix.endswith('/zip'):return self.blobs[int(suffix.split('/')[-2])]
        pytest.fail('unexpected endpoint '+suffix)
    def get_run(self,run_id):
        if str(run_id)=='123':return terminal()
        return {**terminal(),'id':456,'path':publication.WORKFLOW,'head_sha':self.publication_head,
            'display_title':'Daily saved-output recovery '+publication.automatic_receipt_id(self.req),
            'status':'completed' if self.outcome else 'in_progress','conclusion':self.outcome}
    def recovery_runs(self):return copy.deepcopy(self.run_rows)
    def dispatch_recovery(self,wire):
        reservation=json.loads((self.state/'recoveries/123.json').read_text())['publication']
        assert reservation['outcome']=='reserved' and reservation['payload_sha256']==publication.sha(wire.encode())
        self.payload=publication.decode_input(wire);self.dispatched.append(wire)
    def recovery_publication(self,day):
        out=self.repo/'intel'/day
        if self.artifact_commit is None:
            actual={**self.get_run(456),'status':'in_progress','conclusion':None}
            artifacts=[{k:a[k] for k in ('id','name','digest')} for a in self.artifacts]
            checked=publication.validate_saved(self.payload,terminal(),actual,self.files,self.files['request.json'],artifacts=artifacts)
            checked['artifacts']=artifacts
            publication.materialize(checked,self.repo,'TFIXTURE')
            self.git('add','.');self.git('commit','-qm','fixture canonical publication')
            self.artifact_commit=self.git('rev-parse','HEAD').decode().strip()
            publication.delivery.mark_repository(out/'delivery.json',self.artifact_commit,repo_root=self.repo)
            self.git('add','.');self.git('commit','-qm','fixture repository receipt')
        package=json.loads((out/'delivery.json').read_text())
        manifest=json.loads((out/'recovery/manifest.json').read_text())
        if self.bad_readback:manifest['request_hash']='f'*64
        return package,manifest
    def recovery_file(self,ref,path):
        return self.git('show',('HEAD' if ref=='main' else ref)+':'+path)
    def recovery_commit(self,commit):
        parents=self.git('show','-s','--format=%P',commit).decode().split()
        return dict(sha=commit,parents=[dict(sha=p) for p in parents])


def automatic(failed,gh,complete=lambda **_:TOPICS):
    req,state,_=failed
    return publication.automatic_recovery(gh,state,'123',req['report_date'],complete=complete)


def test_automatic_authenticated_handoff_and_exact_publication_readback(failed):
    gh=AuthenticatedGH(failed);calls=[]
    assert automatic(failed,gh,lambda **kw:(calls.append(kw) or TOPICS))['stage']=='recovery_publication_wait'
    assert len(gh.dispatched)==1 and len(calls)==1
    proof=gh.payload['provenance']
    assert proof['kind']=='automatic_checkpoint_recovery' and proof['receipt']['inference_attempts']==1
    assert proof['receipt']['artifacts']==[{k:a[k] for k in ('id','name','digest')} for a in gh.artifacts]
    # No returned run id yet: accepted/unknown dispatch cannot be repeated.
    assert automatic(failed,gh,lambda **_:pytest.fail('repeat'))['stage']=='recovery_publication_wait'
    gh.run_rows=[gh.get_run(456)];gh.outcome='success'
    observed=automatic(failed,gh,lambda **_:pytest.fail('repeat'))
    package,manifest=gh.recovery_publication(failed[0]['report_date'])
    from intel.local_scheduler import recovery_package_binding
    assert observed==dict(stage='recovery_published',run_id='456',publication_identity=dict(source_run_id='123',
        publication_run_id='456',manifest_sha256=native.digest(manifest),package_identity_sha256=recovery_package_binding(package)))
    assert len(gh.dispatched)==1
    record=json.loads((failed[1]/'recoveries/123.json').read_text())
    assert record['publication']['outcome']=='published'
    # The workflow validates that same automatic data, no human attestation.
    actual={**gh.get_run(456),'status':'in_progress','conclusion':None}
    checked=publication.validate_saved(gh.payload,terminal(),actual,gh.files,gh.files['request.json'],artifacts=proof['receipt']['artifacts'])
    assert checked['result']==record['result']


@pytest.mark.parametrize('damage',['artifact','request','marker','contract'])
def test_automatic_preflight_failure_does_not_infer_or_reserve(failed,damage):
    gh=AuthenticatedGH(failed)
    if damage=='artifact':gh.artifacts[0]['digest']='sha256:'+'f'*64
    if damage=='request':gh.files['request.json']=b'{}';gh.blobs[2]=__import__('test_daily_saved_output_recovery').archive(gh.files);gh.artifacts[1]['digest']='sha256:'+publication.sha(gh.blobs[2])
    if damage=='marker':gh.get_run=lambda _: {**terminal(),'display_title':'Industry News Pulse different'}
    if damage=='contract':gh.recovery_contract=lambda _:(_ for _ in ()).throw(ValueError('uninstalled contract'))
    with pytest.raises(ValueError):automatic(failed,gh,lambda **_:pytest.fail('preflight'))
    assert not (failed[1]/'recoveries/123.json').exists() and not gh.dispatched


def test_ambiguous_publication_dispatch_stays_reserved_and_reconciles(failed):
    gh=AuthenticatedGH(failed)
    original=gh.dispatch_recovery
    def lost(wire):original(wire);raise TimeoutError('lost POST response')
    gh.dispatch_recovery=lost
    with pytest.raises(TimeoutError):automatic(failed,gh)
    assert automatic(failed,gh,lambda **_:pytest.fail('repeat'))['stage']=='recovery_publication_unknown'
    gh.run_rows=[gh.get_run(456)];gh.outcome='success'
    assert automatic(failed,gh,lambda **_:pytest.fail('repeat'))['stage']=='recovery_published'
    assert len(gh.dispatched)==1


@pytest.mark.parametrize('damage',['failed_run','duplicate_runs','readback','unowned'])
def test_publication_failure_boundary_never_infers_or_dispatches_again(failed,damage):
    gh=AuthenticatedGH(failed);automatic(failed,gh)
    gh.run_rows=[gh.get_run(456)];gh.outcome='success'
    if damage=='failed_run':gh.outcome='failure'
    if damage=='duplicate_runs':gh.run_rows*=2
    if damage=='readback':gh.bad_readback=True
    if damage=='unowned':
        receipt=failed[1]/'recoveries/123.json';record=json.loads(receipt.read_text());record.pop('publication');native.atomic_json(receipt,record)
    if damage=='failed_run':assert automatic(failed,gh)['stage']=='human_recovery'
    else:
        with pytest.raises(ValueError):automatic(failed,gh)
    assert len(gh.dispatched)==1
