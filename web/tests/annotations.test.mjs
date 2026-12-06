import assert from 'node:assert/strict';
import { test } from 'node:test';
globalThis.location = { protocol: 'http:' };
globalThis.__SEMAGIST_BACKEND_URL__ = 'http://127.0.0.1:8000';
const { resolveAnnotation, computeSourceHash } = await import('../src/annotations.ts');
const annotation={annotation_id:'a',paper_key:'1706.03762v7',kind:'highlight',quote:'attention',prefix:'scaled ',suffix:' mechanism',start_offset:null,end_offset:null,body:'',color:'amber',created_at:'',updated_at:''};
test('annotation recovery uses quote context and refuses missing source text',()=>{
 const text='attention is general; scaled attention mechanism is specific.';
 const resolved=resolveAnnotation(annotation,text);
 assert.equal(text.slice(resolved.resolvedStart,resolved.resolvedEnd),'attention');
 assert.equal(resolved.resolvedStart,text.indexOf('attention mechanism'));
 assert.equal(resolveAnnotation({...annotation,quote:'invented quote'},text).anchored,false);
 assert.notEqual(computeSourceHash('1706.03762v7',text),computeSourceHash('1706.03762v6',text));
});
test('note quotes keep the paper math as LaTeX source',async()=>{
 const { wrapTex } = await import('../src/annotations.ts');
 assert.equal(wrapTex('\\frac{1}{\\sqrt{d_{k}}}'),'$\\frac{1}{\\sqrt{d_{k}}}$');
 assert.equal(wrapTex('x=y',true),'\n$$x=y$$\n');
});
