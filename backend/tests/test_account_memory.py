"""Research profiles and memory/history remain private across session changes."""
import json
import httpx
import pytest

from backend.app.main import app
from backend.app.core.db import get_connection
from backend.app.agent.schemas import AgentRunRequest, MemoryCandidate
from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
from backend.app.providers.client import LLMClient as LLMGateway
from backend.app.user_state import profile, personal_evidence, update_profile, ProfileInput
from backend.tests.test_confirmed_regressions import paper


@pytest.mark.asyncio
async def test_ordinary_research_goal_is_saved_and_reaches_new_chat_answer(paper, monkeypatch):
    from backend.app.user_state import list_memories
    goal = 'My Orion research goal is efficient self-attention for long documents with alpha=0.375.'
    original_stream = LLMGateway.stream_markdown
    prompts = []
    async def stream(self, model, messages, **kwargs):
        prompts.append(str(messages))
        return await original_stream(self, model, messages, **kwargs)
    monkeypatch.setattr(LLMGateway, 'stream_markdown', stream)
    first, _, _ = await create_or_get_run(AgentRunRequest(request_id='ordinary-goal', paper_id=paper, question=goal), 'owner')
    await _active_run_tasks[('owner', first.run_id)]
    saved = list_memories('owner')
    assert any(goal in memory['text'] for memory in saved)
    assert saved[0]['source_url'] == 'https://arxiv.org/html/reg'
    assert saved[0]['paper_title'] == 'Regression'
    second, _, _ = await create_or_get_run(AgentRunRequest(request_id='new-chat', paper_id=paper, question='How does this method relate to my Orion pilot?'), 'owner')
    await _active_run_tasks[('owner', second.run_id)]
    assert 'alpha=0.375' in prompts[-1]
    assert 'Personal research context' in prompts[-1]
    assert personal_evidence('other', 'Orion') == []


def test_automatic_memory_budget_preserves_explicit_notes_and_ignores_inactive(paper):
    from backend.app.user_state import save_memory, list_memories
    pinned = save_memory('owner', 'Please retain this important research direction about table reasoning.')
    for i in range(75):
        save_memory('owner', f'My research project number {i} studies efficient attention in long documents.', pinned=False, topic=f'project-{i}')
    all_notes = list_memories('owner')
    assert any(note['memory_id'] == pinned and note['is_active'] for note in all_notes)
    assert sum(note['is_active'] and not note['is_pinned'] for note in all_notes) <= 60
    active_ids = {note['memory_id'] for note in all_notes if note['is_active']}
    assert all(source.passage_id in active_ids for source in personal_evidence('owner', 'research attention') if source.passage_id.startswith('mem_'))


def test_memory_context_has_a_byte_budget(paper):
    from backend.app.user_state import save_memory, memory_context, MEMORY_CONTEXT_BYTES
    for i in range(5):
        save_memory('owner', ('Nghiên cứu attention cho tài liệu dài. ' * 35) + str(i))
    context = memory_context(personal_evidence('owner', 'attention tài liệu'))
    assert len(context.encode()) <= MEMORY_CONTEXT_BYTES
    assert 'attention' in context


@pytest.mark.parametrize('question,expected',[
    ('Hãy ghi nhớ thiết lập Orion alpha=0.375 cho nghiên cứu của tôi.',True),
    ('Please remember that my Orion pilot uses alpha=0.375.',True),
    ('Do you remember my Orion setting from last time?',False),
    ("Do not remember this hypothetical Orion setting.",False),
    ('Đừng ghi nhớ thông tin nghiên cứu này.',False),
])
def test_explicit_research_memory_keeps_user_words_even_when_provider_omits_metadata(paper,question,expected):
    from backend.app.user_state import remember_result,list_memories
    from backend.app.agent.schemas import AgentResult,RunState
    req=AgentRunRequest(request_id='q',paper_id=paper,question=question)
    result=AgentResult(run_id='r',paper_id=paper,status=RunState.COMPLETED,serving_model='test')
    # No source run is needed for this unit: persist the valid fixture run first.
    c=get_connection();c.execute("INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline) VALUES ('r','owner',?,'q','x','completed','now','now','later')",(paper,));c.commit()
    remember_result('owner',req,result)
    memories=list_memories('owner')
    assert bool(memories)==expected
    if expected:assert memories[0]['text']==question


def test_recent_user_context_is_not_displaced_by_newer_paper_notes(paper):
    from backend.app.user_state import save_memory
    save_memory('owner','My long-term research goal is efficient table reasoning.')
    for i in range(3):
        save_memory('owner',f'Paper observation number {i} about a different topic.',kind='paper_knowledge',paper_id=paper)
    sources=personal_evidence('owner','Can we discuss my research direction?')
    assert any('efficient table reasoning' in source.text for source in sources)


@pytest.mark.asyncio
async def test_profile_memory_api_validation_and_owner_isolation():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as c:
        owner={'Authorization':'Bearer owner'}; other={'Authorization':'Bearer other'}
        assert (await c.get('/api/v1/account',headers=owner)).json()['onboarded'] is False
        value=dict(name='Linh',research_area='Graph retrieval',nationality='Vietnamese',memory_enabled=True)
        assert (await c.put('/api/v1/account/profile',headers=owner,json=value)).json()['onboarded']
        assert (await c.get('/api/v1/account',headers=other)).json()['name']==''
        assert (await c.put('/api/v1/account/profile',headers=owner,json={**value,'nationality':' '})).status_code==422
        note='Our Orion pilot uses alpha=0.375.'
        memory=(await c.post('/api/v1/account/memories',headers=owner,json={'text':note})).json()['memory_id']
        assert (await c.get('/api/v1/account/memories',headers=other)).json()==[]
        assert (await c.delete('/api/v1/account/memories/'+memory,headers=other)).status_code==404
        assert (await c.put('/api/v1/account/memories/'+memory,headers=owner,json={'text':' '*20})).status_code==422
        assert (await c.put('/api/v1/account/memories/'+memory,headers=owner,json={'text':'Our Orion pilot now uses alpha=0.5.'})).status_code==200
        assert (await c.get('/api/v1/account/memories',headers=owner)).json()[0]['text'].endswith('0.5.')
        assert (await c.delete('/api/v1/account/memories/'+memory,headers=owner)).status_code==200


