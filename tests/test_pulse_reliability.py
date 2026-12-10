"""Bounded reliability acceptance. Synthetic completion seam, no provider/network."""
import json
import stat
from pathlib import Path

import pytest

from test_local_model_worker import module, request, run, classified
from test_daily_ledger_native import saved_brief, topics_for

QUIET = ('# ASA Industry News Pulse — 2026-11-23\n\n## Top summary\n\nNo material change.\n\n'
         '## Material signals\n\nNo evidence-backed material signals.\n\n## Candidate disposition\n\n'
         'All candidates classified.\n\n## References\n')


MATERIAL = ('# ASA Industry News Pulse — 2026-11-23\n\n## Top summary\n\nPublic signal.\n\n'
            '## Material signals\n\n### Signal 1\n\nPublic change [REF 1].\n\n'
            '## Candidate disposition\n\nAll candidates classified.\n\n## References\n')
TOPICS = json.dumps([dict(topic_key='public_change', summary='Public change.', entities=[], roadmap_areas=[],
                          source_urls=['https://example.org/news'], source_dates=['2026-11-23'])])


def completion(calls, extraction='bad', crash=False):
    def complete(**kw):
        prompt = kw['messages'][0]['content']; calls.append(kw)
        if kw['model'] == 'gpt-6-luna': return json.dumps([{**classified(), 'classification':'material', 'relevance_score':2}])
        if prompt.startswith('You are extracting'):
            if crash: raise KeyboardInterrupt()
            return extraction
        return MATERIAL
    return complete


def test_process_keeps_private_evidence_and_truthful_contract_receipt(tmp_path):
    m = module(); req = request(); calls = []
    result = m.process(req, run(), tmp_path, lambda r,w:m.execute_request(r,w,completion(calls)))
    claim = json.loads((tmp_path/'claims/123.json').read_text())
    work = tmp_path/'runs'/f"123-{req['request_hash']}"
    assert work.is_dir(), 'failed work must survive process exception handling'
    assert stat.S_IMODE(work.stat().st_mode) == 0o700
    assert (work/'brief.md').is_file() and (work/'triaged.jsonl').is_file()
    assert len(list((work/'native').glob('*-response.json'))) == 4
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in work.rglob('*') if p.is_file())
    checkpoint = json.loads((work/'checkpoint.json').read_text())
    assert claim['checkpoint_sha256'] == m.digest(checkpoint)
    assert result['failure']['stage'] == 'extraction'
    assert claim['diagnostic']['error_code'] == 'extraction_contract_invalid'
    assert 'after bounded correction' in result['failure']['summary']
    m.validate_result(req, result)
    assert m.process(req, run(), tmp_path, lambda *_:pytest.fail('duplicate')) == result
    assert len(calls) == 4


@pytest.mark.parametrize('bad', ['not JSON', '{}', '[]'])
def test_extraction_contract_gets_one_correction_using_same_route(bad):
    m = module(); brief = saved_brief(True); calls = []
    def complete(**kw):
        calls.append(kw)
        return bad if len(calls) == 1 else json.dumps(topics_for(brief))
    assert m.extract_daily_topics(brief, complete) == topics_for(brief)
    assert len(calls) == 2
    assert {c['model'] for c in calls} == {m.MODELS['synthesize']}
    assert 'correction' in calls[1]['messages'][0]['content'].lower()
    assert brief in calls[1]['messages'][0]['content']


def test_extraction_transport_is_not_retried():
    calls = []
    def complete(**kw): calls.append(kw); raise TimeoutError('SECRET')
    with pytest.raises(TimeoutError): module().extract_daily_topics(saved_brief(True), complete)
    assert len(calls) == 1


def test_public_failure_code_and_stage_are_allowlisted(tmp_path):
    m = module()
    def execute(*_):
        exc = RuntimeError('SECRET'); exc.stage='extraction'
        exc.diagnostic={'http_status':429, 'exception_class':'RateLimitError', 'body':'SECRET'}
        raise exc
    result = m.process(request(), run(), tmp_path, execute)
    assert result['failure']['stage'] == 'extraction'
    assert result['failure']['http_codes'] == [429]
    assert json.loads((tmp_path/'claims/123.json').read_text())['diagnostic']['error_code'] == 'provider_rate_limited'
    assert 'SECRET' not in json.dumps(result)
    forged = dict(result['failure'], error_code='SECRET')
    assert not m.failure_status.valid_receipt(forged, '2026-11-23', '123')


