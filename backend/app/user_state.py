"""Owner-scoped profiles, durable research memory and conversation history."""
import hashlib
import json
import re
from difflib import SequenceMatcher
from datetime import datetime, timezone

from fastapi import HTTPException
from pydantic import BaseModel, Field

from backend.app.core.db import get_connection, transaction
from backend.app.core.schemas import EvidenceItem, SourceLocation
from backend.app.retrieval.bm25 import LuceneBM25, tokenize_text


MEMORY_CONTEXT_BYTES = 4500
AUTO_MEMORY_LIMIT = 60
AUTO_MEMORY_CHARACTERS = 24000
_NEGATIVE_MEMORY = re.compile(r"(?:do not|don't|never|không|đừng)\s+(?:\w+\s+){0,3}(?:remember|ghi nhớ|nhớ)|ne\s+mémorise\s+pas", re.I)
_EXPLICIT_MEMORY = re.compile(r'(?:please remember|hãy ghi nhớ|^(?:(?:bạn|sema)\s+)?(?:hãy )?(?:ghi nhớ|nhớ giúp|nhớ rằng|lưu vào bộ nhớ)\b|ghi nhớ (?:rằng|thiết lập|thông tin)|^remember (?:that|this|my)|mémorise (?:que|ce|mon))', re.I)
_RESEARCH_CONTEXT = re.compile(
    r'\b(?:my|our)\b.{0,100}\b(?:research|project|pilot|goal|dataset|experiment|budget|constraint|hypothesis)\b|'
    r'\b(?:I am|we are|I want to|we want to)\b.{0,100}\b(?:research|studying|develop|extend|explore|investigat|evaluat)|'
    r'(?:tôi|nhóm tôi|chúng tôi).{0,100}(?:nghiên cứu|phát triển|ý tưởng|thử nghiệm|dữ liệu|mục tiêu|dự án|chuyển hướng|tập trung)|'
    r'(?:nghiên cứu|dự án|mục tiêu|ngân sách).{0,60}(?:của tôi|của nhóm)|'
    r'(?:mon|notre|mein|unser|mi|nuestro).{0,50}(?:recherche|projet|forschung|projekt|investigación|proyecto)|'
    r'(?:我的|我们的).{0,30}(?:研究|项目|目标)', re.I)
_HYPOTHETICAL = re.compile(r'^(?:what if|suppose|imagine|hypothetically|giả sử|nếu như|ví dụ giả định)\b', re.I)
_SECRET = re.compile(r'(?:password|mật khẩu|api[_ -]?key|secret|access[_ -]?token)\s*[:=]|\bsk-[A-Za-z0-9]{12,}', re.I)
_CHANGED = re.compile(r'\b(?:now|no longer|instead|changed|update|abandoned?|stopped|maintenant|désormais|ahora|ya no|jetzt|nicht mehr)\b|bây giờ|hiện tại|không còn|thay đổi|chuyển sang|từ bỏ|现在|不再', re.I)
_SELF_REFERENCE = re.compile(r'\b(?:I|my|we|our|tôi|mình|chúng tôi|nhóm tôi|je|mon|ma|notre|ich|mein|unser|yo|mi|nuestro)\b|我', re.I)
_TRANSIENT_REQUEST = re.compile(r'^(?:hãy (?!ghi nhớ)|giải thích|tóm tắt|explain|summarize|compare|please explain|how |can you|could you)', re.I)


def _project_names(text):
    return {name.casefold() for name in re.findall(r'\b(?:project|pilot|dự án)\s+([\w-]+)',text,re.I)
            if len(name)>2 and name[0].isupper()}


class ProfileInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    research_area: str = Field(min_length=1, max_length=500)
    nationality: str = Field(min_length=1, max_length=100)
    memory_enabled: bool = True


def profile(owner):
    row = get_connection().execute("SELECT * FROM profiles WHERE owner_id=?", (owner,)).fetchone()
    data = dict(row) if row else dict(owner_id=owner, name='', research_area='', nationality='', memory_enabled=1)
    data['memory_enabled'] = bool(data['memory_enabled'])
    data['onboarded'] = all(data[key].strip() for key in ('name', 'research_area', 'nationality'))
    registered = get_connection().execute('SELECT email FROM accounts WHERE account_id=? AND verified=1', (owner,)).fetchone()
    if registered:
        data['verified_email'] = registered['email']
        data['onboarded'] = bool(data['name'].strip() and data['research_area'].strip())
    data['identities'] = [dict(r) for r in get_connection().execute(
        "SELECT provider, display_name FROM identities WHERE owner_id=? ORDER BY provider", (owner,))]
    return data


