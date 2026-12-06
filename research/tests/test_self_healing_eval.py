"""Official-schema fixture, isolated evaluation, stage replay and scoring checks."""
import json
from pathlib import Path
import pytest
from research.datasets.qasper import read_qasper,QasperSample,QasperAnnotation,map_evidence_to_paragraphs,select_questions
from research.evaluation.run_eval import evaluate_answering
from research.evaluation.metrics import answer_f1,paper_bootstrap
from research.evaluation.replay import ReplayError
FIXTURE=Path(__file__).parent/'fixtures/qasper-fixture-dev-v0.3.json'


def test_official_no_and_fully_mapped_annotation_association():
    papers,_=read_qasper(FIXTURE,'dev')
    assert papers[0]['questions'][1]['annotations'][0]['answer']=='No'
    assert len(select_questions(papers,2)[0]['questions'])==2
    sample=map_evidence_to_paragraphs(QasperSample(question_id='q',paper_id='p',question='?',annotations=[
        QasperAnnotation(answer='a',evidence=['known','missing']),QasperAnnotation(answer='b',evidence=['known'])]),
        [{'id':'p','text':'known'}])
    assert sample.reference_sets==[['p']]
    assert sample.annotations[0].mapping_status=='unmapped_or_ambiguous'
    ambiguous=map_evidence_to_paragraphs(sample,[{'id':'p','text':'known'},{'id':'other','text':'known'}])
    assert ambiguous.reference_sets==[]


def test_scoring_matches_worked_examples_and_paper_bootstrap():
    assert answer_f1('No',['Yes','No'])==1
    assert answer_f1('The alpha, beta',['alpha gamma'])==.5
    assert answer_f1('',[''])==0
    assert answer_f1('Unanswerable',['Unanswerable'])==1
    rows=[dict(question_id='q',paper_id='paper',answer_f1=1),dict(question_id='q2',paper_id='paper',answer_f1=1)]
    other=[{**r,'answer_f1':0} for r in rows]
    comparison=paper_bootstrap(rows,other,resamples=100)
    assert comparison['ci95']==[-1,-1] and comparison['quality_regression']


@pytest.mark.parametrize('method',['B0','B1','B2','P1'])
def test_four_methods_offline_gold_free_db_unchanged_and_pipeline_replay(tmp_path,monkeypatch,method):
    import socket
    from backend.app.core.config import get_settings
    from backend.app.core.db import get_connection
    monkeypatch.setattr(socket.socket,'connect',lambda *a,**kw:pytest.fail('Offline evaluation attempted a socket'))
    db=Path(get_settings().db_path);get_connection().execute('CREATE TABLE sentinel(value TEXT)');get_connection().commit()
    before=db.read_bytes()
    papers,checksum=read_qasper(FIXTURE,'dev')
    out=tmp_path/'first'
    metrics=evaluate_answering(papers,method=method,output_dir=out,source_checksum=checksum)
    assert metrics['total_questions']==4
    assert metrics['human_grounding']=='not_evaluated' and metrics['live_qa_latency']=='not_evaluated'
    rows=[json.loads(line) for line in (out/'results.jsonl').read_text().splitlines()]
    assert all(r['physical_calls'] <= (1 if method in {'B0','B1'} else 2 if method=='B2' else 4) for r in rows)
    for p in (out/'traces').glob('*.json'):
        trace=json.loads(p.read_text())
        for stage in trace['stages']:
            assert 'annotations' not in stage['input']
            assert 'reference_sets' not in json.dumps(stage['input'])
    replay=evaluate_answering(papers,method=method,mode='replay',output_dir=tmp_path/'replay',replay_dir=out,source_checksum=checksum)
    assert replay['answer_f1_itt']==metrics['answer_f1_itt']
    assert replay['physical_calls']==metrics['physical_calls']
    resumed=evaluate_answering(papers,method=method,output_dir=out,source_checksum=checksum,resume=True)
    assert resumed==metrics
    assert db.read_bytes()==before
    assert get_connection().execute('SELECT count(*) FROM papers').fetchone()[0]==0
    with pytest.raises(ValueError,match='different run'):
        evaluate_answering(papers,method=method,output_dir=out,source_checksum=checksum)
    bad=next((out/'traces').glob('*.json'));bad.write_text('{}')
    with pytest.raises(ReplayError,match='checksum'):
        evaluate_answering(papers,method=method,mode='replay',output_dir=tmp_path/'bad',replay_dir=out,source_checksum=checksum)


def test_changed_config_replay_fails_closed(tmp_path):
    papers,checksum=read_qasper(FIXTURE,'dev')
    out=tmp_path/'first'
    evaluate_answering(papers,output_dir=out,source_checksum=checksum)
    with pytest.raises(ReplayError,match='config_hash'):
        evaluate_answering(papers,output_dir=tmp_path/'replay',source_checksum=checksum,mode='replay',replay_dir=out,
                           config={'answering':{'initial_top_k':1}})


