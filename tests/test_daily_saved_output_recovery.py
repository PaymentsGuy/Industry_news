"""Offline recovery acceptance; never calls a provider or dispatches Actions."""
import copy
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from intel import local_model_worker as native, failure_status, pipeline


def recovery():
    from intel import daily_saved_output_recovery
    return daily_saved_output_recovery


def run(recover=False):
    return dict(id=456 if recover else 123, run_attempt=1, head_sha='a'*40,
                head_branch='main', event='workflow_dispatch',
                status='in_progress' if recover else 'completed',
                conclusion=None if recover else 'failure',
                display_title='Industry News Pulse original-dispatch',
                path='.github/workflows/recover-daily-saved-output.yml' if recover else native.WORKFLOW,
                repository={'full_name':native.REPO})


@pytest.fixture
def evidence(tmp_path):
    # Real native materialization/validation with a deterministic fake completion.
    source = run(); source['status'] = 'in_progress'
    raw = [dict(id='a'*16, title='Public news', source='Publisher', source_url='https://example.org/news',
                published_date='2026-11-23T10:00:00Z', text='Public article', fetch_method='rss')]
    req = native.make_request(source, '2026-11-23', raw, [], [])
    req['schema_version'] = 1; req['deadline_unix'] = 1
    req['request_hash'] = native.digest({k:v for k,v in req.items() if k != 'request_hash'})
    rows = [dict(id='a'*16, watchlist_bucket='none', watchlist_entity=None, signal_type='other',
                 roadmap_areas=[], relevance_score=0, headline_paraphrase='Public news.',
                 why_it_matters_for_asa='No material signal.', uncertainty_flags=[],
                 duplicate_of_id=None, classification='noise', _source_item=raw[0])]
    quiet = ('# ASA Industry News Pulse — 2026-11-23\n\n## Top summary\n\nNo material change.\n\n'
             '## Material signals\n\nNo evidence-backed material signals in this interval.\n\n'
             '## Candidate disposition\n\nAll candidates were classified.\n\n## References\n')
    pipeline.write_jsonl(tmp_path/'triaged.jsonl', rows)
    (tmp_path/'ledger.json').write_text('[]'); (tmp_path/'registry.json').write_text('[]')
    pipeline.synthesize_brief(tmp_path/'triaged.jsonl',tmp_path/'brief.md',tmp_path/'ledger.json',tmp_path/'registry.json',
        completion_func=lambda **_:quiet, brief_date=__import__('datetime').date(2026,11,23))
    result = {**native.envelope(req), 'status':'succeeded','reason':None,'failure':None,
              'output':dict(triaged=[{k:v for k,v in rows[0].items() if k!='_source_item'}],
                            brief=(tmp_path/'brief.md').read_text(), topics=[],
                            dispositions=json.loads((tmp_path/'synthesis-dispositions.json').read_text()))}
    native.validate_result(req,result)
    marker = dict(brief_date=req['report_date'],workflow_run_id='123',request_id='original-dispatch')
    failure = failure_status.build_receipt(req['report_date'],'123','synthesis',[],provider='OpenAI Codex')
    files = {'request.json':json.dumps(req).encode(), 'raw.jsonl':(json.dumps(raw[0])+'\n').encode(),
             'generation-attempt.json':json.dumps(marker).encode(), 'failure-status.json':json.dumps(failure).encode()}
    provenance = dict(kind='local_native_reproduction',receipt_id='test-process-receipt',
        receipt_sha256='b'*64,source_revision='c'*40,request_hash=req['request_hash'],
        result_sha256=native.digest(result),provider='openai-codex',models=native.MODELS,
        tools=[],evidence_sha256={'native_execution':'d'*64},
        source_files={'intel/local_model_worker.py':'e'*64,'intel/codex_inference.py':'f'*64})
    payload = dict(result=native.encode_dispatch(result),request_id='original-dispatch',
                   result_sha256=native.digest(result),provenance=provenance)
    return req,result,files,payload


def admitted(evidence):
    req,result,files,payload = evidence
    return recovery().validate_saved(payload,run(),run(True),files,files['request.json'])


def test_historical_schema_one_admitted_without_mutation(evidence):
    before=copy.deepcopy(evidence)
    checked=admitted(evidence)
    assert checked['request']==evidence[0]
    assert checked['result']==evidence[1]
    assert evidence==before


