import {afterEach, expect, it, vi} from 'vitest';
import {ApiClient} from '../src/api/client';
const req = {question:'Read the table', paper_id:'p', request_id:'same'};
const busy = () => Response.json({detail:'Research is busy. Wait for an active question to finish.'}, {status:429, headers:{'Retry-After':'5'}});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
it('waits on run capacity and reuses the original request', async () => {
  vi.useFakeTimers();
  const fetch = vi.fn().mockResolvedValueOnce(busy()).mockResolvedValueOnce(Response.json({run_id:'ok'}));
  vi.stubGlobal('fetch', fetch);
  const client = new ApiClient({token:'test'});
  const pending = client.createAgentRun(req, new AbortController().signal);
  await vi.advanceTimersByTimeAsync(4900);
  expect(fetch).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(700);
  expect((await pending).run_id).toBe('ok');
  expect(fetch.mock.calls[0][1].body).toEqual(fetch.mock.calls[1][1].body);
});
it('never retries quota and stops on cancellation', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({detail:'quota'}, {status:429})).mockResolvedValueOnce(busy());
  vi.stubGlobal('fetch', fetch);
  const client = new ApiClient({token:'test'});
  const ctrl = new AbortController();
  await expect(client.createAgentRun(req, ctrl.signal)).rejects.toMatchObject({code:'QUOTA_EXCEEDED'});
  const pending = client.createAgentRun(req, ctrl.signal, () => queueMicrotask(() => ctrl.abort()));
  await expect(pending).rejects.toMatchObject({name:'AbortError'});
  expect(fetch).toHaveBeenCalledTimes(2);
});
