import { backendOrigin, privacyUrl } from '../api/environment';
/**
 * Lay out the paper-reading and question interface in the side panel.
 *
 * Coordinate usePaper, useAgentRun, Header, ConversationView, Composer,
 * and library to provide a polished conversational AI assistant.
 *
 * Support White and Dark themes, live custom appearance preferences,
 * final-only answers, multiline composer with IME safety, evidence-check progress,
 * and robust source citation navigation.
 */

import React, { useState, useMemo, useCallback, useEffect } from 'react';
import { readAccountToken, ACCOUNT_KEY } from '../api/account-session';
import { ApiClient } from '../api/client';
import { usePaper } from './usePaper';
import { useAgentRun, ChatMessage, ComposerAttachment } from './useAgentRun';
import { Header } from './Header';
import { ConversationView } from './ConversationView';
import { Composer } from './Composer';
import { ComparePapersBar, type ComparisonPaperOption } from './ComparePapersBar';
import { getBackendOrigin } from './credits';
import { AccountProfile, CreditSummary, EvidenceItem } from '../api/types';
import { PageType, JumpStatus } from '../messages';
import { saveNote } from './library';
import { IconLogo } from './Icons';
import { AccountPanel } from './AccountPanel';
import { HistoryPanel } from './HistoryPanel';
import { PaperNotesView } from './PaperNotesView';
import {
  appendClipToBlocks,
  type NotebookBlock,
} from './notebook/notebook-model';
import './notebook/notebook.css';
import {
  AppearancePreferences,
  ThemePreset,
  DEFAULT_PRESET_LIGHT,
  loadAppearancePreferences,
  saveAppearancePreferences,
  applyAppearanceToDOM,
} from './theme';

