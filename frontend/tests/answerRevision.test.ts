import { test } from 'node:test';
import assert from 'node:assert/strict';
import { queryRagStream } from '../src/services/api.ts';

test('authoritative answer replaces draft instead of appending it', async () => {
  const original = globalThis.fetch;
  let answer = '', done = false;
  globalThis.fetch = async () => new Response(new ReadableStream({ start(c) {
    const rows = 'event: token\ndata: "旧稿"\n\nevent: answer_revision\ndata: {"request_id":"r1","revision":1,"answer":"最终稿","check":{"status":"checked"}}\n\nevent: token\ndata: "晚到旧稿"\n\nevent: answer_revision\ndata: {"request_id":"other","revision":2,"answer":"另一请求","check":{"status":"checked"}}\n\nevent: done\ndata: ""\n\n';
    c.enqueue(new TextEncoder().encode(rows)); c.close();
  }}));
  try {
    await queryRagStream({ question: '合成问题' }, t => { answer += t; }, () => {}, () => {},
      () => { done = true; }, e => { throw e; }, undefined,
      { onAnswerRevision: r => { answer = r.answer; } });
    assert.equal(answer, '最终稿'); assert.equal(done, true);
  } finally { globalThis.fetch = original; }
});

test('shortening revision updates text without claiming grounding checked', async () => {
  const original = globalThis.fetch;
  let answer = '', revision: any;
  globalThis.fetch = async () => new Response(new ReadableStream({ start(c) {
    c.enqueue(new TextEncoder().encode('event: token\ndata: "冗长旧稿"\n\nevent: answer_revision\ndata: {"request_id":"short1","revision":1,"reason":"shortening","answer":"简答","quality":{"status":"shortened","notice":"已精简"}}\n\nevent: done\ndata: ""\n\n'));
    c.close();
  }}));
  try {
    await queryRagStream({ question: '合成问题' }, t => { answer += t; }, () => {}, () => {},
      () => {}, e => { throw e; }, undefined,
      { onAnswerRevision: r => { answer = r.answer; revision = r; } });
    assert.equal(answer, '简答');
    assert.equal(revision.check, undefined);
  } finally { globalThis.fetch = original; }
});
