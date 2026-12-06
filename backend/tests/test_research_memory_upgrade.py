"""Source-bound research memory, bounded storage and cross-paper personalization."""
import uuid

import pytest

from backend.app.agent.schemas import AgentResult, AgentRunRequest, ResearchMemoryUpdate, RunState
from backend.app.core.db import get_connection, transaction
from backend.app.user_state import remember_result, save_memory, list_memories, personal_evidence
from backend.tests.test_confirmed_regressions import paper


def remember(paper, question, updates=(), memory_ids=(), status=RunState.COMPLETED):
    run_id = 'run_' + uuid.uuid4().hex
    with transaction() as conn:
        conn.execute('''INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,
            status,created_at,updated_at,deadline) VALUES (?,'owner',?,?,'memory-test',?,'now','now','later')''',
            (run_id,paper,run_id,status.value))
    result = AgentResult(run_id=run_id,paper_id=paper,status=status,serving_model='fixture')
    remember_result('owner',AgentRunRequest(request_id=run_id,paper_id=paper,question=question),
                    result,updates=updates,memory_ids=memory_ids)


def test_scope_metadata_updates_only_a_supplied_owned_fact(paper):
    old = save_memory('owner','My Orion research project uses alpha=0.375.',pinned=False,topic='orion-setting')
    quote = 'My Orion research project now uses alpha=0.5.'
    update = ResearchMemoryUpdate(quote=quote,topic='orion-setting',tags=['attention','calibration'],replaces_id=old)
    remember(paper,quote,[update],[old])
    active = list_memories('owner')
    assert len(active) == 1 and active[0]['text'] == quote
    assert len(list_memories('owner',include_inactive=True)) == 2
    assert active[0]['paper_title'] == 'Regression'
    assert active[0]['paper_key'] and active[0]['source_url'] == 'https://arxiv.org/html/reg'


def test_source_bound_update_cannot_archive_another_users_note(paper):
    other = save_memory('other','My Orion research project uses alpha=0.375.',pinned=False,topic='orion-setting')
    quote = 'My Orion research project now uses alpha=0.5.'
    remember(paper,quote,[ResearchMemoryUpdate(quote=quote,replaces_id=other)], [other])
    assert list_memories('other')[0]['memory_id'] == other
    assert list_memories('other')[0]['is_active']
    assert all(note['owner_id']=='owner' for note in list_memories('owner'))


def test_pinned_note_requires_a_user_change_before_replacement(paper):
    old = save_memory('owner','My Orion research project uses alpha=0.375.',topic='orion-setting')
    quote = 'My Orion research project uses alpha=0.5.'
    remember(paper,quote,[ResearchMemoryUpdate(quote=quote,topic='orion-setting',replaces_id=old)],[old])
    assert any(note['memory_id']==old for note in list_memories('owner'))
    changed = 'My Orion research project now uses alpha=0.6.'
    remember(paper,changed,[ResearchMemoryUpdate(quote=changed,topic='orion-setting',replaces_id=old)],[old])
    notes = list_memories('owner',include_inactive=True)
    assert not next(note for note in notes if note['memory_id']==old)['is_active']
    assert next(note for note in notes if note['text']==changed)['is_pinned']


def test_changed_research_setting_is_consolidated_without_optional_metadata(paper):
    remember(paper,'My Orion research project uses alpha=0.375.')
    remember(paper,'My Orion research project now uses alpha=0.5.')
    notes = list_memories('owner')
    assert len(notes)==1 and '0.5' in notes[0]['text']


def test_vietnamese_project_switch_updates_goal_without_saving_the_request(paper):
    remember(paper,'Tôi đang nghiên cứu RAG cho bảng dữ liệu trong dự án OrionMemoryProbe.')
    remember(paper,'Hiện tại tôi chuyển hướng dự án OrionMemoryProbe sang truy hồi trên đồ thị, không còn tập trung vào RAG cho bảng dữ liệu. Hãy giải thích ngắn paper này có thể liên quan thế nào đến mục tiêu mới của tôi.')
    notes=list_memories('owner')
    assert len(notes)==1 and 'đồ thị' in notes[0]['text']
    assert not notes[0]['text'].startswith('Hãy')


def test_similar_independent_experiments_are_not_merged(paper):
    remember(paper,'My research experiment on dataset Alpha reached 81 percent accuracy.')
    remember(paper,'My research experiment on dataset Bravo reached 81 percent accuracy.')
    assert len(list_memories('owner'))==2


