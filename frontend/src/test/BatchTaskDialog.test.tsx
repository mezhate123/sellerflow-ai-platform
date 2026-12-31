// 批量导入弹窗测试: 验证五条分批、进度汇总与仅重试失败/未完成项.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ batchCreateListingTasks: vi.fn() }));
vi.mock("../api", async () => ({ ...(await vi.importActual<typeof import("../api")>("../api")), ...mocks }));

import BatchTaskDialog from "../components/BatchTaskDialog";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("批量导入分批与重试", () => {
  it("七条资料按五条和两条处理并只重试失败 SKU", async () => {
    mocks.batchCreateListingTasks.mockImplementation(async (items: Array<{ sku: string }>) => ({
      total: items.length,
      created_count: items.filter((item) => item.sku !== "SKU-6").length,
      failed_count: items.filter((item) => item.sku === "SKU-6").length,
      results: items.map((item, index) => item.sku === "SKU-6"
        ? { index: index + 1, sku: item.sku, status: "failed", task_id: null, error: "模型暂时不可用" }
        : { index: index + 1, sku: item.sku, status: "created", task_id: `task-${item.sku}`, error: null }),
    }));
    const onComplete = vi.fn();
    render(<BatchTaskDialog onClose={vi.fn()} onComplete={onComplete} />);
    const csv = ["sku,product_name,source_text", ...Array.from({ length: 7 }, (_, index) => `SKU-${index + 1},商品 ${index + 1},资料 ${index + 1}`)].join("\n");
    fireEvent.change(screen.getByLabelText("商品资料 JSON / CSV"), { target: { value: csv } });
    fireEvent.click(screen.getByRole("button", { name: "开始批量生成" }));

    expect(await screen.findByText("成功 6 条，失败 1 条")).toBeInTheDocument();
    expect(mocks.batchCreateListingTasks.mock.calls.map((call) => call[0].length)).toEqual([5, 2]);
    expect(screen.getByText(/已处理 7 \/ 7 条/)).toBeInTheDocument();
    expect(onComplete).toHaveBeenCalledOnce();

    fireEvent.click(screen.getByRole("button", { name: "重试/继续未完成 1 条" }));
    await waitFor(() => expect(mocks.batchCreateListingTasks).toHaveBeenCalledTimes(3));
    expect(mocks.batchCreateListingTasks.mock.calls[2][0].map((item: { sku: string }) => item.sku)).toEqual(["SKU-6"]);
  });
});
