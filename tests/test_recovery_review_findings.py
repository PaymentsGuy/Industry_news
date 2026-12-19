"""H1/M2 regression matrix: real disposable publication/delivery owners, no live calls."""
import copy
import json
from datetime import datetime

import pytest
from intel import local_scheduler as scheduler, daily_saved_output_recovery as publication
from test_automatic_checkpoint_recovery import failed, AuthenticatedGH, automatic
from test_local_scheduler import FakeGateway


@pytest.fixture
def published(failed):
    gh=AuthenticatedGH(failed)
    assert automatic(failed,gh)['stage']=='recovery_publication_wait'  # CLI-owned receipt, no scheduler state.
    package,manifest=gh.recovery_publication(failed[0]['report_date'])
    gh.run_rows=[gh.get_run(456)]
    return failed,gh,package,manifest


class CliGateway(FakeGateway):
    def __init__(self,published):
        super().__init__();self.fixture,self.gh,self.pkg,self.manifest=published
        self.recoveries=[];self.local_reads=[]
    def recovery_source(self,day,package):
        return dict(source_run_id=str(self.manifest['source_run']['id']),publication_run_id=str(self.manifest['publication_run']['id']),
            manifest_sha256=publication.native.digest(self.manifest))
    def recover_failed(self,day,run_id):
        self.recoveries.append((day,run_id))
        return automatic(self.fixture,self.gh,lambda **_:pytest.fail('reconciliation cannot infer'))
    def verify_local(self,package):self.local_reads.append(package)


@pytest.mark.parametrize('state_kind',['absent','preupgrade','legacy_verified','wrong_cached_identity'])
@pytest.mark.parametrize('outcome',['pending','failed','ambiguous'])
def test_h1_cli_package_requires_same_receipt_terminal_reconciliation_before_delivery(published,tmp_path,state_kind,outcome):
    fixture,gh,package,manifest=published;day=fixture[0]['report_date']
    if outcome=='failed':gh.outcome='failure'
    if outcome=='ambiguous':
        gh.run_rows=[]
        receipt=fixture[1]/'recoveries/123.json';record=json.loads(receipt.read_text());record['publication']['outcome']='reserved';publication.native.atomic_json(receipt,record)
    state=tmp_path/'scheduler';state.mkdir()
    if state_kind!='absent':
        prior=dict(day=day,stage='human_recovery')
        if state_kind in {'legacy_verified','wrong_cached_identity'}:
            prior.update(recovery_publication_verified=True,recovery_source_run_id='999' if state_kind=='wrong_cached_identity' else '123')
        scheduler.atomic_json(state/(day+'.json'),prior)
    gateway=CliGateway(published)
    result=scheduler.Engine(state,gateway,clock=lambda:datetime.fromisoformat(day+'T16:00:00+00:00')).tick('watchdog')
    assert gateway.recoveries==[(day,'123')]
    assert result['stage']=={'pending':'recovery_publication_wait','failed':'human_recovery','ambiguous':'recovery_publication_unknown'}[outcome]
    assert not gateway.dispatches and not gateway.delivery_dispatches and not gateway.local_reads and not gateway.refreshes
    assert len(gh.dispatched)==1 and json.loads((fixture[1]/'recoveries/123.json').read_text())['inference_attempts']==1


@pytest.mark.parametrize('state_kind',['absent','preupgrade'])
def test_h1_success_discovers_cli_identity_and_binds_actual_package_without_prior_state(published,tmp_path,state_kind):
    fixture,gh,package,manifest=published;gh.outcome='success';day=fixture[0]['report_date'];gateway=CliGateway(published)
    root=tmp_path/'scheduler';root.mkdir()
    if state_kind=='preupgrade':scheduler.atomic_json(root/(day+'.json'),dict(day=day,stage='human_recovery'))
    result=scheduler.Engine(root,gateway,clock=lambda:datetime.fromisoformat(day+'T16:00:00+00:00')).tick('watchdog')
    assert gateway.recoveries==[(day,'123')]
    assert result.get('stage')!='error',result
    assert result['recovery_source_run_id']=='123' and result['recovery_publication_verified'] is True
    assert result['recovery_publication_identity']['manifest_sha256']==publication.native.digest(manifest)
    assert result['recovery_publication_identity']['publication_run_id']==package['workflow_run_id']
    assert len(gateway.delivery_dispatches)==1 and len(gh.dispatched)==1


