import assert from 'node:assert/strict';
import {afterEach, mock, test} from 'node:test';

globalThis.location = {protocol: 'http:'};
globalThis.__SEMAGIST_BACKEND_URL__ = 'http://127.0.0.1:8000';
const storage = new Map();
globalThis.window = {setTimeout, clearTimeout, dispatchEvent() {}, sessionStorage: {
  getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, value),
  removeItem: key => storage.delete(key),
}};
const account = await import('../src/account-api.ts');
const api = await import('../src/reader-api.ts');
afterEach(async () => {mock.restoreAll(); await account.clearAccountSession(); storage.clear();});
async function signIn() {
  await account.persistAccountSession({token: 'owned-session', user: {id: 'owner', email: 'reader@example.com', full_name: 'Researcher'}});
}

test('research requests carry the question and owner-scoped attachments without mode flags', async () => {
  await signIn();
  const calls = [];
  mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push({url, init, body: JSON.parse(init.body)});
    return Response.json(calls.length === 1 ? {paper_id: 'paper-owned'} : {run_id: 'run-new', status: 'queued'});
  });
  const attachments = ['comparison-owned'];
  await api.startResearch({ingest: {title: 'Paper'}}, 'Compare methods', 'chat-owned', new AbortController().signal, attachments);
  assert.equal(calls[0].init.headers.Authorization, 'Bearer owned-session');
  assert.equal(calls[1].body.chat_id, 'chat-owned');
  assert.equal(calls[1].body.paper_id, 'paper-owned');
  assert.deepEqual(calls[1].body.comparison_paper_ids, attachments);
  for (const key of ['mode', 'level', 'research_mode', 'response_depth', 'external_search']) {
    assert.equal(calls[1].body[key], undefined);
  }
});

test('history reconstruction pairs by run identity and preserves source provenance and budget', () => {
  const detail = {budget: {chat_id: 'chat', tokens_used: 123, chat_exhausted: false}, messages: [
    {id: 'r1_q', role: 'user', content: 'First'},
    {id: 'r2_q', role: 'user', content: 'Second'},
    {id: 'r2_a', role: 'assistant', status: 'partial', answerBlocks: [{text: 'Answer two', evidence_ids: ['ext']}], evidence: [{passage_id: 'ext', source_type: 'external', source_url: 'https://doi.org/10.1/example'}]},
    {id: 'r1_a', role: 'assistant', status: 'completed', answerBlocks: [{text: 'Answer one', evidence_ids: []}]},
  ]};
  const turns = api.conversationTurns(detail);
  assert.deepEqual(turns.map(turn => [turn.question, turn.result.answer_blocks[0].text]), [['First', 'Answer one'], ['Second', 'Answer two']]);
  assert.equal(turns[1].result.evidence[0].source_type, 'external');
  assert.equal(turns[1].result.tokens_used, 123);
  assert.equal(turns[0].result.run_id, 'r1');
});

