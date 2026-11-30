import { useState, useRef, useEffect, useCallback } from "react";
import {
  Input,
  Button,
  Card,
  Typography,
  Space,
  Tag,
  message,
  Popconfirm,
  Spin,
} from "antd";
import {
  SendOutlined,
  DeleteOutlined,
  RobotOutlined,
  UserOutlined,
  FileTextOutlined,
  PlusOutlined,
  MessageOutlined,
  LoadingOutlined,
  QuestionCircleOutlined,
  CloudUploadOutlined,
  SearchOutlined,
  StopOutlined,
} from "@ant-design/icons";
import {
  queryRagStream,
  listConversations,
  createConversation,
  getConversation,
  deleteConversation,
  waitForConversationIdle,
  type QueryResponse,
  type ConversationInfo,
  type MessageInfo,
} from "../services/api";
import Sidebar from "../components/layout/Sidebar";
import { formatTimestamp } from '../services/timestamps';
import Answer from "../components/chat/Answer";
import ChatAttachments from "../components/chat/ChatAttachments";
import { readChatDraft, writeChatDraft, clearChatDraft, moveChatDraft, readContinuation,
  saveContinuation, clearContinuation, questionWithSupplement } from "../services/chatDraft";

const { Title, Text, Paragraph } = Typography;
const { TextArea } = Input;

interface Message {
  id: number;
  type: "user" | "assistant";
  content: string;
  sources?: QueryResponse["sources"];
  error?: string;
  citationNotice?: string;
  rewriteNotice?: string;
  status?: "running" | "done" | "stopped" | "failed";
}