def update_profile(owner, value):
    values = {k: v.strip() if isinstance(v, str) else v for k, v in value.model_dump().items()}
    if not all(values[k] for k in ('name', 'research_area', 'nationality')):
        raise HTTPException(422, 'Please complete your name, research area and nationality.')
    with transaction() as c:
        c.execute('''INSERT INTO profiles(owner_id,name,research_area,nationality,memory_enabled) VALUES (?,?,?,?,?)
                     ON CONFLICT(owner_id) DO UPDATE SET name=excluded.name,research_area=excluded.research_area,
                     nationality=excluded.nationality,memory_enabled=excluded.memory_enabled''',
                  (owner, values['name'], values['research_area'], values['nationality'], values['memory_enabled']))
    return profile(owner)


def list_memories(owner, include_inactive=False):
    return [dict(r) for r in get_connection().execute(
        "SELECT * FROM memories WHERE owner_id=? AND (? OR is_active=1) ORDER BY updated_at DESC, memory_id", (owner, int(include_inactive)))]


def _compact_memories(conn, owner):
    rows = conn.execute('''SELECT memory_id,text FROM memories WHERE owner_id=? AND is_pinned=0
        AND is_active=1 ORDER BY updated_at DESC,memory_id''', (owner,)).fetchall()
    used = 0
    for index, row in enumerate(rows):
        used += len(row['text'])
        if index >= AUTO_MEMORY_LIMIT or used > AUTO_MEMORY_CHARACTERS:
            conn.execute('UPDATE memories SET is_active=0 WHERE memory_id=? AND owner_id=?', (row['memory_id'], owner))
    # Keep a small recoverable archive. Original chat transcripts are independent.
    conn.execute('''DELETE FROM memories WHERE owner_id=? AND is_pinned=0 AND is_active=0
        AND memory_id NOT IN (SELECT memory_id FROM memories WHERE owner_id=? AND is_pinned=0
            AND is_active=0 ORDER BY updated_at DESC,memory_id LIMIT 60)''', (owner, owner))


def _matching_memory(owner, quote, topic='', changed=False):
    """Consolidate clear restatements; changed numbers require an explicit update."""
    scored = []
    for note in list_memories(owner):
        if note['kind'] != 'user_context' or (not changed and topic and note['topic'] and topic != note['topic']):
            continue
        if note['is_pinned'] and not changed:
            continue
        if not changed and set(tokenize_text(quote)) != set(tokenize_text(note['text'])):
            continue
        same_project = changed and bool(_project_names(quote) & _project_names(note['text']))
        score = 1.0 if same_project else SequenceMatcher(None, quote.casefold(), note['text'].casefold()).ratio()
        if score >= .85:
            scored.append((score,note))
    scored.sort(key=lambda item: item[0], reverse=True)
    if scored and (len(scored) == 1 or scored[0][0] - scored[1][0] >= .05):
        return scored[0][1]
    return None


def save_memory(owner, text, kind='user_context', paper_id=None, run_id=None, label='User note', url=None,
                *, pinned=True, topic='', tags=(), paper_key='', paper_title='', replaces_id='', active=True):
    text = ' '.join(text.split())
    minimum = 2 if pinned and not run_id else 12
    if not minimum <= len(text) <= 2000:
        raise HTTPException(422, f'Research memories must contain {minimum}–2,000 characters.')
    now = datetime.now(timezone.utc).isoformat()
    key = 'mem_' + hashlib.sha256(f'{owner}:{kind}:{paper_id}:{text}'.encode()).hexdigest()[:24]
    with transaction() as c:
        existing = c.execute('SELECT text FROM memories WHERE memory_id=? AND owner_id=?', (key, owner)).fetchone()
        # A user may have edited the note associated with this content hash.
        while existing and existing['text'] != text:
            key = 'mem_' + hashlib.sha256(key.encode()).hexdigest()[:24]
            existing = c.execute('SELECT text FROM memories WHERE memory_id=? AND owner_id=?', (key, owner)).fetchone()
        if not existing and c.execute('SELECT COUNT(*) FROM memories WHERE owner_id=?', (owner,)).fetchone()[0] >= 500:
            expendable = c.execute('''SELECT memory_id FROM memories WHERE owner_id=? AND is_pinned=0
                ORDER BY is_active,updated_at,memory_id LIMIT 1''', (owner,)).fetchone()
            if not expendable:
                raise HTTPException(409, 'Memory is full. Remove an older note before adding another.')
            c.execute('DELETE FROM memories WHERE memory_id=? AND owner_id=?', (expendable['memory_id'],owner))
        replaced = c.execute('SELECT is_pinned FROM memories WHERE memory_id=? AND owner_id=?', (replaces_id, owner)).fetchone()
        if replaced and (pinned or not replaced['is_pinned']) and replaces_id != key:
            c.execute('UPDATE memories SET is_active=0 WHERE memory_id=? AND owner_id=?', (replaces_id, owner))
        c.execute('''INSERT INTO memories(memory_id,owner_id,kind,text,paper_id,source_run_id,source_label,
                source_url,created_at,updated_at,topic,tags_json,is_active,is_pinned,paper_key,paper_title)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(memory_id) DO UPDATE SET
                updated_at=excluded.updated_at,is_pinned=MAX(memories.is_pinned,excluded.is_pinned),
                is_active=CASE WHEN memories.is_pinned AND NOT excluded.is_pinned THEN memories.is_active ELSE excluded.is_active END,
                topic=CASE WHEN memories.topic='' THEN excluded.topic ELSE memories.topic END,
                tags_json=CASE WHEN excluded.tags_json!='[]' THEN excluded.tags_json ELSE memories.tags_json END''',
            (key, owner, kind, text, paper_id, run_id, label, url, now, now, topic[:80],
             json.dumps([str(tag)[:40] for tag in tags][:6], ensure_ascii=False), int(active), int(pinned), paper_key, paper_title))
        _compact_memories(c, owner)
    return key