def interrupted(tmp_path):
    m = module(); req = request(); calls = []
    # Interrupt immediately before extraction begins, not an ambiguous inference.
    original = m.extract_daily_topics
    def stop(*_): raise KeyboardInterrupt()
    m.extract_daily_topics = stop
    try:
        with pytest.raises(KeyboardInterrupt):
            m.process(req, run(), tmp_path, lambda r,w:m.execute_request(r,w,completion(calls)))
    finally: m.extract_daily_topics = original
    return req, calls


def test_checkpoint_recovery_never_repeats_classification_or_synthesis(tmp_path):
    m = module(); req, calls = interrupted(tmp_path)
    claim_before = (tmp_path/'claims/123.json').read_bytes()
    def extract_only(**kw):
        calls.append(kw)
        assert kw['messages'][0]['content'].startswith('You are extracting')
        return TOPICS
    result = m.recover_checkpoint(req, run(), tmp_path, extract_only)
    assert result['status'] == 'succeeded'
    m.validate_result(req, result)
    assert len(calls) == 3
    assert m.recover_checkpoint(req, run(), tmp_path, lambda **_:pytest.fail('duplicate recovery')) == result
    assert (tmp_path/'claims/123.json').read_bytes() == claim_before
    assert not (tmp_path/'submitted-123.json').exists()


@pytest.mark.parametrize('damage', ['missing', 'tampered', 'identity', 'claim', 'ambiguous'])
def test_checkpoint_recovery_fails_closed_before_calls(tmp_path, damage):
    m = module(); req, _ = interrupted(tmp_path)
    work = tmp_path/'runs'/f"123-{req['request_hash']}"
    if damage == 'missing': (work/'checkpoint.json').unlink()
    if damage == 'tampered': (work/'brief.md').write_text('tampered')
    if damage == 'identity': req['run_attempt'] = 2
    if damage == 'claim': (tmp_path/'claims/123.json').unlink()
    if damage == 'ambiguous':
        # Durable request without a response must never be repeated.
        m.atomic_json(work/'native/0003-request.json', {'stage':'extraction','model':m.MODELS['synthesize'],'messages':[]})
    with pytest.raises(ValueError):
        m.recover_checkpoint(req, run(), tmp_path, lambda **_:pytest.fail('must not infer'))


def test_recovery_after_exhausted_extraction_does_not_infer(tmp_path):
    m = module(); req = request(); calls = []
    m.process(req, run(), tmp_path, lambda r,w:m.execute_request(r,w,completion(calls)))
    with pytest.raises(ValueError):
        m.recover_checkpoint(req, run(), tmp_path, lambda **_:pytest.fail('exhausted'))


def test_deadline_prevents_extraction_correction(tmp_path, monkeypatch):
    m = module(); req = request(); calls = []
    complete = completion(calls)
    def expired_after_first_extraction(**kw):
        text = complete(**kw)
        if kw['messages'][0]['content'].startswith('You are extracting'):
            monkeypatch.setattr(m.time, 'time', lambda:req['deadline_unix'] + 1)
        return text
    result = m.process(req, run(), tmp_path, lambda r,w:m.execute_request(r,w,expired_after_first_extraction))
    assert len(calls) == 3
    assert result['failure']['stage'] == 'extraction'
    assert json.loads((tmp_path/'claims/123.json').read_text())['diagnostic']['error_code'] == 'deadline_exceeded'
    assert 'original request deadline' in result['failure']['summary']


@pytest.mark.parametrize('stage,code', [('classification','classification_contract_invalid'),
    ('synthesis','synthesis_contract_invalid'), ('validation','validation_failed'),
    ('dispatch_encoding','dispatch_encoding_failed')])
def test_actual_stage_and_specific_validation_code(tmp_path, stage, code):
    m = module()
    def execute(*_):
        exc = ValueError('SECRET'); exc.stage = stage; raise exc
    result = m.process(request(), run(), tmp_path, execute)
    assert result['failure']['stage'] == stage
    assert json.loads((tmp_path/'claims/123.json').read_text())['diagnostic']['error_code'] == code
    assert 'SECRET' not in json.dumps(result)


