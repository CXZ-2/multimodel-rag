import { test } from "node:test";
import assert from "node:assert/strict";
import { readChatDraft, writeChatDraft, clearChatDraft, moveChatDraft,
  readContinuation, saveContinuation, clearContinuation, questionWithSupplement } from "../src/services/chatDraft.ts";

const values = new Map<string, string>();
Object.defineProperty(globalThis, "sessionStorage", { value: {
  getItem: (key: string) => values.get(key) ?? null,
  setItem: (key: string, value: string) => values.set(key, value),
  removeItem: (key: string) => values.delete(key),
}, configurable: true });

test("页面重建后恢复原样草稿，各会话独立，删除仅清理对应草稿", () => {
  values.clear();
  writeChatDraft(null, "尚未创建会话的草稿\n第二行");
  writeChatDraft("a", "甲会话");
  writeChatDraft("b", "乙会话");
  assert.equal(readChatDraft(null), "尚未创建会话的草稿\n第二行");
  assert.equal(readChatDraft("a"), "甲会话");
  clearChatDraft("a");
  assert.equal(readChatDraft("a"), "");
  assert.equal(readChatDraft("b"), "乙会话");
});

test("自动创建会话迁移草稿；较早的发送回调不得删除较新的文字", () => {
  values.clear();
  writeChatDraft(null, "要发送的问题");
  moveChatDraft(null, "new");
  assert.equal(readChatDraft(null), "");
  assert.equal(readChatDraft("new"), "要发送的问题");
  writeChatDraft("new", "后来编辑的问题");
  clearChatDraft("new", "要发送的问题");
  assert.equal(readChatDraft("new"), "后来编辑的问题");
  clearChatDraft("new", "后来编辑的问题");
  assert.equal(readChatDraft("new"), "");
});

test("停止后保留原问题，补充只合并当前会话，重发原草稿不会重复拼接", () => {
  values.clear();
  saveContinuation("a", "请总结合成文档", "请总结合成文档");
  assert.equal(readContinuation("b"), null);
  assert.equal(questionWithSupplement("a", "重点说明管理责任"), "请总结合成文档\n\n补充信息：重点说明管理责任");
  assert.equal(questionWithSupplement("a", "请总结合成文档"), "请总结合成文档");
  saveContinuation("a", "完整问题及此前补充", "此前补充");
  assert.equal(questionWithSupplement("a", "此前补充"), "完整问题及此前补充");
  assert.equal(questionWithSupplement("b", "独立的新问题"), "独立的新问题");
  clearContinuation("a");
  assert.equal(questionWithSupplement("a", "新的话题"), "新的话题");
});
