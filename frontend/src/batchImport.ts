// 批量导入解析: 接收 JSON 数组或每行一个 JSON 对象, 不调用模型也不执行内容.

export interface ParsedImportItem {
  sku: string;
  product_name: string;
  source_text: string;
}

/** 解析并校验 1 至 50 个商品资料, 重复 SKU 或字段缺失时给出中文错误. */
export function parseBatchImport(text: string): ParsedImportItem[] {
  const trimmed = text.trim();
  if (!trimmed) {
    throw new Error("请粘贴商品资料 JSON 数组或每行一个 JSON 对象。");
  }
  let raw: unknown;
  try {
    raw = JSON.parse(trimmed) as unknown;
  } catch {
    try {
      raw = trimmed.split(/\r?\n/).filter((line) => line.trim()).map((line) => JSON.parse(line) as unknown);
    } catch {
      throw new Error("商品资料不是有效的 JSON 数组或 JSON Lines。");
    }
  }
  if (!Array.isArray(raw)) {
    throw new Error("批量资料必须使用 JSON 数组或每行一个对象。");
  }
  if (raw.length < 1 || raw.length > 50) {
    throw new Error("每次批量导入需要 1 至 50 个商品。");
  }
  const items = raw.map((value, index) => {
    if (typeof value !== "object" || value === null) {
      throw new Error(`第 ${index + 1} 条不是商品对象。`);
    }
    const record = value as Record<string, unknown>;
    const sku = typeof record.sku === "string" ? record.sku.trim() : "";
    const productName = typeof record.product_name === "string" ? record.product_name.trim() : "";
    const sourceText = typeof record.source_text === "string" ? record.source_text.trim() : "";
    if (!sku || !productName || !sourceText) {
      throw new Error(`第 ${index + 1} 条必须包含 sku、product_name 和 source_text。`);
    }
    return { sku, product_name: productName, source_text: sourceText };
  });
  const skus = items.map((item) => item.sku.toLocaleLowerCase());
  if (new Set(skus).size !== skus.length) {
    throw new Error("批量资料中不能包含重复 SKU。");
  }
  return items;
}
