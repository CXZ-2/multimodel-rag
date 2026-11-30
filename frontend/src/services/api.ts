import axios from "axios";

const api = axios.create({ baseURL: "/api" });

export async function getHealthStatus(): Promise<"healthy" | "degraded" | "unavailable"> {
  try {
    const response = await fetch("/api/health", { signal: AbortSignal.timeout(15000) });
    const data = await response.json();
    if (response.ok && data.status === "healthy") return "healthy";
    return data.status === "degraded" ? "degraded" : "unavailable";
  } catch {
    return "unavailable";
  }
}

// --- Existing ---
export interface UploadResponse {
  message: string;
  doc_id: string;
  collection_id: string;
  text_chunks: number;
  images: number;
}

export interface SourceItem {
  type: "text" | "image" | "video";
  index: number;
  content?: string;
  page: number;
  score: number;
  doc_name: string;
  chunk_id?: string;
  metadata?: Record<string, any>;
}

export interface CitationCheck {
  status: "valid" | "warning" | "not_applicable";
  invalid_indices: number[];
  notice?: string;
}

export interface QueryResponse {
  citation_check?: CitationCheck;
  answer: string;
  sources: SourceItem[];
}

export async function uploadPdf(file: File): Promise<UploadResponse> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await api.post<UploadResponse>("/upload", form);
  return data;
}

export async function queryRag(params: {
  question: string;
  conversation_id?: string;
  collection_id?: string;
  top_k?: number;
}): Promise<QueryResponse> {
  const { data } = await api.post<QueryResponse>("/query", params);
  return data;
}

// --- Document Management ---
export interface DocumentInfo {
  id: string;
  filename: string;
  file_size: number;
  status: string;
  generation?: number;
  active_generation?: number;
  index_metadata?: Record<string, any>;
  text_chunks: number;
  image_count: number;
  cleaning_report: Record<string, number>;
  error_message?: string;
  source_url?: string;
  source_type?: string;
  uploaded_at: string;
}

export interface DocumentListResponse {
  items: DocumentInfo[];
  total: number;
}

export interface DocumentStatusResponse {
  id: string;
  status: string;
  text_chunks: number;
  image_count: number;
  error_message?: string;
}

export async function uploadDocuments(files: File[]): Promise<DocumentInfo[]> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  const { data } = await api.post<DocumentInfo[]>("/documents/upload", form);
  return data;
}

export async function listDocuments(params?: {
  status?: string;
  status_group?: "failed";
  source_type?: string;
  page?: number;
  page_size?: number;
}): Promise<DocumentListResponse> {
  const { data } = await api.get<DocumentListResponse>("/documents", { params });
  return data;
}

export async function getDocumentStatus(id: string): Promise<DocumentStatusResponse> {
  const { data } = await api.get<DocumentStatusResponse>(`/documents/${id}/status`);
  return data;
}

export async function getDocument(id: string): Promise<DocumentInfo> {
  return (await api.get<DocumentInfo>(`/documents/${id}`)).data;
}

export type WordBlock = { kind: "paragraph"; text: string } | { kind: "table"; rows: string[][] };
export type DocumentPreview = { kind: "pdf"; url: string; pages: number } | { kind: "word"; blocks: WordBlock[] };
export interface DocumentChunks {
  items: { chunk_id: string; text: string; page: number; metadata: Record<string, any> }[];
  total: number;
  generation: number;
}
export async function getDocumentPreview(id: string): Promise<DocumentPreview> {
  return (await api.get<DocumentPreview>(`/documents/${id}/preview`)).data;
}
export async function getAttachmentPreview(conversationId: string, attachmentId: string): Promise<DocumentPreview> {
  return (await api.get<DocumentPreview>(`/conversations/${conversationId}/attachments/${attachmentId}/preview`)).data;
}
export async function getDocumentChunks(id: string, page: number): Promise<DocumentChunks> {
  return (await api.get<DocumentChunks>(`/documents/${id}/chunks`, { params: { page, page_size: 10 } })).data;
}

export async function deleteDocument(id: string): Promise<{ status: string }> {
  const { data } = await api.delete(`/documents/${id}`);
  return data;
}

export async function retryDocument(id: string): Promise<DocumentInfo> {
  const { data } = await api.post(`/documents/${id}/retry`);
  return data;
}

export async function updateDocumentMetadata(id: string, metadata: {
  document_title: string; document_version: string;
  published_at: string | null; effective_at: string | null;
}): Promise<DocumentInfo> {
  const { data } = await api.patch(`/documents/${id}/metadata`, metadata);
  return data;
}

export async function batchDeleteDocuments(ids: string[]): Promise<{ ok: boolean; deleted: number; deleting: number; errors: string[] }> {
  const { data } = await api.post("/documents/batch-delete", { ids });
  return data;
}

