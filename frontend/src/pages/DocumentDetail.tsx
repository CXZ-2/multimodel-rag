import { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { Alert, Button, Collapse, Descriptions, Dropdown, Empty, Input, Modal, Pagination, Space, Spin, Tabs, Tag, message } from "antd";
import { ArrowLeftOutlined, DownloadOutlined, EditOutlined, MoreOutlined, ReloadOutlined } from "@ant-design/icons";
import Sidebar from "../components/layout/Sidebar";
import PdfReader from "../components/documents/PdfReader";
import { STATUS_MAP } from "../constants";
import { deleteDocument, getDocument, getDocumentChunks, getDocumentPreview, retryDocument, updateDocumentMetadata,
  type DocumentChunks, type DocumentInfo, type DocumentPreview } from "../services/api";
import "./DocumentDetail.css";

type Metadata = { document_title: string; document_version: string; published_at: string; effective_at: string };
const errorText = (error: any) => typeof error?.response?.data?.detail === "string" ? error.response.data.detail : "加载失败，请检查服务连接后重试";
const metaOf = (doc: DocumentInfo): Metadata => ({ document_title: doc.index_metadata?.document_title || doc.filename.replace(/\.[^.]+$/, ""),
  document_version: doc.index_metadata?.document_version || "未确认", published_at: doc.index_metadata?.published_at || "", effective_at: doc.index_metadata?.effective_at || "" });
const reportLabels: Record<string, string> = { headers_removed: "去除页眉页脚", noise_removed: "去除噪声行", paragraphs_merged: "合并段落", duplicates_found: "发现重复", ocr_pages: "OCR 识别页数" };

export default function DocumentDetail() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const back = typeof location.state?.returnTo === "string" && location.state.returnTo.startsWith("/knowledge?") ? location.state.returnTo : "/knowledge";
  const [doc, setDoc] = useState<DocumentInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [docError, setDocError] = useState("");
  const [preview, setPreview] = useState<DocumentPreview | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [previewLoading, setPreviewLoading] = useState(true);
  const [previewVersion, setPreviewVersion] = useState(0);
  const [tab, setTab] = useState("original");
  const [chunks, setChunks] = useState<DocumentChunks | null>(null);
  const [chunkPage, setChunkPage] = useState(1);
  const [chunkLoading, setChunkLoading] = useState(false);
  const [chunkError, setChunkError] = useState("");
  const [editing, setEditing] = useState(false);
  const [metadata, setMetadata] = useState<Metadata>({ document_title: "", document_version: "未确认", published_at: "", effective_at: "" });
  const [saving, setSaving] = useState(false);
  const [retrying, setRetrying] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true); setDocError(""); setDoc(null); setEditing(false); setTab("original"); setChunkPage(1);
    getDocument(id).then(value => { if (active) { setDoc(value); setMetadata(metaOf(value)); } })
      .catch(error => { if (active) setDocError(errorText(error)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [id]);

  useEffect(() => {
    let active = true;
    setPreviewLoading(true); setPreview(null); setPreviewError("");
    getDocumentPreview(id).then(async value => {
      if (value.kind === "pdf") {
        const probe = await fetch(value.url, { headers: { Range: "bytes=0-0" }, signal: AbortSignal.timeout(15000) });
        if (!probe.ok) { await probe.body?.cancel(); throw new Error("原文件读取失败"); }
        await probe.body?.cancel();
      }
      if (active) setPreview(value);
    })
      .catch(error => { if (active) setPreviewError(errorText(error)); }).finally(() => { if (active) setPreviewLoading(false); });
    return () => { active = false; };
  }, [id, previewVersion]);

  useEffect(() => {
    if (tab !== "chunks" || !doc) return;
    let active = true;
    setChunkLoading(true); setChunks(null); setChunkError("");
    getDocumentChunks(id, chunkPage).then(value => { if (active) setChunks(value); })
      .catch(error => { if (active) setChunkError(errorText(error)); }).finally(() => { if (active) setChunkLoading(false); });
    return () => { active = false; };
  }, [id, chunkPage, tab, doc?.generation, doc?.status]);

  useEffect(() => {
    if (!doc || ["done", "failed", "dispatch_failed", "delete_failed", "needs_reindex"].includes(doc.status)) return;
    let active = true;
    const timer = setInterval(() => { getDocument(id).then(value => { if (active) setDoc(value); }).catch(() => {}); }, 3000);
    return () => { active = false; clearInterval(timer); };
  }, [id, doc?.status]);

  const canEdit = !!doc && /\.(pdf|docx)$/i.test(doc.filename) && !["crawled", "video", "generated"].includes(doc.source_type || "") &&
    ["done", "failed", "dispatch_failed", "needs_reindex"].includes(doc.status);
  const changed = !!doc && JSON.stringify(metadata) !== JSON.stringify(metaOf(doc));
  const save = async () => {
    if (!doc || saving || !canEdit || !changed) return;
    setSaving(true);
    try {
      const value = await updateDocumentMetadata(id, { ...metadata, published_at: metadata.published_at || null, effective_at: metadata.effective_at || null });
      setDoc(value); setMetadata(metaOf(value)); setEditing(false); setChunkPage(1);
      if (value.status === "dispatch_failed") message.warning("信息已保存，但处理任务派发失败，请检查服务后重试");
      else message.success("已保存，知识库正在更新；完成前仍使用上一有效版本");
    } catch (error) { message.error(errorText(error)); } finally { setSaving(false); }
  };
  const retry = async () => {
    if (retrying) return;
    setRetrying(true);
    try { const value = await retryDocument(id); setDoc(value);
      if (value.status === "dispatch_failed") message.error(value.error_message || "任务派发失败，请检查服务后重试");
      else message.success("已提交重新处理"); } catch (error) { message.error(errorText(error)); }
    finally { setRetrying(false); }
  };
  const remove = () => Modal.confirm({ title: "确认删除此文档？", content: "将删除原文件和关联索引，此操作不可恢复。", okText: "删除", cancelText: "取消", okButtonProps: { danger: true },
    onOk: async () => { try { await deleteDocument(id); navigate(back, { replace: true }); } catch (error) { message.error(errorText(error)); throw error; } } });

  const original = <div className="original-panel">
    {previewLoading ? <div className="detail-center"><Spin tip="正在读取原文件" /></div> : previewError ?
      <div className="preview-error"><Alert type="warning" showIcon message="暂时无法预览原文件" description={previewError} /><Button icon={<ReloadOutlined />} onClick={() => setPreviewVersion(v => v + 1)}>重试预览</Button><Button onClick={() => setTab("chunks")}>查看已入库内容</Button></div> :
      preview?.kind === "pdf" ? <><div className="reader-caption"><span>原始 PDF 页面 · 本机渲染，支持翻页与缩放</span><span>文字阅读请切换“入库内容” · <a href={preview.url} target="_blank" rel="noopener noreferrer">打开原文件</a></span></div>
        <PdfReader key={`${id}:${previewVersion}`} id={id} pages={preview.pages} /></> :
      preview?.kind === "word" ? <><Alert type="info" showIcon message="Word 正文阅读" description="按原文件顺序展示普通段落和表格，不保证还原原始分页、图片及复杂排版；完整样式请下载原文件查看。" />
        <article className="word-paper">{!preview.blocks.length && <Empty description="未读取到普通正文或表格，请下载原文件查看" />}
          {preview.blocks.map((block, index) => block.kind === "paragraph" ? <p key={index}>{block.text}</p> :
            <div className="word-table-scroll" key={index}><table><tbody>{block.rows.map((row, r) => <tr key={r}>{row.map((cell, c) => <td key={c}>{cell}</td>)}</tr>)}</tbody></table></div>)}</article></> : null}
  </div>;
  const content = <div className="chunk-panel">
    <Alert type="info" showIcon message="这是系统实际收录的片段，不是完整原文件" description="仅显示当前有效入库版本，按页码、段落及条号排列。Word 以段落定位；无条号、无位置的历史片段不保证页内原始顺序，请对照原文。" />
    {chunkLoading ? <div className="detail-center"><Spin /></div> : chunkError ? <Alert type="error" showIcon message={chunkError} /> : !chunks?.total ? <Empty description="暂无有效入库内容；仍可在原文查看中阅读原文件" /> : <>
      <div className="chunk-list">{chunks.items.map((chunk, index) => <section className="chunk-card" key={chunk.chunk_id}>
        <div className="chunk-heading"><strong>{chunk.metadata.article_number || chunk.metadata.chapter || `片段 ${(chunkPage - 1) * 10 + index + 1}`}</strong>
          <span>{/\.docx$/i.test(doc?.filename || "") ? `段落 ${chunk.metadata.paragraph_start || chunk.page}${chunk.metadata.paragraph_end && chunk.metadata.paragraph_end !== chunk.metadata.paragraph_start ? `—${chunk.metadata.paragraph_end}` : ""}` : `第 ${chunk.metadata.page_start || chunk.page}${chunk.metadata.page_end && chunk.metadata.page_end !== (chunk.metadata.page_start || chunk.page) ? `—${chunk.metadata.page_end}` : ""} 页`}</span></div>
        <p>{chunk.text}</p></section>)}</div>
      <Pagination current={chunkPage} pageSize={10} total={chunks.total} showSizeChanger={false} onChange={setChunkPage} showTotal={total => `共 ${total} 个片段`} />
    </>}
  </div>;
  const info = doc && <div className="info-panel">
    <div className="info-title"><h2>条例信息</h2>{!editing && canEdit && <Button icon={<EditOutlined />} onClick={() => { setMetadata(metaOf(doc)); setEditing(true); }}>编辑资料信息</Button>}</div>
    {editing ? <div className="metadata-form"><Alert type="info" showIcon message="保存后会重新处理并更新知识库，日期不清楚可以留空" />
      {([['document_title', '条例名称'], ['document_version', '版本'], ['published_at', '发布日期'], ['effective_at', '施行日期']] as const).map(([key, label]) =>
        <label key={key}>{label}<Input disabled={saving} type={key.endsWith('_at') ? 'date' : 'text'} value={metadata[key]} onChange={e => setMetadata({ ...metadata, [key]: e.target.value })} /></label>)}
      <Space><Button type="primary" loading={saving} disabled={!changed || !metadata.document_title.trim() || !canEdit} onClick={save}>保存并更新知识库</Button><Button disabled={saving} onClick={() => setEditing(false)}>取消</Button></Space></div> :
      <Descriptions bordered column={1} items={[
        { key: 'title', label: '条例名称', children: metaOf(doc).document_title }, { key: 'version', label: '版本', children: metaOf(doc).document_version },
        { key: 'published', label: '发布日期', children: metaOf(doc).published_at || '未填写' }, { key: 'effective', label: '施行日期', children: metaOf(doc).effective_at || '未填写' },
        { key: 'uploaded', label: '上传时间', children: formatTimestamp(doc.uploaded_at) },
      ]} />}
    {!!Object.keys(doc.cleaning_report || {}).length && <Collapse items={[{ key: 'report', label: '处理与清理报告', children: <Descriptions column={1} items={Object.entries(reportLabels).filter(([key]) => doc.cleaning_report[key] !== undefined).map(([key, label]) => ({ key, label, children: doc.cleaning_report[key] }))} /> }]} />}
  </div>;

  return <div className="app-shell"><Sidebar /><main className="app-main detail-main">
    <header className="app-header"><span className="detail-breadcrumb">知识库 <span>/</span> 文档详情</span></header>
    <div className="detail-content"><Button className="detail-back" type="link" icon={<ArrowLeftOutlined />} onClick={() => navigate(back)}>返回知识库</Button>
      {loading ? <div className="detail-center"><Spin /></div> : docError || !doc ? <Alert type="error" showIcon message="无法打开文档" description={docError} /> : <>
        <div className="detail-title-row"><div><h1>{doc.filename}</h1><div className="detail-summary"><Tag color={STATUS_MAP[doc.status]?.color}>{STATUS_MAP[doc.status]?.label || doc.status}</Tag><span>{/\.pdf$/i.test(doc.filename) ? 'PDF' : 'Word'} 文档</span><span>·</span><span>{doc.file_size >= 1048576 ? `${(doc.file_size / 1048576).toFixed(1)} MB` : `${(doc.file_size / 1024).toFixed(0)} KB`}</span><span>·</span><span>{doc.text_chunks} 个文本片段</span></div></div>
          <Space><Button icon={<DownloadOutlined />} href={`/api/documents/${id}/file?download=true`}>下载原文件</Button><Dropdown trigger={['click']} menu={{ items: [{ key: 'delete', label: '删除文档', danger: true, disabled: doc.status === 'deleting' }], onClick: remove }}><Button icon={<MoreOutlined />}>更多</Button></Dropdown></Space></div>
        {doc.status !== 'done' && !!doc.active_generation && <Alert type="info" showIcon message="资料编辑尚未生效" description="本页编辑值将在重新入库成功后生效；问答继续使用上一生效版本，当前处理失败也不会提前混用新信息。" />}
        {doc.error_message && <Alert type="warning" showIcon message="文档处理未完成" description={doc.error_message} action={canEdit && ['failed', 'dispatch_failed', 'needs_reindex'].includes(doc.status) ? <Button loading={retrying} onClick={retry}>重试处理</Button> : undefined} />}
        {!['done', 'failed', 'dispatch_failed', 'delete_failed', 'needs_reindex'].includes(doc.status) && <Alert type="info" showIcon message="文档正在处理，状态将自动更新；原文件仍可查看" />}
        <Tabs activeKey={tab} onChange={setTab} items={[{ key: 'original', label: '原文查看', children: original }, { key: 'chunks', label: `入库内容（${doc.text_chunks}）`, children: content }, { key: 'info', label: '资料信息', children: info }]} />
      </>}
    </div></main></div>;
}
import { formatTimestamp } from '../services/timestamps';
