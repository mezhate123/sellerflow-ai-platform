// 前端中文标签、时间与搜索词解析工具的单元测试.
import { describe, expect, it } from "vitest";

import {
  DATA_SOURCE_LABELS,
  draftFieldLabel,
  eventLabel,
  executionActionLabel,
  executionEventLabel,
  executionStatusLabel,
  fieldLabel,
  parseSearchTerms,
  priorityLabel,
  parseInventoryBatch,
  sectionLabel,
  statusLabel,
} from "../format";

describe("审核页面展示辅助函数", () => {
  it("把后端状态和常见事实字段转换为中文", () => {
    expect(statusLabel("needs_review")).toBe("待审核");
    expect(statusLabel("approved")).toBe("已通过");
    expect(statusLabel("returned")).toBe("已退回");
    expect(fieldLabel("package_contents")).toBe("包装清单");
    expect(fieldLabel("custom_new_field")).toBe("custom_new_field");
    expect(draftFieldLabel("key_points")).toBe("卖点");
    expect(eventLabel("approved")).toBe("审核通过");
    expect(eventLabel("reopened")).toBe("重新打开修订");
    expect(eventLabel("plan_updated")).toBe("调整任务计划");
    expect(priorityLabel("urgent")).toBe("紧急");
    expect(sectionLabel("key_points[2]")).toBe("卖点 3");
    expect(sectionLabel("search_terms[0]")).toBe("搜索词 1");
    expect(sectionLabel("attributes[3]")).toBe("结构化属性 4");
    expect(executionStatusLabel("reconciling")).toBe("待对账");
    expect(executionActionLabel("pause_listing")).toBe("暂停商品");
    expect(executionEventLabel("pause_unknown")).toBe("暂停结果未知, 等待对账");
    expect(DATA_SOURCE_LABELS.real_trial).toBe("真实试用");
    expect(DATA_SOURCE_LABELS.legacy_unclassified).toBe("历史未分类");
  });

  it("支持英文逗号、中文逗号和换行分隔搜索词并清理空白", () => {
    expect(parseSearchTerms("insulated bottle, 500ml water bottle\nmatte black，wide mouth , ,")).toEqual([
      "insulated bottle",
      "500ml water bottle",
      "matte black",
      "wide mouth",
    ]);
    expect(parseSearchTerms(" , \n ， ")).toEqual([]);
  });

  it("解析批量库存清单并拒绝无效数量", () => {
    expect(parseInventoryBatch("SKU-1,0\nSKU-2，30\nSKU-3\t5")).toEqual([
      { sku: "SKU-1", quantity: 0 },
      { sku: "SKU-2", quantity: 30 },
      { sku: "SKU-3", quantity: 5 },
    ]);
    expect(() => parseInventoryBatch("SKU-1,-1")).toThrow("无效");
  });
});
