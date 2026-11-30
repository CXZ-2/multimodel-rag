import { useState, useEffect, useCallback, useRef } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Button, Table, Tag, Typography, Space, message, Upload,
  Empty, Popconfirm, Segmented, Pagination, Tooltip,
} from "antd";
import {
  CloudUploadOutlined, SearchOutlined, DatabaseOutlined,
  DeleteOutlined,
  FilePdfOutlined, ReloadOutlined,
  FolderOpenOutlined,
  CheckCircleOutlined, CloseCircleOutlined, SyncOutlined,
  GlobalOutlined, PictureOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { listDocuments, uploadDocuments, getDocumentStatus, deleteDocument, batchDeleteDocuments, retryDocument, type DocumentInfo } from "../services/api";
import Sidebar from "../components/layout/Sidebar";
import { STATUS_MAP } from "../constants";

const { Title, Text } = Typography;
const canReprocess = (doc: DocumentInfo) => /\.(pdf|docx)$/i.test(doc.filename) && !["crawled", "video", "generated"].includes(doc.source_type || "");
const disabledReason = "该历史来源已停用，仅支持查看和删除；重新处理仅适用于上传的 PDF／Word docx";

export default function KnowledgeBase() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [total, setTotal] = useState(0);
  const requestedPage = Number(params.get("page"));
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
  const statusGroup = params.get("status") === "failed" ? "failed" : "all";
  const setPage = (value: number) => setParams(previous => { const next = new URLSearchParams(previous); next.set("page", String(value)); return next; });
  const setStatusGroup = (value: "all" | "failed") => setParams(previous => { const next = new URLSearchParams(previous); next.set("status", value); next.set("page", "1"); return next; });
  const groupRef = useRef(statusGroup);
  groupRef.current = statusGroup;
  const pageRef = useRef(page);
  pageRef.current = page;
  const fetchVersion = useRef(0);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);

  const fetchDocs = useCallback(async () => {
    if (page !== pageRef.current || statusGroup !== groupRef.current) return;
    const version = ++fetchVersion.current;
    setLoading(true);
    try {
      const res = await listDocuments({ page, page_size: 7, status_group: statusGroup === "failed" ? "failed" : undefined });
      if (version !== fetchVersion.current || page !== pageRef.current || statusGroup !== groupRef.current) return;
      setDocs(res.items);
      setTotal(res.total);
      const lastPage = Math.max(1, Math.ceil(res.total / 7));
      if (page > lastPage) setPage(lastPage);
    } catch { if (version === fetchVersion.current) message.error("获取文档列表失败"); }
    finally { if (version === fetchVersion.current) setLoading(false); }
  }, [page, statusGroup]);

  useEffect(() => { fetchDocs(); }, [fetchDocs]);

  // Poll status for in-progress docs (parallelized)
  useEffect(() => {
    const pendingDocs = docs.filter((d) => !["done", "failed", "dispatch_failed", "delete_failed", "needs_reindex"].includes(d.status));
    if (!pendingDocs.length) return;
    let active = true;
    const timer = setInterval(async () => {
      const results = await Promise.all(
        pendingDocs.map(async (d) => {
          try {
            const s = await getDocumentStatus(d.id);
            return s.status;
          } catch (e: any) { return e?.response?.status === 404 ? "deleted" : d.status; }
        })
      );
      if (!active) return;
      const changed = results.some((s, i) => s !== pendingDocs[i].status);
      if (changed) fetchDocs();
    }, 2000);
    return () => { active = false; clearInterval(timer); };
  }, [docs, fetchDocs]);

  const handleUpload = async (files: File[]) => {
    const supported = files.filter((file) => /\.(pdf|docx)$/i.test(file.name));
    if (supported.length !== files.length) message.warning("仅支持 PDF 和 Word docx，已跳过其他格式");
    if (!supported.length) return;
    files = supported;
    setUploading(true);
    const res: DocumentInfo[] = [];
    try {
      for (let start = 0; start < files.length; start += 20) {
        res.push(...await uploadDocuments(files.slice(start, start + 20)));
        await fetchDocs();
      }
      const failed = res.filter((d) => d.status === "dispatch_failed").length;
      if (failed) message.warning(`${failed} 个文件派发失败，文件已保存，请点击重试`);
      else message.success(`${res.length} 个文件已提交处理`);
      setPage(1);
      await fetchDocs();
    } catch (e: any) {
      const detail = e?.response?.data?.detail ?? "上传失败";
      message.error(res.length ? `已有${res.length}个文件提交，后续上传失败：${detail}` : detail);
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      const res = await deleteDocument(id);
      message.success(res.status === "deleted" ? "已删除并清理向量" : "正在删除，后台完成后列表会更新");
      fetchDocs();
    } catch { message.error("删除失败"); }
  };

  const handleBatchDelete = async () => {
    try {
      const ids = selectedRowKeys.map(String);
      const res = await batchDeleteDocuments(ids);
      if (res.errors.length) message.error(res.errors.join("；"));
      else message.success(`已删除 ${res.deleted} 个，正在删除 ${res.deleting} 个`);
      setSelectedRowKeys([]);
      fetchDocs();
    } catch { message.error("批量删除失败"); }
  };

  const handleRetry = async (doc: DocumentInfo) => {
    if (!canReprocess(doc) && doc.status !== "delete_failed") { message.info(disabledReason); return; }
    try {
      if (doc.status === "delete_failed") await handleDelete(doc.id);
      else {
        const updated = await retryDocument(doc.id);
        if (updated.status === "dispatch_failed") message.error(updated.error_message || "任务派发失败，请检查服务连接");
        else message.success("已提交重新处理");
      }
      await fetchDocs();
    } catch (e: any) { message.error(e?.response?.data?.detail || "重试失败"); }
  };

  const columns: ColumnsType<DocumentInfo> = [
    {
      title: "文件名", dataIndex: "filename", key: "filename",
      render: (name: string, record: DocumentInfo) => {
        if (record.source_type === "crawled" && record.source_url) {
          return (
            <a href={record.source_url} target="_blank" rel="noopener noreferrer">
              <FilePdfOutlined style={{ marginRight: 8, color: "#3b82f6" }} />
              {name}
            </a>
          );
        }
        return (
          <a href={`/knowledge/${record.id}`} onClick={(event) => { if (event.ctrlKey || event.metaKey || event.shiftKey) return; event.preventDefault(); navigate(`/knowledge/${record.id}`, { state: { returnTo: `/knowledge?page=${page}&status=${statusGroup}` } }); }}>
            <FilePdfOutlined style={{ marginRight: 8, color: "#ef4444" }} />
            {name}
          </a>
        );
      },
    },
    {
      title: "大小", dataIndex: "file_size", key: "file_size", width: 100,
      render: (s: number) => {
        const mb = s / 1024 / 1024;
        return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(s / 1024).toFixed(0)} KB`;
      },
    },
    {
      title: "状态", dataIndex: "status", key: "status", width: 120,
      render: (s: string, record: DocumentInfo) => {
        const m = STATUS_MAP[s] || STATUS_MAP.pending;
        return <div><Tag color={m.color} icon={m.icon}>{m.label}</Tag>
          {record.error_message && <Tooltip title={record.error_message}><Text type="danger" style={{ display: "block", maxWidth: 220, fontSize: 11 }} ellipsis>{record.error_message}</Text></Tooltip>}
        </div>;
      },
    },
    {
      title: "文本块", dataIndex: "text_chunks", key: "text_chunks", width: 80,
    },
    {
      title: "图片", dataIndex: "image_count", key: "image_count", width: 60,
    },
    {
      title: "来源", dataIndex: "source_type", key: "source_type", width: 90,
      render: (t: string) => {
        if (t === "crawled") return <Tag color="purple">网页爬取</Tag>;
        return <Tag color="default">上传</Tag>;
      },
    },
    {
      title: "上传时间", dataIndex: "uploaded_at", key: "uploaded_at", width: 160,
      render: (t: string) => formatTimestamp(t),
    },
    {
      title: "操作", key: "actions", width: 140,
      render: (_: any, record: DocumentInfo) => (
        <Space>
        {["failed", "dispatch_failed", "delete_failed", "needs_reindex"].includes(record.status) && (
          <Tooltip title={!canReprocess(record) && record.status !== "delete_failed" ? disabledReason : undefined}>
            <span><Button size="small" disabled={!canReprocess(record) && record.status !== "delete_failed"} onClick={() => handleRetry(record)}>{record.status === "delete_failed" ? "重试删除" : "重试"}</Button></span>
          </Tooltip>
        )}
        <Popconfirm title="确认删除此文档？" onConfirm={() => handleDelete(record.id)}>
          <Button type="text" danger icon={<DeleteOutlined />} size="small" />
        </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div className="app-shell">
      <Sidebar statusText={`${total} 个${statusGroup === "failed" ? "未成功文档" : "文档"}`} />

      {/* Main */}
      <main className="app-main document-page">
        <header className="app-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Text style={{ color: "var(--text-muted)", fontSize: 13 }}>知识库</Text>
            <Text style={{ color: "var(--border)", fontSize: 13 }}>/</Text>
            <Text style={{ color: "var(--text)", fontSize: 13, fontWeight: 600 }}>文档管理</Text>
          </div>
          <Space>
            {selectedRowKeys.length > 0 && (
              <Popconfirm
                title={`确认删除选中的 ${selectedRowKeys.length} 个文档？此操作不可恢复`}
                onConfirm={handleBatchDelete}
              >
                <Button danger icon={<DeleteOutlined />}>
                  已选 {selectedRowKeys.length} 项 · 批量删除
                </Button>
              </Popconfirm>
            )}
            <Upload accept=".pdf,.docx" multiple showUploadList={false} disabled={uploading}
              beforeUpload={(file, fileList) => {
                if (file === fileList[0]) void handleUpload(fileList as File[]);
                return false;
              }}>
              <Button type="primary" icon={<CloudUploadOutlined />} loading={uploading}>
                上传
              </Button>
            </Upload>
            <Upload accept=".pdf,.docx" directory multiple showUploadList={false} disabled={uploading}
              beforeUpload={(file, fileList) => {
                if (file === fileList[0]) void handleUpload(fileList as File[]);
                return false;
              }}>
              <Button icon={<FolderOpenOutlined />} disabled={uploading}>上传文件夹</Button>
            </Upload>
            <Button icon={<ReloadOutlined />} onClick={fetchDocs}>刷新</Button>
          </Space>
        </header>

        <div className="app-content">
          <Segmented options={[{ label: "全部文档", value: "all" }, { label: "未成功", value: "failed" }]}
            value={statusGroup} onChange={(value) => { setStatusGroup(value as "all" | "failed"); }}
            style={{ alignSelf: "flex-start", marginBottom: 14 }} />
          <div className="document-list-scroll">
          <Table
            columns={columns}
            dataSource={docs}
            rowKey="id"
            loading={loading}
            size="small"
            locale={{ emptyText: <Empty description={statusGroup === "failed" ? "暂无未成功文档" : "暂无文档，点击「上传」添加"} /> }}
            pagination={false}
            style={{ background: "#fff", borderRadius: "var(--radius)", overflow: "hidden" }}
            rowSelection={{
              selectedRowKeys,
              onChange: (keys) => setSelectedRowKeys(keys),
            }}
          />
          </div>
          <div className="document-pagination">
            <Pagination current={page} pageSize={7} total={total} showSizeChanger={false} onChange={setPage}
              showTotal={(count) => `共${count}份`} />
          </div>
        </div>
      </main>

    </div>
  );
}
import { formatTimestamp } from '../services/timestamps';
