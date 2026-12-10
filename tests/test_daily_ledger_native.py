"""Daily topic contract and complete disposable downstream path; no paid calls."""
import copy
import hashlib
import json
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from intel import delivery, local_model_worker as worker, update_ledger as ledger

ROOT = Path(__file__).parents[1]
QUIET = ROOT / 'tests/fixtures/local_model_worker/quiet-2026-11-30.md'


def saved_brief(material):
    return (ROOT / 'intel/2026-11-19/brief.md' if material else QUIET).read_text()


def topics_for(brief):
    # Controlled model seam, not recorded inference. Native acceptance is separate.
    topics = []
    for number, text in re.findall(r'(?m)^(\d+)\. (.+)$', brief):
        topics.append(dict(topic_key=f'saved_story_{number}', summary=f'Saved story {number}.',
                           entities=['Saved entity'], roadmap_areas=['horizontal'],
                           source_urls=re.findall(r'https?://\S+', text),
                           source_dates=re.findall(r'\b\d{4}-\d{2}-\d{2}\b', text)))
    return topics


def topic_artifact(brief, topics):
    return dict(schema_version=1, brief_sha256=hashlib.sha256(brief.encode()).hexdigest(), topics=topics)


@pytest.mark.parametrize('material', [True, False], ids=['material-saved', 'quiet-saved'])
def test_daily_without_perplexity_merges_accepted_topics_and_creates_package(monkeypatch, tmp_path, material):
    monkeypatch.delenv('PERPLEXITY_API_KEY', raising=False)
    monkeypatch.setenv('PULSE_MODEL_BACKEND', 'codex')
    monkeypatch.setattr(ledger, 'require_perplexity_api_key', lambda: pytest.fail('retired credential preflight'))
    monkeypatch.setattr(ledger, 'extract_topics_from_brief', lambda *_: pytest.fail('paid inference'))
    brief = saved_brief(material)
    topics = topics_for(brief)
    (tmp_path/'brief.md').write_text(brief)
    (tmp_path/'topics.json').write_text(json.dumps(topic_artifact(brief, topics)))
    # Legacy prior retains an old event; source identity coalesces a renamed topic.
    prior = [dict(topic_key='canonical_story', first_covered='2026-01-01', last_covered='2026-01-01',
                  summary='Historical event.', entities=['Earlier entity'], roadmap_areas=[],
                  source_urls=topics[0]['source_urls'] if topics else ['https://example.org/old'],
                  source_dates=['2026-01-01'])]
    (tmp_path/'registry.json').write_text(json.dumps(prior))
    args = ['--brief-file', str(tmp_path/'brief.md'), '--topics-file', str(tmp_path/'topics.json'),
            '--ledger-out', str(tmp_path/'ledger.json'), '--event-registry', str(tmp_path/'registry.json'),
            '--today', '2026-11-19' if material else '2026-11-30']
    result = CliRunner().invoke(ledger.main, args)
    assert result.exit_code == 0, result.output + repr(result.exception)
    durable = json.loads((tmp_path/'registry.json').read_text())
    canonical = next(t for t in durable['topics'] if t['topic_key'] == 'canonical_story')
    assert canonical['first_covered'] == '2026-01-01'
    assert len(canonical['events']) == (2 if material else 1)
    assert len(json.loads((tmp_path/'ledger.json').read_text())) == (4 if material else 0)
    assert CliRunner().invoke(ledger.main, args).exit_code == 0
    assert json.loads((tmp_path/'registry.json').read_text()) == durable
    start, end = re.search(r'interval:\*\* (\S+) to (\S+)', brief).groups()
    package = delivery.create_package(tmp_path/'brief.md', tmp_path/'delivery.json',
                                     brief_date='2026-11-19' if material else '2026-11-30',
                                     cadence='weekday_daily', workspace_id='T_DISPOSABLE',
                                     workflow_run_id='999999', interval={'start':start, 'end':end})
    assert package['material_signal_count'] == (4 if material else 0)
    assert package['status'] == 'pending'
    assert package['destinations']['slack']['attempt_count'] == 0
    assert json.loads((tmp_path/'delivery.json').read_text()) == package


@pytest.mark.parametrize('change', ['empty', 'object', 'missing', 'extra', 'duplicate', 'key', 'summary',
                                    'entities', 'roadmap', 'url', 'date', 'date-missing', 'coverage'])
def test_daily_topics_reject_invalid_or_incomplete_evidence(change):
    brief = saved_brief(True); topics = topics_for(brief)
    if change == 'empty': topics = []
    if change == 'object': topics = {}
    if change == 'missing': del topics[0]['source_urls']
    if change == 'extra': topics[0]['command'] = 'write'
    if change == 'duplicate': topics.append(copy.deepcopy(topics[0]))
    if change == 'key': topics[0]['topic_key'] = '../bad'
    if change == 'summary': topics[0]['summary'] = ''
    if change == 'entities': topics[0]['entities'] = 'not an array'
    if change == 'roadmap': topics[0]['roadmap_areas'] = ['invented']
    if change == 'url': topics[0]['source_urls'] = ['https://invented.example/']
    if change == 'date': topics[0]['source_dates'] = ['2099-01-01']
    if change == 'date-missing': topics[0]['source_dates'] = []
    if change == 'coverage': topics.pop()
    with pytest.raises(ValueError): ledger.validate_daily_topics(topics, brief)


def test_quiet_topics_cannot_invent_stories():
    with pytest.raises(ValueError): ledger.validate_daily_topics(topics_for(saved_brief(True)), saved_brief(False))