@pytest.mark.parametrize('damage',['skeletal','no_receipt','receipt_transaction','receipt_id','repository_commit','receipt_commit',
    'brief_id','transaction_id','signals','interval','source_path','workspace','manifest_schema','manifest_run',
    'manifest_registry','manifest_verifier','manifest_authority','manifest_provenance','manifest_locks','artifact_lock','current_lock',
    'coherent_wrong_commit','wrong_parent','committed_manifest','committed_manifest_boolean_attempt','committed_package','root_original'])
def test_m2_incomplete_or_mutated_publication_cannot_become_recovery_published(published,damage):
    fixture,gh,package,manifest=published;gh.outcome='success';day=fixture[0]['report_date']
    package,manifest=copy.deepcopy(package),copy.deepcopy(manifest)
    if damage=='skeletal':
        package={k:package[k] for k in ('brief_date','workflow_run_id','canonical_body','content_sha256')}
        package['destinations']={'repository':{'status':'verified'}}
        manifest={k:manifest[k] for k in ('request_hash','result_sha256','provenance','publication_run')}
    elif damage=='no_receipt':package.pop('producer_receipt')
    elif damage=='receipt_transaction':package['producer_receipt']['transaction_id']='wrong'
    elif damage=='receipt_id':package['producer_receipt']['receipt_id']='producer-receipt-wrong'
    elif damage=='repository_commit':package['destinations']['repository']['commit_sha']='f'*40
    elif damage=='receipt_commit':package['producer_receipt']['repository_commit']=gh.git('rev-parse','HEAD').decode().strip()
    elif damage=='brief_id':package['brief_id']='industry-pulse-2000-01-01'
    elif damage=='transaction_id':package['transaction_id']='wrong'
    elif damage=='signals':package['signals'][0]['signal_id']='wrong'
    elif damage=='interval':package['interval']['end']='2000-01-01T00:00:00Z'
    elif damage=='source_path':package['source_repository_path']='intel/wrong/brief.md'
    elif damage=='workspace':package['destinations']['slack']['workspace_id']='TOTHER'
    elif damage=='manifest_schema':manifest['historical_schema']=999
    elif damage=='manifest_run':manifest['publication_run']['run_attempt']=2
    elif damage=='manifest_registry':manifest['publication_registry_sha256']='f'*64
    elif damage=='manifest_verifier':manifest['verifier_sha256']='f'*64
    elif damage=='manifest_authority':manifest['provenance_authority']='invented human approval'
    elif damage=='manifest_provenance':manifest['provenance']['receipt_sha256']='f'*64
    elif damage=='manifest_locks':manifest['materialized_files']={}
    elif damage=='coherent_wrong_commit':
        commit=gh.git('rev-parse','HEAD').decode().strip()
        package['producer_receipt']=publication.delivery._repository_receipt(package,commit,package['source_repository_path'],'intel/'+day+'/delivery.json')
        package['destinations']['repository']['commit_sha']=commit
    elif damage=='wrong_parent':gh.recovery_commit=lambda commit:dict(sha=commit,parents=[dict(sha='f'*40)])
    elif damage=='committed_manifest_boolean_attempt':
        original=gh.recovery_file
        target='intel/'+day+'/recovery/manifest.json'
        def changed_scalar(ref,path):
            raw=original(ref,path)
            if path==target and ref==gh.artifact_commit:
                document=json.loads(raw)
                assert type(document['publication_run']['run_attempt']) is int and document['publication_run']['run_attempt']==1
                document['publication_run']['run_attempt']=True
                return json.dumps(document).encode()
            return raw
        gh.recovery_file=changed_scalar
    elif damage in {'committed_manifest','committed_package','root_original'}:
        original=gh.recovery_file
        target='intel/'+day+'/'+{'committed_manifest':'recovery/manifest.json','committed_package':'delivery.json','root_original':'failure-status.json'}[damage]
        def changed_snapshot(ref,path):
            if path==target and ref==('main' if damage=='root_original' else gh.artifact_commit):return b'{}'
            return original(ref,path)
        gh.recovery_file=changed_snapshot
    else:
        original=gh.recovery_file
        target=next(n for n in manifest['materialized_files'] if n.endswith('/topics.json'))
        def changed(ref,path):
            if path==target and ((damage=='artifact_lock' and ref==gh.artifact_commit) or (damage=='current_lock' and ref=='main')):return b'[]'
            return original(ref,path)
        gh.recovery_file=changed
    gh.recovery_publication=lambda requested:(package,manifest)
    with pytest.raises((ValueError,KeyError)):
        automatic(fixture,gh,lambda **_:pytest.fail('mutated readback cannot infer'))
    assert json.loads((fixture[1]/'recoveries/123.json').read_text())['publication']['outcome']!='published'
    assert len(gh.dispatched)==1


