import { useEffect, useState } from "react";
import { Alert, Button, Modal, Spin } from "antd";
import { getAttachmentPreview, type ConversationAttachment, type DocumentPreview } from "../../services/api";
import PdfReader from "../documents/PdfReader";
import "../../pages/DocumentDetail.css";

export default function AttachmentPreview({ conversationId, attachment, onClose }: {
  conversationId: string; attachment: ConversationAttachment; onClose: () => void;
}) {
  const [preview, setPreview] = useState<DocumentPreview | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const base = `/api/conversations/${conversationId}/attachments/${attachment.id}`;
  useEffect(() => {
    let cancelled = false;
    setPreview(null); setError("");
    getAttachmentPreview(conversationId, attachment.id).then(value => {
      if (!cancelled) setPreview(value);
    }).catch(e => {
      if (!cancelled) setError(e?.response?.data?.detail || "附件原文加载失败，请检查服务连接后重试");
    });
    return () => { cancelled = true; };
  }, [conversationId, attachment.id, retry]);

  return <Modal open title={attachment.filename} onCancel={onClose} footer={null} width={1100}>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12, gap: 12 }}>
      <span>仅当前会话的补充资料 · 查看原文件内容</span>
      <Button href={`${base}/file`}>下载原文件</Button>
    </div>
    {error ? <Alert type="error" showIcon message={error} action={<Button onClick={() => setRetry(v => v + 1)}>重试</Button>} /> :
      !preview ? <div role="status" style={{ padding: 48, textAlign: "center" }}><Spin /><p>正在加载附件原文…</p></div> :
      preview.kind === "pdf" ? <PdfReader key={`${attachment.id}:${retry}`} id={attachment.id} pages={preview.pages} pageBase={`${base}/pages`} /> :
      <div className="original-panel" style={{ maxHeight: "70vh", overflow: "auto" }}>
        <div className="reader-caption">Word 文字与表格阅读；完整排版及嵌入图片请下载原文件查看。</div>
        <article className="word-paper">{preview.blocks.map((block, index) => block.kind === "paragraph" ?
          <p key={index}>{block.text}</p> : <div className="word-table-scroll" key={index}><table><tbody>{block.rows.map((row, i) =>
            <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody></table></div>)}</article>
      </div>}
  </Modal>;
}
