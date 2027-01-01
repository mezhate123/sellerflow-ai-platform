// 执行中心测试: 覆盖服务端筛选分页、空状态语义、异常定位、乱序响应保护与全量去重.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import type {
  ExecutionDetail,
  ExecutionListResponse,
  ExecutionPlatform,
  ExecutionStatus,
  ListingTaskSummary,
} from "../types";

const apiMocks = vi.hoisted(() => ({
  listExecutions: vi.fn(),
  listExecutionPlatforms: vi.fn(),
  listListingTasks: vi.fn(),
  pauseExecution: vi.fn(),
  resumeExecution: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, ...apiMocks };
});

import ExecutionCenter from "../components/ExecutionCenter";

interface QueryOptions {
  limit?: number;
  offset?: number;
  platform?: ExecutionPlatform;
  status?: ExecutionStatus;
}

interface NormalizedQuery {
  limit: number;
  offset: number;
  platform?: ExecutionPlatform;
  status?: ExecutionStatus;
}

// 每个用例自行设置内存数据集, 统一由模拟服务端按筛选条件分页返回.
let dataset: ExecutionDetail[] = [];

/** 把组件传入的对象参数或旧位置参数整理为统一查询条件. */
function normalizeQuery(argument?: number | QueryOptions, legacyOffset = 0): NormalizedQuery {
  if (typeof argument === "number") {
    return { limit: argument, offset: legacyOffset };
  }
  return {
    limit: argument?.limit ?? 50,
    offset: argument?.offset ?? 0,
    ...(argument?.platform ? { platform: argument.platform } : {}),
    ...(argument?.status ? { status: argument.status } : {}),
  };
}

/** 按平台、状态筛选后切出指定页的模拟服务端响应. */
function paginate(items: ExecutionDetail[], argument?: number | QueryOptions): ExecutionListResponse {
  const query = normalizeQuery(argument);
  const filtered = items.filter(
    (item) =>
      (query.platform === undefined || item.platform === query.platform)
      && (query.status === undefined || item.status === query.status),
  );
  return {
    items: filtered.slice(query.offset, query.offset + query.limit),
    total: filtered.length,
    limit: query.limit,
    offset: query.offset,
  };
}

/** 构造展示与操作所需的完整执行记录. */
function makeExecution(index: number, overrides: Partial<ExecutionDetail> = {}): ExecutionDetail {
  const platform = overrides.platform ?? "sandbox";
  return {
    id: `execution-${index}`,
    listing_task_id: `task-${index}`,
    listing_version: 1,
    sku: `SKU-${index}`,
    platform,
    external_id: `${platform}-SKU-${index}`,
    status: "active",
    actor: "运营小王",
    last_error: null,
    retryable_action: null,
    inventory_quantity: null,
    paused_by_inventory: false,
    created_at: "2026-12-31T12:00:00+00:00",
    updated_at: "2026-12-31T12:01:00+00:00",
    actions: [],
    events: [],
    ...overrides,
  };
}

/** 构造批量提交面板所需的已批准草稿摘要. */
function makeTask(index: number): ListingTaskSummary {
  return {
    id: `task-${index}`,
    sku: `SKU-${index}`,
    product_name: `商品 ${index}`,
  } as ListingTaskSummary;
}

