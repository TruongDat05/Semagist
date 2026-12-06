"""Short owner-scoped chat labels, with no extra inference request."""
import re


def clean_title(value):
    text = ' '.join(str(value or '').split()).strip(' #*`\"\'')
    if re.search(r'<[^>]*>|^(?:chat_|run_|hold_)', text, re.I):
        return ''
    if text.casefold() in {'conversation','chat','untitled','new chat','cuộc trò chuyện','hội thoại'}:
        return ''
    if len(text) > 100:
        text = text[:97].rsplit(' ',1)[0].rstrip(' ,;:') + '…'
    return text


def fallback_title(question, paper_title=''):
    text = re.sub(r'```[\s\S]*?```', '', str(question or '')).strip()
    text = re.sub(r'^(?:(?:xin chào|chào bạn|hello|hi)[!,. ]+)', '', text, flags=re.I)
    text = ' '.join(text.split()).strip(' ?.!')
    vietnamese = bool(re.search(r'[ăâđêôơưàáảãạầấẩẫậèéẻẽẹìíỉĩịòóỏõọùúủũụỳýỷỹỵ]|\b(?:tui|mình)\b', text, re.I))
    if re.search(r'(?:biết|nhớ).{0,25}(?:tôi|tui|mình).{0,30}(?:mảng|nghiên cứu|làm về)|my research (?:field|area|interests)',text,re.I):
        return 'Hướng nghiên cứu của tôi' if vietnamese else 'My research interests'
    subject = clean_title(str(paper_title or '').split(':',1)[0])
    patterns = (
        (r'^(?:hãy\s+|bạn\s+|please\s+)?(?:giải thích|explain)\s*', 'Giải thích', 'Explaining'),
        (r'^(?:hãy\s+|bạn\s+|please\s+)?(?:tóm tắt|summarize|summarise)\s*', 'Tóm tắt', 'Summary of'),
        (r'^(?:hãy\s+|please\s+)?(?:so sánh|compare)\s*', 'So sánh', 'Comparing'),
        (r'^(?:hãy\s+|please\s+)?(?:phân tích|analyze|analyse)\s*', 'Phân tích', 'Analyzing'),
    )
    for pattern,vi,en in patterns:
        match = re.match(pattern,text,re.I)
        if not match:
            continue
        topic = text[match.end():]
        topic = re.sub(r'^(?:(?:cho|giúp)\s+(?:tôi|tui|mình|em)\s*)?(?:(?:về|about|the meaning of)\s+)?','',topic,flags=re.I).strip(' ?.!')
        if not topic or re.fullmatch(r'(?:this |the )?(?:paper|bài báo)(?: này| trên)?',topic,re.I):
            topic = subject or ('paper' if vietnamese else 'the paper')
        return clean_title((vi if vietnamese else en) + ' ' + topic)
    text = re.sub(r'^(?:hãy|please|can you|could you)\s+','',text,flags=re.I)
    if text and len(text)>3:
        return clean_title(text[0].upper()+text[1:]) or subject or 'Research discussion'
    return clean_title(('Thảo luận ' if vietnamese else 'Discussing ') + subject) if subject else 'Research discussion'


def display_title(stored, question, paper_title=''):
    return clean_title(stored) or fallback_title(question,paper_title)


def conversation_metadata(conn, owner, chat_ids):
    if not chat_ids:
        return {}
    placeholders=','.join('?' for _ in chat_ids)
    rows=conn.execute('''SELECT c.chat_id,c.title,p.title AS paper_title,p.paper_id,
        (SELECT question FROM runs r WHERE r.chat_id=c.chat_id AND r.owner_id=c.owner_id
            AND TRIM(COALESCE(question,''))!='' ORDER BY created_at,rowid LIMIT 1) AS question
        FROM conversations c LEFT JOIN papers p ON p.paper_id=c.paper_id AND p.owner_id=c.owner_id
        WHERE c.owner_id=? AND c.chat_id IN (''' + placeholders + ')', (owner,*chat_ids)).fetchall()
    return {row['chat_id']:dict(title=display_title(row['title'],row['question'],row['paper_title']),
        paper_title=row['paper_title'] or '',can_open=row['paper_id'] is not None) for row in rows}


def save_conversation_title(conn, owner, chat_id, run_id, proposed=''):
    row=conn.execute('''SELECT c.title,p.title AS paper_title,
        (SELECT run_id FROM runs r WHERE r.chat_id=c.chat_id AND r.owner_id=c.owner_id
            ORDER BY created_at,rowid LIMIT 1) AS first_run,
        (SELECT question FROM runs r WHERE r.chat_id=c.chat_id AND r.owner_id=c.owner_id
            ORDER BY created_at,rowid LIMIT 1) AS question
        FROM conversations c JOIN papers p ON p.paper_id=c.paper_id AND p.owner_id=c.owner_id
        WHERE c.chat_id=? AND c.owner_id=?''',(chat_id,owner)).fetchone()
    if row and not row['title']:
        title=display_title(proposed if row['first_run']==run_id else '',row['question'],row['paper_title'])
        conn.execute("UPDATE conversations SET title=? WHERE chat_id=? AND owner_id=? AND title=''",(title,chat_id,owner))


def migrate_conversation_titles(conn):
    if 'title' not in {row['name'] for row in conn.execute('PRAGMA table_info(conversations)')}:
        conn.execute("ALTER TABLE conversations ADD COLUMN title TEXT NOT NULL DEFAULT ''")
    rows=conn.execute('''SELECT c.chat_id,c.owner_id,p.title AS paper_title,
        (SELECT question FROM runs r WHERE r.chat_id=c.chat_id AND r.owner_id=c.owner_id
            AND TRIM(COALESCE(question,''))!='' ORDER BY created_at,rowid LIMIT 1) AS question
        FROM conversations c LEFT JOIN papers p ON p.paper_id=c.paper_id AND p.owner_id=c.owner_id
        WHERE c.title='' ''').fetchall()
    for row in rows:
        if row['question']:
            conn.execute('UPDATE conversations SET title=? WHERE chat_id=? AND owner_id=?',
                (fallback_title(row['question'],row['paper_title']),row['chat_id'],row['owner_id']))