def test_transport_timeout_is_not_reported_as_original_deadline(tmp_path):
    m = module()
    def execute(*_): raise TimeoutError('SECRET')
    result = m.process(request(), run(), tmp_path, execute)
    assert json.loads((tmp_path/'claims/123.json').read_text())['diagnostic']['error_code'] == 'inference_timeout'
    assert 'original request deadline' not in result['failure']['summary']


def test_expired_checkpoint_recovery_cannot_start_new_inference(tmp_path, monkeypatch):
    m = module(); req, calls = interrupted(tmp_path)
    monkeypatch.setattr(m.time, 'time', lambda:req['deadline_unix'] + 1)
    with pytest.raises(TimeoutError):
        m.recover_checkpoint(req, run(), tmp_path, lambda **_:pytest.fail('deadline'))
    with pytest.raises(ValueError, match='reserved'):
        m.recover_checkpoint(req, run(), tmp_path, lambda **_:pytest.fail('repeat'))
    assert len(calls) == 2


def test_recovery_ambiguous_native_extraction_never_repeats(tmp_path):
    m = module(); req = request(); calls = []
    with pytest.raises(KeyboardInterrupt):
        m.process(req, run(), tmp_path, lambda r,w:m.execute_request(r,w,completion(calls,crash=True)))
    with pytest.raises(ValueError, match='checkpoint'):
        m.recover_checkpoint(req, run(), tmp_path, lambda **_:pytest.fail('ambiguous repeat'))
    assert len(calls) == 3


def test_terminal_checkpoint_reuses_completed_extraction_after_deadline(tmp_path, monkeypatch):
    m = module(); req = request(); calls = []
    result = m.process(req, run(), tmp_path, lambda r,w:m.execute_request(r,w,completion(calls,extraction=TOPICS)))
    assert result['status'] == 'succeeded'
    monkeypatch.setattr(m.time, 'time', lambda:req['deadline_unix'] + 1)
    observed = {**run(), 'status':'completed','conclusion':'failure'}
    recovered = m.recover_checkpoint(req, observed, tmp_path, lambda **_:pytest.fail('saved calls repeat'))
    assert recovered == result
    assert len(calls) == 3


def test_recovery_transport_unknown_is_reserved_once(tmp_path):
    m = module(); req, calls = interrupted(tmp_path)
    def fail(**kw): calls.append(kw); raise TimeoutError('SECRET')
    with pytest.raises(TimeoutError): m.recover_checkpoint(req, run(), tmp_path, fail)
    with pytest.raises(ValueError, match='reserved'):
        m.recover_checkpoint(req, run(), tmp_path, lambda **_:pytest.fail('ambiguous recovery repeat'))
    assert len(calls) == 3
    assert len(list((tmp_path/'recoveries').glob('*-request.json'))) == 1


def test_recovered_checkpoint_enters_existing_saved_output_admission(tmp_path):
    import hashlib
    from intel import daily_saved_output_recovery as publication
    m = module(); req, _ = interrupted(tmp_path)
    result = m.recover_checkpoint(req, run(), tmp_path, lambda **_:TOPICS)
    source = {**run(), 'status':'completed', 'conclusion':'failure',
              'display_title':'Industry News Pulse checkpoint-test'}
    actual = {**source, 'id':456, 'path':publication.WORKFLOW,
              'status':'in_progress', 'conclusion':None}
    marker = {'brief_date':req['report_date'], 'workflow_run_id':req['run_id'], 'request_id':'checkpoint-test'}
    failure = m.failed_result(req, 'execution_unknown')['failure']
    files = {'request.json':m.encoded(req).encode(),
             'raw.jsonl':(''.join(m.encoded(r)+'\n' for r in req['raw'])).encode(),
             'generation-attempt.json':m.encoded(marker).encode(),
             'failure-status.json':m.encoded(failure).encode()}
    sha = lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    root = Path(m.__file__).parents[1]
    provenance = dict(kind='local_native_reproduction', receipt_id='checkpoint-test',
        receipt_sha256=sha(tmp_path/'recoveries/123.json'), source_revision=req['head_sha'],
        request_hash=req['request_hash'], result_sha256=m.digest(result), provider='openai-codex',
        models=m.MODELS, tools=[], evidence_sha256={'native_execution':sha(tmp_path/'runs'/f"123-{req['request_hash']}"/'checkpoint.json')},
        source_files={name:sha(root/name) for name in ['intel/local_model_worker.py','intel/codex_inference.py']})
    payload = dict(result=m.encode_dispatch(result), request_id='checkpoint-test',
                   result_sha256=m.digest(result), provenance=provenance)
    admitted = publication.validate_saved(payload, source, actual, files, files['request.json'])
    assert admitted['result'] == result
    assert admitted['request'] == req