export default function ChatPage() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Conversation state
  const [conversations, setConversations] = useState<ConversationInfo[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(() => {
    return localStorage.getItem("chat_active_conv") || null;
  });
  const activeConvRef = useRef(activeConvId);
  activeConvRef.current = activeConvId;
  const [draft, setDraft] = useState(() => ({ id: activeConvId, text: readChatDraft(activeConvId) }));
  const input = draft.id === activeConvId ? draft.text : readChatDraft(activeConvId);
  const setInput = (text: string) => {
    writeChatDraft(activeConvId, text);
    setDraft({ id: activeConvId, text });
  };
  const [convsLoading, setConvsLoading] = useState(false);
  const [streamingContent, setStreamingContent] = useState("");
  const [stage, setStage] = useState("");
  const [elapsed, setElapsed] = useState(0);
  const [attachmentsBusy, setAttachmentsBusy] = useState(false);
  const requestRef = useRef<{ controller: AbortController; question: string; conversationId: string; completion: Promise<void> } | null>(null);
  const creatingRef = useRef<Promise<string> | null>(null);
  const preparingRef = useRef(false);
  const selectionRef = useRef(0);
  const needsIdleRef = useRef(new Set<string>());

  useEffect(() => () => { requestRef.current?.controller.abort(); }, []);

  const ensureConversation = async (): Promise<string> => {
    if (activeConvRef.current) return activeConvRef.current;
    if (!creatingRef.current) {
      const selection = selectionRef.current;
      creatingRef.current = createConversation().then(conv => {
        setConversations(prev => [conv, ...prev]);
        if (selection === selectionRef.current) {
          moveChatDraft(null, conv.id);
          activeConvRef.current = conv.id;
          setActiveConvId(conv.id);
        }
        return conv.id;
      }).finally(() => { creatingRef.current = null; });
    }
    return creatingRef.current;
  };

  // 持久化 activeConvId 到 localStorage，切换 tab 时恢复
  useEffect(() => {
    if (activeConvId) {
      localStorage.setItem("chat_active_conv", activeConvId);
    } else {
      localStorage.removeItem("chat_active_conv");
    }
  }, [activeConvId]);

  const fetchConversations = useCallback(async (): Promise<ConversationInfo[]> => {
    setConvsLoading(true);
    try {
      const list = await listConversations();
      setConversations(list);
      return list;
    } catch { return []; }
    finally { setConvsLoading(false); }
  }, []);

  useEffect(() => {
    let cancelled = false;
    const selection = selectionRef.current;
    fetchConversations().then(async (list) => {
      if (cancelled || selection !== selectionRef.current) return;
      if (list && list.length > 0) {
        // 优先恢复上次选中的会话，其次选最新
        const savedConvId = localStorage.getItem("chat_active_conv");
        if (!savedConvId && readChatDraft(null)) return;
        const targetId = savedConvId && list.some(c => c.id === savedConvId)
          ? savedConvId
          : list[0].id;
        setActiveConvId(targetId);
        try {
          const detail = await getConversation(targetId);
          if (cancelled || selection !== selectionRef.current) return;
          const msgs: Message[] = detail.messages.map((m: MessageInfo, idx: number) => ({
            id: idx,
            type: m.role as "user" | "assistant",
            content: m.content,
            sources: m.sources,
            rewriteNotice: m.rewrite_record?.normalization_notice,
            citationNotice: m.rewrite_record?.grounding_check?.notice || m.rewrite_record?.answer_quality?.notice,
          }));
          setMessages(msgs);
        } catch { /* ignore */ }
      }
    });
    return () => { cancelled = true; };
  }, [fetchConversations]);

  // Load conversation history when clicking a conversation
  const handleSelectConv = async (id: string) => {
    requestRef.current?.controller.abort();
    const selection = ++selectionRef.current;
    setActiveConvId(id);
    activeConvRef.current = id;
    setMessages([]);
    try {
      const detail = await getConversation(id);
      if (selection !== selectionRef.current) return;
      const msgs: Message[] = detail.messages.map((m: MessageInfo, idx: number) => ({
        id: idx,
        type: m.role as "user" | "assistant",
        content: m.content,
        sources: m.sources,
        rewriteNotice: m.rewrite_record?.normalization_notice,
        citationNotice: m.rewrite_record?.grounding_check?.notice || m.rewrite_record?.answer_quality?.notice,
      }));
      setMessages(msgs);
    } catch {
      message.error("加载会话失败");
    }
  };

  const handleNewConv = async () => {
    requestRef.current?.controller.abort();
    const selection = ++selectionRef.current;
    try {
      const conv = await createConversation();
      setConversations((prev) => [conv, ...prev]);
      if (selection !== selectionRef.current) return;
      setActiveConvId(conv.id);
      activeConvRef.current = conv.id;
      setMessages([]);
    } catch { message.error("创建会话失败"); }
  };

  const handleDeleteConv = async (id: string) => {
    try {
      await deleteConversation(id);
      clearChatDraft(id);
      clearContinuation(id);
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (activeConvId === id) {
        setActiveConvId(null);
        setMessages([]);
      }
      message.success("会话已删除");
    } catch { message.error("删除失败"); }
  };

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading, streamingContent]);

  const handleSend = async () => {
    if (!input.trim() || attachmentsBusy || preparingRef.current) return;
    preparingRef.current = true;
    const previous = requestRef.current?.conversationId === activeConvId ? requestRef.current : null;
    const selection = selectionRef.current;
    let question = input.trim();
    const draftText = input;
    if (previous) {
      previous.controller.abort();
      await previous.completion;
    }
    let convId: string;
    try { convId = await ensureConversation(); }
    catch {
      preparingRef.current = false;
      message.error("创建会话失败，问题草稿已保留，请重试");
      return;
    }
    if (selection !== selectionRef.current) { preparingRef.current = false; return; }
    // 使迟到的历史加载快照失效，避免覆盖刚发送的新消息。
    selectionRef.current++;
    question = questionWithSupplement(convId, question);
    const controller = new AbortController();
    const assistantMsgId = Date.now() + 1;
    const request = { controller, question, conversationId: convId, completion: Promise.resolve() };
    requestRef.current = request;
    preparingRef.current = false;
    setMessages(prev => [...prev, { id: assistantMsgId - 1, type: "user", content: question },
      { id: assistantMsgId, type: "assistant", content: "", sources: [], status: "running" }]);
    // 仅清空屏幕，保留存储中的原问题；失败或离开页面后仍可恢复。
    setDraft({ id: convId, text: "" });
    setLoading(true);
    setStage("正在理解问题并检索资料");
    setElapsed(0);
    setStreamingContent("");
    const started = Date.now();
    const tick = setInterval(() => {
      if (requestRef.current === request) setElapsed(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    const timeout = setTimeout(() => controller.abort(new DOMException("模型响应超时，草稿已保留，可以重试", "TimeoutError")), 180000);
    const update = (patch: Partial<Message>) => {
      if (activeConvRef.current === convId) setMessages(msgs => msgs.map(m => m.id === assistantMsgId ? { ...m, ...patch } : m));
    };
    const failed = (error: Error) => {
      if (controller.signal.aborted) needsIdleRef.current.add(convId);
      saveContinuation(convId, question, draftText);
      update(error.name === "AbortError" ? { status: "stopped" } : { status: "failed", error: error.message || "查询失败" });
      if (activeConvRef.current === convId) setDraft({ id: convId, text: readChatDraft(convId) });
    };
    let content = "";
    request.completion = (async () => {
      try {
        setStage("正在确认会话状态");
        await waitForConversationIdle(convId, controller.signal);
        needsIdleRef.current.delete(convId);
        await queryRagStream({ question, conversation_id: convId }, token => {
          content += token;
          update({ content });
          if (requestRef.current === request) setStreamingContent(content);
        }, sources => update({ sources }), () => {}, () => {
          clearChatDraft(convId, draftText);
          clearContinuation(convId);
          update({ status: "done" });
          if (activeConvRef.current === convId) setDraft({ id: convId, text: readChatDraft(convId) });
          void fetchConversations();
        }, failed, check => { if (check.notice) update({ citationNotice: check.notice }); },
        { signal: controller.signal, onStatus: value => { if (requestRef.current === request) setStage(value); },
          onRewrite: record => update({ rewriteNotice: record.normalization_notice,
            ...(record.answer_quality?.notice ? { citationNotice: record.answer_quality.notice } : {}) }),
          onAnswerRevision: value => {
            if (requestRef.current !== request) return;
            content = value.answer;
            update({ content, citationNotice: value.check?.notice || value.quality?.notice });
            setStreamingContent(content);
          } });
      } catch (error: any) { failed(controller.signal.aborted ? controller.signal.reason : error); }
      finally {
        clearInterval(tick);
        clearTimeout(timeout);
        if (requestRef.current === request) {
          requestRef.current = null;
          setLoading(false);
          setStreamingContent("");
        }
      }
    })();
    await request.completion;
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div className="app-shell">
      <Sidebar />

      {/* Conversation Sidebar */}
      <aside className="conv-sidebar">
        <div className="conv-sidebar-header">
          <span className="conv-sidebar-title">会话</span>
          <Button
            type="primary"
            size="small"
            icon={<PlusOutlined />}
            onClick={handleNewConv}
            className="conv-new-btn"
          >
            新建
          </Button>
        </div>

        <div className="conv-list">
          {convsLoading ? (
            <div style={{ textAlign: "center", padding: 40 }}>
              <Spin indicator={<LoadingOutlined style={{ fontSize: 20 }} />} />
            </div>
          ) : conversations.length === 0 ? (
            <div className="conv-empty">
              <MessageOutlined style={{ fontSize: 28, color: "var(--text-muted)", opacity: 0.4 }} />
              <span>暂无会话</span>
            </div>
          ) : (
            conversations.map((c) => (
              <div
                key={c.id}
                className={`conv-item ${activeConvId === c.id ? "active" : ""}`}
                onClick={() => handleSelectConv(c.id)}
              >
                <div className="conv-item-main">
                  <div className="conv-item-title">
                    {c.title.length > 20 ? c.title.slice(0, 20) + "..." : c.title}
                  </div>
                  <div className="conv-item-meta">
                    {c.message_count} 条消息 · {formatTimestamp(c.updated_at)}
                  </div>
                </div>
                <Popconfirm
                  title="确认删除此会话？"
                  onConfirm={(e) => {
                    e?.stopPropagation();
                    handleDeleteConv(c.id);
                  }}
                  onCancel={(e) => e?.stopPropagation()}
                >
                  <Button
                    type="text"
                    size="small"
                    icon={<DeleteOutlined />}
                    className="conv-delete-btn"
                    onClick={(e) => e.stopPropagation()}
                  />
                </Popconfirm>
              </div>
            ))
          )}
        </div>
      </aside>

      {/* Main Chat Area */}
      <main className="app-main chat-main" style={{ display: "flex", flexDirection: "column", height: "100vh" }}>
        <header className="app-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Text style={{ color: "var(--text-muted)", fontSize: 13 }}>智能问答</Text>
            <Text style={{ color: "var(--border)", fontSize: 13 }}>/</Text>
            <Text style={{ color: "var(--text)", fontSize: 13, fontWeight: 600 }}>
              {messages.length > 0 ? `对话中 · ${messages.filter(m => m.type === 'assistant' && (!m.status || m.status === 'done')).length} 轮` : '新建会话'}
            </Text>
          </div>
          <Space>
            <Button
              type="text"
              icon={<QuestionCircleOutlined />}
              style={{ color: "var(--text-muted)" }}
            >
              帮助
            </Button>
          </Space>
        </header>

        {/* Messages area */}
        <div style={{
          flex: 1,
          overflowY: "auto",
          padding: "0 28px",
        }}>
          <div style={{ maxWidth: 860, margin: "0 auto" }}>
            {messages.length === 0 ? (
              /* Empty state */
              <div style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                paddingTop: "16vh",
              }}>
                <div style={{
                  width: 80,
                  height: 80,
                  borderRadius: 22,
                  background: "linear-gradient(135deg, #eff3ff, #e0e7ff)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  marginBottom: 20,
                  boxShadow: "0 0 40px rgba(94,129,254,.1)",
                }}>
                  <RobotOutlined style={{ fontSize: 36, color: "var(--primary)" }} />
                </div>
                <Text strong style={{ fontSize: 18, color: "var(--text)", marginBottom: 6 }}>
                  {activeConvId ? "开始对话" : "开始条例知识问答"}
                </Text>
                <Text style={{ fontSize: 14, color: "var(--text-secondary)", textAlign: "center", lineHeight: 1.7, maxWidth: 400 }}>
                  {activeConvId
                    ? "输入条例问题，系统将检索文档并提供回答依据，支持最近 10 轮完整问答连续追问"
                    : "新建一个会话或选择已有会话开始问答"}
                </Text>

                <div style={{ marginTop: 28, display: "flex", flexWrap: "wrap", gap: 8, justifyContent: "center", maxWidth: 500 }}>
                  {[
                    { icon: <FileTextOutlined />, text: "总结文档主要内容" },
                    { icon: <SearchOutlined />, text: "帮我找出关键数据" },
                    { icon: <FileTextOutlined />, text: "这条条例何时施行？" },
                  ].map((s, i) => (
                    <div
                      key={i}
                      onClick={() => { setInput(s.text); }}
                      style={{
                        padding: "8px 14px",
                        borderRadius: 20,
                        border: "1px solid var(--border)",
                        fontSize: 12,
                        color: "var(--text-secondary)",
                        cursor: "pointer",
                        transition: "all var(--transition)",
                        display: "flex",
                        alignItems: "center",
                        gap: 6,
                        background: "var(--bg-surface)",
                      }}
                      onMouseEnter={(e) => {
                        (e.currentTarget as HTMLElement).style.borderColor = "var(--primary)";
                        (e.currentTarget as HTMLElement).style.color = "var(--primary)";
                      }}
                      onMouseLeave={(e) => {
                        (e.currentTarget as HTMLElement).style.borderColor = "var(--border)";
                        (e.currentTarget as HTMLElement).style.color = "var(--text-secondary)";
                      }}
                    >
                      {s.icon} {s.text}
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              /* Messages */
              <div style={{ padding: "24px 0" }}>
                {messages.map((msg, idx) => (
                  <div key={msg.id} className={`chat-message-row ${msg.type}`} style={{
                    animationDelay: `${idx * .03}s`,
                  }}>
                    <div className={`chat-avatar ${msg.type}`}>
                      {msg.type === "user" ? <UserOutlined /> : <RobotOutlined />}
                    </div>

                    <div className={`chat-bubble ${msg.type}`}>
                      {msg.type === "assistant" ? (
                        <>
                          {msg.rewriteNotice && <div role="note" style={{ color: "var(--text-secondary)", fontSize: 12, marginBottom: 8 }}>{msg.rewriteNotice}</div>}
                          <Answer id={msg.id} content={msg.content.replace(/^\[来自知识库\]\s*/, "")} sources={msg.sources} />
                          {msg.status === "running" && <div className="chat-run-status" role="status">
                            <LoadingOutlined />{stage} · {elapsed} 秒
                            {elapsed >= 30 && <span>响应较慢，可停止或补充信息</span>}
                          </div>}
                          {msg.status === "stopped" && <div className="chat-run-status">已停止接收，可补充后重新发送；保存结果以刷新后的会话为准</div>}
                          {msg.citationNotice && <div role="status" style={{ color: "var(--text-secondary)", marginTop: 8 }}>{msg.citationNotice}</div>}
                          {msg.error && <div role="alert" style={{ color: "#b91c1c", marginTop: 8 }}>{msg.error}（已保留收到的文字，请核对来源后重试）</div>}
                        </>
                      ) : (
                        <span>{msg.content}</span>
                      )}
                    </div>
                  </div>
                ))}

              </div>
            )}
            <div ref={bottomRef} />
          </div>
        </div>

        {/* Input bar */}
        <div style={{
          padding: "16px 28px 22px",
          background: "linear-gradient(180deg, transparent, var(--bg-base) 30%)",
        }}>
          <div style={{ maxWidth: 860, margin: "0 auto" }}>
            {!loading && readContinuation(activeConvId) && <div className="chat-run-status">
              正在补充上一条未完成的问题
              <Button type="link" size="small" onClick={() => {
                if (activeConvId) clearContinuation(activeConvId);
                setDraft({ id: activeConvId, text: input });
              }}>取消补充，改问新问题</Button>
            </div>}
            <div className="chat-input-wrap">
              <ChatAttachments conversationId={activeConvId} ensureConversation={ensureConversation}
                onBusy={setAttachmentsBusy} generating={loading} />
              <TextArea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={loading ? "可继续输入补充信息，发送时将停止当前回答并重新提问…" : "输入条例问题，也可点击左侧回形针补充文档…"}
                autoSize={{ minRows: 1, maxRows: 4 }}
                style={{
                  flex: 1,
                  border: "none",
                  resize: "none",
                  fontSize: 14,
                  lineHeight: 1.6,
                  padding: "10px 0",
                  boxShadow: "none",
                  background: "transparent",
                  outline: "none",
                }}
              />

              {loading && <Button danger icon={<StopOutlined />} aria-label="停止生成" title="停止生成"
                onClick={() => requestRef.current?.controller.abort()} style={{ height: 40 }}>停止</Button>}
              <Button
                type="primary"
                icon={<SendOutlined />}
                onClick={handleSend}
                aria-label={loading ? "停止并发送补充信息" : "发送问题"}
                title={loading ? "停止并发送补充信息" : "发送问题"}
                disabled={!input.trim() || attachmentsBusy}
                style={{
                  width: 40,
                  height: 40,
                  borderRadius: 10,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: 16,
                  flexShrink: 0,
                }}
              />
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
