import { test } from "node:test";
import assert from "node:assert/strict";
import { queryRagStream, type CitationCheck } from "../src/services/api.ts";

async function runStream(parts: string[]) {
  const originalFetch = globalThis.fetch;
  const tokens: string[] = [];
  const errors: Error[] = [];
  const checks: CitationCheck[] = [];
  let done = 0;
  globalThis.fetch = async () => new Response(new ReadableStream({
    start(controller) {
      for (const part of parts) controller.enqueue(new TextEncoder().encode(part));
      controller.close();
    },
  }));
  try {
    await queryRagStream({ question: "测试" }, token => tokens.push(token),
      () => {}, () => {}, () => { done++; }, error => errors.push(error), check => checks.push(check));
    return { tokens, errors, done, checks };
  } finally {
    globalThis.fetch = originalFetch;
  }
}

test("网络在事件名称与内容之间截断时仍能显示文字", async () => {
  const result = await runStream(["event: token\n", 'data: "正常文字"\n\n',
    'event: done\ndata: ""\n\n']);
  assert.deepEqual(result.tokens, ["正常文字"]);
  assert.equal(result.done, 1);
});

test("服务错误事件不会被当成成功", async () => {
  const result = await runStream(['event: error\ndata: "模型服务暂时不可用"\n\n']);
  assert.equal(result.errors.length, 1);
  assert.equal(result.done, 0);
});

test("流提前断开时通知页面结束等待", async () => {
  const result = await runStream(['event: token\ndata: "部分回答"\n\n']);
  assert.equal(result.errors.length, 1);
});

test("引用检查提示传递给页面且正常结束不丢正文", async () => {
  const check: CitationCheck = { status: "warning", invalid_indices: [], notice: "回答未标注来源编号，请核对原文" };
  const result = await runStream(['event: token\ndata: "已有正文"\n\n',
    `event: citation_check\ndata: ${JSON.stringify(check)}\n\n`, 'event: done\ndata: ""\n\n']);
  assert.deepEqual(result.checks, [check]);
  assert.deepEqual(result.tokens, ["已有正文"]);
  assert.equal(result.done, 1);
});

test("引用编号非法时报错但保留已收到正文且不成功结束", async () => {
  const result = await runStream(['event: token\ndata: "部分回答[来源99]"\n\n',
    'event: error\ndata: "引用编号无效，请重试"\n\n']);
  assert.deepEqual(result.tokens, ["部分回答[来源99]"]);
  assert.equal(result.errors[0].message, "引用编号无效，请重试");
  assert.equal(result.done, 0);
});

test("取消信号传到网络请求，停止后退出等待且不报成功", async () => {
  const originalFetch = globalThis.fetch;
  const controller = new AbortController();
  let receivedSignal: AbortSignal | null | undefined;
  let stopped = false;
  let success = false;
  globalThis.fetch = async (_url, init) => {
    receivedSignal = init?.signal;
    return new Promise((_resolve, reject) => {
      controller.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    });
  };
  try {
    const pending = queryRagStream({ question: "测试取消" }, () => {}, () => {}, () => {},
      () => { success = true; }, error => { stopped = error.name === "AbortError"; }, undefined,
      { signal: controller.signal });
    controller.abort();
    await pending;
    assert.equal(receivedSignal, controller.signal);
    assert.equal(stopped, true);
    assert.equal(success, false);
  } finally { globalThis.fetch = originalFetch; }
});

test("运行阶段能传给界面，不会被误作正文", async () => {
  const originalFetch = globalThis.fetch;
  const stages: string[] = [];
  globalThis.fetch = async () => new Response('event: status\ndata: "正在检索资料"\n\nevent: done\ndata: ""\n\n');
  try {
    await queryRagStream({ question: "测试" }, () => {}, () => {}, () => {}, () => {}, () => {}, undefined,
      { onStatus: text => stages.push(text) });
    assert.deepEqual(stages, ["正在检索资料"]);
  } finally { globalThis.fetch = originalFetch; }
});

test("问题规范提示能传给页面，原问与回答正文保持分开", async () => {
  const originalFetch = globalThis.fetch;
  const notices: string[] = [];
  const tokens: string[] = [];
  globalThis.fetch = async () => new Response('event: rewrite\ndata: {"retrieval_query":"安全设施要求","normalization_notice":"已规范错字"}\n\nevent: token\ndata: "原文回答"\n\nevent: done\ndata: ""\n\n');
  try {
    await queryRagStream({ question: "安权设施要求" }, token => tokens.push(token), () => {}, () => {}, () => {}, () => {}, undefined,
      { onRewrite: record => notices.push(record.normalization_notice || "") });
    assert.deepEqual(notices, ["已规范错字"]);
    assert.deepEqual(tokens, ["原文回答"]);
  } finally { globalThis.fetch = originalFetch; }
});
