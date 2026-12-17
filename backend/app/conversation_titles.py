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


def _clean_paper_subject(paper_title):
    raw = str(paper_title or '').split(':', 1)[0]
    raw = re.sub(r'\$([^$]+)\$', lambda m: m.group(1), raw)
    raw = re.sub(r'\\(?:tau|alpha|beta|gamma|delta|theta|lambda|sigma|omega|mu|pi)\b', lambda m: m.group(0)[1:], raw, flags=re.I)
    raw = re.sub(r'\\[a-zA-Z]+', ' ', raw)
    raw = re.sub(r'[{}]', '', raw)
    subject = clean_title(raw)
    if len(subject) > 48:
        subject = subject[:45].rsplit(' ', 1)[0].rstrip(' ,;:-') + '…'
    return subject


def _is_vietnamese(text, language=None):
    if language == 'vi':
        return True
    if language and language != 'vi':
        return False
    return bool(re.search(
        r'[ăâđêôơưàáảãạầấẩẫậèéẻẽẹìíỉĩịòóỏõọùúủũụỳýỷỹỵ]|'
        r'\b(?:tui|mình|nì|gthich|về\s+j|nói\s+về|bài\s+này|bài\s+trên|hướng\s+đi)\b',
        text,
        re.I,
    ))


def topic_title(question, paper_title='', *, intent='analysis', language=None):
    """Build a concise thematic topic label (never a verbatim raw question)."""
    text = re.sub(r'```[\s\S]*?```', '', str(question or '')).strip()
    text = re.sub(r'^(?:(?:xin chào|chào bạn|hello|hi)[!,. ]+)', '', text, flags=re.I)
    text = ' '.join(text.split()).strip(' ?.!')
    vi = _is_vietnamese(text, language)
    subject = _clean_paper_subject(paper_title)

    if re.search(r'(?:biết|nhớ).{0,25}(?:tôi|tui|mình).{0,30}(?:mảng|nghiên cứu|làm về)|my research (?:field|area|interests)', text, re.I):
        return 'Hướng nghiên cứu của tôi' if vi else 'My research interests'

    # Ideation / new research directions
    if intent == 'ideas' or re.search(
        r'\b(?:propose|brainstorm|future\s+direction|next\s+step|new\s+direction|extension|extend\s+this|research\s+ideas?)\b|'
        r'hướng\s+(?:đi\s+)?mới|hướng\s+phát\s+triển|hướng\s+nghiên\s+cứu|đề\s+xuất|ý\s+tưởng\s+mở\s+rộng',
        text,
        re.I,
    ):
        base = 'Hướng nghiên cứu mới' if vi else 'Research directions'
        return clean_title(f'{base}: {subject}' if subject else base)

    # Attached image / visual figure inspection
    if re.search(
        r'^(?:analyze|explain|describe|read|inspect)\s+(?:the\s+)?(?:attached\s+)?(?:image|figure|diagram|chart|screenshot)|'
        r'\b(?:visualize|visual\s+analysis)\b|'
        r'phân\s+tích\s+(?:hình|ảnh|biểu\s+đồ|sơ\s+đồ)|giải\s+thích\s+(?:hình|ảnh)\s+(?:này|đính\s+kèm)',
        text,
        re.I,
    ):
        base = 'Phân tích hình ảnh' if vi else 'Visual figure analysis'
        return clean_title(f'{base}: {subject}' if subject else base)

    # Thematic section / aspect buckets
    aspect_rules = (
        (
            r'\b(?:method|methodology|step\s+by\s+step|architecture|pipeline|algorithm|how\s+(?:it|the\s+method|this\s+method)\s+works)\b|'
            r'phương\s+pháp|kiến\s+trúc|quy\s+trình|thuật\s+toán|từng\s+bước',
            'Phương pháp',
            'Method overview',
        ),
        (
            r'\b(?:key\s+contributions?|main\s+contributions?|novelty|contributions?)\b|đóng\s+góp\s+chính|điểm\s+mới',
            'Đóng góp chính',
            'Key contributions',
        ),
        (
            r'\b(?:limitations?|weakness(?:es)?|drawbacks?|failure\s+modes?|constraints?)\b|hạn\s+chế|nhược\s+điểm|điểm\s+yếu',
            'Hạn chế & giả định',
            'Limitations & assumptions',
        ),
        (
            r'\b(?:ablations?|experimental\s+results?|experiments?|evaluation|benchmarks?|baselines?)\b|thực\s+nghiệm|kết\s+quả\s+đánh\s+giá|ablation',
            'Kết quả thực nghiệm',
            'Experiments & results',
        ),
        (
            r'\b(?:conclusions?|takeaways?|future\s+work)\b|kết\s+luận',
            'Kết luận',
            'Conclusion & takeaways',
        ),
        (
            r'\b(?:abstract|introduction|motivation|problem\s+statement)\b|mở\s+đầu|động\s+lực|bài\s+toán',
            'Tổng quan bài toán',
            'Problem & motivation',
        ),
    )
    for pattern, vi_label, en_label in aspect_rules:
        if re.search(pattern, text, re.I):
            label = vi_label if vi else en_label
            return clean_title(f'{label}: {subject}' if subject else label)

    # Generic overview / explain / summarize / compare / analyze patterns
    patterns = (
        (r'^(?:hãy\s+|bạn\s+|please\s+|can\s+you\s+|could\s+you\s+)?(?:giải\s+thích|gthich|explain)\s*', 'Giải thích', 'Explaining'),
        (r'^(?:hãy\s+|bạn\s+|please\s+|can\s+you\s+|could\s+you\s+)?(?:tóm\s+tắt|summarize|summarise)\s*', 'Tóm tắt', 'Summary of'),
        (r'^(?:hãy\s+|please\s+)?(?:so\s+sánh|compare)\s*', 'So sánh', 'Comparing'),
        (r'^(?:hãy\s+|please\s+)?(?:phân\s+tích|analyze|analyse)\s*', 'Phân tích', 'Analyzing'),
    )
    generic_paper_re = re.compile(
        r'^(?:(?:this|the)\s+)?(?:paper|article|bài\s+báo|bài)(?:\s+(?:này|trên|nì|đó))?'
        r'(?:\s+(?:nói\s+về\s+(?:gì|j|cái\s+gì)|là\s+gì|như\s+thế\s+nào|dễ\s+hiểu))?$',
        re.I,
    )
    for pattern, vi_prefix, en_prefix in patterns:
        match = re.match(pattern, text, re.I)
        if not match:
            continue
        topic = text[match.end():]
        topic = re.sub(
            r'^(?:(?:cho|giúp)\s+(?:tôi|tui|mình|em|t)\s*)?(?:(?:về|about|the\s+meaning\s+of)\s+)?',
            '',
            topic,
            flags=re.I,
        ).strip(' ?.!')
        if not topic or generic_paper_re.fullmatch(topic):
            topic = subject or ('paper' if vi else 'the paper')
        return clean_title((vi_prefix if vi else en_prefix) + ' ' + topic)

    # Colloquial "paper này nói về gì / k hiểu bài này"
    if re.search(
        r'(?:paper|bài(?:\s+báo)?)\s*(?:này|trên|nì)?\s*(?:nói\s+về\s+(?:gì|j|cái\s+gì)|là\s+gì)|'
        r'(?:không|k|ko|chưa)\s+hiểu\s+(?:paper|bài)',
        text,
        re.I,
    ):
        if subject:
            return clean_title(('Tổng quan ' if vi else 'Overview of ') + subject)
        return 'Tổng quan bài báo' if vi else 'Paper overview'

    # Strip interrogative / conversational wrappers to produce a noun-phrase topic
    stripped = re.sub(
        r'^(?:hãy|bạn\s+có\s+thể|cho\s+(?:tôi|tui|mình|em)\s+hỏi|please|can\s+you|could\s+you|'
        r'what\s+(?:is|are|does|did)\s+(?:the\s+)?|how\s+(?:does|do|is|are)\s+(?:the\s+)?|'
        r'why\s+(?:does|do|is|are)\s+(?:the\s+)?|tell\s+me\s+about\s+)\s*',
        '',
        text,
        flags=re.I,
    )
    stripped = re.sub(
        r'\s*(?:nói\s+về\s+(?:gì|j|cái\s+gì)|là\s+gì|như\s+thế\s+nào|ra\s+sao|vậy|v|ạ|nhỉ|nhé|không|k)\s*$',
        '',
        stripped,
        flags=re.I,
    ).strip(' ?,.:;-!')
    if stripped and len(stripped) > 3:
        words = stripped.split()
        compact = ' '.join(words[:7])
        titled = clean_title(compact[0].upper() + compact[1:])
        if titled:
            return titled
    return clean_title(('Thảo luận ' if vi else 'Discussing ') + subject) if subject else ('Thảo luận bài báo' if vi else 'Research discussion')


def fallback_title(question, paper_title=''):
    return topic_title(question, paper_title)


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
