const key = (id: string | null) => id ? `chat_draft:conversation:${id}` : "chat_draft:unsaved";

export function readChatDraft(id: string | null): string {
  return sessionStorage.getItem(key(id)) ?? "";
}

export function writeChatDraft(id: string | null, text: string): void {
  if (text) sessionStorage.setItem(key(id), text);
  else sessionStorage.removeItem(key(id));
}

export function clearChatDraft(id: string | null, expected?: string): void {
  if (expected === undefined || readChatDraft(id) === expected) {
    sessionStorage.removeItem(key(id));
  }
}

export function moveChatDraft(from: string | null, to: string): void {
  writeChatDraft(to, readChatDraft(from));
  clearChatDraft(from);
}

export function readContinuation(id: string | null): { question: string; draft: string } | null {
  if (!id) return null;
  const value = sessionStorage.getItem(`chat_continuation:${id}`);
  if (!value) return null;
  try { return JSON.parse(value); } catch { return null; }
}

export function saveContinuation(id: string, question: string, draft: string): void {
  sessionStorage.setItem(`chat_continuation:${id}`, JSON.stringify({ question, draft }));
}

export function clearContinuation(id: string): void {
  sessionStorage.removeItem(`chat_continuation:${id}`);
}

export function questionWithSupplement(id: string, text: string): string {
  const previous = readContinuation(id);
  if (!previous) return text.trim();
  return previous.draft.trim() === text.trim() ? previous.question : `${previous.question}\n\n补充信息：${text.trim()}`;
}
