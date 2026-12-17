/**
 * Manage durable runs, audited answer streaming, polling fallback, and history.
 *
 * Expose startRun, cancelRun, resetConversation, and retryLastTurn. Track the active run
 * in chrome.storage.session so that reopening the side panel recovers polling/streaming.
 *
 * Show executed evidence/draft/audit/recovery phases; ignore unverified answer deltas.
 * Fall back gracefully to polling when streaming is unavailable.
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import { ApiClient, ApiError } from '../api/client';
import { activityStep, isResearchEvent, isApprovedAnswerBlock, mergeStreamedEvidence, recordResearchStep, type ResearchStep } from '../api/research-progress';
import {
  AgentRunResponse,
  SavedConversation,
  GroundingSummary, ChatBudget, CHAT_TOKEN_LIMIT,
  AgentRunEvent,
  AnswerBlock,
  EvidenceItem,
  isTerminalRunStatus,
} from '../api/types';

export interface HistoryTurn {
  role: 'user' | 'assistant';
  content: string;
}

export interface ComposerAttachment {
  id: string;
  name: string;
  size: number;
  type: string;
  dataUrl?: string;
  textSnippet?: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: number;
  attachments?: ComposerAttachment[];
  status?: AgentRunResponse['status'];
  answerBlocks?: AnswerBlock[];
  followUps?: string[];
  evidence?: EvidenceItem[];
  answeringMetadata?: GroundingSummary | null;
  researchOptions?: { deep_research?: boolean; comparison_paper_ids?: string[] };
  servingModel?: string | null;
  fallbackReason?: string | null;
  limitations?: string | null;
  error?: string | null;
  userFeedback?: 'like' | 'dislike' | null;
  stepProgress?: ResearchStep[] | null;
  runId?: string | null;
  isStreaming?: boolean;
  isLiveDeepResearch?: boolean;
}

export interface UseAgentRunOptions {
  client: ApiClient;
  paperId: string | null;
  arxivId?: string | null;
  version?: string | null;
  canonicalUrl?: string | null;
  pollIntervalMs?: number;
  ownerId?: string;
}

export interface UseAgentRunReturn {
  budget: ChatBudget;
  runId: string | null;
  status: AgentRunResponse['status'] | null;
  polling: boolean;
  activeStep: string | null;
  answerBlocks: AnswerBlock[];
  evidence: EvidenceItem[];
  servingModel: string | null;
  fallbackReason: string | null;
  limitations: string | null;
  errorMessage: string | null;
  history: HistoryTurn[];
  // Conversational additions
  messages: ChatMessage[];
  startRun: (
    question: string,
    attachments?: ComposerAttachment[],
    overridePaperId?: string,
    options?: { deepResearch?: boolean; comparisonPaperIds?: string[]; editMessageIndex?: number }
  ) => Promise<void>;
  cancelRun: () => Promise<void>;
  resetConversation: () => void;
  retryLastTurn: (options?: { deepResearch?: boolean; comparisonPaperIds?: string[] }) => Promise<void>;
  restoreConversation: (conversation: SavedConversation) => void;
  submitMessageFeedback: (messageId: string, clickedVote: 'like' | 'dislike') => Promise<void>;
}

const EMPTY_BUDGET: ChatBudget = { chat_id: null, tokens_used: 0, token_limit: CHAT_TOKEN_LIMIT, usage_estimated: false, chat_exhausted: false };

const SESSION_STORAGE_KEY = 'semagist_active_agent_run';
const MAX_HISTORY_TURNS = 12; // 3 full round-trips (user + assistant)

function updateAssistant(messages: ChatMessage[], update: (message: ChatMessage) => ChatMessage): ChatMessage[] {
  const last = messages.at(-1);
  return last?.role === 'assistant' ? [...messages.slice(0, -1), update(last)] : messages;
}

export function useAgentRun({
  client,
  paperId,
  arxivId,
  version,
  canonicalUrl,
  pollIntervalMs = 800,
  ownerId,
}: UseAgentRunOptions): UseAgentRunReturn {
  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState<AgentRunResponse['status'] | null>(null);
  const [polling, setPolling] = useState(false);
  const [activeStep, setActiveStep] = useState<string | null>(null);
  const [answerBlocks, setAnswerBlocks] = useState<AnswerBlock[]>([]);
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [servingModel, setServingModel] = useState<string | null>(null);
  const [fallbackReason, setFallbackReason] = useState<string | null>(null);
  const [limitations, setLimitations] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryTurn[]>([]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);

  const [budget, setBudget] = useState<ChatBudget>(EMPTY_BUDGET);
  const chatIdRef = useRef<string | null>(null);
  const acceptBudget = useCallback((response: Partial<ChatBudget>) => {
    if (response.chat_id) chatIdRef.current = response.chat_id;
    setBudget(previous => ({ ...previous, ...Object.fromEntries(Object.entries(response).filter(([key, value]) => value !== undefined && ['chat_id', 'tokens_used', 'token_limit', 'usage_estimated', 'chat_exhausted'].includes(key))) }));
  }, []);

  const generation = useRef(0);
  const chatGeneration = useRef(0);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const isMountedRef = useRef(true);
  const currentPaperRef = useRef<string | null>(paperId);
  const activeQuestionRef = useRef<string>('');
  const activeDeepResearchRef = useRef<boolean>(false);
  const activeComparisonIdsRef = useRef<string[]>([]);
  const activeImagesRef = useRef<ComposerAttachment[]>([]);
  const messagesRef = useRef<ChatMessage[]>(messages);
  messagesRef.current = messages;

  // Stable conversation key for persisting and restoring chat history across tab switches
  const documentKey =
    canonicalUrl ||
    (arxivId ? `arxiv_${arxivId}` : null) ||
    (paperId ? `paper_${paperId}` : null);
  const conversationKey = documentKey && (ownerId ? `${ownerId}:${documentKey}` : documentKey);
  const activeKeyRef = useRef<string | null>(null);
  const [loadedConversationKey, setLoadedConversationKey] = useState<string | null>(null);
  const resetConversationRef = useRef<() => void>(() => {});

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      ++generation.current;
      isMountedRef.current = false;
      if (pollTimerRef.current) {
        clearTimeout(pollTimerRef.current);
      }
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
    };
  }, []);

  // Clear transient in-flight state when paperId changes
  useEffect(() => {
    if (currentPaperRef.current !== paperId) {
      ++generation.current;
      currentPaperRef.current = paperId;
      if (pollTimerRef.current) {
        clearTimeout(pollTimerRef.current);
      }
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
      setRunId(null);
      setStatus(null);
      setPolling(false);
      setActiveStep(null);
      setErrorMessage(null);

      // In environments without chrome.storage (like unit tests), clear chat state on paper change
      if (typeof chrome === 'undefined' || !chrome.storage?.local) {
        setAnswerBlocks([]);
        setEvidence([]);
        setServingModel(null);
        setFallbackReason(null);
        setLimitations(null);
        setHistory([]);
        setMessages([]);
        setBudget(EMPTY_BUDGET); chatIdRef.current = null;
      }

      if (typeof chrome !== 'undefined' && chrome.storage?.session) {
        chrome.storage.session.remove(SESSION_STORAGE_KEY).catch(() => {});
      }
    }
  }, [paperId]);

  // Load and restore saved chat history whenever paper/conversation changes
  useEffect(() => {
    if (activeKeyRef.current !== conversationKey) {
      ++generation.current;
      abortControllerRef.current?.abort();
      if (pollTimerRef.current) clearTimeout(pollTimerRef.current);
      activeKeyRef.current = conversationKey;
      setBudget(EMPTY_BUDGET); chatIdRef.current = null;
      const restoreEpoch = ++chatGeneration.current;
      setLoadedConversationKey(null);

      if (!conversationKey) {
        setMessages([]);
        setHistory([]);
        setAnswerBlocks([]);
        setEvidence([]);
        setServingModel(null);
        setFallbackReason(null);
        setLimitations(null);
        return;
      }

      if (typeof chrome !== 'undefined' && chrome.storage?.local) {
        const storageKey = `semagist_chat_${conversationKey}`;
        chrome.storage.local
          .get(storageKey)
          .then((data) => {
            if (activeKeyRef.current !== conversationKey || !isMountedRef.current || chatGeneration.current !== restoreEpoch) return;
            setLoadedConversationKey(conversationKey);
            const stored = data[storageKey];
            if (stored && Array.isArray(stored.messages) && stored.messages.length > 0) {
              setMessages(stored.messages.map((message: ChatMessage) => ['queued', 'running', 'cancelled', 'failed'].includes(message.status || '') ? {...message,content:'',answerBlocks:[]} : message));
              if (stored.budget) {
                acceptBudget(stored.budget);
                if (stored.budget.chat_id) client.getChatState(stored.budget.chat_id).then(latest => {
                  if (activeKeyRef.current === conversationKey && chatGeneration.current === restoreEpoch) acceptBudget(latest);
                }).catch((err) => {
                  if (activeKeyRef.current === conversationKey && chatGeneration.current === restoreEpoch && err instanceof ApiError && err.status === 404) {
                    resetConversationRef.current();
                  }
                });
              }
              setHistory(stored.history || []);
              setAnswerBlocks(stored.answerBlocks || []);
              setEvidence(stored.evidence || []);
              setServingModel(stored.servingModel || null);
              setFallbackReason(stored.fallbackReason || null);
              setLimitations(stored.limitations || null);
            } else {
              setMessages([]);
              setHistory([]);
              setAnswerBlocks([]);
              setEvidence([]);
              setServingModel(null);
              setFallbackReason(null);
              setLimitations(null);
            }
          })
          .catch(() => {
            if (activeKeyRef.current === conversationKey && isMountedRef.current) {
              setMessages([]);
              setHistory([]);
              setAnswerBlocks([]);
              setEvidence([]);
            }
          });
      }
    }
  }, [conversationKey]);

  // Persist completed / updated conversation to chrome.storage.local
  const lastSavedMsgCountRef = useRef(0);
  useEffect(() => {
    if (!conversationKey || activeKeyRef.current !== conversationKey || loadedConversationKey !== conversationKey) return;
    if (messages.length > 0 && typeof chrome !== 'undefined' && chrome.storage?.local) {
      const storageKey = `semagist_chat_${conversationKey}`;
      const writeNow = () => {
        lastSavedMsgCountRef.current = messages.length;
        chrome.storage.local
          .set({
            [storageKey]: {
              messages,
              history,
              answerBlocks,
              evidence,
              servingModel,
              fallbackReason,
              limitations,
              updatedAt: Date.now(),
              budget,
            },
          })
          .catch(() => {});
      };
      if (polling && messages.length === lastSavedMsgCountRef.current) {
        const timer = setTimeout(writeNow, 600);
        return () => clearTimeout(timer);
      }
      writeNow();
    }
  }, [
    conversationKey,
    loadedConversationKey,
    polling,
    budget,
    messages,
    history,
    answerBlocks,
    evidence,
    servingModel,
    fallbackReason,
    limitations,
  ]);

  // Session storage restoration on mount
  useEffect(() => {
    if (!paperId) return;
    const epoch = generation.current;

    if (typeof chrome !== 'undefined' && chrome.storage?.session) {
      chrome.storage.session
        .get(SESSION_STORAGE_KEY)
        .then((data) => {
          if (generation.current !== epoch || !isMountedRef.current) return;
          const stored = data[SESSION_STORAGE_KEY];
          if (
            stored &&
            stored.paperId === paperId &&
            stored.runId &&
            ['queued', 'running'].includes(stored.status)
          ) {
            setRunId(stored.runId);
            setStatus(stored.status);
            pollRun(stored.runId);
          }
        })
        .catch(() => {});
    }
  }, [paperId]);

  const updateSessionStorage = useCallback(
    (newRunId: string | null, newStatus: string | null) => {
      if (typeof chrome !== 'undefined' && chrome.storage?.session) {
        if (
          !newRunId ||
          isTerminalRunStatus(newStatus || '')
        ) {
          chrome.storage.session.remove(SESSION_STORAGE_KEY).catch(() => {});
        } else {
          chrome.storage.session
            .set({
              [SESSION_STORAGE_KEY]: {
                runId: newRunId,
                paperId,
                arxivId,
                version,
                status: newStatus,
              },
            })
            .catch(() => {});
        }
      }
    },
    [paperId, arxivId, version]
  );

  const pollRun = useCallback(
    async (targetRunId: string) => {
      const epoch = generation.current;
      if (pollTimerRef.current) {
        clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }

      setPolling(true);

      const check = async () => {
        if (!isMountedRef.current || generation.current !== epoch) return;

        try {
          const res = await client.getAgentRun(targetRunId);
          if (!isMountedRef.current || generation.current !== epoch) return;

          acceptBudget(res);
          setStatus(res.status);
          setServingModel(res.serving_model || null);
          setFallbackReason(res.fallback_reason || null);
          setLimitations(res.limitations || null);
          setErrorMessage(res.error_message || null);

          if (!['queued','running'].includes(res.status) && res.evidence) {
            setEvidence(res.evidence);
          }

          if (!['queued','running'].includes(res.status) && res.answer_blocks) {
            setAnswerBlocks(res.answer_blocks);
          }

          const terminal = isTerminalRunStatus(res.status);

          if (terminal) {
            setPolling(false);
            setActiveStep(null);
            updateSessionStorage(targetRunId, res.status);

            const answerText =
              res.answer_blocks?.map((b) => b.text).join('\n\n') || '';

            setMessages((prev) => {
              const updated = [...prev];
              const last = updated[updated.length - 1];
              if (last && last.role === 'assistant') {
                updated[updated.length - 1] = {
                  ...last,
                  status: res.status,
                  content: answerText,
                  answerBlocks: res.answer_blocks || [],
                  followUps: res.follow_ups || [],
                  evidence: res.evidence || [],
                  answeringMetadata: res.answering_metadata || null,
                  stepProgress: res.step_progress ?? last.stepProgress,
                  servingModel: res.serving_model || null,
                  fallbackReason: res.fallback_reason || null,
                  limitations: res.limitations || null,
                  error: res.error_message || null,
                  isStreaming: false,
                };
              }
              return updated;
            });

            // Record into conversational history if an answer was produced
            if (['completed', 'partial', 'needs_clarification'].includes(res.status) && res.answer_blocks?.length) {
              setHistory((prev) => {
                const updated = [...prev];
                if (activeQuestionRef.current) {
                  updated.push({ role: 'user', content: activeQuestionRef.current });
                }
                updated.push({ role: 'assistant', content: answerText });
                return updated.slice(-MAX_HISTORY_TURNS);
              });
            }
            return;
          }

          // In-progress status descriptions
          if (res.status === 'queued') {
            setActiveStep('Queued for processing...');
          } else if (res.status === 'running') {
            const phase = res.step_progress?.at(-1)?.message || 'Research in progress…';
            setActiveStep(phase);
            if (res.step_progress) setMessages(previous => updateAssistant(previous, message => ({...message, stepProgress: res.step_progress})));
          }

          updateSessionStorage(targetRunId, res.status);
          pollTimerRef.current = setTimeout(check, pollIntervalMs);
        } catch (err) {
          if (!isMountedRef.current || generation.current !== epoch) return;
          setPolling(false);
          setActiveStep(null);
          setErrorMessage((err as Error).message);
          setStatus('failed');
          updateSessionStorage(targetRunId, 'failed');
          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last && last.role === 'assistant') {
              updated[updated.length - 1] = {
                ...last,
                status: 'failed',
                error: (err as Error).message,
                isStreaming: false,
              };
            }
            return updated;
          });
        }
      };

      await check();
    },
    [client, pollIntervalMs, updateSessionStorage]
  );

  const startRun = useCallback(
    async (
      questionText: string,
      attachments?: ComposerAttachment[],
      overridePaperId?: string,
      options?: { deepResearch?: boolean; comparisonPaperIds?: string[]; editMessageIndex?: number }
    ) => {
      const targetPaperId = overridePaperId || paperId;
      if (budget.chat_exhausted) return;
      ++chatGeneration.current;
      setLoadedConversationKey(conversationKey);
      if (!targetPaperId || (!questionText.trim() && (!attachments || attachments.length === 0))) return;
      if (overridePaperId && currentPaperRef.current === null) {
        currentPaperRef.current = overridePaperId;
      }
      const epoch = ++generation.current;
      const useDeepResearch = Boolean(options?.deepResearch);
      const comparisonIds = (options?.comparisonPaperIds || [])
        .filter((id) => id && id !== targetPaperId)
        .slice(0, 3);
      const editIdx =
        typeof options?.editMessageIndex === 'number' &&
        options.editMessageIndex >= 0 &&
        options.editMessageIndex < messagesRef.current.length
          ? options.editMessageIndex
          : null;

      if (pollTimerRef.current) {
        clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }

      const trimmedQuestion = questionText.trim() || 'Analyze the attached image(s) in the context of this paper.';
      activeQuestionRef.current = trimmedQuestion;
      activeDeepResearchRef.current = useDeepResearch;
      activeComparisonIdsRef.current = comparisonIds;
      activeImagesRef.current = attachments || [];
      setAnswerBlocks([]);
      setEvidence([]);
      setServingModel(null);
      setRunId(null);
      setErrorMessage(null);
      setFallbackReason(null);
      setLimitations(null);
      setActiveStep('Starting research…');
      setPolling(true);

      const baseMessages = editIdx !== null ? messagesRef.current.slice(0, editIdx) : messagesRef.current;
      const effectiveHistory: HistoryTurn[] =
        editIdx !== null
          ? baseMessages
              .map((m) => ({
                role: m.role,
                content:
                  m.role === 'assistant'
                    ? (m.answerBlocks || []).map((b) => b.text).join('\n\n') || m.content
                    : m.content,
              }))
              .filter((turn) => turn.content.trim())
              .slice(-MAX_HISTORY_TURNS)
          : history.slice(-MAX_HISTORY_TURNS);

      if (editIdx !== null) {
        setHistory(effectiveHistory);
      }

      // Append user message with attachments and new in-flight assistant message
      const userMsgId = `u_${Date.now()}`;
      const asstMsgId = `a_${Date.now()}`;
      setMessages((prev) => {
        const prefix = editIdx !== null ? prev.slice(0, editIdx) : prev;
        return [
          ...prefix,
          {
            id: userMsgId,
            role: 'user',
            content: trimmedQuestion,
            attachments: attachments && attachments.length > 0 ? attachments : undefined,
            timestamp: Date.now(),
          },
          {
            id: asstMsgId,
            role: 'assistant',
            content: '',
            timestamp: Date.now(),
            status: 'queued',
            isStreaming: true,
            isLiveDeepResearch: useDeepResearch,
            researchOptions: {
              deep_research: useDeepResearch,
              ...(comparisonIds.length ? { comparison_paper_ids: comparisonIds } : {}),
            },
          },
        ];
      });

      const requestId = `req_agent_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
      const abortCtrl = new AbortController();
      abortControllerRef.current = abortCtrl;

      try {
        const res = await client.createAgentRun({
          request_id: requestId,
          paper_id: targetPaperId,
          question: trimmedQuestion,
          ...(attachments?.length ? {images:attachments.filter(i=>i.dataUrl).map(i=>({name:i.name,data_url:i.dataUrl!}))} : {}),
          chat_id: chatIdRef.current || undefined,
          history: effectiveHistory.map((turn) => ({ ...turn, content: turn.content.slice(0, 4096) })),
          ...(useDeepResearch ? { deep_research: true } : {}),
          ...(comparisonIds.length ? { comparison_paper_ids: comparisonIds } : {}),
        }, abortCtrl.signal, () => setActiveStep('Queued · Waiting for another question to finish…'));

        if (!isMountedRef.current || generation.current !== epoch) {
          client.cancelAgentRun(res.run_id).catch(() => {});
          return;
        }

        acceptBudget(res);
        setRunId(res.run_id);
        setStatus(res.status);
        updateSessionStorage(res.run_id, res.status);
        setMessages((previous) =>
          updateAssistant(previous, (message) => ({ ...message, runId: res.run_id })),
        );

        if (isTerminalRunStatus(res.status)) {
          setPolling(false);
          setActiveStep(null);
          if (res.answer_blocks) setAnswerBlocks(res.answer_blocks);
          if (res.evidence) setEvidence(res.evidence);
          setServingModel(res.serving_model || null);
          setFallbackReason(res.fallback_reason || null);
          setLimitations(res.limitations || null);
          setErrorMessage(res.error_message || null);

          const answerText =
            res.answer_blocks?.map((b) => b.text).join('\n\n') || '';

          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last && last.role === 'assistant') {
              updated[updated.length - 1] = {
                ...last,
                status: res.status,
                content: answerText,
                answerBlocks: res.answer_blocks || [],
                followUps: res.follow_ups || [],
                evidence: res.evidence || [],
                answeringMetadata: res.answering_metadata || null,
                  stepProgress: res.step_progress ?? last.stepProgress,
                  servingModel: res.serving_model || null,
                fallbackReason: res.fallback_reason || null,
                limitations: res.limitations || null,
                error: res.error_message || null,
                isStreaming: false,
              };
            }
            return updated;
          });

          // Record into conversational history if an answer was produced
          if (['completed', 'partial', 'needs_clarification'].includes(res.status) && res.answer_blocks?.length) {
            setHistory((prev) => {
              const updated = [...prev];
              if (activeQuestionRef.current) {
                updated.push({ role: 'user', content: activeQuestionRef.current });
              }
              updated.push({ role: 'assistant', content: answerText });
              return updated.slice(-MAX_HISTORY_TURNS);
            });
          }
          return;
        }

        // Connect to genuine streaming events
        let streamEnded = false;
        try {
          await client.streamAgentRunEvents(
            res.run_id,
            (ev: AgentRunEvent) => {
              if (!isMountedRef.current || generation.current !== epoch) return;

              if (isResearchEvent(ev)) {
                const step = activityStep(ev);
                setActiveStep(step.message);
                setMessages(previous => updateAssistant(previous, message => ({
                  ...message, stepProgress: recordResearchStep(message.stepProgress || [], step),
                })));
              } else if (ev.type === 'answer_block' && isApprovedAnswerBlock(ev)) {
                const {index, block, evidence: items = []} = ev;
                setMessages(previous => updateAssistant(previous, message => {
                  const blocks = [...(message.answerBlocks || [])];
                  blocks[index] = block;
                  return {...message, answerBlocks: blocks, evidence: mergeStreamedEvidence(message.evidence || [], items)};
                }));
              } else if (ev.type === 'evidence' && Array.isArray(ev.evidence)) {
                setEvidence(prev => mergeStreamedEvidence(prev, ev.evidence!));
                setMessages(previous => updateAssistant(previous, message => ({
                  ...message, evidence: mergeStreamedEvidence(message.evidence || [], ev.evidence!),
                })));
              } else if (ev.type === 'delta' && (ev.delta || ev.text)) {
                const stripTags = (s: string) => s
                  .replace(/<(?:answer_meta|follow_ups)>[\s\S]*$/g, '')
                  .replace(/<(?:a(?:n(?:s(?:w(?:e(?:r(?:_(?:m(?:e(?:t(?:a)?)?)?)?)?)?)?)?)?)?|f(?:o(?:l(?:l(?:o(?:w(?:_(?:u(?:p(?:s)?)?)?)?)?)?)?)?)?)?$/g, '');
                const deltaText = stripTags(ev.text || '');
                const rawPiece = stripTags(ev.delta || '');
                setMessages(previous => updateAssistant(previous, message => ({
                  ...message, content: deltaText || stripTags(message.content + rawPiece),
                })));
              } else if (ev.type === 'status' && ev.status) {
                setStatus(ev.status);
              } else if (ev.type === 'done') {
                acceptBudget(ev);
                streamEnded = true;
                setPolling(false);
                setActiveStep(null);
                if (ev.status) setStatus(ev.status);
                if (ev.answer_blocks) setAnswerBlocks(ev.answer_blocks);
                if (ev.evidence) setEvidence(ev.evidence);
                setServingModel(ev.serving_model || null);
                setFallbackReason(ev.fallback_reason || null);
                setLimitations(ev.limitations || null);
                setErrorMessage(ev.error_message || null);

                const finalAnsText =
                  ev.answer_blocks?.map((b) => b.text).join('\n\n') || '';

                setMessages((prev) => {
                  const updated = [...prev];
                  const last = updated[updated.length - 1];
                  if (last && last.role === 'assistant') {
                    updated[updated.length - 1] = {
                      ...last,
                      status: ev.status,
                      content: finalAnsText,
                      answerBlocks: ev.answer_blocks || [],
                      followUps: ev.follow_ups || [],
                      evidence: ev.evidence || [],
                      answeringMetadata: ev.answering_metadata || null,
                      stepProgress: ev.step_progress ?? last.stepProgress,
                      servingModel: ev.serving_model || null,
                      fallbackReason: ev.fallback_reason || null,
                      limitations: ev.limitations || null,
                      error: ev.error_message || null,
                      isStreaming: false,
                    };
                  }
                  return updated;
                });

                if (['completed', 'partial', 'needs_clarification'].includes(ev.status || '') && ev.answer_blocks?.length) {
                  setHistory((prev) => {
                    const updated = [...prev];
                    if (activeQuestionRef.current) {
                      updated.push({ role: 'user', content: activeQuestionRef.current });
                    }
                    updated.push({ role: 'assistant', content: finalAnsText });
                    return updated.slice(-MAX_HISTORY_TURNS);
                  });
                }
                updateSessionStorage(res.run_id, ev.status || 'completed');
              } else if (ev.type === 'error') {
                acceptBudget(ev);
                streamEnded = true;
                setPolling(false);
                setActiveStep(null);
                setStatus('failed');
                setErrorMessage(ev.error || 'Execution error');
                setMessages((prev) => {
                  const updated = [...prev];
                  const last = updated[updated.length - 1];
                  if (last && last.role === 'assistant') {
                    updated[updated.length - 1] = {
                      ...last,
                      status: 'failed',
                      error: ev.error || 'Execution error',
                      isStreaming: false,
                    };
                  }
                  return updated;
                });
                updateSessionStorage(res.run_id, 'failed');
              }
            },
            abortCtrl.signal
          );
        } catch {
          // Streaming connection threw or was rejected
        }

        if (!streamEnded && generation.current === epoch && isMountedRef.current) {
          pollRun(res.run_id);
        }
      } catch (err) {
        if (!isMountedRef.current || generation.current !== epoch) return;
        setPolling(false);
        setActiveStep(null);
        setErrorMessage((err as Error).message);
        setStatus('failed');
        setMessages((prev) => {
          const updated = [...prev];
          const last = updated[updated.length - 1];
          if (last && last.role === 'assistant') {
            updated[updated.length - 1] = {
              ...last,
              status: 'failed',
              error: (err as Error).message,
              isStreaming: false,
            };
          }
          return updated;
        });
      }
    },
    [paperId, history, client, updateSessionStorage, pollRun, acceptBudget, budget.chat_exhausted, messages, conversationKey]
  );

  const cancelRun = useCallback(async () => {
    const epoch = ++generation.current;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setPolling(false);
    setActiveStep(null);
    setStatus('cancelled');

    setMessages((prev) => {
      const updated = [...prev];
      const last = updated[updated.length - 1];
      if (last && last.role === 'assistant' && last.isStreaming) {
        updated[updated.length - 1] = {
          ...last,
          status: 'cancelled',
          answerBlocks: last.answerBlocks?.length ? last.answerBlocks : [],
          evidence: last.evidence?.length ? last.evidence : [],
          isStreaming: false,
        };
      }
      return updated;
    });

    if (!runId) return;

    try {
      const res = await client.cancelAgentRun(runId);
      if (generation.current === epoch) { setStatus(res.status); acceptBudget(res); }
    } catch {
      if (generation.current === epoch) setStatus('cancelled');
    } finally {
      if (generation.current !== epoch) return;
      setPolling(false);
      setActiveStep(null);
      updateSessionStorage(runId, 'cancelled');
    }
  }, [runId, client, updateSessionStorage]);

  const resetConversation = useCallback(() => {
    ++generation.current;
    ++chatGeneration.current;
    setLoadedConversationKey(conversationKey);
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setBudget(EMPTY_BUDGET); chatIdRef.current = null;
    setRunId(null);
    setStatus(null);
    setPolling(false);
    setActiveStep(null);
    setAnswerBlocks([]);
    setEvidence([]);
    setServingModel(null);
    setFallbackReason(null);
    setLimitations(null);
    setErrorMessage(null);
    setHistory([]);
    setMessages([]);
    activeQuestionRef.current = '';
    activeImagesRef.current = [];
    activeDeepResearchRef.current = false;
    activeComparisonIdsRef.current = [];

    if (typeof chrome !== 'undefined') {
      if (chrome.storage?.session) {
        chrome.storage.session.remove(SESSION_STORAGE_KEY).catch(() => {});
      }
      if (chrome.storage?.local && conversationKey) {
        chrome.storage.local.remove(`semagist_chat_${conversationKey}`).catch(() => {});
      }
    }
  }, [conversationKey]);
  resetConversationRef.current = resetConversation;

  const retryLastTurn = useCallback(async (options?: { deepResearch?: boolean; comparisonPaperIds?: string[] }) => {
    if (activeQuestionRef.current) {
      const q = activeQuestionRef.current;
      const deep = options?.deepResearch ?? activeDeepResearchRef.current;
      const compareIds = options?.comparisonPaperIds ?? activeComparisonIdsRef.current;
      setMessages((prev) => {
        // Drop trailing failed assistant message and the user question so it re-adds cleanly
        if (prev.length >= 2 && prev[prev.length - 1].role === 'assistant' && prev[prev.length - 2].role === 'user') {
          return prev.slice(0, -2);
        }
        return prev;
      });
      await startRun(q, activeImagesRef.current, undefined, { deepResearch: deep, comparisonPaperIds: compareIds });
    }
  }, [startRun]);

  const restoreConversation = useCallback((saved: SavedConversation) => {
    resetConversation();
    const last = saved.messages.filter(message => message.role === 'assistant').at(-1);
    const restored = saved.messages.map((message) =>
      message.role === 'assistant' && !message.runId && message.id.endsWith('_a')
        ? { ...message, runId: message.id.slice(0, -2) }
        : message,
    );
    setMessages(restored);
    const completedMessages=saved.active_run_id ? saved.messages.slice(0,-2) : saved.messages;
    setHistory(completedMessages.map(message => ({role:message.role,content:message.role === 'assistant'
      ? (message.answerBlocks || []).map(block => block.text).join('\n\n') : message.content}))
      .filter(turn => turn.content.trim()).slice(-MAX_HISTORY_TURNS));
    acceptBudget(saved.budget);
    setAnswerBlocks(last?.answerBlocks || []); setEvidence(last?.evidence || []);
    setStatus(last?.status || null); setServingModel(last?.servingModel || null);
    setLimitations(last?.limitations || null);
    activeQuestionRef.current = saved.messages.filter(message=>message.role==='user').at(-1)?.content || '';
    activeImagesRef.current = saved.messages.filter(message=>message.role==='user').at(-1)?.attachments || [];
    activeDeepResearchRef.current = Boolean(last?.researchOptions?.deep_research ?? last?.answeringMetadata?.deep_research);
    activeComparisonIdsRef.current = last?.researchOptions?.comparison_paper_ids || [];
    if(saved.active_run_id){setRunId(saved.active_run_id);setPolling(true);void pollRun(saved.active_run_id);}
  }, [resetConversation,acceptBudget,pollRun]);

  const submitMessageFeedback = useCallback(async (messageId: string, clickedVote: 'like' | 'dislike') => {
    const target = messagesRef.current.find((m) => m.id === messageId);
    const cleanRunId = (target?.runId || (messageId.endsWith('_a') ? messageId.slice(0, -2) : messageId)).trim();
    if (!cleanRunId || cleanRunId === 'pending') return;
    const previousVote: 'like' | 'dislike' | null = target?.userFeedback ?? null;
    const resolvedVote: 'like' | 'dislike' | null = previousVote === clickedVote ? null : clickedVote;
    setMessages((prev) =>
      prev.map((m) => (m.id === messageId ? { ...m, userFeedback: resolvedVote } : m))
    );
    try {
      const saved = await client.submitRunFeedback(cleanRunId, resolvedVote);
      setMessages((prev) =>
        prev.map((m) => (m.id === messageId ? { ...m, userFeedback: saved.vote ?? null } : m))
      );
    } catch {
      setMessages((prev) =>
        prev.map((m) => (m.id === messageId ? { ...m, userFeedback: previousVote } : m))
      );
    }
  }, [client]);

  return {
    budget,
    runId,
    status,
    polling,
    activeStep,
    answerBlocks,
    evidence,
    servingModel,
    fallbackReason,
    limitations,
    errorMessage,
    history,
    messages,
    startRun,
    cancelRun,
    resetConversation,
    retryLastTurn,
    restoreConversation,
    submitMessageFeedback,
  };
}
