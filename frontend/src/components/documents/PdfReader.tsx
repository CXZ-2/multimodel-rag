import { useState } from "react";
import { Alert, Button, InputNumber, Space, Spin } from "antd";
import { LeftOutlined, RightOutlined, MinusOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";

export default function PdfReader({ id, pages, pageBase = `/api/documents/${id}/pages` }: { id: string; pages: number; pageBase?: string }) {
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(100);
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const changePage = (next: number) => {
    next = Math.max(1, Math.min(pages, Math.floor(next)));
    if (next === page) return;
    setLoading(true); setError(false); setPage(next);
  };
  const retry = () => { setLoading(true); setError(false); setVersion(v => v + 1); };
  const imageUrl = `${pageBase}/${page}?v=${version}`;
  const first = Math.max(1, Math.min(page - 1, pages - 2));
  return <div className="local-pdf-reader">
    <div className="pdf-toolbar">
      <Space><Button aria-label="上一页" icon={<LeftOutlined />} disabled={page === 1} onClick={() => changePage(page - 1)} />
        <label className="pdf-page-input">第 <InputNumber aria-label="PDF页码" min={1} max={pages} value={page} controls={false} onChange={value => { if (value !== null) changePage(value); }} /> 页 / 共 {pages} 页</label>
        <Button aria-label="下一页" icon={<RightOutlined />} disabled={page === pages} onClick={() => changePage(page + 1)} /></Space>
      <Space><Button aria-label="缩小" icon={<MinusOutlined />} disabled={zoom <= 50} onClick={() => setZoom(v => Math.max(50, v - 25))} />
        <Button onClick={() => setZoom(100)} title="恢复适合宽度">{zoom}%</Button>
        <Button aria-label="放大" icon={<PlusOutlined />} disabled={zoom >= 200} onClick={() => setZoom(v => Math.min(200, v + 25))} />
        <Button icon={<ReloadOutlined />} onClick={retry}>重试</Button></Space>
    </div>
    <div className="pdf-reading-area">
      <nav className="pdf-thumbnails" aria-label="PDF页面缩略图">{Array.from({ length: Math.min(3, pages) }, (_, index) => first + index).map(number =>
        <button key={number} className={page === number ? "selected" : ""} aria-label={`查看第${number}页`} onClick={() => changePage(number)}>
          <img loading="lazy" src={`${pageBase}/${number}`} alt={`第 ${number} 页缩略图`} /><span>{number}</span></button>)}</nav>
      <div className="pdf-sheet-scroll" key={page}>
        {loading && <div className="pdf-loading"><Spin tip="正在渲染原文页面" /></div>}
        {error && <div className="pdf-page-error"><Alert type="error" showIcon message="这一页未能加载" description="请检查服务连接后重试；也可使用上方入口下载原文件。" action={<Button onClick={retry}>重试本页</Button>} /></div>}
        <img key={imageUrl} className="pdf-page-image" src={imageUrl} alt={`PDF 原文第 ${page} 页`} style={{ width: `${zoom}%`, display: error ? "none" : "block" }}
          onLoad={() => setLoading(false)} onError={() => { setLoading(false); setError(true); }} />
      </div>
    </div>
  </div>;
}
