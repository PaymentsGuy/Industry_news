"""Provider-free regression: historical delivery versus current GitHub read health."""
import json
import socket
import subprocess

import pytest
from intel import local_scheduler as scheduler
from test_local_scheduler import DAY, FakeGateway, now, package


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError('live network forbidden in regression tests')
    monkeypatch.setattr(socket, 'create_connection', denied)


def broken_gateway(tmp_path, result=None, error=None):
    def run(*args, **kwargs):
        if error is not None:
            raise error
        return result
    return scheduler.NativeGateway(tmp_path/'repo', tmp_path/'vault', run=run)


def unreadable(tmp_path, *, code=1, out='', err='SECRET-STDERR', endpoint='repos/PaymentsGuy/Industry_news'):
    native = broken_gateway(tmp_path, subprocess.CompletedProcess([], code, out, err))
    return lambda day: native._api(endpoint)


def engine(tmp_path):
    gateway = FakeGateway()
    return scheduler.Engine(tmp_path, gateway, clock=lambda: now()), gateway


def test_completed_delivery_survives_failed_reverification_and_recovers_without_replay(tmp_path):
    eng, gw = engine(tmp_path)
    gw.pkg = package()
    initial = eng.tick('watchdog')
    completed = initial['stage_timestamps']['complete']
    gw.package = unreadable(tmp_path, out='<html>SECRET-BODY</html>')
    failed = eng.tick('watchdog')
    assert failed['stage'] == 'verification_unavailable'
    assert failed['verification_status'] == 'unavailable'
    assert failed['stage_timestamps']['complete'] == completed
    assert failed['github_read_failure']['category'] == 'unreadable_json'
    assert 'previously verified delivery' in gw.notifications[-1]
    assert 'generation failed' not in gw.notifications[-1]
    assert 'SECRET' not in json.dumps(failed) + ''.join(gw.notifications)
    eng.tick('watchdog')
    assert len(gw.notifications) == 1
    gw.package = lambda day: package()
    recovered = eng.tick('watchdog')
    assert recovered['stage'] == 'complete'
    assert recovered['verification_status'] == 'current'
    assert len(gw.notifications) == 2
    eng.tick('watchdog')
    assert len(gw.notifications) == 2
    assert not gw.dispatches and not gw.delivery_dispatches and not gw.refreshes


def test_failed_reverification_alerts_before_delivery_deadline(tmp_path):
    gw = FakeGateway()
    eng = scheduler.Engine(tmp_path, gw, clock=lambda: now('2026-10-30T13:45:00+00:00'))
    gw.pkg = package()
    eng.tick('watchdog')
    gw.package = unreadable(tmp_path)
    result = eng.tick('watchdog')
    assert result['stage'] == 'verification_unavailable'
    assert len(gw.notifications) == 1


def test_unverified_initial_read_is_still_error_not_complete(tmp_path):
    eng, gw = engine(tmp_path)
    gw.package = unreadable(tmp_path)
    value = eng.tick('watchdog')
    assert value['stage'] == 'error'
    assert value['github_read_failure']['category'] == 'empty_response'
    assert 'complete' not in value['stage_timestamps']
    assert not gw.dispatches


def test_legacy_complete_timestamp_does_not_authorize_missing_package_replay(tmp_path):
    eng, gw = engine(tmp_path)
    path = tmp_path/(DAY+'.json')
    tmp_path.mkdir(exist_ok=True)
    path.write_text(json.dumps({'day': DAY, 'stage': 'complete', 'stage_timestamps': {'complete': now().isoformat()}}))
    value = eng.tick('watchdog')
    assert value['stage'] == 'human_recovery'
    assert 'previously verified package' in value['error'].lower()
    assert not gw.dispatches and not gw.delivery_dispatches


def test_real_validation_failure_after_completion_is_not_telemetry_only(tmp_path):
    eng, gw = engine(tmp_path)
    gw.pkg = package()
    eng.tick('watchdog')
    gw.local_ok = False
    value = eng.tick('watchdog')
    assert value['stage'] == 'error'
    assert value['verification_status'] != 'current'
    assert 'Vault signature mismatch' in value['error']
    assert not gw.dispatches


@pytest.mark.parametrize('code,out,err,category,http_status', [
    (1, '', 'SECRET-STDERR', 'empty_response', None),
    (0, '<html>SECRET-BODY</html>', 'SECRET-STDERR', 'unreadable_json', None),
    (1, '{"message":"SECRET-BODY","status":"403"}', 'SECRET-STDERR (HTTP 403)', 'api_rejected', 403),
])
def test_native_read_diagnostic_is_bounded_and_secret_free(tmp_path, code, out, err, category, http_status):
    read = unreadable(tmp_path, code=code, out=out, err=err,
                      endpoint='repos/PaymentsGuy/Industry_news/contents/intel/'+DAY+'/delivery.json?SECRET-TOKEN=x')
    with pytest.raises(RuntimeError) as caught:
        read(DAY)
    diagnostic = getattr(caught.value, 'diagnostic', {})
    assert diagnostic.get('category') == category
    assert diagnostic['endpoint_kind'] == 'contents'
    assert diagnostic['returncode'] == code
    assert diagnostic['stdout_bytes'] == len(out.encode())
    assert diagnostic['stderr_bytes'] == len(err.encode())
    assert diagnostic.get('http_status') == http_status
    assert 'SECRET' not in json.dumps(diagnostic) + str(caught.value)


@pytest.mark.parametrize('error,category', [
    (subprocess.TimeoutExpired(['SECRET-COMMAND'], 60, output='SECRET'), 'timeout'),
    (OSError('SECRET-PATH'), 'command_unavailable'),
])
def test_native_timeout_and_os_failure_retain_fixed_categories(tmp_path, error, category):
    gw = broken_gateway(tmp_path, error=error)
    with pytest.raises(RuntimeError) as caught:
        gw._api('repos/PaymentsGuy/Industry_news')
    assert getattr(caught.value, 'diagnostic', {}).get('category') == category
    assert 'SECRET' not in str(caught.value)


def test_exact_contents_404_still_is_only_allowed_absence(tmp_path):
    response = subprocess.CompletedProcess([], 1, '{"message":"Not Found","status":"404"}', 'gh: Not Found (HTTP 404)')
    gw = broken_gateway(tmp_path, response)
    assert gw._api('repos/PaymentsGuy/Industry_news/contents/x', absent_ok=True) is None
    with pytest.raises(RuntimeError):
        gw._api('repos/PaymentsGuy/Industry_news/contents/x')
