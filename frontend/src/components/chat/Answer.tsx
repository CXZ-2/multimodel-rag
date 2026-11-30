import { useState } from "react";
import ReactMarkdown from "react-markdown";
import { Tag, Typography } from "antd";
import { citationPlugin } from "../../services/citations";
import type { SourceItem } from "../../services/api";

const { Text, Paragraph } = Typography;

export default function Answer({ id, content, sources = [] }: { id: number; content: string; sources?: SourceItem[] }) {
  const [expanded, setExpanded] = useState(false);
  return <>
    <ReactMarkdown rehypePlugins={[[citationPlugin, sources.map((source) => source.index)]]} components={{
      p: ({ children }) => <Paragraph style={{ marginBottom: 8, fontSize: 13.5, lineHeight: 1.75 }}>{children}</Paragraph>,
      button: ({ node, children, ...props }) => <button {...props} onClick={() => {
        const index = Number(node?.properties?.["data-citation-index"] ?? node?.properties?.dataCitationIndex);
        setExpanded(true);
        requestAnimationFrame(() => {
          const card = document.getElementById(`source-${id}-${index}`);
          card?.scrollIntoView({ behavior: "smooth", block: "center" });
          card?.focus({ preventScroll: true });
        });
      }}>{children}</button>,
      img: ({ alt }) => <Text type="secondary">[历史媒体已停用：{alt || "图片"}]</Text>,
      a: ({ href, children }) => {
        if (href && (/\/api\/videos(?:\/|$)/i.test(href) || /\.(mp4|mov|webm)(\?|$)/i.test(href))) {
          return <Text type="secondary">{children}（历史视频已停用）</Text>;
        }
        return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
      },
    }}>{content}</ReactMarkdown>
    {sources.length > 0 && <div className="sources-section">
      <button type="button" className="sources-toggle" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        参考来源 · 共 {sources.length} 条 · {expanded ? "收起 ▲" : "展开 ▼"}
      </button>
      {expanded && sources.map((source, i) => {
        const meta = source.metadata || {};
        const legacyMedia = source.type === "image" || source.type === "video";
        const location = meta.source_type === "docx"
          ? `Word 第 ${meta.paragraph_start ?? "未知"} 至 ${meta.paragraph_end ?? "未知"} 段`
          : `PDF 第 ${meta.page_start ?? source.page ?? "未知"} 至 ${meta.page_end ?? source.page ?? "未知"} 页`;
        return <div key={i} id={`source-${id}-${source.index}`} tabIndex={-1} className="source-item">
          <div style={{ marginBottom: 6 }}><Tag color="blue">[来源{source.index}]</Tag>{meta.source_scope === "conversation_attachment" && <Tag>会话补充资料</Tag>}<Text strong>{meta.document_title || source.doc_name || "历史来源"}</Text></div>
          <div className="source-metadata">
            <span>文件：{source.doc_name || "未记录"}</span>
            <span>章条：{[meta.chapter, meta.article_number, meta.article_title].filter(Boolean).join(" · ") || "未记录"}</span>
            <span>位置：{legacyMedia ? "历史媒体来源" : location}</span>
          </div>
          {legacyMedia && <Text type="secondary">历史图片／视频来源已停用，保留文字记录，不加载媒体。</Text>}
          <div className="source-excerpt"><Text type="secondary">提取原文：</Text>{source.content || (legacyMedia ? "该历史媒体来源未保存原文片段" : "该来源未记录原文片段")}</div>
        </div>;
      })}
    </div>}
  </>;
}