// --- Conversation Management ---
export interface ConversationInfo {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface RewriteRecord {
  grounding_check?: { status: string; notice?: string };
  answer_quality?: { status: string; notice?: string; policy_version?: string };
  retrieval_query?: string;
  normalization_notice?: string;
}

export interface MessageInfo {
  id: string;
  role: string;
  content: string;
  sources?: any[];
  created_at: string;
  rewrite_record?: RewriteRecord;
}

export interface ConversationDetail {
  id: string;
  title: string;
  messages: MessageInfo[];
  created_at: string;
}

export async function listConversations(): Promise<ConversationInfo[]> {
  const { data } = await api.get<ConversationInfo[]>("/conversations");
  return data;
}

export async function createConversation(): Promise<ConversationInfo> {
  const { data } = await api.post<ConversationInfo>("/conversations");
  return data;
}

export async function getConversation(id: string): Promise<ConversationDetail> {
  const { data } = await api.get<ConversationDetail>(`/conversations/${id}`);
  return data;
}

export async function deleteConversation(id: string): Promise<void> {
  await api.delete(`/conversations/${id}`);
}

export interface ConversationAttachment {
  id: string;
  filename: string;
  file_size: number;
  status: string;
  error_message?: string;
  text_chunks: number;
}

export async function listConversationAttachments(id: string): Promise<ConversationAttachment[]> {
  return (await api.get(`/conversations/${id}/attachments`)).data;
}

export async function uploadConversationAttachments(id: string, files: File[]): Promise<ConversationAttachment[]> {
  const body = new FormData();
  files.forEach(file => body.append("files", file));
  return (await api.post(`/conversations/${id}/attachments`, body)).data;
}

export async function deleteConversationAttachment(id: string, attachmentId: string): Promise<void> {
  await api.delete(`/conversations/${id}/attachments/${attachmentId}`);
}

export async function waitForConversationIdle(id: string, signal: AbortSignal): Promise<void> {
  const deadline = Date.now() + 65000;
  while (Date.now() < deadline) {
    const { data } = await api.get(`/conversations/${id}/activity`, { signal });
    if (!data.busy) return;
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => { signal.removeEventListener("abort", abort); resolve(); }, 500);
      const abort = () => { clearTimeout(timer); reject(signal.reason); };
      if (signal.aborted) abort();
      else signal.addEventListener("abort", abort, { once: true });
    });
  }
  throw new Error("上一轮仍在停止中，草稿已保留，请稍后重试");
}

export async function appendMessage(convId: string, body: {
  role?: string;
  content: string;
  sources?: any[];
}): Promise<MessageInfo> {
  const { data } = await api.post<MessageInfo>(`/conversations/${convId}/messages`, body);
  return data;
}

// --- SSE 流式查询 ---
export async function queryRagStream(
  params: {
    question: string;
    conversation_id?: string;
  },
  onToken: (token: string) => void,
  onSources: (sources: SourceItem[]) => void,
  onAgent: (agent: string) => void,
  onDone: () => void,
  onError: (err: Error) => void,
  onCitationCheck?: (check: CitationCheck) => void,
  options?: { signal?: AbortSignal; onStatus?: (status: string) => void; onRewrite?: (record: RewriteRecord) => void;
    onAnswerRevision?: (value: { answer: string; reason?: string; check?: { status: string; notice?: string };
      quality?: { status: string; notice?: string } }) => void },
): Promise<void> {
  let finalRequest: string | null = null;
  let finalRevision = 0;
  let response: Response;
  try {
    response = await fetch("/api/query/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
      signal: options?.signal,
    });
  } catch (e: any) {
    onError(options?.signal?.aborted ? options.signal.reason : e);
    return;
  }

  if (!response.ok) {
    let detail = "请求失败，请稍后重试";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* 使用中文默认提示 */ }
    onError(new Error(`${detail}（HTTP ${response.status}）`));
    return;
  }

  if (!response.body) {
    onError(new Error("服务器未返回回答数据"));
    return;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let eventType = "";

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        onError(new Error("回答流提前中断，请重试"));
        return;
      }
      buffer += decoder.decode(value, { stream: true });

      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const line of lines) {
        if (line.startsWith("event: ")) {
          eventType = line.slice(7);
        } else if (line.startsWith("data: ")) {
          try {
            const data = JSON.parse(line.slice(6));
            switch (eventType) {
              case "rewrite":
                if (data && typeof data.retrieval_query === "string") options?.onRewrite?.(data);
                break;
              case "status":
                if (typeof data === "string") options?.onStatus?.(data);
                break;
              case "token":
                if (!finalRevision) onToken(typeof data === "string" ? data : "");
                break;
              case "answer_revision":
                if (data && typeof data.request_id === 'string' && Number.isInteger(data.revision) &&
                    data.revision > finalRevision && (!finalRequest || finalRequest === data.request_id) &&
                    typeof data.answer === 'string' && (
                      (data.reason === 'shortening' && data.quality?.status === 'shortened' && !data.check) ||
                      ((data.reason === undefined || data.reason === 'grounding') && data.check?.status === 'checked'))) {
                  finalRequest = data.request_id;
                  finalRevision = data.revision;
                  options?.onAnswerRevision?.(data);
                }
                break;
              case "sources":
                onSources(Array.isArray(data) ? data : []);
                break;
              case "agent":
                onAgent(typeof data === "string" ? data : "");
                break;
              case "citation_check":
                if (data && ["valid", "warning", "not_applicable"].includes(data.status) && Array.isArray(data.invalid_indices)) {
                  onCitationCheck?.(data);
                }
                break;
              case "done":
                onDone();
                return;
              case "error":
                onError(new Error(typeof data === "string" ? data : "回答生成失败"));
                return;
            }
          } catch { /* skip malformed JSON */ }
          eventType = "";
        }
      }
    }
  } catch (e: any) {
    onError(options?.signal?.aborted ? options.signal.reason : e);
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
