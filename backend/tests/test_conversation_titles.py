"""Conversation labels and credit activity share private, restorable chat metadata."""
from backend.app import credits, user_state
from backend.app.core.db import transaction
from backend.tests.test_confirmed_regressions import paper
import pytest


def seed_chat(paper, question, chat='chat_topic'):
    with transaction() as conn:
        conn.execute('INSERT INTO conversations(chat_id,owner_id,paper_id) VALUES (?,\'owner\',?)',(chat,paper))
        conn.execute('''INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,
            created_at,updated_at,deadline,chat_id,question) VALUES (?,'owner',?,?,'fp','completed','now','now','later',?,?)''',
            (chat+'_run',paper,chat+'_request',chat,question))


def test_history_uses_a_concise_topic_for_a_generic_paper_question(paper):
    seed_chat(paper,'giải thích cho tui về paper trên')
    row=user_state.conversations('owner')[0]
    assert row['title']=='Giải thích Regression'
    assert user_state.conversations('other')==[]


def test_wallet_returns_the_same_title_as_history_and_preserves_amounts(paper):
    seed_chat(paper,'giải thích cho tui về paper trên')
    credits.grant_credits('owner',1000,'topup','seed-budget')
    hold=credits.reserve_hold('owner','debit-op','chat-model',1000,100)
    credits.mark_dispatched(hold['hold_id'])
    settled=credits.settle_hold(hold['hold_id'],1000,100)
    with transaction() as conn:
        conn.execute('''INSERT INTO usage_ledger(owner_id,run_id,request_id,operation,provider,model,status,
            billing_attempt_id,created_at) VALUES('owner','chat_topic_run','chat_topic_request','chat','fixture','fixture','success',?,?)''',
            (hold['hold_id'],'2026-12-04T16:26:00+00:00'))
    activity=credits.wallet_summary('owner')['conversation_usage'][0]
    assert activity['title']==user_state.conversations('owner')[0]['title']
    assert activity['can_open'] is True and activity['paper_title']=='Regression'
    assert activity['credits_used']==settled['charged_microrc']/credits.MICRORC
    assert credits.wallet_summary('other')['conversation_usage']==[]


def test_generated_title_is_saved_once_and_stays_private(paper):
    from backend.app.conversation_titles import save_conversation_title,conversation_metadata
    from backend.app.core.db import get_connection
    seed_chat(paper,'Explain the key mechanism.')
    with transaction() as conn:
        save_conversation_title(conn,'owner','chat_topic','chat_topic_run','How self-attention works')
        save_conversation_title(conn,'owner','chat_topic','later_run','An unrelated follow-up')
    assert user_state.conversations('owner')[0]['title']=='How self-attention works'
    assert conversation_metadata(get_connection(),'other',['chat_topic'])=={}


def test_title_migration_names_old_chats_without_changing_questions_or_credits(paper):
    from backend.app.core.db import get_connection,init_db
    seed_chat(paper,'giải thích cho tui về paper trên')
    conn=get_connection()
    before=[tuple(row) for row in conn.execute('SELECT * FROM runs')]
    conn.execute('ALTER TABLE conversations DROP COLUMN title')
    conn.execute("DELETE FROM schema_migrations WHERE name='phase11_conversation_titles_v1'")
    conn.commit()
    init_db()
    assert user_state.conversations('owner')[0]['title']=='Giải thích Regression'
    assert before==[tuple(row) for row in conn.execute('SELECT * FROM runs')]
    assert not conn.execute('PRAGMA foreign_key_check').fetchall()


def test_profile_question_and_generic_explanation_get_distinct_topics():
    from backend.app.conversation_titles import fallback_title
    assert fallback_title('bạn biết tôi làm về mảng nào k','Agentic Geometric Perception')=='Hướng nghiên cứu của tôi'
    assert fallback_title('giải thích cho tui về paper trên','EvEgoIMU: Event-based Egocentric-Inertial 3D Human Motion Capture')=='Giải thích EvEgoIMU'


def test_titles_are_short_and_invalid_model_metadata_uses_the_source_question():
    from backend.app.conversation_titles import display_title
    assert len(display_title('word '*100,'Explain self-attention'))<=100
    assert display_title('chat_deadbeef','Explain this paper','Transformer')=='Explaining Transformer'
    assert display_title('<script>bad</script>','Explain this paper','Transformer')=='Explaining Transformer'


@pytest.mark.asyncio
async def test_answer_pipeline_persists_scope_title_and_keeps_it_on_followup(paper,monkeypatch):
    from backend.app.agent import scope
    from backend.app.agent.scope import ResearchPlan
    from backend.app.agent.schemas import AgentRunRequest
    from backend.tests.test_chat_experience import finish
    calls=[]
    async def scoped(req,*args,**kwargs):
        calls.append(req.question)
        return ResearchPlan(scope='paper',paper_query='self attention',
            conversation_title='Understanding self-attention' if len(calls)==1 else 'A later question')
    monkeypatch.setattr(scope,'plan_research',scoped)
    first=await finish(AgentRunRequest(request_id='title-first',paper_id=paper,question='Explain self-attention'))
    assert first.status=='completed'
    assert user_state.conversations('owner')[0]['title']=='Understanding self-attention'
    second=await finish(AgentRunRequest(request_id='title-followup',paper_id=paper,
        chat_id=first.chat_id,question='How does it replace recurrence?'))
    assert second.status=='completed'
    assert len(calls)==2
    assert user_state.conversations('owner')[0]['title']=='Understanding self-attention'