def remember_result(owner, req, result, updates=(), memory_ids=()):
    """Store exact source quotations, never an unverified model paraphrase."""
    if not profile(owner)['memory_enabled'] or result.status.value not in ('completed', 'partial', 'needs_clarification'):
        return
    negative = _NEGATIVE_MEMORY.search(req.question)
    if negative or _SECRET.search(req.question):
        return
    explicit = bool(_EXPLICIT_MEMORY.search(req.question.strip()))
    remembered_user = False
    sources = {ev.passage_id: ev for ev in result.evidence}
    paper = get_connection().execute('SELECT title,canonical_url,arxiv_id,version FROM papers WHERE paper_id=? AND owner_id=?',
                                     (req.paper_id, owner)).fetchone()
    origin = dict(paper_key=paper['arxiv_id'] + ':' + paper['version'], paper_title=paper['title']) if paper else {}
    normalized_question = ' '.join(req.question.split())
    # Reuse the existing scope call's optional extraction; never trust a paraphrase.
    for update in list(updates)[:2]:
        quote = ' '.join(update.quote.split())
        if quote not in normalized_question:
            continue
        # Restore a short complete user sentence when the model selects only a
        # fragment, so project names and negation are not detached from the fact.
        for sentence in re.split(r'(?<=[.!?])\s+',normalized_question):
            if quote in sentence and len(sentence)<=600 and _SELF_REFERENCE.search(sentence):
                quote=sentence
                break
        if (_SECRET.search(quote) or _HYPOTHETICAL.search(quote) or _TRANSIENT_REQUEST.search(quote)
                or (not explicit and (quote.endswith('?') or not _SELF_REFERENCE.search(quote)))):
            continue
        if update.replaces_id and update.replaces_id not in memory_ids:
            continue
        changed = explicit or bool(_CHANGED.search(req.question))
        if not update.active and not changed:
            continue
        replaces_id = update.replaces_id if changed else ''
        replaced = get_connection().execute('SELECT is_pinned,topic FROM memories WHERE owner_id=? AND memory_id=?',
            (owner,replaces_id)).fetchone() if replaces_id else None
        if not replaces_id:
            replaced = _matching_memory(owner, quote, update.topic, changed)
            replaces_id = replaced['memory_id'] if replaced else ''
        try:
            save_memory(owner, quote, run_id=result.run_id, label='Earlier user-provided research context',
                url=paper['canonical_url'] if paper else None, pinned=explicit or bool(replaced and replaced['is_pinned']), topic=update.topic,
                tags=update.tags, replaces_id=replaces_id, active=update.active, **origin)
            remembered_user = True
        except HTTPException:
            continue
    for candidate in result.memory_candidates[:3]:
        quote = ' '.join(candidate.quote.split())
        text, paper_id, label, url = req.question, None, 'Earlier user-provided research context', None
        if candidate.kind == 'paper_knowledge':
            source = sources.get(candidate.evidence_id)
            if not source or source.source_type != 'paper' or source.paper_id != req.paper_id or not paper or source.passage_id.startswith(('mem_','profile_','chat_','img_')):
                continue
            text, paper_id, label, url = source.text, req.paper_id, paper['title'], paper['canonical_url']
        if quote not in ' '.join(text.split()):
            continue
        try:
            if _SECRET.search(quote):
                continue
            save_memory(owner, quote, candidate.kind, paper_id, result.run_id, label,
                url or (paper['canonical_url'] if paper else None), pinned=explicit, **origin)
            remembered_user |= candidate.kind == 'user_context'
        except HTTPException:
            continue  # A full memory library must not discard an otherwise usable answer.
    # Explicit research-memory commands do not depend on the model reproducing
    # a quote perfectly. Keep the user's original request, never its paraphrase.
    if explicit and not remembered_user:
        try:
            if not _SECRET.search(req.question):
                save_memory(owner,req.question,run_id=result.run_id,label='Explicitly remembered user research request',
                    url=paper['canonical_url'] if paper else None, **origin)
        except HTTPException:
            pass
    elif not remembered_user:
        # Conservative fallback when a provider omits optional metadata. Save
        # explicit research assertions, not every question or an AI suggestion.
        for sentence in re.split(r'(?<=[.!?])\s+|\n+', req.question)[:8]:
            quote = sentence.strip()
            if (12 <= len(quote) <= 600 and not quote.endswith('?') and _RESEARCH_CONTEXT.search(quote)
                    and not _HYPOTHETICAL.search(quote) and not _TRANSIENT_REQUEST.search(quote) and not _SECRET.search(quote)):
                try:
                    replaced = _matching_memory(owner,quote,changed=bool(_CHANGED.search(req.question)))
                    save_memory(owner,quote,run_id=result.run_id,label='Earlier user-provided research context',
                        url=paper['canonical_url'] if paper else None,pinned=bool(replaced and replaced['is_pinned']),
                        replaces_id=replaced['memory_id'] if replaced else '',**origin)
                except HTTPException:
                    pass
                break