test('response streaming delivers progressive deltas and verified answer blocks and returns durable result', async () => {
  await signIn();
  const canonical = {run_id: 'r1', status: 'completed', answer_blocks: [{text: 'Verified ∑ answer', evidence_ids: ['p1']}], evidence: []};
  const encoder = new TextEncoder();
  const data = encoder.encode([
    {type: 'activity', state: 'searching_paper', operation_id: 'archive-1', phase: 'started', message: 'Retrieving relevant sections…'},
    {type: 'activity', state: 'searching_paper', operation_id: 'archive-1', phase: 'completed', message: 'Found two supporting sections.'},
    {type: 'evidence', evidence: [{passage_id: 'p1', text: 'Evidence passage', source_type: 'paper', section_path: 'Intro', locator: {}}]},
    {type: 'delta', delta: 'Verified ', text: 'Verified '},
    {type: 'delta', delta: '∑ answer', text: 'Verified ∑ answer'},
    {type: 'answer_block', index: 0, verified: false, block: {text: 'UNVERIFIED DRAFT'}},
    {type: 'answer_block', index: 0, verified: true, block: canonical.answer_blocks[0], evidence: []},
    {type: 'done'},
  ].map(event => 'data: ' + JSON.stringify(event) + '\n\n').join(''));
  mock.method(globalThis, 'fetch', async url => String(url).endsWith('/events')
    ? new Response(new ReadableStream({start(controller) {for (let i = 0; i < data.length; i += 3) controller.enqueue(data.slice(i, i + 3)); controller.close();}}))
    : Response.json(canonical));
  const activity = [], blocks = [], deltas = [], streamedEvidence = [];
  const result = await api.streamResearch(
    'r1',
    new AbortController().signal,
    message => activity.push(message),
    (index, block) => blocks.push({index, block}),
    (_delta, text) => deltas.push(text),
    ev => streamedEvidence.push(...ev),
  );
  assert.deepEqual(activity, [
    {action_name: 'searching_paper', operation_id: 'archive-1', phase: 'started', message: 'Retrieving relevant sections…'},
    {action_name: 'searching_paper', operation_id: 'archive-1', phase: 'completed', message: 'Found two supporting sections.'},
  ]);
  assert.deepEqual(deltas, ['Verified ', 'Verified ∑ answer']);
  assert.equal(streamedEvidence.length, 1);
  assert.deepEqual(blocks, [{index: 0, block: canonical.answer_blocks[0]}]);
  assert.deepEqual(result, canonical);
});

test('edit branches use the owned source conversation and selected prior run', async () => {
  await signIn();
  let sent;
  mock.method(globalThis, 'fetch', async (url, init) => {sent = {url, init}; return Response.json({chat_id: 'new-branch'});});
  const result = await api.branchConversation('owned-chat', 'r2', new AbortController().signal);
  assert.equal(sent.url, '/api/v1/account/chats/owned-chat/branch');
  assert.deepEqual(JSON.parse(sent.init.body), {before_run_id: 'r2'});
  assert.equal(result.chat_id, 'new-branch');
});

test('streamResearch hides control tags from deltas and preserves empty follow_ups and verification_scope', async () => {
  await signIn();
  const canonical = {
    run_id: 'r2',
    status: 'completed',
    answer_blocks: [{text: 'Verified one sentence [p1].', evidence_ids: ['p1']}],
    evidence: [],
    follow_ups: [],
    answering_metadata: {verification_state: 'verified', verification_scope: 'citation_binding'},
  };
  const data = new TextEncoder().encode([
    {type: 'delta', delta: 'Verified one sentence [p1].<ans', text: 'Verified one sentence [p1].<ans'},
    {type: 'delta', delta: 'wer_meta>{"disposition":"answered"}</answer_meta>', text: 'Verified one sentence [p1].<answer_meta>{"disposition":"answered"}</answer_meta>'},
    {type: 'done'},
  ].map(e => 'data: ' + JSON.stringify(e) + '\n\n').join(''));
  mock.method(globalThis, 'fetch', async url => String(url).endsWith('/events')
    ? new Response(new ReadableStream({start(c) {c.enqueue(data); c.close();}}))
    : Response.json(canonical));
  const deltas = [];
  const res = await api.streamResearch('r2', new AbortController().signal, () => {}, undefined, (_d, t) => deltas.push(t));
  assert.ok(deltas.every(t => !t.includes('<answer_meta') && !t.includes('<follow_ups') && !t.endsWith('<ans')));
  assert.deepEqual(res.follow_ups, []);
  assert.equal(res.answering_metadata?.verification_scope, 'citation_binding');
});