export const AuthenticatedReader: React.FC = () => {
  const client = useMemo(() => new ApiClient(), []);
  const [account, setAccount] = useState<AccountProfile | null>(null);
  const [error, setError] = useState('');
  const [appearance, setAppearance] = useState<AppearancePreferences>(DEFAULT_PRESET_LIGHT);

  // Initialize and apply appearance preferences, and sync across sidepanel/floating window
  useEffect(() => {
    void loadAppearancePreferences().then((loaded) => {
      setAppearance(loaded);
      applyAppearanceToDOM(loaded);
    });
    if (typeof chrome !== 'undefined' && chrome.storage?.onChanged) {
      const onStorage = (changes: Record<string, chrome.storage.StorageChange>, area: string) => {
        if (area === 'local' && (changes.semagist_ui_theme || changes.semagist_appearance_prefs)) {
          void loadAppearancePreferences().then((loaded) => {
            setAppearance(loaded);
            applyAppearanceToDOM(loaded);
          });
        }
      };
      chrome.storage.onChanged.addListener(onStorage);
      return () => chrome.storage.onChanged.removeListener(onStorage);
    }
  }, []);


  const refresh = useCallback(async () => {
    setError('');
    try {
      const next = await client.getAccount();
      // Unscoped legacy records remain local pending explicit ownership confirmation.
      setAccount(next);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [client]);

  useEffect(() => {
    void refresh();
    const listener = (changes: Record<string, chrome.storage.StorageChange>) => {
      if (changes[client.sessionStorageKey]) void refresh();
    };
    if (typeof chrome !== 'undefined') chrome.storage?.onChanged?.addListener(listener);
    return () => {
      if (typeof chrome !== 'undefined') chrome.storage?.onChanged?.removeListener(listener);
    };
  }, [refresh, client]);

  if (!account)
    return (
      <main className="panel-container account-loading">
        <span className="loading-logo-ring" aria-hidden="true">
          <IconLogo size={24} />
        </span>
        {error ? (
          <>
            <p role="alert">{error}</p>
            <button className="btn btn-secondary" onClick={() => void refresh()}>
              Reconnect
            </button>
          </>
        ) : (
          <p role="status">Opening your research workspace…</p>
        )}
      </main>
    );

  if (!account.onboarded)
    return (
      <main className="panel-container account-setup">
        <AccountPanel
          key={account.owner_id}
          client={client}
          account={account}
          onSaved={setAccount}
          refresh={refresh}
          onboarding
          appearance={appearance}
          onAppearanceChange={setAppearance}
        />
      </main>
    );

  return (
    <Workspace
      key={account.owner_id}
      client={client}
      account={account}
      onAccountSaved={setAccount}
      refreshAccount={refresh}
      appearance={appearance}
      onAppearanceChange={setAppearance}
    />
  );
};

const Workspace: React.FC<{
  client: ApiClient;
  account: AccountProfile;
  onAccountSaved: (account: AccountProfile) => void;
  refreshAccount: () => Promise<void>;
  appearance: AppearancePreferences;
  onAppearanceChange: (prefs: AppearancePreferences) => void;
}> = ({ client, account, onAccountSaved, refreshAccount, appearance, onAppearanceChange }) => {
  const {
    context,
    loading,
    analyzing,
    paperId,
    paperStatus,
    error: paperError,
    analyze,
    jump,
  } = usePaper(client, account.owner_id);

  const [view, setView] = useState<'chat' | 'notes' | 'history' | 'settings'>('chat');
  const [notebookBlocks, setNotebookBlocks] = useState<NotebookBlock[] | null>(null);

  const [chatRevision, setChatRevision] = useState(0);
  const [jumpFeedback, setJumpFeedback] = useState<string | null>(null);
  const [indexingTurn, setIndexingTurn] = useState<ChatMessage | null>(null);
  const indexingEpoch = React.useRef(0);
  const [saveFeedback, setSaveFeedback] = useState<string | null>(null);
  const [composerDraft, setComposerDraft] = useState<string>('');
  const [deepResearch, setDeepResearch] = useState<boolean>(false);
  const [credits, setCredits] = useState<CreditSummary | null>(null);
  const [comparisonPapers, setComparisonPapers] = useState<ComparisonPaperOption[]>([]);
  const [attachedPaperIds, setAttachedPaperIds] = useState<string[]>([]);
  const [editingTurn, setEditingTurn] = useState<{ index: number; originalText: string } | null>(null);
  const [dragOverWorkspace, setDragOverWorkspace] = useState(false);
  const [droppedImages, setDroppedImages] = useState<{ id: number; files: File[] } | null>(null);
  const dragDepthRef = React.useRef(0);
  const dropSeqRef = React.useRef(0);

  const refreshCredits = useCallback(async () => {
    try {
      const summary = await client.getCredits();
      if (summary && typeof summary.available_credits === 'number') {
        setCredits(summary);
      }
    } catch {
      // Supplemental credit summary never blocks the workspace.
    }
  }, [client]);

  useEffect(() => {
    void refreshCredits();
  }, [refreshCredits, account.owner_id]);

  // Load previously indexed papers from chat history for multi-paper comparison
  useEffect(() => {
    let active = true;
    void client
      .getChats()
      .then((chats) => {
        if (!active || !Array.isArray(chats)) return;
        const seen = new Set<string>();
        const options: ComparisonPaperOption[] = [];
        for (const chat of chats) {
          const pid = (chat.paper_id || '').trim();
          if (!pid || pid === paperId || seen.has(pid)) continue;
          seen.add(pid);
          const match = (chat.canonical_url || '').match(/(\d{4}\.\d{4,5}(?:v\d+)?)/);
          options.push({
            paperId: pid,
            title: chat.paper_title || chat.title || (match ? `arXiv:${match[1]}` : pid),
            arxivId: match?.[1],
          });
        }
        setComparisonPapers(options);
      })
      .catch(() => {
        // Supplemental comparison picker never blocks the workspace.
      });
    return () => {
      active = false;
    };
  }, [client, account.owner_id, paperId]);

  const toggleTheme = useCallback(() => {
    const nextTheme: ThemePreset =
      appearance.theme === 'light'
        ? 'dark'
        : 'light';
    const next: AppearancePreferences = {
      ...appearance,
      theme: nextTheme,
    };
    onAppearanceChange(next);
    applyAppearanceToDOM(next);
    void saveAppearancePreferences(next);
  }, [appearance, onAppearanceChange]);

  const {
    polling: agentPolling,
    activeStep: agentActiveStep,
    errorMessage: agentError,
    messages,
    startRun,
    cancelRun,
    resetConversation,
    retryLastTurn,
    restoreConversation,
    submitMessageFeedback,
    budget,
  } = useAgentRun({
    client,
    paperId,
    arxivId: context?.arxivId,
    version: context?.version,
    canonicalUrl: context?.canonicalUrl,
    ownerId: account.owner_id,
  });

  useEffect(() => {
    setJumpFeedback(null);
    setSaveFeedback(null);
    setEditingTurn(null);
    setAttachedPaperIds((prev) => prev.filter((id) => id !== paperId));
  }, [paperId]);

  useEffect(() => {
    setComposerDraft('');
    setEditingTurn(null);
    setIndexingTurn(null);
    return () => { indexingEpoch.current++; };
  }, [context?.canonicalUrl, context?.arxivId, context?.version, chatRevision]);

  const wasBusyRef = React.useRef(false);
  useEffect(() => {
    if (wasBusyRef.current && !agentPolling) {
      void refreshCredits();
    }
    wasBusyRef.current = agentPolling;
  }, [agentPolling, refreshCredits]);

  const handleAsk = async (
    queryText: string,
    attachments?: ComposerAttachment[]
  ) => {
    if (!queryText.trim() && (!attachments || attachments.length === 0)) return;
    setJumpFeedback(null);
    setSaveFeedback(null);

    let activeId = paperId;
    if (!activeId) {
      const epoch = ++indexingEpoch.current;
      const turn: ChatMessage = { id: 'indexing', role: 'user', content: queryText, attachments, timestamp: Date.now() };
      setIndexingTurn(turn);
      activeId = await analyze().catch(() => null);
      if (epoch !== indexingEpoch.current) return;
      if (!activeId) {
        setIndexingTurn({ ...turn, error: 'Could not index the paper. Check that it has fully loaded.' });
        return;
      }
    }
    setIndexingTurn(null);

    const editMessageIndex = editingTurn?.index;
    setEditingTurn(null);
    await startRun(queryText, attachments, activeId, {
      deepResearch,
      comparisonPaperIds: attachedPaperIds,
      editMessageIndex,
    });
  };

  const handleToggleComparisonPaper = useCallback((targetPaperId: string) => {
    setAttachedPaperIds((prev) =>
      prev.includes(targetPaperId)
        ? prev.filter((id) => id !== targetPaperId)
        : prev.length >= 3
          ? prev
          : [...prev, targetPaperId]
    );
  }, []);

  const handleEditUserMessage = useCallback((index: number, content: string) => {
    setEditingTurn({ index, originalText: content });
    setComposerDraft(content);
  }, []);

  const handleCancelEdit = useCallback(() => {
    setEditingTurn(null);
    setComposerDraft('');
  }, []);

  const handleJump = useCallback(
    async (item: EvidenceItem) => {
      setJumpFeedback(null);

      if (!context?.arxivId) return;

      const res = await jump({
        elementId: item.locator.element_id,
        selector: item.locator.selector,
        sectionId: item.section_id || item.locator.element_id,
        fingerprint: item.fingerprint || '',
        arxivId: context.arxivId,
        version: context.version || 'unknown',
      });

      if (res.status === JumpStatus.VERIFIED) {
        setJumpFeedback('Source paragraph verified and highlighted.');
      } else if (res.status === JumpStatus.SECTION_FALLBACK) {
        setJumpFeedback(`Navigated to section fallback (${res.fallbackSectionId}).`);
      } else {
        setJumpFeedback('Source location could not be verified in the active document.');
      }

      setTimeout(() => setJumpFeedback(null), 4000);
    },
    [context, jump]
  );

  const activePaperKey = context?.arxivId
    ? `${context.arxivId}${context.version && context.version !== 'unknown' ? context.version : ''}`
    : null;

  const handleSaveAnswerToNotes = async (text: string) => {
    if (!paperId || !context?.arxivId) return;
    try {
      await saveNote(account.owner_id, {
        paperId,
        arxivId: context.arxivId,
        version: context.version || 'unknown',
        title: paperStatus?.title || `arXiv:${context.arxivId}`,
        canonicalUrl: context.canonicalUrl || `https://arxiv.org/html/${context.arxivId}`,
        text,
        type: 'answer',
      });
      if (activePaperKey) {
        try {
          const doc = await client.getNotebook(activePaperKey);
          const nextBlocks = appendClipToBlocks(doc.blocks || [], text, { asQuote: true });
          await client.saveNotebook(activePaperKey, {
            paper_title: paperStatus?.title || `arXiv:${context.arxivId}`,
            canonical_url: context.canonicalUrl || `https://arxiv.org/html/${activePaperKey}`,
            blocks: nextBlocks,
          });
          setNotebookBlocks(nextBlocks);
        } catch {
          // Local backup already saved above.
        }
      }
      setSaveFeedback('Saved to this paper’s Notebook.');
    } catch {
      setSaveFeedback('Failed to save answer to notes.');
    }
    setTimeout(() => setSaveFeedback(null), 4000);
  };

  const isBusy = agentPolling || Boolean(indexingTurn && !indexingTurn.error);
  const displayError = paperError || agentError;
  const isCreditError = Boolean(
    displayError && /(credit|quota|balance|insufficient|hết hạn mức|top up)/i.test(displayError)
  );
  const lastMsg = messages.length > 0 ? messages[messages.length - 1] : null;
  const awaitingClarification = Boolean(
    !agentPolling && lastMsg?.role === 'assistant' && lastMsg.status === 'needs_clarification'
  );

  if (loading) {
    return (
      <main className="panel-container" role="main" aria-label="Loading Semagist">
        <header className="panel-header">
          <div className="header-brand">
            <span className="header-logo-wrap" aria-hidden="true">
              <IconLogo size={17} className="brand-logo" />
            </span>
            <h1 className="panel-title">Semagist</h1>
          </div>
        </header>
        <div className="empty-state-loading" role="status">
          <span className="activity-pulse-dot" aria-hidden="true" />
          <p className="description">Detecting arXiv paper context...</p>
        </div>
      </main>
    );
  }

  return (
    <main className="panel-container" role="main" aria-label="Semagist Research Assistant">
      <Header
        context={context}
        paperStatus={paperStatus}
        theme={appearance.theme}
        onToggleTheme={toggleTheme}
        onNewConversation={() => {
          resetConversation();
          setComposerDraft('');
          setEditingTurn(null);
          setAttachedPaperIds([]);
          setChatRevision((value) => value + 1);
          setView('chat');
        }}
        isBusy={isBusy}
        isAnalyzing={analyzing}
        activeStep={agentActiveStep}
        displayName={account.identities[0]?.display_name || account.name}
        account={account}
        credits={credits}
        onRefreshCredits={() => void refreshCredits()}
        onSignOut={() => void client.signOut().then(() => refreshAccount())}
        onHistory={() => setView(view === 'history' ? 'chat' : 'history')}
        onNotes={() => setView(view === 'notes' ? 'chat' : 'notes')}
        onSettings={() => setView(view === 'settings' ? 'chat' : 'settings')}
        view={view}
      />

      {(context?.pageType === PageType.HTML || context?.pageType === PageType.ABSTRACT) &&
        (view === 'chat' || view === 'notes') && (
          <div className="companion-mode-bar" role="tablist" aria-label="Paper workspace">
            <button
              type="button"
              role="tab"
              aria-selected={view === 'chat'}
              className={`companion-mode-tab ${view === 'chat' ? 'is-active' : ''}`}
              onClick={() => setView('chat')}
            >
              Ask Paper
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'notes'}
              className={`companion-mode-tab ${view === 'notes' ? 'is-active' : ''}`}
              onClick={() => setView('notes')}
            >
              Notebook
            </button>
          </div>
        )}

      {view !== 'chat' && view !== 'notes' && (
        <div className="page-toolbar">
          <button className="btn btn-ghost btn-sm" onClick={() => setView('chat')}>
            Back to chat
          </button>
        </div>
      )}

      {view === 'notes' && (
        <PaperNotesView
          client={client}
          ownerId={account.owner_id}
          paperKey={activePaperKey}
          paperTitle={paperStatus?.title || (context?.arxivId ? `arXiv:${context.arxivId}` : '')}
          canonicalUrl={context?.canonicalUrl || ''}
          initialMode={activePaperKey ? 'paper' : 'all'}
          externalBlocks={notebookBlocks}
          onExternalBlocksSynced={setNotebookBlocks}
        />
      )}

      {view === 'settings' && (
        <div className="settings-scroll">
          <AccountPanel
            client={client}
            account={account}
            onSaved={onAccountSaved}
            refresh={refreshAccount}
            appearance={appearance}
            onAppearanceChange={onAppearanceChange}
            credits={credits}
            onRefreshCredits={refreshCredits}
          />
        </div>
      )}

      {view === 'history' && (
        <HistoryPanel
          client={client}
          ownerId={account.owner_id}
          canonicalUrl={context?.canonicalUrl}
          onRestore={(saved) => {
            restoreConversation(saved);
            const last = [...saved.messages].reverse().find(message=>message.role==='assistant');
            setDeepResearch(Boolean(last?.researchOptions?.deep_research ?? last?.answeringMetadata?.deep_research));
            setAttachedPaperIds(last?.researchOptions?.comparison_paper_ids || []);
            setEditingTurn(null);
            setComposerDraft('');
            setChatRevision((value) => value + 1);
            setView('chat');
          }}
          onDeleted={(id, chatCanonicalUrl) => {
            if (budget.chat_id === id || (chatCanonicalUrl && context?.canonicalUrl === chatCanonicalUrl && (!budget.chat_id || budget.chat_id === id))) {
              resetConversation();
            }
          }}
        />
      )}

      {/* Global alert for paper/query errors (shown only in chat view) */}
      {view === 'chat' && displayError ? (
        <div className="alert alert-danger global-paper-alert" role="alert">
          <div className="global-paper-alert-body">{displayError}</div>
          {isCreditError && (
            <a
              href={`${getBackendOrigin()}/workspace?usage=1`}
              target="_blank"
              rel="noreferrer"
              className="btn btn-primary btn-sm global-paper-alert-cta"
            >
              Top up Credits
            </a>
          )}
        </div>
      ) : null}

      {/* Transient feedback toast */}
      {jumpFeedback ? (
        <div className="feedback-toast" role="status">
          {jumpFeedback}
        </div>
      ) : null}

      {saveFeedback ? (
        <div className="feedback-toast" role="status">
          {saveFeedback}
        </div>
      ) : null}

      {/* Unsupported or Abstract page guidance */}
      {view === 'chat' && context?.pageType === PageType.UNSUPPORTED ? (
        <div className="card notice-card" role="region" aria-label="Unsupported Page">
          <h3>Unsupported Page</h3>
          <p className="description">
            Please navigate to an arXiv HTML paper (e.g. <code>https://arxiv.org/html/...</code>) to use Semagist.
          </p>
        </div>
      ) : null}

      {view === 'chat' && context?.pageType === PageType.ABSTRACT ? (
        <div className="card notice-card" role="region" aria-label="arXiv Abstract Page">
          <h3>arXiv Abstract Page</h3>
          <p className="description">
            Semagist operates directly on arXiv HTML papers with full-text paragraph navigation.
          </p>
          {context.htmlUrl ? (
            <a href={context.htmlUrl} target="_blank" rel="noreferrer" className="btn btn-primary">
              Open HTML Version
            </a>
          ) : (
            <p className="description text-warning">
              No experimental HTML conversion is available for this paper.
            </p>
          )}
        </div>
      ) : null}

      {/* HTML Page flow */}
      {view === 'chat' && context?.pageType === PageType.HTML ? (
        <div
          className={`qa-workspace ${dragOverWorkspace ? 'is-drag-over' : ''}`}
          aria-label="Paper Assistant Workspace"
          onDragEnter={(event) => {
            if (event.dataTransfer?.types?.includes('Files')) {
              event.preventDefault();
              dragDepthRef.current += 1;
              setDragOverWorkspace(true);
            }
          }}
          onDragOver={(event) => {
            if (event.dataTransfer?.types?.includes('Files')) {
              event.preventDefault();
            }
          }}
          onDragLeave={(event) => {
            if (event.dataTransfer?.types?.includes('Files')) {
              event.preventDefault();
              dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
              if (dragDepthRef.current === 0) setDragOverWorkspace(false);
            }
          }}
          onDrop={(event) => {
            event.preventDefault();
            dragDepthRef.current = 0;
            setDragOverWorkspace(false);
            const imageFiles = Array.from(event.dataTransfer?.files || []).filter((file) =>
              /^image\/(png|jpeg|webp)$/i.test(file.type)
            );
            if (imageFiles.length > 0) {
              dropSeqRef.current += 1;
              setDroppedImages({ id: dropSeqRef.current, files: imageFiles });
            }
          }}
        >
          {dragOverWorkspace && (
            <div className="workspace-drop-overlay" aria-hidden="true">
              <div className="workspace-drop-card">
                <strong>Drop figures or equations to attach</strong>
                <span>PNG, JPEG, or WebP · up to 5 images</span>
              </div>
            </div>
          )}

          <ConversationView
            paperTitle={paperStatus?.title}
            arxivId={context?.arxivId || undefined}
            messages={indexingTurn ? [...messages, indexingTurn] : messages}
            onEditMessage={indexingTurn ? undefined : handleEditUserMessage}
            editingIndex={editingTurn?.index ?? null}
            exhausted={budget?.chat_exhausted}
            onJump={handleJump}
            onSaveAnswer={handleSaveAnswerToNotes}
            onFeedback={(messageId, vote) => void submitMessageFeedback(messageId, vote)}
            onRetry={() => retryLastTurn({ deepResearch, comparisonPaperIds: attachedPaperIds })}
            isBusy={isBusy}
            activeStep={agentActiveStep}
          />

          {indexingTurn && (indexingTurn.error ? (
            <div role="alert">{indexingTurn.error} <button type="button" disabled={analyzing}
              onClick={() => void handleAsk(indexingTurn.content, indexingTurn.attachments)}>Retry question</button></div>
          ) : <span role="status">Indexing the paper…</span>)}
          <ComparePapersBar
            papers={comparisonPapers}
            selectedIds={attachedPaperIds}
            onToggle={handleToggleComparisonPaper}
            onClear={() => setAttachedPaperIds([])}
            disabled={isBusy || budget?.chat_exhausted}
          />

          {/* Accessible Multiline Composer */}
          <Composer
            key={`${context?.canonicalUrl || context?.arxivId}:${context?.version || ''}:${chatRevision}`}
            onSend={handleAsk}
            onStop={indexingTurn ? () => { indexingEpoch.current++; setIndexingTurn(null); } : cancelRun}
            isBusy={isBusy}
            submitBlocked={analyzing}
            tokensUsed={budget?.tokens_used}
            tokenLimit={Math.max(
              ['pro', 'max', 'ultimate', 'unlimited'].includes(String(credits?.plan?.plan || '').toLowerCase()) ? 2_000_000 : 500_000,
              budget?.token_limit || 0,
            )}
            exhausted={budget?.chat_exhausted}
            usageEstimated={budget?.usage_estimated}
            draftText={composerDraft}
            onDraftChange={setComposerDraft}
            deepResearch={deepResearch}
            onToggleDeepResearch={setDeepResearch}
            awaitingClarification={awaitingClarification}
            editingMessage={Boolean(editingTurn)}
            onCancelEdit={handleCancelEdit}
            externalDroppedFiles={droppedImages}
            privacyHref={privacyUrl()}
          />
        </div>
      ) : null}
    </main>
  );
};


/** Anonymous reader surfaces never start ingestion or model work. */
export const App: React.FC = () => {
  const [token, setToken] = useState<string | null>(null);
  const [checking, setChecking] = useState(true);
  useEffect(() => {
    let generation = 0;
    let disposed = false;
    const origin = backendOrigin;
    const refresh = async () => {
      const current = ++generation;
      setChecking(true);
      try {
        const candidate = await readAccountToken(origin);
        const response = candidate ? await fetch(origin + '/api/v1/auth/me', { headers: { Authorization: 'Bearer ' + candidate } }) : null;
        if (!disposed && current === generation) setToken(response?.ok ? candidate : null);
      } catch { if (!disposed && current === generation) setToken(null); }
      finally { if (!disposed && current === generation) setChecking(false); }
    };
    void refresh();
    const change = (changes: Record<string, chrome.storage.StorageChange>, area: string) => {
      if (area === 'local' && Object.keys(changes).some(key => key.startsWith(ACCOUNT_KEY))) void refresh();
    };
    if (typeof chrome !== 'undefined') chrome.storage?.onChanged?.addListener(change);
    return () => { disposed = true; generation++; if (typeof chrome !== 'undefined') chrome.storage?.onChanged?.removeListener(change); };
  }, []);
  if (checking) return <main className="account-auth-gate" role="status">Opening your reading companion…</main>;
  if (!token) return <main className="account-auth-gate">
    <span className="loading-logo-ring" aria-hidden="true">
      <IconLogo size={28} />
    </span>
    <h1>Your reading companion</h1>
    <p>Sign in to Semagist to read, save, and annotate your research.</p>
    <p>Your Semagist website session connects this companion to the same account. Questions, paper passages, images you attach and notes are processed by Semagist to provide research features.</p>
    <a href={privacyUrl()} target="_blank" rel="noreferrer">Privacy and data use</a>
    <button type="button" onClick={() => void chrome.runtime.sendMessage({ type: 'OPEN_WORKSPACE' })}>Open Semagist website</button>
  </main>;
  return <AuthenticatedReader key={token} />;
};