def test_checkpoint_reuses_invalid_completed_extraction_only_corrects_once(tmp_path, monkeypatch):
    m = module(); req = request(); calls = []; original = m.extract_daily_topics
    def stop_after_completed_response(brief, complete):
        # Capture the same first prompt, stop after the completed invalid response
        # but before the correction is requested.
        def stopped(**kw):
            complete(**kw)
            raise KeyboardInterrupt()
        return original(brief, stopped)
    monkeypatch.setattr(m, 'extract_daily_topics', stop_after_completed_response)
    with pytest.raises(KeyboardInterrupt):
        m.process(req, run(), tmp_path, lambda r,w:m.execute_request(r,w,completion(calls)))
    monkeypatch.setattr(m, 'extract_daily_topics', original)
    def corrected(**kw): calls.append(kw); return TOPICS
    recovered = m.recover_checkpoint(req, run(), tmp_path, corrected)
    assert recovered['status'] == 'succeeded'
    assert len(calls) == 4
    assert 'CORRECTION' in calls[-1]['messages'][0]['content']


def test_checkpoint_payload_is_fsynced_before_manifest(tmp_path, monkeypatch):
    import os
    m = module(); req = request(); payload = tmp_path/'brief.md'; payload.write_text('private')
    events = []; real = os.fsync
    def fsync(fd):
        if os.fstat(fd).st_ino == payload.stat().st_ino: events.append('payload')
        return real(fd)
    monkeypatch.setattr(m.os, 'fsync', fsync)
    original = m.atomic_json
    def write(path, value):
        if path.name == 'checkpoint.json': assert events == ['payload']
        return original(path,value)
    monkeypatch.setattr(m, 'atomic_json', write)
    m.seal_checkpoint(req, tmp_path)


def test_await_timeout_does_not_invent_synthesis_stage(tmp_path):
    m = module(); req = request()
    with pytest.raises(TimeoutError): m.await_result(req, None, tmp_path, timeout=0)
    receipt = json.loads((tmp_path/'failure-status.json').read_text())
    assert receipt['stage'] == 'execution'
    assert 'original request deadline' in receipt['summary']


def test_private_intermediates_expire_but_idempotency_records_survive(tmp_path):
    import os
    m = module(); req = request(); now = 2_000_000_000
    stale = tmp_path/'runs'/f"123-{req['request_hash']}"; stale.mkdir(parents=True)
    (stale/'native').mkdir(); (stale/'native/0001-response.json').write_text('private raw')
    fresh = tmp_path/'runs'/f"124-{'b'*64}"; fresh.mkdir()
    (fresh/'checkpoint.json').write_text('{}')
    (tmp_path/'claims').mkdir(); claim = tmp_path/'claims/123.json'; claim.write_text('keep claim')
    submission = tmp_path/'submitted-123.json'; submission.write_text('keep submission')
    recovery = tmp_path/'recoveries'; recovery.mkdir()
    receipt = recovery/'123.json'; receipt.write_text('keep idempotency receipt')
    request_file = recovery/'123-0001-request.json'; request_file.write_text('private prompt')
    response_file = recovery/'123-0001-response.json'; response_file.write_text('private response')
    old = now - 31*86400
    for p in [stale, request_file, response_file, claim, submission, receipt]: os.utime(p,(old,old))
    os.utime(fresh,(now,now))
    m.prune_private_work(tmp_path, now=now)
    assert not stale.exists() and fresh.exists()
    assert not request_file.exists() and not response_file.exists()
    assert claim.read_text() == 'keep claim'
    assert submission.read_text() == 'keep submission'
    assert receipt.read_text() == 'keep idempotency receipt'


def test_private_retention_never_follows_symlink_outside_state(tmp_path):
    import os
    m = module(); state = tmp_path/'state'; runs = state/'runs'; runs.mkdir(parents=True)
    outside = tmp_path/'outside'; outside.mkdir(); (outside/'evidence').write_text('leave alone')
    link = runs/f"123-{'a'*64}"; link.symlink_to(outside, target_is_directory=True)
    os.utime(outside,(1,1))
    m.prune_private_work(state, now=2_000_000_000)
    assert (outside/'evidence').read_text() == 'leave alone'
    assert link.is_symlink()


