interface MarkdownNode {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: MarkdownNode[];
}

export function citationPlugin(indices: number[]) {
  const validIndices = new Set(indices);
  return (tree: MarkdownNode) => {
    const visit = (node: MarkdownNode) => {
      if (["a", "code", "pre"].includes(node.tagName || "") || !node.children) return;
      node.children = node.children.flatMap((child) => {
        if (child.type !== "text" || !child.value) {
          visit(child);
          return [child];
        }
        const parts: MarkdownNode[] = [];
        let cursor = 0;
        for (const match of child.value.matchAll(/\[来源([1-9]\d*)\]/g)) {
          const index = Number(match[1]);
          if (!validIndices.has(index)) continue;
          const start = match.index!;
          if (start > cursor) parts.push({ type: "text", value: child.value.slice(cursor, start) });
          parts.push({ type: "element", tagName: "button", properties: {
            type: "button", "data-citation-index": index, className: ["citation-link"],
            "aria-label": `查看来源${index}`,
          }, children: [{ type: "text", value: match[0] }] });
          cursor = start + match[0].length;
        }
        if (!parts.length) return [child];
        if (cursor < child.value.length) parts.push({ type: "text", value: child.value.slice(cursor) });
        return parts;
      });
    };
    visit(tree);
  };
}