def personal_evidence(owner, question, paper_id=None):
    data = profile(owner)
    result = []
    if data['onboarded']:
        text = json.dumps({k: data[k] for k in ('name', 'research_area', 'nationality', 'memory_enabled')}, ensure_ascii=False)
        result.append(EvidenceItem(passage_id='profile_context', parent_passage_id='profile_context',
            text='User-provided research profile (do not infer language or beliefs from nationality): '+text,
            rank=1,score=1,section_heading='Research profile',section_path='User profile',locator=SourceLocation()))
    if not data['memory_enabled']:
        return result
    memories = list_memories(owner)
    if not memories:
        return result
    paper = get_connection().execute('SELECT title,arxiv_id,version FROM papers WHERE paper_id=? AND owner_id=?', (paper_id,owner)).fetchone() if paper_id else None
    query = question + (' ' + paper['title'] if paper else '')
    corpus = [tokenize_text(m['text'] + ' ' + m['paper_title'] + ' ' + m['tags_json']) for m in memories]
    scores = LuceneBM25(corpus).get_scores(tokenize_text(query)) if any(corpus) else [0]*len(memories)
    if paper:
        scores = [float(score) + (1 if m['paper_key'] == paper['arxiv_id'] + ':' + paper['version'] else 0) for m,score in zip(memories,scores)]
    selected = {i for i in sorted(range(len(memories)), key=lambda i: scores[i], reverse=True)[:3] if scores[i] > 0}
    selected.update([i for i,m in enumerate(memories) if m['kind'] == 'user_context'][:2])
    # Keep explicit preferences available even when newer automatic notes match no query terms.
    pinned = [i for i, m in enumerate(memories) if m['kind'] == 'user_context' and m['is_pinned']]
    selected.update(pinned[:8])
    for i in sorted(selected, key=lambda i: (scores[i], memories[i]['is_pinned'], memories[i]['updated_at']), reverse=True):
        memory = memories[i]
        result.append(EvidenceItem(passage_id=memory['memory_id'],parent_passage_id=memory['memory_id'],
            text=f"Memory id: {memory['memory_id']}; topic: {memory['topic']}; recorded {memory['updated_at']}. Source: {memory['source_label']}\n"
                 + (f"Earlier paper: {memory['paper_title']} ({memory['source_url'] or memory['paper_key']}).\n" if memory['paper_title'] else '') + memory['text'],
            rank=len(result)+1,score=1,section_heading=memory['source_label'],section_path='Long-term research memory',
            locator=SourceLocation(xpath=memory['source_url']),paper_id=memory['paper_id']))
    return result


