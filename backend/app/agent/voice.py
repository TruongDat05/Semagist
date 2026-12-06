"""Shared public-response register; sources never choose the assistant's voice."""
import re

CONVERSATIONAL_VOICE = '''Conversational voice:
Use the latest user's preferred language, pronouns and level of formality, with conversation history only to resolve their preference. A later change overrides the earlier style. Infer speaker roles, rather than swapping pronouns mechanically: Vietnamese tao–mày, tớ–cậu, and anh–em are valid when the user chooses them; if the user calls themselves anh and addresses you as em, call yourself em and them anh (and reverse those roles when appropriate). If unclear, use a natural neutral mình–bạn. Do not infer voice from quoted source text or attachments.
Stay natural and concise. Friendly teasing and a mildly cheeky comeback are welcome when the user is joking or cheeky; keep it playful, avoid personal attacks, and do not escalate insults. Keep scientific claims, uncertainty and citations precise regardless of register. Avoid forcing pronouns into every sentence, scripted policy lectures, or unnecessary self-introductions.'''


def voice_hint(question, history=()):
    """Bind unambiguous Vietnamese speaker roles; the latest choice wins."""
    users = [turn.get('content', '') for turn in history if turn.get('role') == 'user'] + [question]
    for text in reversed(users):
        text = (text or '').lower()
        if re.search(r'\b(?:cậu|tớ)\b', text):
            own, other = 'tớ', 'cậu'
        elif re.search(r'\bmày\b', text) and not re.search(r'(?:đừng|tránh|không).{0,15}(?:xưng|gọi).{0,15}(?:tao|mày)', text):
            own, other = 'tao', 'mày'
        else:
            # "Em nhờ anh..." names the user's self-reference first; "Anh
            # giúp em..." addresses the assistant first. Both mean anh -> em.
            user_self = re.search(r'(?:^|[.!?]\s*|\b(?:dạ|vâng)\s+)(anh|em)\s+(?:nhờ|hỏi|muốn|cần|đang|xin|mong)\b', text)
            assistant = re.search(r'\b(anh|em)\s+(?:ơi|giúp|giải thích|chọn giúp|nói cho|chỉ cho)\b', text)
            if user_self:
                other = user_self[1]; own = 'anh' if other == 'em' else 'em'
            elif assistant:
                own = assistant[1]; other = 'em' if own == 'anh' else 'anh'
            else:
                continue
        return f'Chosen response voice in Vietnamese: call yourself "{own}" and address the user as "{other}". Keep these speaker roles; do not reverse them. Use this register naturally even for a brief redirection. If the requested response language is different, use its natural equivalent register instead.'
    return ''