/** 创建可手动控制完成顺序的异步结果, 用于模拟请求乱序. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

beforeEach(() => {
  dataset = [];
  apiMocks.listExecutions.mockImplementation((argument?: number | QueryOptions) =>
    Promise.resolve(paginate(dataset, argument)),
  );
  apiMocks.listExecutionPlatforms.mockResolvedValue({
    items: [
      { platform: "sandbox", available: true },
      { platform: "shopify", available: true },
    ],
  });
  apiMocks.listListingTasks.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
  apiMocks.pauseExecution.mockImplementation(async (id: string) => {
    const current = dataset.find((item) => item.id === id);
    if (!current) throw new Error("未找到执行任务");
    return { ...current, status: "paused", updated_at: "2026-12-31T13:00:00+00:00" };
  });
  apiMocks.resumeExecution.mockImplementation(async (id: string) => {
    const current = dataset.find((item) => item.id === id);
    if (!current) throw new Error("未找到执行任务");
    return {
      ...current,
      status: "active",
      external_id: current.external_id ?? `${current.platform}-${current.sku}`,
      updated_at: "2026-12-31T13:00:00+00:00",
    };
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("平台执行中心筛选与分页", () => {
  /** 初始加载只请求当前页, 同时用完整目录核对可提交草稿. */
  it("初始加载请求第一页并显示平台短标识", async () => {
    dataset = [
      makeExecution(1, { platform: "sandbox" }),
      makeExecution(2, { platform: "shopify" }),
    ];
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByText("SKU-1")).toBeInTheDocument();
    expect(apiMocks.listExecutions).toHaveBeenCalledWith({ limit: 20, offset: 0 });
    expect(screen.getByText("SANDBOX")).toHaveClass("execution-platform-chip", "platform-sandbox");
    expect(screen.getByText("SHOPIFY")).toHaveClass("execution-platform-chip", "platform-shopify");
    expect(screen.getAllByText("2 条执行任务").length).toBeGreaterThan(0);
  });

  /** 平台和状态筛选必须传给服务端, 每次都从第一页开始并支持一键清空. */
  it("平台与状态筛选向服务端传参并重置到第一页", async () => {
    dataset = [
      makeExecution(1, { platform: "sandbox", status: "active" }),
      makeExecution(2, { platform: "shopify", status: "failed" }),
      makeExecution(3, { platform: "shopify", status: "active" }),
    ];
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("筛选平台"), { target: { value: "shopify" } });
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenCalledWith({
        limit: 20,
        offset: 0,
        platform: "shopify",
      }),
    );
    expect(await screen.findByText("SKU-2")).toBeInTheDocument();
    expect(screen.queryByText("SKU-1")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("筛选状态"), { target: { value: "failed" } });
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenCalledWith({
        limit: 20,
        offset: 0,
        platform: "shopify",
        status: "failed",
      }),
    );
    await waitFor(() => expect(screen.queryByText("SKU-3")).not.toBeInTheDocument());
    expect(screen.getAllByText("1 条筛选结果").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "清空筛选" }));
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({ limit: 20, offset: 0 }),
    );
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();
  });

  /** 上一页/下一页使用服务端 offset, 新页没有旧选择时自动选中该页第一项. */
  it("翻页使用服务端 offset 并在新页自动选择第一条", async () => {
    dataset = Array.from({ length: 45 }, (_, index) => makeExecution(index + 1));
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByText("SKU-1")).toBeInTheDocument();
    expect(screen.queryByText("SKU-21")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "SKU-1 · 可售中" })).toBeInTheDocument();
    expect(screen.getAllByText("第 1 / 3 页")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({ limit: 20, offset: 20 }),
    );
    expect(await screen.findByText("SKU-21")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "SKU-21 · 可售中" })).toBeInTheDocument();
    expect(screen.getAllByText("第 2 / 3 页")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({ limit: 20, offset: 40 }),
    );
    expect(await screen.findByText("SKU-41")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "上一页" }));
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({ limit: 20, offset: 20 }),
    );
    expect(await screen.findByText("SKU-21")).toBeInTheDocument();
  });

  /** 服务端数据减少导致当前页越界时, 刷新应自动回到最后一个有效页. */
  it("当前页越界时刷新回退到最后一个有效页", async () => {
    dataset = Array.from({ length: 45 }, (_, index) => makeExecution(index + 1));
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({ limit: 20, offset: 20 }),
    );
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("SKU-41")).toBeInTheDocument();

    // 模拟其他操作删减了记录, 原第三页已不存在; 刷新先得到空页再回退到第 2 页.
    dataset = dataset.slice(0, 25);
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));

    expect(await screen.findByText("SKU-21")).toBeInTheDocument();
    expect(screen.queryByText("SKU-41")).not.toBeInTheDocument();
    expect(screen.getAllByText("第 2 / 2 页")).toHaveLength(2);
    expect(apiMocks.listExecutions).toHaveBeenCalledWith({ limit: 20, offset: 40 });
    expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({ limit: 20, offset: 20 });
  });

  /** 过滤总数决定页码文本, 第二页只有剩余三项且下一页禁用. */
  it("筛选结果展示过滤后的总数和页码", async () => {
    dataset = [
      ...Array.from({ length: 23 }, (_, index) =>
        makeExecution(index + 1, { platform: "shopify", status: "failed" }),
      ),
      makeExecution(24, { platform: "sandbox", status: "active" }),
    ];
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("筛选平台"), { target: { value: "shopify" } });
    fireEvent.change(screen.getByLabelText("筛选状态"), { target: { value: "failed" } });

    await waitFor(() => {
      expect(screen.getAllByText("23 条筛选结果").length).toBeGreaterThan(0);
      expect(screen.getAllByText("第 1 / 2 页")).toHaveLength(2);
    });
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({
        limit: 20,
        offset: 20,
        platform: "shopify",
        status: "failed",
      }),
    );
    expect(await screen.findByText("SKU-23")).toBeInTheDocument();
    expect(screen.getAllByText("第 2 / 2 页")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
  });

  /** 数据库为空与筛选无结果必须使用不同文案, 不能混淆为同一种空状态. */
  it("区分数据库为空与筛选无结果语义", async () => {
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByText("还没有平台执行任务")).toBeInTheDocument();
    expect(screen.getByText("选择或提交一条执行任务")).toBeInTheDocument();
    expect(screen.queryByText("当前筛选没有匹配的执行任务")).not.toBeInTheDocument();
    cleanup();

    dataset = [makeExecution(1, { platform: "sandbox" })];
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("筛选平台"), { target: { value: "shopify" } });
    expect(await screen.findByText("当前筛选没有匹配的执行任务")).toBeInTheDocument();
    expect(screen.getByText("当前筛选没有可查看的执行任务")).toBeInTheDocument();
    expect(screen.getAllByText("第 0 / 0 页")).toHaveLength(2);
    expect(screen.queryByText("还没有平台执行任务")).not.toBeInTheDocument();
  });

  /** 查询失败只显示后端中文错误, 不把堆栈或请求细节暴露到页面. */
  it("执行任务查询失败时显示中文错误", async () => {
    apiMocks.listExecutions.mockImplementation((argument?: number | QueryOptions) => {
      const query = normalizeQuery(argument);
      if (query.limit === 20) {
        return Promise.reject(new ApiError(500, "执行任务查询失败，请稍后重试"));
      }
      return Promise.resolve(paginate(dataset, query));
    });
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("执行任务查询失败，请稍后重试");
  });

  /** 四个快捷按钮分别定位失败、待对账、暂停和可售任务, 并同步选中态. */
  it("异常快捷定位切换对应状态筛选", async () => {
    dataset = [
      makeExecution(1, { status: "failed" }),
      makeExecution(2, { status: "reconciling" }),
      makeExecution(3, { status: "paused" }),
      makeExecution(4, { status: "active" }),
    ];
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();

    const quickFilters: Array<{ label: string; status: ExecutionStatus; sku: string }> = [
      { label: "失败", status: "failed", sku: "SKU-1" },
      { label: "待对账", status: "reconciling", sku: "SKU-2" },
      { label: "已暂停", status: "paused", sku: "SKU-3" },
      { label: "可售", status: "active", sku: "SKU-4" },
    ];
    for (const filter of quickFilters) {
      const button = screen.getByRole("button", { name: filter.label });
      fireEvent.click(button);
      await waitFor(() =>
        expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({
          limit: 20,
          offset: 0,
          status: filter.status,
        }),
      );
      expect(button).toHaveAttribute("aria-pressed", "true");
      expect(await screen.findByText(filter.sku)).toBeInTheDocument();
    }
  });

  /** 已分页到第二页时仍以全量执行记录排除已有任务的草稿, 防止重复提交. */
  it("分页后仍以全量记录阻止重复提交", async () => {
    dataset = Array.from({ length: 25 }, (_, index) => makeExecution(index + 1));
    const approvedTasks = [makeTask(24), makeTask(26)];
    apiMocks.listListingTasks.mockResolvedValue({
      items: approvedTasks,
      total: approvedTasks.length,
      limit: 50,
      offset: 0,
    });
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByLabelText("选择 SKU-26")).toBeInTheDocument();
    expect(screen.queryByLabelText("选择 SKU-24")).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    expect(screen.getByRole("button", { name: "批量提交到模拟平台（1）" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("SKU-24")).toBeInTheDocument();
    expect(screen.queryByLabelText("选择 SKU-24")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "批量提交到模拟平台（1）" })).toBeEnabled();
  });

  /** 旧筛选的慢响应晚到时必须被请求序号丢弃, 不能覆盖新筛选结果. */
  it("乱序响应时旧筛选结果不会覆盖新筛选结果", async () => {
    dataset = [makeExecution(1, { status: "active" })];
    const delayedPlatform = deferred<ExecutionListResponse>();
    const delayedFailed = deferred<ExecutionListResponse>();
    apiMocks.listExecutions.mockImplementation((argument?: number | QueryOptions) => {
      const query = normalizeQuery(argument);
      if (query.limit === 100) return Promise.resolve(paginate(dataset, query));
      if (query.status === "failed") return delayedFailed.promise;
      if (query.platform === "shopify") return delayedPlatform.promise;
      return Promise.resolve(paginate(dataset, query));
    });
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("筛选平台"), { target: { value: "shopify" } });
    fireEvent.change(screen.getByLabelText("筛选状态"), { target: { value: "failed" } });

    await act(async () => {
      delayedFailed.resolve({
        items: [makeExecution(2, { platform: "shopify", status: "failed" })],
        total: 1,
        limit: 20,
        offset: 0,
      });
      await delayedFailed.promise;
    });
    expect(await screen.findByText("SKU-2")).toBeInTheDocument();

    await act(async () => {
      delayedPlatform.resolve({
        items: [makeExecution(3, { platform: "shopify", status: "active" })],
        total: 1,
        limit: 20,
        offset: 0,
      });
      await delayedPlatform.promise;
    });
    await waitFor(() => expect(screen.queryByText("SKU-3")).not.toBeInTheDocument());
    expect(screen.getByText("SKU-2")).toBeInTheDocument();
  });

  /** 操作成功后重新查询当前筛选; 服务端旧记录不能把刚恢复的任务重新显示为已暂停. */
  it("操作成功后按当前筛选重新查询并保留最新操作结果", async () => {
    dataset = [makeExecution(1, { status: "paused", external_id: "sandbox-SKU-1" })];
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    expect(await screen.findByText("SKU-1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "已暂停" }));
    await waitFor(() =>
      expect(apiMocks.listExecutions).toHaveBeenLastCalledWith({
        limit: 20,
        offset: 0,
        status: "paused",
      }),
    );
    const pausedQueryCountBefore = apiMocks.listExecutions.mock.calls.filter(([argument]) => {
      const query = normalizeQuery(argument);
      return query.limit === 20 && query.offset === 0 && query.status === "paused";
    }).length;

    fireEvent.click(screen.getByRole("button", { name: "恢复商品" }));
    await waitFor(() =>
      expect(apiMocks.resumeExecution).toHaveBeenCalledWith(
        "execution-1",
        expect.stringMatching(/^resume-/),
        "运营小王",
      ),
    );
    await waitFor(() =>
      expect(
        apiMocks.listExecutions.mock.calls.filter(([argument]) => {
          const query = normalizeQuery(argument);
          return query.limit === 20 && query.offset === 0 && query.status === "paused";
        }).length,
      ).toBeGreaterThan(pausedQueryCountBefore),
    );
    expect(await screen.findByText("当前筛选没有匹配的执行任务")).toBeInTheDocument();
    expect(screen.queryByText("恢复商品")).not.toBeInTheDocument();
  });
});