test('startResearch sends deep_research only when enabled and conversationTurns preserves deep_research', async () => {
  await signIn();
  const bodies = [];
  mock.method(globalThis, 'fetch', async (url, init) => {
    if (String(url).endsWith('/papers/ingest')) return Response.json({paper_id: 'p1'});
    bodies.push(JSON.parse(init.body));
    return Response.json({run_id: 'r_dr', status: 'queued', deep_research: Boolean(bodies.at(-1).deep_research)});
  });
  const doc = {ingest: {title: 'Test'}};
  await api.startResearch(doc, 'Normal Q', null, new AbortController().signal, [], false);
  await api.startResearch(doc, 'Deep Q', null, new AbortController().signal, [], true);
  assert.equal('deep_research' in bodies[0], false);
  assert.equal(bodies[1].deep_research, true);

  const turns = api.conversationTurns({
    budget: {chat_id: 'c1', tokens_used: 100, token_limit: 500000, usage_estimated: false, chat_exhausted: false},
    paper_id: 'p1',
    canonical_url: 'https://arxiv.org/html/1706.03762v7',
    active_run_id: null,
    messages: [
      {id: 'r_dr_q', role: 'user', content: 'Deep Q'},
      {id: 'r_dr_a', role: 'assistant', status: 'completed', answerBlocks: [{text: 'Verified', evidence_ids: ['p1']}], researchOptions: {deep_research: true}, answeringMetadata: {verification_state: 'verified', deep_research: true}},
    ],
  });
  assert.equal(turns[0].result.deep_research, true);
});

test('research requests forward images in either visible Deep Research selection', async () => {
  await signIn();
  const calls=[];
  mock.method(globalThis,'fetch',async (url,init)=>{calls.push(JSON.parse(init.body));return Response.json(url.endsWith('/ingest')?{paper_id:'p'}:{run_id:'r',status:'queued'});});
  const images=[{name:'table.png',data_url:'data:image/png;base64,iVBORw0KGgo='}];
  for (const deep of [true,false]) {
    await api.startResearch({ingest:{}},'Read this table',null,new AbortController().signal,[],deep,images);
    assert.deepEqual(calls.at(-1).images,images);
    assert.equal(Boolean(calls.at(-1).deep_research),deep);
  }
});

test('deleteConversation sends DELETE and preserves 409 active-chat conflict status', async () => {
  await signIn();
  let seen;
  mock.method(globalThis, 'fetch', async (url, init) => {
    seen = { url, method: init.method, auth: init.headers.Authorization };
    return Response.json({ status: 'deleted' });
  });
  const res = await api.deleteConversation('chat-old', new AbortController().signal);
  assert.equal(seen.url, '/api/v1/account/chats/chat-old');
  assert.equal(seen.method, 'DELETE');
  assert.equal(seen.auth, 'Bearer owned-session');
  assert.deepEqual(res, { status: 'deleted' });

  mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: 'Stop the current answer before deleting this chat.' }, { status: 409 }),
  );
  await assert.rejects(
    () => api.deleteConversation('chat-active'),
    (err) => err instanceof Error && err.status === 409 && err.message.includes('Stop the current answer'),
  );
});

test('clearCachedConversationState removes matching drafts, clears URL chat param, and notifies mounted Readers', () => {
  storage.set('semagist_question_v1:owner:2401.00001v1:chat-old', JSON.stringify({ question: 'draft', editRunId: null }));
  storage.set('semagist_question_v1:owner:2401.00001v1:chat-keep', JSON.stringify({ question: 'keep', editRunId: null }));

  const store = {
    get length() { return storage.size; },
    key: (idx) => Array.from(storage.keys())[idx] ?? null,
    getItem: (k) => storage.get(k) ?? null,
    setItem: (k, v) => storage.set(k, v),
    removeItem: (k) => storage.delete(k),
  };
  let replacedUrl = null;
  const dispatched = [];
  const prevWindow = globalThis.window;
  const prevCustomEvent = globalThis.CustomEvent;
  globalThis.CustomEvent = class CustomEventMock {
    constructor(type, init) {
      this.type = type;
      this.detail = init?.detail;
    }
  };
  globalThis.window = {
    setTimeout,
    clearTimeout,
    sessionStorage: store,
    location: { pathname: '/workspace', search: '?paper=2401.00001v1&chat=chat-old', hash: '' },
    history: { replaceState: (_s, _t, url) => { replacedUrl = url; } },
    dispatchEvent: (ev) => { dispatched.push(ev); return true; },
  };
  try {
    api.clearCachedConversationState('chat-old');
    assert.equal(storage.has('semagist_question_v1:owner:2401.00001v1:chat-old'), false);
    assert.equal(storage.has('semagist_question_v1:owner:2401.00001v1:chat-keep'), true);
    assert.equal(replacedUrl, '/workspace?paper=2401.00001v1');
    assert.equal(dispatched.length, 1);
    assert.equal(dispatched[0].type, 'semagist-chat-deleted');
    assert.equal(dispatched[0].detail.chatId, 'chat-old');
  } finally {
    globalThis.window = prevWindow;
    globalThis.CustomEvent = prevCustomEvent;
  }
});

