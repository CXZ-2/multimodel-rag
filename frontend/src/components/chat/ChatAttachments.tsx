import { useEffect, useRef, useState } from "react";
import { Button, Tag, message } from "antd";
import { PaperClipOutlined, CloseOutlined } from "@ant-design/icons";
import AttachmentPreview from "./AttachmentPreview";
import { listConversationAttachments, uploadConversationAttachments, deleteConversationAttachment,
  type ConversationAttachment } from "../../services/api";

export default function ChatAttachments({ conversationId, ensureConversation, onBusy, generating }: {
  conversationId: string | null;
  ensureConversation: () => Promise<string>;
  onBusy: (busy: boolean) => void;
  generating: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [rows, setRows] = useState<ConversationAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<ConversationAttachment | null>(null);
  const current = useRef(conversationId);
  current.current = conversationId;
  const refresh = useRef<() => void>(() => {});

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    setRows([]);
    setSelected(null);
    setError("");
    if (!conversationId) { onBusy(false); return; }
    onBusy(true);
    const load = async () => {
      try {
        const items = await listConversationAttachments(conversationId);
        if (cancelled) return;
        setRows(items);
        setError("");
        onBusy(items.some(item => item.status !== "done"));
        if (items.some(item => ["queued", "processing"].includes(item.status))) timer = setTimeout(load, 2500);
      } catch {
        if (!cancelled) { setError("补充资料状态读取失败，请重试"); onBusy(true); }
      }
    };
    refresh.current = () => { clearTimeout(timer); void load(); };
    void load();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [conversationId, onBusy]);

  const upload = async (files: File[]) => {
    if (!files.length) return;
    if (files.some(file => !/\.(pdf|docx)$/i.test(file.name) || file.size > 50 * 1024 * 1024)) {
      message.error("仅支持 PDF、Word .docx，每份不超过 50 MB");
      return;
    }
    setUploading(true);
    onBusy(true);
    try {
      const id = await ensureConversation();
      await uploadConversationAttachments(id, files);
      if (current.current === id) refresh.current();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "上传失败，请重试；原草稿已保留");
      refresh.current();
    } finally { setUploading(false); }
  };

  return <>
    <input ref={input} type="file" accept=".pdf,.docx" multiple hidden onChange={event => {
      void upload(Array.from(event.target.files || []));
      event.target.value = "";
    }} />
    <Button type="text" icon={<PaperClipOutlined />} aria-label="上传补充资料"
      title={generating ? "可先输入补充信息，停止回答后再上传资料" : "上传当前会话的补充资料：PDF、Word，每份最多50MB"}
      loading={uploading} disabled={generating || uploading} onClick={() => input.current?.click()}
      style={{ width: 40, height: 40, flexShrink: 0 }} />
    {(rows.length > 0 || uploading || error) && <div className="chat-attachment-list">
      <div className="chat-attachment-note">补充资料仅本会话可用，回答仍可参考公共知识库</div>
      {uploading && <div role="status">正在上传补充资料…</div>}
      {error && <div role="alert">{error} <Button size="small" onClick={() => refresh.current()}>重试</Button></div>}
      {rows.map(row => <div className="chat-attachment-row" key={row.id}>
        <button type="button" className="chat-attachment-name" title={`查看附件：${row.filename}`}
          aria-label={`查看附件 ${row.filename}`} onClick={() => setSelected(row)}
          style={{ background: "none", border: 0, padding: 0, textAlign: "left", cursor: "pointer", color: "var(--primary)", font: "inherit" }}>{row.filename}</button>
        <Tag color={row.status === "done" ? "green" : row.status === "failed" ? "red" : "blue"}>
          {row.status === "done" ? `可用 · ${row.text_chunks}片段` : row.status === "failed" ? "失败" : "处理中"}
        </Tag>
        {row.error_message && <span className="chat-attachment-error" title={row.error_message}>{row.error_message}</span>}
        <Button size="small" type="text" icon={<CloseOutlined />} aria-label={`移除附件 ${row.filename}`} disabled={generating || row.status === "processing"}
          onClick={async () => {
            if (!conversationId) return;
            try { await deleteConversationAttachment(conversationId, row.id); refresh.current(); }
            catch (e: any) { message.error(e?.response?.data?.detail || "移除失败，请稍后重试"); }
          }} />
      </div>)}
    </div>}
    {selected && conversationId && <AttachmentPreview key={`${conversationId}:${selected.id}`} conversationId={conversationId}
      attachment={selected} onClose={() => setSelected(null)} />}
  </>;
}
