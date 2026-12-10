"""Zero material means zero new ledger topics, even with duplicate references."""
from pathlib import Path
import pytest
from intel import local_model_worker as worker

QUIET = (Path(__file__).parent/'fixtures/local_model_worker/quiet-2026-11-30.md').read_text()

@pytest.mark.parametrize('references', [False, True])
def test_validated_zero_material_never_calls_extraction_model(references):
    brief = QUIET
    if references:
        brief = brief.replace('## References', '## Candidate disposition\n\nPreviously covered duplicate story. [REF 1]\n\n## References')
        brief += '\n1. Example, "Previously covered story", 2026-11-29. https://example.org/duplicate\n'
    calls=[]
    def complete(**kw):
        calls.append(kw)
        return '[{"topic_key":"duplicate_story"}]'
    assert worker.extract_daily_topics(brief, complete) == []
    assert calls == []

def test_invalid_brief_cannot_take_zero_material_shortcut():
    with pytest.raises(ValueError):
        worker.extract_daily_topics('**Material signals:** 0',lambda **_: pytest.fail('model called'))