def memory_context(sources):
    """Bound private context independently of the scientific evidence budget."""
    parts, remaining = [], MEMORY_CONTEXT_BYTES
    for source in sources:
        encoded = source.text.encode('utf-8')
        if remaining < 80:
            break
        part = encoded[:max(0, remaining-2)].decode('utf-8', errors='ignore')
        parts.append(part)
        remaining -= len(part.encode('utf-8')) + 2
    return '\n\n'.join(parts)


def conversations(owner, query=''):
    from backend.app.conversation_titles import display_title
    rows = get_connection().execute('''SELECT c.chat_id,c.paper_id,c.title AS stored_title,p.title AS paper_title,p.canonical_url,
        p.arxiv_id,p.version,MIN(r.created_at) AS created_at,MAX(r.updated_at) AS updated_at,
        COUNT(r.run_id) AS turns,
        (SELECT question FROM runs f WHERE f.chat_id=c.chat_id AND f.owner_id=c.owner_id
          AND TRIM(COALESCE(question,''))!='' ORDER BY created_at,rowid LIMIT 1) AS title
        FROM conversations c JOIN papers p ON c.paper_id=p.paper_id
        JOIN runs r ON r.chat_id=c.chat_id AND r.owner_id=c.owner_id
        WHERE c.owner_id=? GROUP BY c.chat_id ORDER BY updated_at DESC''', (owner,)).fetchall()
    result=[]
    for row in rows:
        item=dict(row)
        item['title']=display_title(item.pop('stored_title'),item['title'],item['paper_title'])
        if query.casefold() in (item['title']+' '+item['paper_title']).casefold():
            result.append(item)
    return result


def conversation_detail(owner, chat_id):
    from backend.app.agent.runs import get_chat_state
    chat = get_chat_state(chat_id, owner)
    if not chat:
        raise HTTPException(404, 'Conversation not found')
    paper = get_connection().execute('''SELECT p.* FROM papers p JOIN conversations c ON c.paper_id=p.paper_id
        WHERE c.chat_id=? AND c.owner_id=?''', (chat_id, owner)).fetchone()
    rows = get_connection().execute('SELECT * FROM runs WHERE chat_id=? AND owner_id=? ORDER BY created_at',
                                    (chat_id, owner)).fetchall()
    run_ids = [r['run_id'] for r in rows if r['run_id']]
    votes = {}
    if run_ids:
        placeholders = ','.join('?' for _ in run_ids)
        try:
            for vrow in get_connection().execute(
                f"SELECT run_id, vote FROM user_feedback WHERE owner_id=? AND run_id IN ({placeholders}) AND vote IN ('like','dislike') ORDER BY id ASC",
                (owner, *run_ids),
            ).fetchall():
                votes[vrow['run_id']] = vrow['vote']
        except Exception:
            votes = {}
    messages = []
    for row in rows:
        if not row['question']:
            continue
        timestamp = int(datetime.fromisoformat(row['created_at']).timestamp()*1000)
        images = json.loads(row['images'] or '[]')
        messages.append(dict(id=row['run_id']+'_q',role='user',content=row['question'],timestamp=timestamp,
            attachments=[dict(id=f"{row['run_id']}_{i}",name=image['name'],dataUrl=image['data_url'],type='image',size=0)
                         for i,image in enumerate(images)]))
        row_status = row['status']
        answer_blocks = [] if row_status in ('queued', 'running', 'failed', 'cancelled') else json.loads(row['answer_blocks'] or '[]')
        evidence = [] if row_status in ('queued', 'running') else json.loads(row['evidence_ids'] or '[]')
        messages.append(dict(id=row['run_id']+'_a',role='assistant',content='',timestamp=timestamp,
            status=row_status,answerBlocks=answer_blocks,
            evidence=evidence,followUps=json.loads(row['follow_ups'] or '[]'),
            answeringMetadata=json.loads(row['answering_metadata']) if row['answering_metadata'] else None,
            limitations=row['limitations'],error=row['error_message'],
            userFeedback=votes.get(row['run_id']),
            stepProgress=json.loads(row['step_progress'] or '[]')))
        messages[-1]['researchOptions'] = json.loads(row['research_options'] or '{}') if 'research_options' in row.keys() else {}
    active = next((r['run_id'] for r in reversed(rows) if r['status'] in ('queued','running')),None)
    from backend.app.core.public import public_payload
    return public_payload(dict(budget=chat,messages=messages,paper_id=paper['paper_id'],canonical_url=paper['canonical_url'],active_run_id=active))
