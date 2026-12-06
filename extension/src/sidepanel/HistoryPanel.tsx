import {useEffect,useRef,useState} from 'react';
import {ApiClient} from '../api/client';
import {ChatSummary,SavedConversation} from '../api/types';
import {ConversationView} from './ConversationView';

interface Props {
  client:ApiClient;
  ownerId:string;
  canonicalUrl?:string|null;
  onRestore:(chat:SavedConversation)=>void;
  onDeleted:(id:string,canonicalUrl?:string)=>void;
}

async function clearCachedExtensionChat(ownerId: string, chatId: string, canonicalUrl?: string): Promise<void> {
  if (typeof chrome === 'undefined') return;
  try {
    if (chrome.storage?.local && typeof chrome.storage.local.get === 'function') {
      const all = await chrome.storage.local.get(null);
      if (all && typeof all === 'object') {
        const matchingKeys: string[] = [];
        const ownedKey = canonicalUrl ? `semagist_chat_${ownerId}:${canonicalUrl}` : '';
        const legacyKey = canonicalUrl ? `semagist_chat_${canonicalUrl}` : '';
        for (const [key, value] of Object.entries(all)) {
          if (!key.startsWith('semagist_chat_')) continue;
          const storedChatId = (value as { budget?: { chat_id?: string | null } } | null)?.budget?.chat_id;
          if (storedChatId === chatId || ((key === ownedKey || key === legacyKey) && !storedChatId)) {
            matchingKeys.push(key);
          }
        }
        if (matchingKeys.length > 0 && typeof chrome.storage.local.remove === 'function') {
          await chrome.storage.local.remove(matchingKeys);
        }
      }
    }
  } catch {
    // Storage cleanup remains best-effort when extension storage is unavailable.
  }
  try {
    if (chrome.storage?.session && typeof chrome.storage.session.get === 'function') {
      const sessionData = await chrome.storage.session.get('semagist_active_agent_run');
      const activeRun = sessionData?.semagist_active_agent_run as { chatId?: string; paperUrl?: string } | undefined;
      if (activeRun && (activeRun.chatId === chatId || (canonicalUrl && activeRun.paperUrl === canonicalUrl && !activeRun.chatId))) {
        await chrome.storage.session.remove('semagist_active_agent_run');
      }
    }
  } catch {
    // Ignore session storage errors.
  }
}

