import { test } from "node:test";
import assert from "node:assert/strict";
import { unified } from "unified";
import remarkParse from "remark-parse";
import remarkRehype from "remark-rehype";
import { citationPlugin } from "../src/services/citations.ts";

async function renderTree(markdown: string) {
  const processor = unified().use(remarkParse).use(remarkRehype).use(citationPlugin, [1, 4]);
  return processor.run(processor.parse(markdown));
}

test("普通正文中所有有效来源编号转为按钮，无效编号保持原文", async () => {
  const tree = await renderTree("依据[来源1]及[来源4]，未知[来源9]。");
  const children = (tree.children[0] as any).children;
  assert.deepEqual(children.filter((n: any) => n.tagName === "button").map((n: any) => n.properties["data-citation-index"]), [1, 4]);
  assert.ok(children.some((n: any) => n.value?.includes("[来源9]")));
});

test("代码块、行内代码、外链文本及链接地址保持不变", async () => {
  const markdown = "`[来源1]`\n\n```text\n[来源4]\n```\n\n[[来源1]](https://example.com/x)\n\n[官网](https://example.com/%5B来源4%5D)";
  const plain = unified().use(remarkParse).use(remarkRehype);
  assert.deepEqual(await renderTree(markdown), await plain.run(plain.parse(markdown)));
});
