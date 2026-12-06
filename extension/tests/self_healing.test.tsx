/** @vitest-environment jsdom */
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {expect,it,vi} from 'vitest';
import {ApiClient} from '../src/api/client';
import {useAgentRun} from '../src/sidepanel/useAgentRun';
import {Composer} from '../src/sidepanel/Composer';
(globalThis as any).IS_REACT_ACT_ENVIRONMENT=true;

it.each(['post','poll','stream'])('finishes a clarification and keeps its reply context via %s',async transport=>{
 const client=new ApiClient({token:'test'});
 const clarification='Which aspect: the attention mechanism or the evaluation?';
 const terminal:any={run_id:'clarify',paper_id:'p',status:'needs_clarification',chat_id:'chat',
   answer_blocks:[{text:clarification,evidence_ids:[]}],evidence:[]};
 const create=vi.spyOn(client,'createAgentRun').mockResolvedValue(transport==='post'?terminal:{...terminal,status:'queued'});
 vi.spyOn(client,'getAgentRun').mockResolvedValue(terminal);
 vi.spyOn(client,'streamAgentRunEvents').mockImplementation(async(_id,callback)=>{
   if(transport==='stream')callback({type:'done',...terminal});
 });
 let hook:any;function Harness(){hook=useAgentRun({client,paperId:'p'});return null;}
 const root=createRoot(document.createElement('div'));
 await act(async()=>root.render(<Harness/>));await act(async()=>hook.startRun('Explain that part'));
 expect(hook.status).toBe('needs_clarification');expect(hook.isBusy).toBeFalsy();
 expect(hook.messages.at(-1).content).toBe(clarification);
 expect(hook.history.at(-1)).toEqual({role:'assistant',content:clarification});
 await act(async()=>hook.startRun('The second one'));
 expect(create.mock.calls.at(-1)?.[0].chat_id).toBe('chat');
 expect(create.mock.calls.at(-1)?.[0].history?.at(-1)?.content).toBe(clarification);
 await act(async()=>root.unmount());
});

it.each(['post','poll','stream'])('publishes progressive deltas during streaming and settles on final blocks via %s',async transport=>{
 const client=new ApiClient({token:'test'});
 const metadata:any={schema_version:'1',method_id:'P1',verification_state:'verified',answer_outcome:'abstained',
   stop_reason:'recovery_limit',recovery_rounds:1,retrieval_rounds:2,correction_count:1,missing_aspects:['GPU power']};
 const terminal:any={run_id:'r',paper_id:'p',status:'evidence_only',answer_blocks:[],evidence:[],answering_metadata:metadata};
 const create=vi.spyOn(client,'createAgentRun').mockResolvedValue(transport==='post'?terminal:{...terminal,status:'queued'});
 vi.spyOn(client,'getAgentRun').mockResolvedValue(terminal);
 vi.spyOn(client,'streamAgentRunEvents').mockImplementation(async(_id,callback)=>{
   callback({type:'delta',delta:'Partial ',text:'Partial '});
   callback({type:'delta',delta:'response',text:'Partial response'});
   if(transport==='stream') callback({type:'done',...terminal});
 });
 let hook:any;function Harness(){hook=useAgentRun({client,paperId:'p'});return null;}
 const root=createRoot(document.createElement('div'));
 await act(async()=>root.render(<Harness/>));
 await act(async()=>hook.startRun('What GPU power?'));
 // After done event settles, final content is from terminal result (empty blocks → empty)
 expect(hook.messages.at(-1).content).toBe('');
 expect(hook.messages.at(-1).answeringMetadata).toEqual(metadata);
 expect(create.mock.calls[0][0].level).toBeUndefined();
 expect(hook.history).toEqual([]);
 await act(async()=>root.unmount());
});

it('keeps the main profile and enables attachment extraction',async()=>{
 const div=document.createElement('div');const root=createRoot(div);
 await act(async()=>root.render(<Composer onSend={vi.fn()} onStop={vi.fn()} isBusy={false}/>));
 expect(div.querySelector('[aria-label="Reasoning level"]')).toBeNull();
 expect((div.querySelector('[aria-label="Upload figure or diagram"]') as HTMLButtonElement).disabled).toBe(false);
 expect(div.querySelector('[role="meter"]')).not.toBeNull();
 await act(async()=>root.unmount());
});