def test_complete_resume_never_reindexes_and_unresolved_attempt_blocks_resume(tmp_path,monkeypatch):
    from backend.app.providers.client import RetrievalClient
    papers,checksum=read_qasper(FIXTURE,'dev');out=tmp_path/'first'
    evaluate_answering(papers,output_dir=out,source_checksum=checksum)
    async def forbidden(*a,**kw): pytest.fail('A completed resume must not issue provider operations')
    monkeypatch.setattr(RetrievalClient,'get_embeddings',forbidden)
    result=evaluate_answering(papers,output_dir=out,source_checksum=checksum,resume=True)
    assert result['total_questions']==4
    (out/'inflight.json').write_text('{"unresolved_input_reserve":64000}')
    with pytest.raises(ValueError,match='unresolved usage/counters'):
        evaluate_answering(papers,output_dir=out,source_checksum=checksum,resume=True)


def test_human_labels_are_separate_from_internal_verifier_and_zero_claim_precision(tmp_path):
    from research.evaluation.qa_audit import export_blind_audit,import_human_judgments,summarize_human_judgments
    from research.evaluation.metrics import summarize_answering
    rows=[dict(identity_hash='identity',question_id='q',paper_id='p',method_id='P1',question='?',answer_blocks=[],evidence=[],
        status='failed',answer_f1=0,answering_metadata={'answer_outcome':None},wall_seconds=1,input_tokens=10,output_tokens=5,
        physical_calls=1,usage_estimated=True,all_unanswerable=True)]
    metrics=summarize_answering(rows,'replay')
    assert metrics['correct_abstention_rate']==0 and metrics['technical_failure_rate']==1
    assert metrics['internal_verifier_support_precision'] is None
    export_blind_audit(rows,tmp_path)
    assert (tmp_path/'human_judgments.jsonl').read_text()==''
    key=json.loads((tmp_path/'audit_key.json').read_text());aid=next(iter(key))
    (tmp_path/'labels.jsonl').write_text(json.dumps(dict(audit_id=aid,score=2,total_claims=0,supported_claims=0,completeness=0,
                                                      source_quotes=['No answer was released.']))+'\n')
    judgments=import_human_judgments(tmp_path/'labels.jsonl',tmp_path/'audit_key.json')
    summary=summarize_human_judgments(rows,judgments)
    assert summary['human_grounding'] is None and summary['human_completeness']==0


def test_missing_stage_and_changed_prompt_never_use_final_answer_as_replay(tmp_path):
    from research.evaluation.replay import PipelineReplay
    from backend.app.retrieval.context import digest
    import asyncio
    adapter=PipelineReplay([{'stages':[dict(stage='draft0',input_hash=digest([{'role':'user','content':'old'}]),
        output={'claims':[]},attempt={'input_tokens':10,'output_tokens':5})],'retrievals':[]}],'config','config')
    with pytest.raises(ReplayError,match='prompt hash'):
        adapter.expected_stage='draft0'
        asyncio.run(adapter.generate_step(model='chat-model',messages=[{'role':'user','content':'new prompt'}]))


def test_prepare_measures_actual_files_and_selects_requested_split(tmp_path):
    from scripts.prepare_qasper import prepare_dataset
    import hashlib
    raw=json.loads(FIXTURE.read_text());source=tmp_path/'raw.json';source.write_text(json.dumps({'dev':raw,'test':{'different-paper':next(iter(raw.values()))}}))
    first=prepare_dataset(source,'dev',tmp_path/'prepared',limit=2)
    assert first['sha256']==hashlib.sha256(source.read_bytes()).hexdigest()
    assert first['papers_sha256']==hashlib.sha256((tmp_path/'prepared/papers.json').read_bytes()).hexdigest()
    subset=json.loads((tmp_path/'prepared/subset-pilot.json').read_text())
    assert len(subset['question_ids'])==2 and subset['paper_ids']==['fixture-paper']
    test,_=read_qasper(source,'test')
    assert test[0]['paper_id']=='different-paper'
    with pytest.raises(ValueError,match='split/version/checksum'):
        read_qasper(source,'test',first)


def test_live_requires_provider_preflight_before_any_requests(tmp_path,monkeypatch):
    from backend.app.providers.client import RetrievalClient
    monkeypatch.setenv('API_KEY','fixture-unused')
    papers,checksum=read_qasper(FIXTURE,'dev')
    async def forbidden(*a,**kw): pytest.fail('Preflight must fail before provider operations')
    monkeypatch.setattr(RetrievalClient,'get_embeddings',forbidden)
    with pytest.raises(ValueError,match='provider-preflight'):
        evaluate_answering(papers,mode='live',output_dir=tmp_path/'live',source_checksum=checksum)


def test_longer_evidence_string_is_not_falsely_fully_mapped():
    sample=QasperSample(question_id='q',paper_id='p',question='?',annotations=[QasperAnnotation(answer='a',evidence=['known and another missing premise'])])
    assert map_evidence_to_paragraphs(sample,[{'id':'p','text':'known'}]).reference_sets==[]
