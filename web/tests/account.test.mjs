import assert from 'node:assert/strict';
import { afterEach, test, mock } from 'node:test';
globalThis.location={protocol:'http:'};
globalThis.__SEMAGIST_BACKEND_URL__='http://127.0.0.1:8000';
const values=new Map();globalThis.window={sessionStorage:{getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)}};
const {persistAccountSession,getAccountToken,clearAccountSession,registerAccount}=await import('../src/account-api.ts');
afterEach(async()=>{mock.restoreAll();await clearAccountSession();values.clear();});
test('verified account capability survives reload storage and clears on logout',async()=>{
 const session={token:'issued-test-capability',user:{id:'owner-a',email:'test@gmail.com',full_name:'Researcher',phone:'+84912345678',personal_info:'',research_interests:'AI'}};
 await persistAccountSession(session);assert.equal(await getAccountToken(),session.token);
 assert.ok(values.has('semagist_account_session_v1'));
 await clearAccountSession();assert.equal(await getAccountToken(),null);assert.equal(values.has('semagist_account_session_v1'),false);
});
test('internal delivery errors are not exposed by account forms',async()=>{
 mock.method(globalThis,'fetch',async()=>Response.json({detail:'Traceback with private backend configuration'},{status:503}));
 await assert.rejects(registerAccount({email:'test@gmail.com',full_name:'Researcher',phone:'+84912345678',personal_info:'',research_interests:'AI',password:'long test passphrase'}),error=>error.status===503&&!/Traceback|private backend/.test(error.message));
});
