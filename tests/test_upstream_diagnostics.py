"""No-network regressions for first-failure attribution and private checkpoints."""
import io
import json
from types import SimpleNamespace

import pytest

from intel import codex_inference as helper
from test_local_model_worker import module, request, run


def test_helper_failure_keeps_only_safe_type_and_http_status(monkeypatch, capsys):
    class UnauthorizedError(Exception):
        status_code = 401
    monkeypatch.setattr(helper.sys, 'stdin', io.StringIO(json.dumps({'model':'gpt-6-luna','messages':[]})))
    monkeypatch.setattr(helper, 'infer', lambda *_: (_ for _ in ()).throw(UnauthorizedError('SECRET provider body')))
    assert helper.main() == 1
    output = capsys.readouterr().out
    assert 'SECRET' not in output
    assert json.loads(output)['diagnostic'] == {'exception_class':'UnauthorizedError','http_status':401}


def test_completion_preserves_sanitized_helper_failure(tmp_path, monkeypatch):
    m = module(); (tmp_path/'config.yaml').touch()
    results = iter([SimpleNamespace(returncode=0, stdout=json.dumps(['python','-I','-c',"runpy.run_module('runpy', run_name='__main__', alter_sys=True)"])),
                    SimpleNamespace(returncode=1, stdout=json.dumps({'error':'codex_inference_failed','diagnostic':{'exception_class':'AuthenticationError','http_status':401,'body':'SECRET'}}))])
    monkeypatch.setattr(m.subprocess, 'run', lambda *a, **k: next(results))
    with pytest.raises(RuntimeError) as caught:
        m.hermes_completion(model='gpt-6-luna', messages=[], home=tmp_path)
    assert caught.value.diagnostic == {'exception_class':'AuthenticationError','http_status':401}
    assert 'SECRET' not in str(caught.value)


@pytest.mark.parametrize('stage,model', [('classification','gpt-6-luna'),('synthesis','gpt-6.1-sol'),('extraction','gpt-6.1-sol'),('validation',None),('dispatch_encoding',None)])
def test_process_retains_actual_safe_failure_without_changing_result_contract(tmp_path, stage, model):
    m = module(); req = request()
    def execute(*_):
        exc = RuntimeError('SECRET')
        exc.stage = stage; exc.model = model
        exc.diagnostic = {'exception_class':'RateLimitError','http_status':429,'body':'SECRET'}
        raise exc
    result = m.process(req, run(), tmp_path, execute)
    claim = json.loads((tmp_path/'claims/123.json').read_text())
    assert claim['diagnostic'] == {'stage':stage,'model':model,'exception_class':'RateLimitError','http_status':429,
                                   'error_code':'provider_rate_limited'}
    assert 'error_code' not in result['failure']
    assert 'SECRET' not in json.dumps(claim)
    assert set(result) == m.RESULT_KEYS
    m.validate_result(req, result)
    assert m.process(req, run(), tmp_path, execute) == result


def test_execute_preserves_call_before_classification_parsing_failure(tmp_path):
    m = module(); req = request()
    with pytest.raises(ValueError) as caught:
        m.execute_request(req, tmp_path, lambda **_: 'malformed completed response')
    assert caught.value.stage == 'classification'
    assert caught.value.model == 'gpt-6-luna'
    assert json.loads((tmp_path/'native/0001-response.json').read_text())['text'] == 'malformed completed response'
    assert json.loads((tmp_path/'native/0001-request.json').read_text())['model'] == 'gpt-6-luna'
