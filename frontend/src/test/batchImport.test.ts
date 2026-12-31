// 批量导入解析测试: 验证 JSON 数组、JSON Lines、必填字段、数量和重复 SKU.
import { describe, expect, it } from "vitest";

import { parseBatchImport } from "../batchImport";

describe("批量商品资料解析", () => {
  it("支持 JSON 数组和 JSON Lines 并去除字段空白", () => {
    expect(parseBatchImport('[{"sku":" A1 ","product_name":" 商品 A ","source_text":" 资料 "}]')).toEqual([
      { sku: "A1", product_name: "商品 A", source_text: "资料" },
    ]);
    expect(parseBatchImport('{"sku":"A1","product_name":"商品","source_text":"资料"}\n{"sku":"A2","product_name":"商品2","source_text":"资料2"}')).toHaveLength(2);
  });

  it("拒绝空输入、缺字段和重复 SKU", () => {
    expect(() => parseBatchImport(" ")).toThrow("请粘贴");
    expect(() => parseBatchImport('[{"sku":"A1"}]')).toThrow("必须包含");
    expect(() => parseBatchImport('[{"sku":"A1","product_name":"A","source_text":"x"},{"sku":"a1","product_name":"B","source_text":"y"}]')).toThrow("重复 SKU");
  });

  it("限制每次最多五十个商品", () => {
    const items = Array.from({ length: 51 }, (_, index) => ({ sku: `SKU-${index}`, product_name: "商品", source_text: "资料" }));
    expect(() => parseBatchImport(JSON.stringify(items))).toThrow("1 至 50");
  });
});