def test_poll_prunes_expired_private_evidence_without_touching_claims(tmp_path, monkeypatch):
    m = module(); events = []
    monkeypatch.setattr(m, 'prune_private_work', lambda state:events.append(Path(state)))
    class EmptyGH:
        def pending(self): return []
    m.poll_once(EmptyGH(), tmp_path)
    assert events == [tmp_path]


def test_prompt_example_has_all_six_fields():
    m = module(); example = m.EXTRACTION_PROMPT.split('Example:',1)[1].split('If the brief',1)[0]
    assert set(json.loads(example)[0]) == {'topic_key','summary','entities','roadmap_areas','source_urls','source_dates'}


@pytest.mark.parametrize('stage,code,http', [
    ('extraction', 'extraction_contract_invalid', None),
    ('extraction', 'provider_rate_limited', 429),
    ('classification', 'classification_contract_invalid', None),
    ('validation', 'validation_failed', None),
    ('dispatch_encoding', 'dispatch_encoding_failed', None),
    ('execution', 'execution_failed', None),
    ('execution', 'deadline_exceeded', None),
])
def test_aggregate_wait_preserves_accepted_worker_failure(tmp_path, monkeypatch, stage, code, http):
    m = module(); req = request()
    monkeypatch.setenv('GITHUB_RUN_ID', req['run_id'])
    monkeypatch.setenv('PULSE_MODEL_BACKEND', 'codex')
    result = m.failed_result(req, 'execution_failed', {'stage':stage, 'http_status':http}, code)
    with pytest.raises(RuntimeError, match='local inference failed'):
        m.accept_result(req, result, tmp_path)
    path = tmp_path/'failure-status.json'; before = path.read_bytes()
    assert m.failure_status.write_failure(tmp_path, req['report_date'], 'synthesis') == result['failure']
    assert path.read_bytes() == before


@pytest.mark.parametrize('case', [
    'collect', 'triage', 'ledger', 'delivery', 'repository', 'slack', 'workflow',
    'backend', 'provider', 'nonworker', 'date', 'run', 'unsafe', 'extra', 'malformed',
])
def test_aggregate_wait_rejects_unrelated_or_invalid_accepted_receipt(tmp_path, monkeypatch, case):
    m = module(); req = request(); fs = m.failure_status
    monkeypatch.setenv('GITHUB_RUN_ID', req['run_id'])
    monkeypatch.setenv('PULSE_MODEL_BACKEND', 'codex')
    result = m.failed_result(req, 'execution_failed', {'stage':'extraction'}, 'extraction_contract_invalid')
    with pytest.raises(RuntimeError, match='local inference failed'):
        m.accept_result(req, result, tmp_path)
    path = tmp_path/'failure-status.json'; before = path.read_bytes()
    stage = case if case in {'collect', 'triage', 'ledger', 'delivery', 'repository', 'slack', 'workflow'} else 'synthesis'
    report_date = req['report_date']
    value = result['failure']
    if case == 'backend': monkeypatch.setenv('PULSE_MODEL_BACKEND', 'perplexity')
    if case == 'provider': value = fs.build_receipt(report_date, req['run_id'], 'extraction', [])
    if case == 'nonworker': value = fs.build_receipt(report_date, req['run_id'], 'ledger', [])
    if case == 'date': report_date = '2026-11-24'
    if case == 'run': monkeypatch.setenv('GITHUB_RUN_ID', '456')
    if case == 'unsafe': value = dict(value, summary='SECRET')
    if case == 'extra': value = dict(value, private_body='SECRET')
    if case in {'provider', 'nonworker', 'unsafe', 'extra'}: path.write_text(json.dumps(value))
    if case == 'malformed': path.write_text('{')
    replacement = fs.write_failure(tmp_path, report_date, stage)
    assert replacement['stage'] == stage and 'error_code' not in replacement
    assert fs.valid_receipt(replacement, report_date, '456' if case == 'run' else req['run_id'])
    assert json.loads(path.read_text()) == replacement
    assert path.read_bytes() != before and 'SECRET' not in path.read_text()