@pytest.mark.asyncio
async def test_grounded_memory_survives_new_chat_without_leaking_other_sessions(paper,monkeypatch):
    update_profile('owner',ProfileInput(name='Linh',research_area='RAG',nationality='Vietnamese'))
    question='For our Orion pilot, set the damping factor alpha=0.375.'
    calls=[]
    original_scope=LLMGateway.generate_step
    original_stream=LLMGateway.stream_markdown
    async def generate(self,**kw):
        calls.append(('scope', kw))
        if self.expected_stage=='scope' and len(calls)>2:
            assert 'alpha=0.375' in str(kw['messages']) and 'Earlier user-provided' in str(kw['messages'])
        if self.expected_stage!='scope':
            assert 'mem_' not in str(getattr(self,'stage_payload',{}).get('view',{}))
        return await original_scope(self,**kw)
    async def stream(self,model,messages,**kw):
        calls.append(('stream', messages))
        evidence_prompt = messages[-1]['content'].split('=== Source Evidence ===')[-1]
        assert 'mem_' not in evidence_prompt
        if len(calls) > 2:
            assert 'alpha=0.375' in str(messages)
        res = await original_stream(self,model,messages,**kw)
        if len(calls)==2:
            res['memory_candidates']=[
                MemoryCandidate(kind='user_context',quote=question),
                MemoryCandidate(kind='paper_knowledge',quote='Self-attention replaces recurrence.',evidence_id='p1'),
                MemoryCandidate(kind='paper_knowledge',quote='The paper achieves an invented score of 99.9.',evidence_id='p1')]
        return res
    monkeypatch.setattr(LLMGateway,'generate_step',generate)
    monkeypatch.setattr(LLMGateway,'stream_markdown',stream)
    first,_,_=await create_or_get_run(AgentRunRequest(request_id='remember',paper_id=paper,question=question),'owner')
    await _active_run_tasks[('owner',first.run_id)]
    assert get_run(first.run_id,'owner').answer_blocks
    assert get_run(first.run_id,'owner').status.value in ('completed','partial')
    memories=get_connection().execute('SELECT * FROM memories WHERE owner_id=?',('owner',)).fetchall()
    assert len(memories)==2 and all('99.9' not in row['text'] for row in memories)
    second,_,_=await create_or_get_run(AgentRunRequest(request_id='recall',paper_id=paper,question='How does my Orion pilot relate to this method?'),'owner')
    await _active_run_tasks[('owner',second.run_id)]
    assert get_run(second.run_id,'owner').chat_id != get_run(first.run_id,'owner').chat_id
    assert get_run(second.run_id,'owner').status.value in ('completed','partial')
    assert len(calls)==4, 'Two turns use scope + stream; memory never adds an inference call'
    assert personal_evidence('other','Orion')==[]
    update_profile('owner',ProfileInput(name='Linh',research_area='RAG',nationality='Vietnamese',memory_enabled=False))
    assert all(not ev.passage_id.startswith('mem_') for ev in personal_evidence('owner','Orion'))


@pytest.mark.asyncio
async def test_history_restores_old_chats_and_images_and_deletes_only_owned_chat(paper):
    c=get_connection()
    for i in range(2):
        c.execute('INSERT INTO conversations(chat_id,owner_id,paper_id) VALUES (?,?,?)',(f'chat{i}','owner',paper))
        c.execute('''INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,
                     updated_at,deadline,chat_id,question,answer_blocks,images) VALUES (?,?,?,?,'x','completed',?,?,?,?,?,?,?)''',
                  (f'run{i}','owner',paper,f'q{i}',f'2026-11-20T00:00:0{i}+00:00',f'2026-11-20T00:00:0{i}+00:00','later',f'chat{i}',
                   f'Explain Orion step {i}',json.dumps([dict(text='A saved answer.',evidence_ids=['p1'])]),json.dumps([dict(name='chart.png',data_url='data:image/png;base64,AAA')]) ))
    c.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        owner={'Authorization':'Bearer owner'};other={'Authorization':'Bearer other'}
        result=(await client.get('/api/v1/account/chats',headers=owner)).json()
        assert [chat['chat_id'] for chat in result]==['chat1','chat0']
        assert (await client.get('/api/v1/account/chats',headers=other)).json()==[]
        assert (await client.get('/api/v1/account/chats/chat0',headers=other)).status_code==404
        restored=(await client.get('/api/v1/account/chats/chat0',headers=owner)).json()
        assert restored['messages'][0]['attachments'][0]['name']=='chart.png'
        assert restored['messages'][1]['answerBlocks'][0]['text']=='A saved answer.'
        assert (await client.delete('/api/v1/account/chats/chat0',headers=other)).status_code==404
        assert (await client.delete('/api/v1/account/chats/chat0',headers=owner)).status_code==200
        assert len((await client.get('/api/v1/account/chats',headers=owner)).json())==1