@pytest.mark.parametrize('question',[
    'What if my research project used a different dataset?',
    'Suppose my research project uses attention for a hypothetical example.',
    'Please remember my research API_KEY=sk-this-is-a-private-test-key.',
    'Do not remember this. My research project uses attention.',
    'Explain the attention mechanism in this paper.',
])
def test_transient_hypothetical_sensitive_or_opt_out_context_is_not_saved(paper,question):
    remember(paper,question,[ResearchMemoryUpdate(quote=question)])
    assert list_memories('owner') == []


@pytest.mark.parametrize('status',[RunState.FAILED,RunState.CANCELLED,RunState.REFUSED])
def test_unsuccessful_runs_do_not_write_memory(paper,status):
    remember(paper,'My research goal is efficient attention.',status=status)
    assert list_memories('owner') == []


def test_clear_user_goal_is_remembered_even_when_answer_needs_clarification(paper):
    remember(paper,'My research goal is efficient attention for long documents.',status=RunState.NEEDS_CLARIFICATION)
    assert len(list_memories('owner'))==1


def test_fabricated_quote_is_not_admitted(paper):
    remember(paper,'Explain self-attention.',[ResearchMemoryUpdate(quote='My research experiment reached 99.9 percent accuracy.')])
    assert list_memories('owner') == []


def test_memory_disabled_stops_automatic_writes_and_retrieval(paper):
    save_memory('owner','My research goal is efficient attention.')
    with transaction() as conn:
        conn.execute("INSERT INTO profiles(owner_id,memory_enabled) VALUES('owner',0)")
    remember(paper,'My research project now studies graph retrieval.')
    assert len(list_memories('owner')) == 1
    assert not any(source.passage_id.startswith('mem_') for source in personal_evidence('owner','attention'))


def test_research_goal_keeps_paper_reference_when_source_is_deleted(paper):
    remember(paper,'My research goal is efficient attention for long documents.')
    with transaction() as conn:
        conn.execute('DELETE FROM papers WHERE paper_id=? AND owner_id=?',(paper,'owner'))
    notes = list_memories('owner')
    assert len(notes)==1 and notes[0]['paper_title']=='Regression'
    assert notes[0]['source_url']=='https://arxiv.org/html/reg'


def test_english_tags_retrieve_vietnamese_research_context(paper):
    key = save_memory('owner','Tôi đang nghiên cứu truy hồi thông tin trên bảng dữ liệu.',
                      pinned=False,tags=['table','retrieval','embedding'])
    for i in range(8):
        save_memory('owner',f'My unrelated research project number {i} studies network routing.',pinned=False)
    assert key in {source.passage_id for source in personal_evidence('owner','table embedding')}


def test_optional_bad_memory_metadata_does_not_break_research_routing():
    from backend.app.agent.scope import _normalize_scope_payload, ResearchPlan
    data = _normalize_scope_payload({'scope':'paper','memory_updates':[{'quote':7},None]},attachment_count=0)
    assert ResearchPlan.model_validate(data).memory_updates == []


def test_migration_preserves_old_text_and_protects_existing_notes(paper):
    from backend.app.core.db import init_db
    key = save_memory('owner','An existing research note must remain exactly as written.',paper_id=paper)
    conn = get_connection()
    for column in ('topic','tags_json','is_active','is_pinned','paper_key','paper_title'):
        conn.execute(f'ALTER TABLE memories DROP COLUMN {column}')
    conn.execute("DELETE FROM schema_migrations WHERE name='phase10_research_memory_v1'")
    conn.commit()
    init_db()
    note = next(note for note in list_memories('owner') if note['memory_id']==key)
    assert note['text']=='An existing research note must remain exactly as written.'
    assert note['is_active'] and note['is_pinned'] and note['paper_title']=='Regression'
    assert not conn.execute('PRAGMA foreign_key_check').fetchall()


@pytest.mark.asyncio
async def test_memory_storage_failure_does_not_discard_the_answer(paper,monkeypatch):
    from backend.app import user_state
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    def broken(*args,**kwargs):
        raise RuntimeError('isolated memory storage failure')
    monkeypatch.setattr(user_state,'remember_result',broken)
    response,_,_=await create_or_get_run(AgentRunRequest(request_id='memory-failure',paper_id=paper,question='What replaces recurrence?'),'owner')
    await _active_run_tasks[('owner',response.run_id)]
    result=get_run(response.run_id,'owner')
    assert result.status in (RunState.COMPLETED,RunState.PARTIAL)
    assert result.answer_blocks