export function HistoryPanel({client,ownerId,canonicalUrl,onRestore,onDeleted}:Props) {
  const [chats,setChats] = useState<ChatSummary[]>([]);
  const [query,setQuery] = useState('');
  const [selected,setSelected] = useState<SavedConversation|null>(null);
  const [loading,setLoading] = useState(true);
  const [deletingId,setDeletingId] = useState<string|null>(null);
  const [error,setError] = useState('');
  const [confirmDelete,setConfirmDelete] = useState<string|null>(null);
  const cancelBtnRef = useRef<HTMLButtonElement|null>(null);
  const deleteBtnRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const reload = async()=>setChats(await client.getChats());
  useEffect(()=>{reload().catch(e=>setError(e.message)).finally(()=>setLoading(false));},[client,ownerId]);
  useEffect(()=>{
    if(confirmDelete) cancelBtnRef.current?.focus();
  },[confirmDelete]);
  const open = async(chat:ChatSummary)=>{
    if(deletingId) return;
    setError('');setLoading(true);
    try {const saved=await client.getConversation(chat.chat_id);
      if(saved.canonical_url === canonicalUrl) onRestore(saved); else setSelected(saved);
    } catch(e){setError((e as Error).message);} finally{setLoading(false);}
  };
  const openPaper = async()=>{
    if(!selected)return;
    await chrome.storage.local.set({[`semagist_chat_${ownerId}:${selected.canonical_url}`]:{
      messages:selected.messages,budget:selected.budget,history:[],updatedAt:Date.now(),
    }});
    await chrome.tabs.create({url:selected.canonical_url});
  };
  const handleDelete = async(chat:ChatSummary)=>{
    if(deletingId) return;
    setDeletingId(chat.chat_id);
    setError('');
    try {
      await client.deleteConversation(chat.chat_id);
      await clearCachedExtensionChat(ownerId, chat.chat_id, chat.canonical_url);
      onDeleted(chat.chat_id, chat.canonical_url);
      setChats(prev => prev.filter(item => item.chat_id !== chat.chat_id));
      setConfirmDelete(null);
      await reload().catch(() => {});
    } catch(e) {
      setError((e as Error).message || 'Could not delete chat.');
    } finally {
      setDeletingId(null);
    }
  };
  if(selected)return <section className="history-reader"><div className="page-toolbar">
    <button type="button" className="btn btn-ghost btn-sm" onClick={()=>setSelected(null)}>Back to history</button>
    <button type="button" className="btn btn-secondary btn-sm" onClick={()=>void openPaper()}>Open paper to continue</button></div>
    <ConversationView messages={selected.messages} onFollowUp={()=>{}} exhausted
      onSelectEvidence={()=>{}} onJump={source=>{void chrome.tabs.create({url:selected.canonical_url+(source.locator.element_id ? '#'+encodeURIComponent(source.locator.element_id) : '')});}}
      onRetry={()=>{}} isBusy={false} activeStep={null}/></section>;
  const filtered=chats.filter(chat=>((chat.title||'')+' '+chat.paper_title).toLocaleLowerCase().includes(query.toLocaleLowerCase()));
  return <section className="history-panel" aria-label="Chat history"><div className="settings-heading"><h2>Chat history</h2><p className="description">Return to a research session, including chats from other papers.</p></div>
    <label className="sr-only" htmlFor="chat-history-search">Search chat history</label>
    <input id="chat-history-search" className="text-input" type="search" placeholder="Search chats and papers…" value={query} onChange={e=>setQuery(e.target.value)}/>
    {loading && <p className="description" role="status">Loading chats…</p>}
    {error && <p className="alert alert-danger" role="alert">{error}</p>}
    {!loading && !filtered.length && <p className="empty-state-copy">{query ? 'No matching chats.' : 'Your research conversations will appear here.'}</p>}
    <ul className="chat-history-list">{filtered.map(chat=>{
      const isConfirming = confirmDelete === chat.chat_id;
      const isDeleting = deletingId === chat.chat_id;
      return <li key={chat.chat_id} className="chat-history-item">
        <button type="button" className="chat-history-open" disabled={loading || deletingId !== null} onClick={()=>void open(chat)}><strong>{(chat.title||'Research chat').slice(0,100)}</strong>
          <span>{chat.paper_title}</span><small>{new Date(chat.updated_at).toLocaleDateString()} · {chat.turns} {chat.turns===1 ? 'turn' : 'turns'}</small></button>
        {isConfirming ? <div
            className="history-delete-confirm"
            role="group"
            aria-label={`Confirm deleting ${(chat.title||'Research chat').slice(0,60)}`}
            onKeyDown={e=>{if(e.key==='Escape'&&!isDeleting){e.preventDefault();setConfirmDelete(null);requestAnimationFrame(()=>deleteBtnRefs.current.get(chat.chat_id)?.focus());}}}
          ><p>Delete this chat? Long-term memories are kept separately.</p>
          <button ref={cancelBtnRef} type="button" className="btn btn-secondary btn-sm" disabled={isDeleting} onClick={()=>{setConfirmDelete(null);requestAnimationFrame(()=>deleteBtnRefs.current.get(chat.chat_id)?.focus());}}>Cancel</button>
          <button type="button" className="btn btn-secondary btn-sm danger-action" disabled={isDeleting} aria-busy={isDeleting||undefined} onClick={()=>void handleDelete(chat)}>{isDeleting ? 'Deleting…' : 'Delete chat'}</button></div>
          : <button
              ref={el=>{if(el)deleteBtnRefs.current.set(chat.chat_id,el);else deleteBtnRefs.current.delete(chat.chat_id);}}
              type="button"
              className="text-action history-delete"
              disabled={loading || deletingId !== null}
              aria-label={`Delete chat ${(chat.title||'').slice(0,60)}`}
              onClick={()=>{setError('');setConfirmDelete(chat.chat_id);}}
            >Delete</button>}
      </li>;
    })}</ul>
  </section>;
}