def test_h1_native_discovery_uses_authenticated_publication_and_original_manifest_identity(published,tmp_path,monkeypatch):
    fixture,gh,package,manifest=published;day=fixture[0]['report_date']
    gateway=scheduler.NativeGateway(tmp_path,tmp_path)
    monkeypatch.setattr(gateway,'_api',lambda endpoint:gh.get_run(endpoint.rsplit('/',1)[1]))
    monkeypatch.setattr(gateway,'_contents',lambda requested,name:manifest)
    identity=gateway.recovery_source(day,package)
    assert identity==dict(source_run_id='123',publication_run_id='456',manifest_sha256=publication.native.digest(manifest))
    manifest['source_run']['head_sha']='f'*40
    with pytest.raises(ValueError):gateway.recovery_source(day,package)


@pytest.mark.parametrize('changed',['package','manifest','child_binding'])
def test_h1_reconciled_receipt_must_bind_exact_scheduler_snapshot(published,tmp_path,changed):
    fixture,gh,package,manifest=published;gh.outcome='success';day=fixture[0]['report_date'];gateway=CliGateway(published)
    gateway.pkg=copy.deepcopy(package);gateway.manifest=copy.deepcopy(manifest)
    if changed=='package':gateway.pkg['transaction_id']='changed after package read'
    if changed=='manifest':gateway.manifest['historical_schema']=99
    if changed=='child_binding':
        original=gateway.recover_failed
        def wrong_receipt(day,run_id):
            result=original(day,run_id);result['publication_identity']['source_run_id']='999';return result
        gateway.recover_failed=wrong_receipt
    result=scheduler.Engine(tmp_path/'scheduler',gateway,clock=lambda:datetime.fromisoformat(day+'T16:00:00+00:00')).tick('watchdog')
    assert result['stage']=='error' and 'does not bind' in result['error']
    assert not gateway.delivery_dispatches and not gateway.local_reads and not gateway.refreshes
    assert len(gh.dispatched)==1


def test_m2_readback_endpoints_are_get_only_and_path_bound(monkeypatch):
    import base64
    from types import SimpleNamespace
    from intel import local_model_worker as native
    calls=[]
    def run(argv,**kwargs):
        calls.append(argv)
        if '/git/commits/' in argv[-1]:return SimpleNamespace(returncode=0,stdout=b'{"sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","parents":[]}',stderr=b'')
        name=argv[-1].split('/contents/',1)[1].split('?ref=',1)[0]
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(path=name,encoding='base64',content=base64.b64encode(b'fixture').decode())).encode(),stderr=b'')
    monkeypatch.setattr(native.subprocess,'run',run);gh=native.GitHub()
    assert gh.recovery_file('a'*40,'intel/2026-11-23/topics.json')==b'fixture'
    assert gh.recovery_commit('a'*40)['sha']=='a'*40
    assert len(calls)==2
    for endpoint,payload in (
        ('repos/'+native.REPO+'/contents/intel/2026-11-23/topics.json?ref='+('a'*40),{'write':True}),
        ('repos/'+native.REPO+'/git/commits/'+('a'*40),{'write':True}),
        ('repos/'+native.REPO+'/contents/credentials.json?ref=main',None),
        ('repos/'+native.REPO+'/contents/intel/2026-11-23/../../credentials.json?ref=main',None)):
        with pytest.raises(ValueError):gh.api(endpoint,payload)
    assert len(calls)==2