@pytest.mark.parametrize('field,value', [('head_branch','other'),('path',native.RESULT_WORKFLOW),
    ('event','schedule'),('status','in_progress'),('conclusion','success'),('run_attempt',2),
    ('head_sha','b'*40),('id',999),('display_title','different')])
def test_original_identity_rejected(evidence,field,value):
    _,_,files,payload=evidence; source=run();source[field]=value
    with pytest.raises(ValueError): recovery().validate_saved(payload,source,run(True),files,files['request.json'])


@pytest.mark.parametrize('field,value',[('path',native.WORKFLOW),('id',123),('event','push'),
    ('head_branch','other'),('status','completed')])
def test_recovery_identity_rejected(evidence,field,value):
    _,_,files,payload=evidence; actual=run(True);actual[field]=value
    with pytest.raises(ValueError): recovery().validate_saved(payload,run(),actual,files,files['request.json'])


@pytest.mark.parametrize('name', ['raw.jsonl','request.json','generation-attempt.json','failure-status.json'])
def test_evidence_mismatch_rejected(evidence,name):
    _,_,files,payload=evidence;files[name]=b'{}'
    with pytest.raises(ValueError): recovery().validate_saved(payload,run(),run(True),files,json.dumps(evidence[0]).encode())


@pytest.mark.parametrize('mutation',['failed','coverage','topics','dispositions','context','hash','provenance','extra'])
def test_invalid_saved_output_rejected_before_writes(evidence,tmp_path,mutation):
    req,result,files,payload=evidence
    if mutation=='failed': result=native.failed_result(req,'execution_failed')
    if mutation=='coverage': result['output']['triaged']=[]
    if mutation=='topics': del result['output']['topics']
    if mutation=='dispositions': result['output']['dispositions']['initial_classification_counts']={}
    if mutation=='context':
        req['ledger']=[{'changed':True}];files['request.json']=json.dumps(req).encode()
    if mutation=='hash': result['request_hash']='f'*64
    if mutation=='provenance': payload['provenance']['tools']=['shell']
    if mutation=='extra': payload['provenance']['raw_log']='secret'
    payload['result']=native.encode_dispatch(result);payload['result_sha256']=native.digest(result)
    payload['provenance']['result_sha256']=native.digest(result)
    with pytest.raises(ValueError): recovery().validate_saved(payload,run(),run(True),files,files['request.json'])
    assert not (tmp_path/'published').exists()


def test_outer_dispatch_aggregate_limit(evidence):
    payload=evidence[3];payload['request_id']='x'*60000
    with pytest.raises(ValueError,match='dispatch'): recovery().decode_input(json.dumps(payload))


@pytest.mark.parametrize('field',['schema_version','run_attempt'])
def test_recovered_envelope_cannot_coerce_historical_integer_types(evidence,field):
    result=evidence[1];payload=evidence[3];result[field]=True
    payload['result']=native.encode_dispatch(result);payload['result_sha256']=native.digest(result)
    payload['provenance']['result_sha256']=native.digest(result)
    with pytest.raises(ValueError,match='envelope'):admitted(evidence)


def archive(files):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for name,body in files.items():z.writestr(name,body)
    return out.getvalue()


@pytest.mark.parametrize('mutation',['expired','duplicate','wrong_run','wrong_head','digest','unsafe','missing'])
def test_artifact_identity_and_archive_boundary(evidence,mutation):
    files=evidence[2];blob=archive(files)
    metadata=dict(id=7,name='intel-2026-11-23',expired=False,size_in_bytes=len(blob),
        digest='sha256:'+hashlib.sha256(blob).hexdigest(),workflow_run=dict(id=123,head_sha='a'*40,head_branch='main'))
    listing=dict(total_count=1,artifacts=[metadata])
    if mutation=='expired': metadata['expired']=True
    if mutation=='duplicate':listing['artifacts']*=2;listing['total_count']=2
    if mutation=='wrong_run':metadata['workflow_run']['id']=999
    if mutation=='wrong_head':metadata['workflow_run']['head_sha']='b'*40
    if mutation=='digest':metadata['digest']='sha256:'+'f'*64
    if mutation=='unsafe':blob=archive({'../request.json':b'{}'})
    if mutation=='missing':listing['artifacts']=[];listing['total_count']=0
    class GH:
        def api(self,suffix,**kw):return blob if kw.get('binary') else listing
    with pytest.raises(ValueError): recovery().download_artifact(GH(),run(),metadata['name'],set(files))


