import { test } from "node:test";
import assert from "node:assert/strict";
import { getHealthStatus } from "../src/services/api.ts";

test("健康接口正常、组件异常与断网均返回真实状态", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () => Response.json({ status: "healthy" });
    assert.equal(await getHealthStatus(), "healthy");
    globalThis.fetch = async () => Response.json({ status: "degraded" }, { status: 503 });
    assert.equal(await getHealthStatus(), "degraded");
    globalThis.fetch = async () => { throw new Error("Network unavailable"); };
    assert.equal(await getHealthStatus(), "unavailable");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