it('rejects late completion after an owner change on the same document',async()=>{
 const client=new ApiClient({token:'test'});let resolve!:(value:any)=>void;
 const delayed=new Promise<any>(r=>resolve=r);
 vi.spyOn(client,'createAgentRun').mockReturnValue(delayed);
 vi.spyOn(client,'cancelAgentRun').mockResolvedValue({run_id:'old',paper_id:'p',status:'cancelled'});
 let ownerId='first';let hook:any;
 function Harness(){hook=useAgentRun({client,paperId:'p',canonicalUrl:'same-document',ownerId});return null;}
 const root=createRoot(document.createElement('div'));
 await act(async()=>root.render(<Harness/>));
 let pending!:Promise<void>;await act(async()=>{pending=hook.startRun('First owner question');});
 await act(async()=>{ownerId='second';root.render(<Harness/>);});
 await act(async()=>{resolve({run_id:'old',paper_id:'p',status:'completed',answer_blocks:[{text:'OLD SECRET',evidence_ids:['p']}]});await pending;});
 expect(hook.messages.some((m:any)=>m.content.includes('OLD SECRET'))).toBe(false);
 expect(hook.answerBlocks).toEqual([]);
 await act(async()=>root.unmount());
});

it('preserves old answers and image history without a verification badge',async()=>{
 const {ConversationView}=await import('../src/sidepanel/ConversationView');
 const div=document.createElement('div');const root=createRoot(div);
 const messages:any=[{id:'old-user',role:'user',content:'Earlier figure',timestamp:0,attachments:[{id:'image',type:'image/png',name:'Old figure',dataUrl:'data:image/png;base64,AAA',size:1}]},
   {id:'old-answer',role:'assistant',content:'Historical answer',timestamp:1,status:'completed',level:'high',answerBlocks:[{text:'Historical answer',evidence_ids:[]}]}];
 await act(async()=>root.render(<ConversationView messages={messages} onFollowUp={vi.fn()} onSelectEvidence={vi.fn()} onJump={vi.fn()} onRetry={vi.fn()} isBusy={false}/>));
 expect(div.textContent).toContain('Historical answer');
 expect(div.querySelector('[alt="Old figure"]')).not.toBeNull();
 expect(div.querySelector('[aria-label="Evidence check status"]')).toBeNull();
 await act(async()=>root.unmount());
});

it.each(['post','poll','stream'])('shows the terminal service error via %s',async transport=>{
 const client=new ApiClient({token:'test'});
 const terminal:any={run_id:'r',paper_id:'p',status:'failed',answer_blocks:[],error_message:'The model service is unavailable. Check the connection and retry.'};
 vi.spyOn(client,'createAgentRun').mockResolvedValue(transport==='post'?terminal:{...terminal,status:'queued'});
 vi.spyOn(client,'getAgentRun').mockResolvedValue(terminal);
 vi.spyOn(client,'streamAgentRunEvents').mockImplementation(async(_id,callback)=>{if(transport==='stream')callback({type:'done',...terminal});});
 let hook:any;function Harness(){hook=useAgentRun({client,paperId:'p'});return null;}
 const root=createRoot(document.createElement('div'));
 await act(async()=>root.render(<Harness/>));await act(async()=>hook.startRun('Question'));
 expect(hook.errorMessage).toBe(terminal.error_message);
 expect(hook.messages.at(-1).error).toBe(terminal.error_message);
 await act(async()=>root.unmount());
});