def test_materialize_preserves_failure_and_replay_destinations(evidence,tmp_path):
    m=recovery();checked=admitted(evidence);out=tmp_path/'intel'/'2026-11-23';out.mkdir(parents=True)
    for name in ('generation-attempt.json','failure-status.json'):(out/name).write_bytes(evidence[2][name])
    m.materialize(checked,tmp_path,'TWORKSPACE')
    package=out/'delivery.json';v=json.loads(package.read_text());v['destinations']['slack']['status']='verified'
    package.write_text(json.dumps(v));before={p.relative_to(tmp_path):p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    checked['recovery_run']['id']=789
    assert m.materialize(checked,tmp_path,'TWORKSPACE')=='replay'
    assert before=={p.relative_to(tmp_path):p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert (out/'recovery/original-123/failure-status.json').read_bytes()==evidence[2]['failure-status.json']
    assert (out/'failure-status.json').read_bytes()==evidence[2]['failure-status.json']
    manifest=json.loads((out/'recovery/manifest.json').read_text())
    assert manifest['publication_run']['id']==456
    assert manifest['provenance']['kind']=='local_native_reproduction'


@pytest.mark.parametrize('conflict',['brief','manifest','package','marker','failure'])
def test_conflicts_leave_original_failure(evidence,tmp_path,conflict):
    m=recovery();checked=admitted(evidence);out=tmp_path/'intel/2026-11-23';out.mkdir(parents=True)
    for name in ('generation-attempt.json','failure-status.json'):(out/name).write_bytes(evidence[2][name])
    m.materialize(checked,tmp_path,'TWORKSPACE')
    target={'brief':'brief.md','manifest':'recovery/manifest.json','package':'delivery.json',
            'marker':'generation-attempt.json','failure':'failure-status.json'}[conflict]
    (out/target).write_text('{}')
    before={p:p.read_bytes() for p in out.rglob('*') if p.is_file()}
    with pytest.raises(ValueError):m.materialize(checked,tmp_path,'TWORKSPACE')
    assert before=={p:p.read_bytes() for p in out.rglob('*') if p.is_file()}


def test_workflow_is_manual_publication_only():
    text=(Path(__file__).parents[1]/'.github/workflows/recover-daily-saved-output.yml').read_text()
    assert 'workflow_dispatch:' in text and 'group: daily-intel' in text
    assert 'PULSE_RECOVERY: ${{ inputs.recovery }}' in text
    assert 'python -m intel.daily_saved_output_recovery' in text
    assert all(word not in text for word in ['SLACK_BOT_TOKEN','resume-slack','recover-intel','synthesize','schedule:'])


def test_replay_cannot_remove_evidence_locks(evidence,tmp_path):
    m=recovery();checked=admitted(evidence);out=tmp_path/'intel/2026-11-23';out.mkdir(parents=True)
    for name in ('generation-attempt.json','failure-status.json'):(out/name).write_bytes(evidence[2][name])
    m.materialize(checked,tmp_path,'TWORKSPACE')
    manifest_file=out/'recovery/manifest.json';manifest=json.loads(manifest_file.read_text())
    manifest['materialized_files']={};manifest_file.write_text(json.dumps(manifest))
    (out/'topics.json').write_text('{}')
    with pytest.raises(ValueError,match='materialized'):m.materialize(checked,tmp_path,'TWORKSPACE')


@pytest.mark.parametrize('mutation',['missing','extra','bad_hash'])
def test_provenance_requires_exact_native_source_files(evidence,mutation):
    payload=evidence[3]
    if mutation=='missing':payload['provenance'].pop('source_files')
    if mutation=='extra':payload['provenance']['source_files']['secret.txt']='e'*64
    if mutation=='bad_hash':payload['provenance']['source_files']['intel/local_model_worker.py']='unknown'
    with pytest.raises(ValueError):admitted(evidence)


def test_download_uses_authenticated_exact_artifact_id(evidence):
    files=evidence[2];blob=archive(files);seen=[]
    metadata=dict(id=77,name='intel-2026-11-23',expired=False,size_in_bytes=len(blob),
        digest='sha256:'+hashlib.sha256(blob).hexdigest(),workflow_run=dict(id=123,head_sha='a'*40,head_branch='main'))
    class GH:
        def api(self,suffix,**kw):
            seen.append(suffix)
            return blob if kw.get('binary') else dict(total_count=1,artifacts=[metadata])
    restored,receipt=recovery().download_artifact(GH(),run(),metadata['name'],set(files))
    assert restored==files and receipt['id']==77
    assert seen[-1]=='repos/PaymentsGuy/Industry_news/actions/artifacts/77/zip'


class MemoryGit:
    """Transport-only fake; existing delivery.mark_repository runs unchanged."""
    def __init__(self,root):
        self.root=root;self.commits={};self.remote={};self.calls=[];self.head='0'*40
        self.break_readback=False;self.fail_receipt_push=False
    def snapshot(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
    def __call__(self,root,*args):
        self.calls.append(args)
        if args[0] in {'config','fetch','add'}:return b''
        if args[0]=='status':return b''
        if args[0]=='commit':
            self.head=str(len(self.commits)+1)*40;self.commits[self.head]=self.snapshot();return b''
        if args[0]=='rev-parse':return self.head.encode()
        if args[0]=='push':
            if self.fail_receipt_push and len(self.commits)==2:raise RuntimeError('receipt push rejected')
            self.remote=self.commits[self.head].copy();return b''
        if args[0]=='show':
            rev,path=args[1].split(':',1)
            if self.break_readback:return b'wrong remote bytes'
            return (self.remote if rev=='origin/main' else self.commits[rev])[path]
        if args[0]=='diff':return b'changed' if (self.root/args[-1]).read_bytes()!=self.remote.get(args[-1]) else b''
        if args[0]=='log':return next(iter(self.commits)).encode()
        raise AssertionError(args)
    def subprocess(self,argv,**kwargs):
        import subprocess
        assert argv[:2]==['git','-C'] and argv[3]=='show'
        return subprocess.CompletedProcess(argv,0,self(self.root,'show',argv[4]),b'')


def publication_fixture(evidence,tmp_path,monkeypatch):
    m=recovery();root=tmp_path/'publication';out=root/'intel/2026-11-23';out.mkdir(parents=True)
    for name in ('generation-attempt.json','failure-status.json'):(out/name).write_bytes(evidence[2][name])
    git=MemoryGit(root);monkeypatch.setattr(m,'git',git)
    monkeypatch.setattr(m.delivery.subprocess,'run',git.subprocess)
    return m,root,git,admitted(evidence)


def test_publication_push_readback_receipt_and_replay(evidence,tmp_path,monkeypatch):
    m,root,git,checked=publication_fixture(evidence,tmp_path,monkeypatch)
    m.publish(checked,root,'TWORKSPACE')
    package=json.loads(git.remote['intel/2026-11-23/delivery.json'])
    assert package['destinations']['repository']=={'status':'verified','commit_sha':'1'*40}
    assert package['workflow_run_id']=='456'
    assert len(git.commits)==2
    assert package['destinations']['slack']['status']=='pending' and package['destinations']['vault']['status']=='pending'
    before=git.snapshot();checked['recovery_run']['id']=789
    m.publish(checked,root,'TWORKSPACE')
    assert git.snapshot()==before and len(git.commits)==2


def test_remote_artifact_mismatch_prevents_receipt(evidence,tmp_path,monkeypatch):
    m,root,git,checked=publication_fixture(evidence,tmp_path,monkeypatch);git.break_readback=True
    with pytest.raises(ValueError,match='remote'):m.publish(checked,root,'TWORKSPACE')
    package=json.loads((root/'intel/2026-11-23/delivery.json').read_text())
    assert package['destinations']['repository']['status']=='pending'
    assert len(git.commits)==1
    assert (root/'intel/2026-11-23/failure-status.json').read_bytes()==evidence[2]['failure-status.json']


def test_interrupted_receipt_push_resumes_original_artifact_commit(evidence,tmp_path,monkeypatch):
    m,root,git,checked=publication_fixture(evidence,tmp_path,monkeypatch);git.fail_receipt_push=True
    with pytest.raises(RuntimeError,match='rejected'):m.publish(checked,root,'TWORKSPACE')
    # Simulate next clean checkout of remotely committed artifact, not local unpushed receipt.
    for name,body in git.remote.items():(root/name).write_bytes(body)
    git.fail_receipt_push=False;checked['recovery_run']['id']=789
    m.publish(checked,root,'TWORKSPACE')
    package=json.loads(git.remote['intel/2026-11-23/delivery.json'])
    assert package['producer_receipt']['repository_commit']=='1'*40
    assert package['workflow_run_id']=='456'
