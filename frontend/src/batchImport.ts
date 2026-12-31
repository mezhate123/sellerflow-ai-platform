// 批量导入解析: 接收 JSON 数组、JSON Lines 或带表头的 CSV 文本, 不调用模型也不执行内容.

export interface ParsedImportItem {
  sku: string;
  product_name: string;
  source_text: string;
}

/** 解析并校验 1 至 50 个商品资料, 重复 SKU 或字段缺失时给出中文错误. */
export function parseBatchImport(text: string): ParsedImportItem[] {
  const trimmed = text.replace(/^\uFEFF/, "").trim();
  if (!trimmed) throw new Error("请粘贴商品资料 JSON 或 CSV。");
  const records = trimmed.startsWith("[") || trimmed.startsWith("{")
    ? parseJsonInput(trimmed)
    : parseCsvInput(trimmed);
  return validateItems(records);
}

/** 解析 JSON 数组或每行一个对象, 把格式错误转换成可操作的中文提示. */
function parseJsonInput(text: string): unknown[] {
  let raw: unknown;
  try {
    raw = JSON.parse(text) as unknown;
  } catch {
    try {
      raw = text.split(/\r?\n/).filter((line) => line.trim()).map((line) => JSON.parse(line) as unknown);
    } catch {
      throw new Error("商品资料不是有效的 JSON 数组或 JSON Lines。");
    }
  }
  if (!Array.isArray(raw)) throw new Error("批量资料必须使用 JSON 数组、JSON Lines 或 CSV。");
  return raw;
}

/** 使用有限状态机解析 CSV, 支持引号内逗号、换行和两个双引号转义. */
function parseCsvInput(text: string): unknown[] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (quoted) {
      if (char === '"' && text[index + 1] === '"') {
        cell += '"';
        index += 1;
      } else if (char === '"') quoted = false;
      else cell += char;
    } else if (char === '"' && cell.length === 0) quoted = true;
    else if (char === ",") { row.push(cell); cell = ""; }
    else if (char === "\n" || char === "\r") {
      if (char === "\r" && text[index + 1] === "\n") index += 1;
      row.push(cell);
      if (row.some((value) => value.trim())) rows.push(row);
      row = []; cell = "";
    } else cell += char;
  }
  if (quoted) throw new Error("CSV 存在未闭合的双引号。");
  row.push(cell);
  if (row.some((value) => value.trim())) rows.push(row);
  if (rows.length < 2) throw new Error("CSV 需要表头和至少一条商品资料。");
  const headers = rows[0].map((value) => value.trim().toLocaleLowerCase());
  const required = ["sku", "product_name", "source_text"];
  const missing = required.filter((name) => !headers.includes(name));
  if (missing.length > 0) throw new Error(`CSV 缺少表头：${missing.join("、")}。`);
  return rows.slice(1).map((values, index) => {
    if (values.length !== headers.length) throw new Error(`CSV 第 ${index + 2} 行列数与表头不一致。`);
    return Object.fromEntries(headers.map((header, column) => [header, values[column]]));
  });
}

/** 合并 JSON/CSV 记录并校验必填字段、数量和重复 SKU. */
function validateItems(raw: unknown[]): ParsedImportItem[] {
  if (raw.length < 1 || raw.length > 50) throw new Error("每次批量导入需要 1 至 50 个商品。");
  const items = raw.map((value, index) => {
    if (typeof value !== "object" || value === null) throw new Error(`第 ${index + 1} 条不是商品对象。`);
    const record = value as Record<string, unknown>;
    const sku = typeof record.sku === "string" ? record.sku.trim() : "";
    const productName = typeof record.product_name === "string" ? record.product_name.trim() : "";
    const sourceText = typeof record.source_text === "string" ? record.source_text.trim() : "";
    if (!sku || !productName || !sourceText) throw new Error(`第 ${index + 1} 条必须包含 sku、product_name 和 source_text。`);
    return { sku, product_name: productName, source_text: sourceText };
  });
  const skus = items.map((item) => item.sku.toLocaleLowerCase());
  if (new Set(skus).size !== skus.length) throw new Error("批量资料中不能包含重复 SKU。");
  return items;
}