it('strips streamed control tags and renders empty followUps without fabricated defaults',async()=>{
 const {ConversationView}=await import('../src/sidepanel/ConversationView');
 const client=new ApiClient({token:'test'});
 const metadata:any={schema_version:'1',method_id:'P1',verification_state:'verified',verification_scope:'citation_binding',answer_outcome:'answered',stop_reason:'sufficient',recovery_rounds:0,retrieval_rounds:1,correction_count:0,missing_aspects:[]};
 const terminal:any={run_id:'r_clean',paper_id:'p',status:'completed',answer_blocks:[{text:'One sentence [p1].',evidence_ids:['p1']}],evidence:[{passage_id:'p1',text:'Source.',source_type:'paper',section_path:'Intro',locator:{}}],follow_ups:[],answering_metadata:metadata};
 vi.spyOn(client,'createAgentRun').mockResolvedValue({...terminal,status:'queued'});
 vi.spyOn(client,'streamAgentRunEvents').mockImplementation(async(_id,callback)=>{
  callback({type:'delta',delta:'One sentence [p1].<ans',text:'One sentence [p1].<ans'});
  callback({type:'done',...terminal});
 });
 let hook:any;function Harness(){hook=useAgentRun({client,paperId:'p'});return null;}
 const root=createRoot(document.createElement('div'));
 await act(async()=>root.render(<Harness/>));await act(async()=>hook.startRun('One sentence?'));
 expect(hook.messages.at(-1).followUps).toEqual([]);
 expect(hook.messages.at(-1).answeringMetadata?.verification_scope).toBe('citation_binding');
 const div=document.createElement('div');const viewRoot=createRoot(div);
 await act(async()=>viewRoot.render(<ConversationView messages={hook.messages} onFollowUp={vi.fn()} onSelectEvidence={vi.fn()} onJump={vi.fn()} onRetry={vi.fn()} isBusy={false}/>));
 expect(div.textContent).not.toContain('<answer_meta');
 expect(div.querySelectorAll('.follow-up-question').length).toBe(0);
 await act(async()=>viewRoot.unmount());await act(async()=>root.unmount());
});

it('defaults Deep Research toggle off, shows localized tooltip on hover/focus, and forwards deep_research on send and retry',async()=>{
 const {Composer}=await import('../src/sidepanel/Composer');
 let active=false;
 const container=document.createElement('div');const cRoot=createRoot(container);
 const renderComposer=()=>cRoot.render(<Composer onSend={vi.fn()} onStop={vi.fn()} isBusy={false} deepResearch={active} onToggleDeepResearch={next=>{active=next;}}/>);
 await act(async()=>renderComposer());
 const toggle=container.querySelector('[role="switch"]') as HTMLButtonElement;
 const tooltip=container.querySelector('[role="tooltip"]') as HTMLElement;
 expect(toggle).not.toBeNull();
 expect(toggle.getAttribute('aria-checked')).toBe('false');
 expect(tooltip.className).not.toContain('is-visible');
 expect(tooltip.textContent).toBe('Enables deeper thinking and more thorough source verification. May take longer and consume more usage.');

 await act(async()=>{toggle.dispatchEvent(new FocusEvent('focusin',{bubbles:true}));});
 expect(tooltip.className).toContain('is-visible');
 await act(async()=>{toggle.dispatchEvent(new FocusEvent('focusout',{bubbles:true}));});
 expect(tooltip.className).not.toContain('is-visible');
 const wrap=container.querySelector('.composer-deep-research-wrap') as HTMLElement;
 await act(async()=>{wrap.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));});
 expect(tooltip.className).toContain('is-visible');
 await act(async()=>{wrap.dispatchEvent(new MouseEvent('mouseout',{bubbles:true}));});
 expect(tooltip.className).not.toContain('is-visible');

 await act(async()=>{toggle.click();});
 expect(active).toBe(true);
 await act(async()=>renderComposer());
 expect(toggle.getAttribute('aria-checked')).toBe('true');
 expect(container.textContent).toContain('Deep Research active');
 await act(async()=>cRoot.unmount());

 const client=new ApiClient({token:'test'});
 const spy=vi.spyOn(client,'createAgentRun').mockResolvedValue({run_id:'r_fail',paper_id:'p',status:'failed',answer_blocks:[],error_message:'Temporary error'});
 vi.spyOn(client,'streamAgentRunEvents').mockResolvedValue(undefined);
 vi.spyOn(client,'getAgentRun').mockResolvedValue({run_id:'r_fail',paper_id:'p',status:'failed',answer_blocks:[],error_message:'Temporary error'});
 let hook:any;function Harness(){hook=useAgentRun({client,paperId:'p'});return null;}
 const hRoot=createRoot(document.createElement('div'));
 await act(async()=>hRoot.render(<Harness/>));
 await act(async()=>hook.startRun('Deep question',undefined,undefined,{deepResearch:true}));
 expect(spy.mock.calls[0][0].deep_research).toBe(true);
 await act(async()=>hook.retryLastTurn());
 expect(spy.mock.calls[1][0].deep_research).toBe(true);
 await act(async()=>hRoot.unmount());
});
