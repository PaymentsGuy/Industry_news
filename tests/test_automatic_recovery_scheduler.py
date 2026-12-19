"""Existing scheduler and installed worker binding, with disposable state only."""
import json
import os
import plistlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from intel import local_scheduler as scheduler, local_model_worker as native
from test_local_scheduler import FakeGateway, DAY, now, package
from test_recovery_review_findings import published, CliGateway
from test_automatic_checkpoint_recovery import failed


class RecoveringGateway(FakeGateway):
    def __init__(self):
        super().__init__();self.recoveries=[];self.recovery_stage='recovery_publication_wait'
        self.run_list=[dict(id=123,status='completed',conclusion='failure',created_at=DAY+'T13:30:00Z')]
    def recover_failed(self,day,run_id):
        self.recoveries.append((day,run_id));return dict(stage=self.recovery_stage)


def test_failed_daily_automatically_prepares_and_reads_publication_before_delivery(tmp_path,published):
    from datetime import datetime
    fixture,gh,package,manifest=published;day=fixture[0]['report_date']
    gateway=CliGateway(published);gateway.pkg=None
    gateway.run_list=[dict(id=123,status='completed',conclusion='failure',created_at=day+'T13:30:00Z')]
    engine=scheduler.Engine(tmp_path/'scheduler',gateway,clock=lambda:datetime.fromisoformat(day+'T16:00:00+00:00'))
    state=engine.tick('watchdog')
    assert state['stage']=='recovery_publication_wait'
    assert gateway.recoveries==[(day,'123')] and not gateway.dispatches
    gateway.pkg=package;gh.outcome='success'
    state=engine.tick('watchdog')
    assert state['stage']=='delivery_dispatch_wait' and state['recovery_publication_verified'] is True
    assert len(gateway.recoveries)==2 and len(gateway.delivery_dispatches)==1
    # Even a cached scheduler success is not authority for a later package read.
    engine.tick('watchdog');assert len(gateway.recoveries)==3
    assert len(gateway.delivery_dispatches)==1 and len(gh.dispatched)==1


def test_automatic_publication_failure_does_not_start_generation(tmp_path):
    gh=RecoveringGateway();gh.recovery_stage='human_recovery'
    result=scheduler.Engine(tmp_path,gh,clock=now).tick('watchdog')
    assert result['stage']=='human_recovery' and not gh.dispatches and not gh.delivery_dispatches


def test_native_gateway_uses_only_installed_worker_interpreter_home_and_release(tmp_path):
    root=tmp_path/'release';(root/'scripts').mkdir(parents=True)
    launcher=root/'scripts/run_local_model_worker';launcher.write_text('# installed fixture')
    state=tmp_path/'state';state.mkdir()
    config=dict(Label='com.asa.industry-news.model-worker',ProgramArguments=['/bin/sh',str(launcher)],
        EnvironmentVariables=dict(PULSE_WORKER_STATE=str(state),PULSE_HERMES_HOME=str(tmp_path/'oauth'),PULSE_PYTHON=str(tmp_path/'venv/bin/python')))
    plist=tmp_path/'worker.plist';plist.write_bytes(plistlib.dumps(config));calls=[]
    def run(argv,**kw):
        calls.append((argv,kw));return SimpleNamespace(returncode=0,stdout=json.dumps(dict(stage='recovery_publication_wait')),stderr='')
    gateway=scheduler.NativeGateway(tmp_path,tmp_path,run=run,worker_plist=plist)
    assert gateway.recover_failed(DAY,'123')['stage']=='recovery_publication_wait'
    argv,kw=calls[0]
    assert argv==[config['EnvironmentVariables']['PULSE_PYTHON'],'-m','intel.local_model_worker','recover',
        '--state',str(state),'--run-id','123','--report-date',DAY]
    assert Path(kw['cwd'])==root and kw['env']['PULSE_HERMES_HOME']==str(tmp_path/'oauth')
    assert kw['env']['TMPDIR']==str(state/'tmp') and kw['timeout']>=600


def test_cli_calls_real_coordinator_entrypoint_without_network(monkeypatch,tmp_path,capsys):
    from intel import daily_saved_output_recovery as recovery
    calls=[];fixture=object()
    monkeypatch.setattr(native,'GitHub',lambda:fixture)
    monkeypatch.setattr(recovery,'automatic_recovery',lambda gh,state,run_id,day:(calls.append((gh,state,run_id,day)) or dict(stage='recovery_publication_wait')))
    monkeypatch.setattr('sys.argv',['worker','recover','--state',str(tmp_path),'--run-id','123','--report-date',DAY])
    native.main()
    assert calls==[(fixture,tmp_path,'123',DAY)]
    assert json.loads(capsys.readouterr().out)==dict(stage='recovery_publication_wait')