def test_aggregate_wait_preserves_waiter_deadline_receipt(tmp_path, monkeypatch):
    m = module(); req = request()
    monkeypatch.setenv('GITHUB_RUN_ID', req['run_id'])
    monkeypatch.setenv('PULSE_MODEL_BACKEND', 'codex')
    with pytest.raises(TimeoutError): m.await_result(req, None, tmp_path, timeout=0)
    path = tmp_path/'failure-status.json'; before = path.read_bytes()
    receipt = m.failure_status.write_failure(tmp_path, req['report_date'], 'synthesis')
    assert receipt['stage'] == 'execution' and 'original request deadline' in receipt['summary']
    assert path.read_bytes() == before


def test_recovery_reservation_and_parent_link_are_fsynced_before_completion(tmp_path, monkeypatch):
    import os
    m = module(); req, _ = interrupted(tmp_path)
    recovery = tmp_path/'recoveries'; assert not recovery.exists()
    receipt = recovery/'123.json'; request_tmp = recovery/'123-0001-request.tmp'
    events = []; real_fsync = os.fsync
    def fsync(fd):
        identity = os.fstat(fd)
        for name, path in [('reservation', receipt), ('recoveries', recovery),
                           ('state', tmp_path), ('request', request_tmp)]:
            if path.exists() and (identity.st_dev, identity.st_ino) == (path.stat().st_dev, path.stat().st_ino):
                events.append(name)
        return real_fsync(fd)
    monkeypatch.setattr(m.os, 'fsync', fsync)
    def complete(**kwargs):
        events.append('completion')
        assert events == ['reservation', 'recoveries', 'state', 'request', 'recoveries', 'completion']
        assert json.loads(receipt.read_text()) == {'request_hash':req['request_hash'], 'status':'unknown'}
        assert kwargs['messages'][0]['content'].startswith('You are extracting')
        return TOPICS
    assert m.recover_checkpoint(req, run(), tmp_path, complete)['status'] == 'succeeded'


@pytest.mark.parametrize('code', [None, 'extraction_contract_invalid', 'classification_contract_invalid',
    'synthesis_contract_invalid', 'validation_failed', 'dispatch_encoding_failed',
    'provider_rate_limited', 'provider_payment_required', 'provider_authentication_failed',
    'provider_request_failed', 'deadline_exceeded', 'inference_timeout', 'execution_failed'])
def test_public_failure_uses_exact_legacy_wire_shape_with_canonical_code_wording(code):
    fs = module().failure_status
    receipt = fs.build_receipt('2026-11-23', '123', 'extraction', [429],
        attempted_at='2026-11-23T15:00:00Z', provider='OpenAI Codex', error_code=code)
    assert set(receipt) == {'schema_version', 'producer', 'status', 'brief_id', 'brief_date',
        'workflow_run_id', 'run_url', 'attempted_at', 'stage', 'provider', 'http_codes', 'summary', 'action'}
    assert fs.valid_receipt(receipt, '2026-11-23', '123')
    if code == 'extraction_contract_invalid':
        assert receipt['summary'] == 'OpenAI Codex extraction failed the required topic contract after bounded correction.'
        assert receipt['action'] == 'Inspect private run-bound extraction evidence; use explicit checkpoint recovery, never reset the claim.'
    if code == 'deadline_exceeded':
        assert receipt['summary'] == 'OpenAI Codex extraction exceeded the original request deadline.'
        assert receipt['action'] == 'Inspect private run-bound evidence and reconcile saved output; do not repeat earlier inference.'


@pytest.mark.parametrize('field,value', [
    ('error_code', None), ('error_code', 'extraction_contract_invalid'), ('private_body', 'SECRET'),
    ('summary', 'SECRET'), ('action', 'SECRET'), ('brief_date', '2026-11-24'),
    ('workflow_run_id', '456'), ('attempted_at', '2026-11-23T15:00:00'),
    ('provider', 'SECRET'), ('stage', 'SECRET'), ('http_codes', [200]),
])
def test_public_failure_validator_rejects_noncanonical_legacy_wire_values(field, value):
    fs = module().failure_status
    receipt = fs.build_receipt('2026-11-23', '123', 'extraction', [],
        attempted_at='2026-11-23T15:00:00Z', provider='OpenAI Codex', error_code='extraction_contract_invalid')
    assert not fs.valid_receipt(dict(receipt, **{field:value}), '2026-11-23', '123')


def test_public_failure_builder_rejects_nonallowlisted_private_code():
    with pytest.raises(ValueError, match='invalid error code'):
        module().failure_status.build_receipt('2026-11-23', '123', 'extraction', [], error_code='SECRET')