@pytest.mark.parametrize('change', ['hash', 'schema', 'topics', 'missing-file', 'missing-option', 'date'])
def test_daily_preflight_fails_closed_before_ledger_writes(monkeypatch, tmp_path, change):
    monkeypatch.delenv('PERPLEXITY_API_KEY', raising=False)
    monkeypatch.setenv('PULSE_MODEL_BACKEND', 'codex')
    paid_calls = []
    monkeypatch.setattr(ledger, 'require_perplexity_api_key', lambda: paid_calls.append('preflight'))
    monkeypatch.setattr(ledger, 'extract_topics_from_brief', lambda *_: paid_calls.append('inference'))
    brief = saved_brief(True); value = topic_artifact(brief, topics_for(brief))
    if change == 'hash': value['brief_sha256'] = 'a'*64
    if change == 'schema': value['schema_version'] = 2
    if change == 'topics': value['topics'] = []
    (tmp_path/'brief.md').write_text(brief)
    if change != 'missing-file': (tmp_path/'topics.json').write_text(json.dumps(value))
    args = ['--brief-file', str(tmp_path/'brief.md'), '--ledger-out', str(tmp_path/'ledger.json'),
            '--event-registry', str(tmp_path/'registry.json'), '--today', '2026-11-20' if change == 'date' else '2026-11-19']
    if change != 'missing-option': args += ['--topics-file', str(tmp_path/'topics.json')]
    result = CliRunner().invoke(ledger.main, args)
    assert result.exit_code != 0
    assert paid_calls == []
    assert not (tmp_path/'ledger.json').exists()
    assert not (tmp_path/'registry.json').exists()


def test_daily_worker_extracts_with_fixed_native_model_and_strict_json(tmp_path, monkeypatch):
    brief = saved_brief(True); calls = []
    monkeypatch.delenv('PERPLEXITY_API_KEY', raising=False)
    def complete(**kwargs): calls.append(kwargs); return json.dumps(topics_for(brief))
    assert worker.extract_daily_topics(brief, complete) == topics_for(brief)
    assert len(calls) == 1
    assert calls[0]['model'] == worker.MODELS['synthesize']
    assert calls[0]['messages'][0]['content'].endswith(brief)
    for invalid in ['not JSON', '{}', '[]']:
        with pytest.raises(ValueError): worker.extract_daily_topics(brief, lambda **_: invalid)


def test_daily_workflow_consumes_native_topics_with_explicit_report_date():
    text = (ROOT/'.github/workflows/daily-intel.yml').read_text()
    assert '--topics-file intel/${DATE}/topics.json' in text
    assert '--today "${DATE}"' in text
    assert 'PERPLEXITY_API_KEY' not in text


def test_v1_request_cannot_silently_skip_topic_extraction(tmp_path):
    from test_local_model_worker import request, run
    req = request()
    req['schema_version'] = 1
    req['request_hash'] = worker.digest({k:v for k,v in req.items() if k != 'request_hash'})
    with pytest.raises(ValueError):
        worker.process(req, run(), tmp_path/'state', lambda *_: pytest.fail('legacy request inferred'))
    assert not (tmp_path/'state').exists()


def test_native_result_materializes_only_brief_bound_topics(tmp_path):
    from test_local_model_worker import material_result
    req, result = material_result(tmp_path)
    assert req['schema_version'] == 2
    assert 'topics' in result['output']
    worker.accept_result(req, worker.decode_dispatch(worker.encode_dispatch(result)), tmp_path/'accepted')
    artifact = json.loads((tmp_path/'accepted/topics.json').read_text())
    assert artifact == topic_artifact(result['output']['brief'], result['output']['topics'])
    for change in ['missing', 'bad', 'extra']:
        bad = copy.deepcopy(result)
        if change == 'missing': del bad['output']['topics']
        if change == 'bad': bad['output']['topics'] = []
        if change == 'extra': bad['output']['topics'][0]['path'] = '../write'
        with pytest.raises(ValueError): worker.accept_result(req, bad, tmp_path/change)
        assert not (tmp_path/change).exists()


def test_topic_timeout_keeps_claim_and_never_repeats_native_call(tmp_path):
    from test_local_model_worker import request, run, classified
    req = request(); calls = []
    from test_pulse_reliability import MATERIAL
    # A material brief exercises the model extraction timeout; quiet briefs do not infer.
    material = MATERIAL
    def complete(**kw):
        calls.append(kw['model'])
        if kw['model'] == worker.MODELS['classify']: return json.dumps([{**classified(), 'classification':'material', 'relevance_score':2}])
        if kw['messages'][0]['content'].startswith('You are extracting'): raise TimeoutError('private response')
        return material
    result = worker.process(req, run(), tmp_path/'state', lambda r,w: worker.execute_request(r,w,complete))
    assert result['status'] == 'failed'
    assert len(calls) == 3
    assert worker.process(req, run(), tmp_path/'state', lambda *_: pytest.fail('repeated')) == result
    assert len(calls) == 3
    assert 'private response' not in json.dumps(result)


def test_legacy_weekly_preflight_remains_required(monkeypatch, tmp_path):
    monkeypatch.delenv('PERPLEXITY_API_KEY', raising=False)
    monkeypatch.delenv('PULSE_MODEL_BACKEND', raising=False)
    (tmp_path/'brief.md').write_text('weekly legacy input')
    result = CliRunner().invoke(ledger.main, ['--brief-file', str(tmp_path/'brief.md'),
                                            '--ledger-out', str(tmp_path/'ledger.json')])
    assert result.exit_code == 2
    assert not (tmp_path/'ledger.json').exists()