test('excerpt jumps require the same parser, document and unique paragraph fingerprint', async () => {
  const {createHash} = await import('node:crypto');
  const hash = text => createHash('sha256').update(text).digest('hex');
  const content_html = '<p id="pl-S1.p1">−3.2 μm</p>';
  const paragraph = {id: 'pl-S1.p1', fingerprint: hash('−3.2 μm')};
  const ingest = {parser_version: 'html-1', paragraphs: [paragraph]};
  const doc = {content_html, ingest};
  const passage = {
    anchor: paragraph.id, span_hash: paragraph.fingerprint,
    artifact_hash: hash(content_html), parser: ingest.parser_version,
  };
  assert.equal(await api.matchesPassage(doc, passage), true);
  for (const change of [
    {parser: 'html-2'}, {anchor: 'pl-S1.p2'}, {span_hash: hash('3.2 μm')},
    {artifact_hash: hash(content_html + ' ')},
  ]) {
    assert.equal(await api.matchesPassage(doc, {...passage, ...change}), false);
  }
  ingest.paragraphs.push(paragraph);
  assert.equal(await api.matchesPassage(doc, passage), false);
});

test('a busy reader retries the same run without ingesting again', async () => {
  await signIn();
  const bodies = [];
  mock.method(globalThis, 'fetch', async (url, init) => {
    bodies.push(JSON.parse(init.body));
    if (bodies.length === 1) return Response.json({paper_id:'p'});
    if (bodies.length === 2) return Response.json({detail:'Research is busy. Wait for an active question to finish.'},
      {status:429, headers:{'Retry-After':'1'}});
    return Response.json({run_id:'r'});
  });
  const run = await api.startResearch({ingest:{}}, 'Question', null, new AbortController().signal);
  assert.equal(run.run_id, 'r');
  assert.deepEqual(bodies[1], bodies[2]);
});

test('startResearch caches paper_id across turns and retries ingest once on 404 paper not found', async () => {
  await signIn();
  const calls = [];
  let failOnce = false;
  mock.method(globalThis, 'fetch', async (url, init) => {
    const path = String(url);
    calls.push(`${init?.method || 'GET'} ${path}`);
    if (path.endsWith('/api/v1/papers/ingest')) {
      return Response.json({ paper_id: 'paper-cached-1' });
    }
    if (path.endsWith('/api/v1/agent/runs')) {
      if (failOnce) {
        failOnce = false;
        return new Response(JSON.stringify({ detail: 'Paper not found' }), {
          status: 404,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return Response.json({ run_id: 'run-cached', status: 'queued' });
    }
    return new Response('{}', { status: 404 });
  });

  const doc = { ingest: { title: 'Cached Paper', arxiv_id: '2410.12345', version: 'v1' } };
  const signal = new AbortController().signal;
  await api.startResearch(doc, 'Turn 1', null, signal);
  assert.equal(calls.filter((c) => c.includes('/api/v1/papers/ingest')).length, 1);

  await api.startResearch(doc, 'Turn 2', 'chat-1', signal);
  assert.equal(calls.filter((c) => c.includes('/api/v1/papers/ingest')).length, 1);

  failOnce = true;
  await api.startResearch(doc, 'Turn 3', 'chat-1', signal);
  assert.equal(calls.filter((c) => c.includes('/api/v1/papers/ingest')).length, 2);
});
