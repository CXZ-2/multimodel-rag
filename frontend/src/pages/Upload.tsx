import { useState, useEffect } from "react";
import { useNavigate, useLocation } from "react-router-dom";
import { Upload, Button, Typography, message, Tag, Space, Segmented, Pagination } from "antd";
import {
  InboxOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  RocketOutlined,
  LoadingOutlined,
  CloseCircleOutlined,
  SyncOutlined,
  DeleteOutlined,
  GlobalOutlined,
  FolderOpenOutlined,
  ReloadOutlined,
} from "@ant-design/icons";
import type { UploadProps } from "antd";
import { uploadDocuments, getDocumentStatus, type DocumentInfo } from "../services/api";
import Sidebar from "../components/layout/Sidebar";
import { STATUS_MAP } from "../constants";

const { Dragger } = Upload;
const { Title, Text } = Typography;
const TERMINAL_STATUSES = ["done", "failed", "dispatch_failed", "delete_failed", "needs_reindex"];
const isFailed = (doc: DocumentInfo) => ["failed", "dispatch_failed", "delete_failed"].includes(doc.status);

export default function UploadPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [uploading, setUploading] = useState(false);
  const [results, setResults] = useState<DocumentInfo[]>(() => {
    try {
      const saved = localStorage.getItem("upload_results");
      return saved ? JSON.parse(saved) : [];
    } catch { return []; }
  });
  const [resultGroup, setResultGroup] = useState<"all" | "failed">("all");
  const [resultPage, setResultPage] = useState(1);
  const [refreshing, setRefreshing] = useState(false);

  async function refreshResults(rows: DocumentInfo[]) {
    setRefreshing(true);
    try {
      for (let start = 0; start < rows.length; start += 7) {
        const updated = await Promise.all(rows.slice(start, start + 7).map(async (doc) => {
          try { return { ...doc, ...await getDocumentStatus(doc.id) }; }
          catch { return doc; }
        }));
        const updates = new Map(updated.map((doc) => [doc.id, doc]));
        setResults((current) => current.map((doc) => updates.get(doc.id) || doc));
      }
    } finally { setRefreshing(false); }
  }

  useEffect(() => { void refreshResults(results.filter(isFailed)); }, []);

  // Persist results to localStorage
  useEffect(() => {
    localStorage.setItem("upload_results", JSON.stringify(results));
  }, [results]);

  // Poll status for in-progress documents
  useEffect(() => {
    const pending = results.filter((d) => !TERMINAL_STATUSES.includes(d.status));
    if (!pending.length) return;
    const timer = setInterval(async () => {
      const updated = await Promise.all(
        pending.map(async (d) => {
          try {
            const s = await getDocumentStatus(d.id);
            return { ...d, status: s.status, text_chunks: s.text_chunks, image_count: s.image_count, error_message: s.error_message };
          } catch { return d; }
        })
      );
      const updates = new Map(updated.map((doc) => [doc.id, doc]));
      setResults((current) => current.map((doc) => updates.get(doc.id) || doc));
    }, 2000);
    return () => clearInterval(timer);
  }, [results]);

  const handleUpload = async (files: File[]) => {
    const supported = files.filter((file) => /\.(pdf|docx)$/i.test(file.name));
    if (supported.length !== files.length) message.warning("仅支持 PDF 和 Word docx，已跳过其他格式");
    if (!supported.length) return;
    files = supported;
    setUploading(true);
    setResults([]);
    setResultPage(1);
    setResultGroup("all");
    const docs: DocumentInfo[] = [];
    try {
      for (let start = 0; start < files.length; start += 20) {
        const batch = await uploadDocuments(files.slice(start, start + 20));
        docs.push(...batch);
        setResults((current) => [...current, ...batch]);
      }
      const failed = docs.filter((d) => d.status === "dispatch_failed").length;
      if (failed) message.warning(`${failed} 个文件派发失败，文件已保存，请到知识库管理重试`);
      else message.success(`${docs.length} 个文件已提交处理`);
    } catch (e: any) {
      const msg = e?.response?.data?.detail ?? e?.message ?? "上传失败";
      message.error(docs.length ? `已有${docs.length}个文件提交，后续上传失败：${msg}` : msg);
    } finally {
      setUploading(false);
    }
  };

  const uploadProps: UploadProps = {
    accept: ".pdf,.docx",
    multiple: true,
    showUploadList: false,
    disabled: uploading,
    beforeUpload: (file, fileList) => {
      if (file === fileList[0]) void handleUpload(fileList as File[]);
      return false;
    },
  };

  const doneCount = results.filter((d) => d.status === "done").length;
  const failedCount = results.filter((d) => ["failed", "dispatch_failed", "delete_failed"].includes(d.status)).length;
  const pendingCount = results.filter((d) => !TERMINAL_STATUSES.includes(d.status)).length;
  const filteredResults = resultGroup === "failed" ? results.filter(isFailed) : results;
  const visibleResults = filteredResults.slice((resultPage - 1) * 7, resultPage * 7);
  useEffect(() => {
    const lastPage = Math.max(1, Math.ceil(filteredResults.length / 7));
    if (resultPage > lastPage) setResultPage(lastPage);
  }, [filteredResults.length, resultPage]);

  return (
    <div className="app-shell">
      <Sidebar />

      {/* Main */}
      <main className="app-main document-page">
        <header className="app-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Text style={{ color: "var(--text-muted)", fontSize: 13 }}>文档管理</Text>
            <Text style={{ color: "var(--border)", fontSize: 13 }}>/</Text>
            <Text style={{ color: "var(--text)", fontSize: 13, fontWeight: 600 }}>上传文档</Text>
          </div>
          <Space size={8}>
            <Button
              type="primary"
              icon={<RocketOutlined />}
              onClick={() => navigate("/chat")}
            >
              进入问答
            </Button>
          </Space>
        </header>

        <div className="app-content">
          {/* Upload Card */}
          <div className="upload-card upload-page-card">
            <div className="upload-card-header">
              <div>
                <Text strong style={{ fontSize: 15, color: "var(--text)" }}>
                  上传文档
                </Text>
                <Text style={{ fontSize: 12, color: "var(--text-muted)", marginLeft: 10 }}>
                  支持批量选择 · 文件夹上传 · 拖拽文件
                </Text>
              </div>
              <Space>
                <Tag color="blue" style={{ borderRadius: 6 }}>最大500MB / 文件</Tag>
                <Upload {...uploadProps}>
                  <Button type="primary" icon={<CloudUploadOutlined />} loading={uploading}>上传</Button>
                </Upload>
                <Upload {...uploadProps} directory>
                  <Button icon={<FolderOpenOutlined />} disabled={uploading}>上传文件夹</Button>
                </Upload>
              </Space>
            </div>

            <div className="upload-card-body">
              {results.length === 0 && <Dragger
                {...uploadProps}
                className="custom-dragger"
              >
                <InboxOutlined style={{
                  fontSize: 52,
                  color: "#d1d5db",
                  transition: "all var(--transition)",
                }} />
                <p style={{
                  fontSize: 15,
                  fontWeight: 600,
                  color: "var(--text)",
                  margin: "12px 0 4px",
                }}>
                  点击或拖拽多个文档到此区域
                </p>
                <p style={{
                  fontSize: 12,
                  color: "var(--text-muted)",
                  lineHeight: 1.6,
                  maxWidth: 340,
                  margin: "0 auto",
                }}>
                  仅支持 PDF、Word docx 格式，可多选文件或使用“上传文件夹”，包含子文件夹。
                  上传后系统自动解析、清洗并生成向量索引。
                </p>
              </Dragger>}

              {/* Uploading indicator */}
              {uploading && (
                <div style={{
                  marginTop: 20,
                  background: "var(--primary-light)",
                  border: "1px solid var(--primary-soft)",
                  borderRadius: "var(--radius)",
                  padding: "16px 20px",
                  display: "flex",
                  alignItems: "center",
                  gap: 14,
                }}>
                  <div style={{
                    width: 40,
                    height: 40,
                    borderRadius: 11,
                    background: "var(--primary)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    animation: "pulse-ring 2s infinite",
                  }}>
                    <CloudUploadOutlined style={{ color: "#fff", fontSize: 18 }} />
                  </div>
                  <div style={{ flex: 1 }}>
                    <Text strong style={{ fontSize: 14, color: "var(--text)" }}>
                      正在提交文件...
                    </Text>
                    <div style={{
                      marginTop: 8,
                      height: 4,
                      borderRadius: 2,
                      background: "var(--primary-soft)",
                      overflow: "hidden",
                    }}>
                      <div className="skeleton-shimmer" style={{ height: "100%", borderRadius: 2 }} />
                    </div>
                  </div>
                </div>
              )}

              {/* File Queue / Results */}
              {results.length > 0 && (
                <div className="upload-results">
                  <div style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    marginBottom: 14,
                  }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                      {doneCount === results.length
                        ? <CheckCircleOutlined style={{ fontSize: 18, color: "#10b981" }} />
                        : pendingCount > 0 ? <LoadingOutlined style={{ fontSize: 18, color: "var(--primary)" }} />
                        : <CloseCircleOutlined style={{ fontSize: 18, color: "#ef4444" }} />
                      }
                      <Text strong style={{ fontSize: 15, color: "var(--text)" }}>
                        {doneCount === results.length
                          ? `全部完成 · ${results.length} 个文件`
                          : `${pendingCount > 0 ? "处理中" : "处理结束"} · ${doneCount}/${results.length} 完成${failedCount > 0 ? ` · ${failedCount} 失败` : ""}`}
                      </Text>
                    </div>
                    <Space size={8}>
                      <Button size="small" icon={<ReloadOutlined />} loading={refreshing} disabled={uploading}
                        onClick={() => void refreshResults(results)}>刷新状态</Button>
                      <Button
                        size="small"
                        onClick={() => navigate("/knowledge")}
                        style={{ borderRadius: 8 }}
                      >
                        知识库管理
                      </Button>
                      <Button
                        size="small"
                        onClick={() => { setResults([]); localStorage.removeItem("upload_results"); }}
                        style={{ borderRadius: 8 }}
                      >
                        清除记录
                      </Button>
                    </Space>
                  </div>

                  <Segmented options={[{ label: `全部（${results.length}）`, value: "all" },
                    { label: `未成功（${failedCount}）`, value: "failed" }]} value={resultGroup}
                    onChange={(value) => { setResultGroup(value as "all" | "failed"); setResultPage(1); }}
                    style={{ alignSelf: "flex-start", marginBottom: 12 }} />
                  <div className="document-list-scroll" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    {visibleResults.map((doc) => {
                      const statusInfo = STATUS_MAP[doc.status] || STATUS_MAP.pending;
                      const failed = ["failed", "dispatch_failed", "delete_failed"].includes(doc.status);
                      return (
                        <div
                          key={doc.id}
                          style={{
                            background: "var(--bg-base)",
                            border: "1px solid var(--border-light)",
                            borderRadius: "var(--radius-sm)",
                            padding: "8px 12px",
                            display: "flex",
                            alignItems: "center",
                            gap: 10,
                          }}
                        >
                          <div style={{
                            width: 36,
                            height: 36,
                            borderRadius: 9,
                            background: doc.status === "done" ? "#ecfdf5" : failed ? "#fef2f2" : "#eff3ff",
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "center",
                            flexShrink: 0,
                          }}>
                            {doc.status === "done" ? (
                              <CheckCircleOutlined style={{ color: "#10b981", fontSize: 16 }} />
                            ) : failed ? (
                              <CloseCircleOutlined style={{ color: "#ef4444", fontSize: 16 }} />
                            ) : (
                              <SyncOutlined spin style={{ color: "var(--primary)", fontSize: 16 }} />
                            )}
                          </div>
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                              <Text className="upload-result-title" style={{ fontSize: 13, fontWeight: 500, color: "var(--text)" }}>
                                {doc.filename}
                              </Text>
                              <Tag color={statusInfo.color} style={{ margin: 0, fontSize: 10 }}>
                                {statusInfo.icon} {statusInfo.label}
                              </Tag>
                            </div>
                            {doc.status === "done" && (
                              <Text style={{ fontSize: 11, color: "var(--text-muted)" }}>
                                {doc.text_chunks} 个文本块 · {doc.image_count} 张图片
                              </Text>
                            )}
                            {failed && doc.error_message && (
                              <Text type="danger" ellipsis={{ tooltip: doc.error_message }} style={{ fontSize: 11, display: "block" }}>
                                {doc.error_message}
                              </Text>
                            )}
                            {!TERMINAL_STATUSES.includes(doc.status) && (
                              <Text style={{ fontSize: 11, color: "var(--text-muted)" }}>
                                异步处理中...
                              </Text>
                            )}
                          </div>
                          <div style={{ width: 80, flexShrink: 0, textAlign: "right" }}>
                            <Text style={{ fontSize: 11, color: "var(--text-muted)" }}>
                              {(doc.file_size / 1024).toFixed(0)} KB
                            </Text>
                          </div>
                          <Button
                            type="text"
                            size="small"
                            icon={<DeleteOutlined />}
                            onClick={() => {
                              const next = results.filter((d) => d.id !== doc.id);
                              setResults(next);
                              if (next.length === 0) localStorage.removeItem("upload_results");
                            }}
                            style={{ color: "var(--text-muted)", flexShrink: 0 }}
                          />
                        </div>
                      );
                    })}
                  </div>
                  <div className="document-pagination">
                    <Pagination current={resultPage} pageSize={7} total={filteredResults.length} showSizeChanger={false}
                      onChange={setResultPage} showTotal={(count) => `共${count}份`} />
                  </div>

                </div>
              )}
            </div>
          </div>
        </div>
      </main>

    </div>
  );
}
