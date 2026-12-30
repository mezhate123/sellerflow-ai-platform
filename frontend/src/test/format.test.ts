// 前端中文标签、时间与搜索词解析工具的单元测试.
import { describe, expect, it } from "vitest";

import {
  draftFieldLabel,
  eventLabel,
  executionActionLabel,
  executionEventLabel,
  executionStatusLabel,
  fieldLabel,
  parseSearchTerms,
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
    expect(sectionLabel("key_points[2]")).toBe("卖点 3");
    expect(executionStatusLabel("reconciling")).toBe("待对账");
    expect(executionActionLabel("pause_listing")).toBe("暂停商品");
    expect(executionEventLabel("pause_unknown")).toBe("暂停结果未知, 等待对账");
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
});
