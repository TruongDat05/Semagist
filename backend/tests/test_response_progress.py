"""Public execution metrics survive polling/history without exposing hidden reasoning."""
import pytest
from backend.app.agent import runs
from backend.app.agent.schemas import AgentRunRequest
from backend.app.agent.progress import operation
from backend.app.cache.paper_store import store_paper_and_chunks
from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput
from backend.app.retrieval.chunking import chunk_paper


def test_operation_measures_real_duration_and_marks_interruption(monkeypatch):
    clock = iter([10, 10.123])
    monkeypatch.setattr('backend.app.agent.progress.time.monotonic', lambda: next(clock))
    events = []
    with pytest.raises(RuntimeError):
        with operation(events.append, 'retrieval', 'Reading the caption'):
            raise RuntimeError('interrupted')
    assert [event['phase'] for event in events] == ['started', 'failed']
    assert events[-1]['duration_ms'] == 123
    assert 'completed' not in [event['phase'] for event in events]


@pytest.mark.asyncio
async def test_worker_persists_acknowledgment_operations_summary_and_elapsed_metrics():
    owner, paper_id = 'response-progress-owner', 'response-progress-paper'
    paper = PaperIngestRequest(title='Research interface fixture', arxiv_id='2401.12345',
        canonical_url='https://arxiv.org/html/2401.12345',
        sections=[SectionInput(id='S1', heading='Results', path='Results', order=0)],
        paragraphs=[ParagraphInput(id='S1.p1', section_id='S1', section_path='Results',
            text='Figure 1 compares the baseline with the proposed method on the same evaluation task.',
            source_locator={'element_id': 'S1.p1'})])
    store_paper_and_chunks(paper_id, owner, paper, 'fixture-hash', chunk_paper(paper.paragraphs, paper_id=paper_id))
    response, _, _ = await runs.create_or_get_run(AgentRunRequest(request_id='response-progress', paper_id=paper_id,
        question='Explain Figure 1 using its caption.', external_search='off'), owner)
    task = runs._active_run_tasks.get((owner, response.run_id))
    if task:
        await task
    result = runs.get_run(response.run_id, owner)
    assert result.status.value in {'completed', 'partial'}, result.error_message
    steps = result.step_progress
    assert steps
    kinds = {step.event_type for step in steps}
    assert {'acknowledgment', 'reasoning_summary', 'activity', 'answer_streaming', 'evidence_verification', 'completion'} <= kinds
    acknowledgment = next(step for step in steps if step.event_type == 'acknowledgment')
    assert 'figure 1' in acknowledgment.message.lower()
    assert all(step.elapsed_ms is not None and step.elapsed_ms >= step.started_ms >= 0 for step in steps)
    completed_operations = [step for step in steps if step.event_type in {'activity', 'answer_streaming', 'evidence_verification'}]
    assert all(step.phase == 'completed' and step.duration_ms is not None for step in completed_operations)
    assert len({step.operation_id for step in steps}) == len(steps)
    assert steps[-1].event_type == 'completion'
