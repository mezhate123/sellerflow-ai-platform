// 审核洞察工作台测试: 验证 UTC 趋势查询、无样本语义、分页导出和个人 SLA 提醒边界.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  AuthSession,
  ReviewQualityTrendBucket,
  ReviewQualityTrendQuery,
  ReviewQualityTrendResponse,
  ReviewSlaNotificationListResponse,
  ReviewSlaNotificationRecord,
  ReviewSlaScanResponse,
  UserRole,
} from "../types";

const apiMocks = vi.hoisted(() => ({
  getReviewQualityTrends: vi.fn(),
  exportReviewQualityTrendsCsv: vi.fn(),
  listReviewSlaNotifications: vi.fn(),
  markReviewSlaNotificationRead: vi.fn(),
  scanReviewSla: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    getReviewQualityTrends: apiMocks.getReviewQualityTrends,
    exportReviewQualityTrendsCsv: apiMocks.exportReviewQualityTrendsCsv,
    listReviewSlaNotifications: apiMocks.listReviewSlaNotifications,
    markReviewSlaNotificationRead: apiMocks.markReviewSlaNotificationRead,
    scanReviewSla: apiMocks.scanReviewSla,
  };
});

import ReviewInsightsCenter from "../components/ReviewInsightsCenter";

const SENSITIVE_TOKEN = "csrf-review-insights-sentinel";
const EMPTY_SLA: ReviewSlaNotificationListResponse = {
  items: [],
  total: 0,
  unread_count: 0,
  limit: 10,
  offset: 0,
};

/** 构造指定角色的认证会话, 便于验证界面权限不依赖令牌内容. */
function sessionFor(role: UserRole): AuthSession {
  return {
    user: {
      id: `user-${role}`,
      username: role,
      display_name: `测试${role}`,
      role,
      active: true,
      created_at: "2027-01-01T00:00:00Z",
    },
    csrf_token: SENSITIVE_TOKEN,
    expires_at: "2027-01-16T00:00:00Z",
  };
}

/** 生成字段完整的趋势桶, 单个测试只覆盖与断言相关的字段. */
function trendBucket(
  overrides: Partial<ReviewQualityTrendBucket> = {},
): ReviewQualityTrendBucket {
  return {
    bucket_start: "2027-01-01T00:00:00Z",
    bucket_end: "2027-01-02T00:00:00Z",
    has_samples: false,
    sample_status: "no_samples",
    total_tasks: 0,
    pending_tasks: 0,
    approved_tasks: 0,
    returned_tasks: 0,
    closed_tasks: 0,
    average_cycle_seconds: null,
    human_edited_tasks: 0,
    human_edited_task_rate: 0,
    human_versions: 0,
    average_human_saves_per_task: 0,
    draft_edit_events: 0,
    average_changed_fields_per_edit: null,
    tasks_with_risk_findings: 0,
    tasks_with_missing_fields: 0,
    issue_classifications: 0,
    confirmed_issues: 0,
    false_positive_issues: 0,
    false_positive_rate: null,
    missed_issue_reports: 0,
    tasks_with_missed_issues: 0,
    rule_feedback_dispositions: 0,
    accepted_rule_feedback: 0,
    rejected_rule_feedback: 0,
    ...overrides,
  };
}

/** 按查询条件构造趋势响应, 让分页时的范围元数据保持一致. */
function trendResponse(
  query: ReviewQualityTrendQuery,
  overrides: Partial<ReviewQualityTrendResponse> = {},
): ReviewQualityTrendResponse {
  const limit = query.limit ?? 30;
  const offset = query.offset ?? 0;
  return {
    generated_at: "2027-01-15T12:00:00Z",
    scope: query.scope,
    bucket: query.bucket,
    range_start: query.from,
    range_end: query.to,
    total_buckets: 0,
    limit,
    offset,
    has_samples: false,
    sample_status: "no_samples",
    items: [],
    ...overrides,
  };
}

/** 构造一条当前用户的审核 SLA 提醒, 可按测试需要覆盖阶段和已读状态. */
function slaRecord(
  overrides: Partial<ReviewSlaNotificationRecord> = {},
): ReviewSlaNotificationRecord {
  return {
    id: 1,
    task_id: "task-review-1",
    notification_type: "upcoming",
    due_at: "2027-01-15T16:00:00Z",
    triggered_at: "2027-01-15T12:00:00Z",
    title: "审核任务即将到期 · RF-001",
    message: "任务 RF-001 将在 2027-01-15 16:00 UTC 到期，请尽快完成审核。",
    read_at: null,
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2027-01-15T12:34:56Z"));
  apiMocks.getReviewQualityTrends.mockImplementation(async (query: ReviewQualityTrendQuery) =>
    trendResponse(query),
  );
  apiMocks.exportReviewQualityTrendsCsv.mockResolvedValue({
    blob: new Blob(["csv"], { type: "text/csv" }),
    filename: "sellerflow-review-quality-trends-20270115T120000Z.csv",
  });
  apiMocks.listReviewSlaNotifications.mockResolvedValue(EMPTY_SLA);
  apiMocks.markReviewSlaNotificationRead.mockResolvedValue(
    slaRecord({ read_at: "2027-01-15T13:00:00Z" }),
  );
  apiMocks.scanReviewSla.mockResolvedValue({
    scanned_at: "2027-01-15T12:45:00Z",
    scanned_tasks: 3,
    created_notifications: 2,
    skipped_notifications: 1,
    upcoming_notifications: 1,
    overdue_notifications: 1,
    escalated_notifications: 0,
  } satisfies ReviewSlaScanResponse);
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:review-insights-test"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(),
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe("审核洞察工作台", () => {
  /** 验证默认范围严格使用 real_trial 日桶和最近 30 个完整 UTC 日. */
  it("默认查询真实试用的最近 30 个完整 UTC 日", async () => {
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);

    expect(await screen.findByText("当前查询范围没有可用样本")).toBeInTheDocument();
    expect(screen.getByLabelText("来源范围")).toHaveValue("real_trial");
    expect(screen.getByRole("button", { name: "日桶" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("开始日期（UTC，含）")).toHaveValue("2026-12-16");
    expect(screen.getByLabelText("结束日期（UTC，不含）")).toHaveValue("2027-01-15");
    expect(apiMocks.getReviewQualityTrends).toHaveBeenCalledWith({
      scope: "real_trial",
      bucket: "day",
      from: "2026-12-16T00:00:00Z",
      to: "2027-01-15T00:00:00Z",
      limit: 30,
      offset: 0,
    });
    expect(apiMocks.listReviewSlaNotifications).toHaveBeenCalledWith({
      unread_only: false,
      limit: 10,
      offset: 0,
    });
  });

  /** 验证 internal 与 all 来源和周一 UTC 周桶都原样传给后端. */
  it("切换三种来源范围和日周桶后按半开 UTC 边界重新查询", async () => {
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);
    const apply = await screen.findByRole("button", { name: "应用查询" });

    fireEvent.change(screen.getByLabelText("来源范围"), { target: { value: "internal" } });
    fireEvent.click(screen.getByRole("button", { name: "周桶" }));
    fireEvent.change(screen.getByLabelText("开始日期（UTC，含）"), {
      target: { value: "2027-01-04" },
    });
    fireEvent.change(screen.getByLabelText("结束日期（UTC，不含）"), {
      target: { value: "2027-02-01" },
    });
    fireEvent.click(apply);

    await waitFor(() => {
      expect(apiMocks.getReviewQualityTrends).toHaveBeenLastCalledWith({
        scope: "internal",
        bucket: "week",
        from: "2027-01-04T00:00:00Z",
        to: "2027-02-01T00:00:00Z",
        limit: 30,
        offset: 0,
      });
    });
    await waitFor(() => expect(apply).toBeEnabled());

    fireEvent.change(screen.getByLabelText("来源范围"), { target: { value: "all" } });
    fireEvent.click(screen.getByRole("button", { name: "日桶" }));
    fireEvent.click(apply);
    await waitFor(() => {
      expect(apiMocks.getReviewQualityTrends).toHaveBeenLastCalledWith({
        scope: "all",
        bucket: "day",
        from: "2027-01-04T00:00:00Z",
        to: "2027-02-01T00:00:00Z",
        limit: 30,
        offset: 0,
      });
    });
  });

  /** 验证空日期、倒置区间和超过 730 天均被前端拦截, 且精确 730 天仍可提交. */
  it("严格校验 UTC 时间范围并在合法边界重新查询", async () => {
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);
    const apply = await screen.findByRole("button", { name: "应用查询" });
    const fromInput = screen.getByLabelText("开始日期（UTC，含）");
    const toInput = screen.getByLabelText("结束日期（UTC，不含）");
    const initialCalls = apiMocks.getReviewQualityTrends.mock.calls.length;

    fireEvent.change(fromInput, { target: { value: "" } });
    fireEvent.click(apply);
    expect(screen.getByRole("alert")).toHaveTextContent("请填写有效的 UTC 开始日期和结束日期");

    fireEvent.change(fromInput, { target: { value: "2027-02-01" } });
    fireEvent.change(toInput, { target: { value: "2027-01-01" } });
    fireEvent.click(apply);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "开始日期必须早于结束日期（结束日期不含边界）",
    );

    fireEvent.change(fromInput, { target: { value: "2024-01-01" } });
    fireEvent.change(toInput, { target: { value: "2026-01-02" } });
    fireEvent.click(apply);
    expect(screen.getByRole("alert")).toHaveTextContent("查询时间范围不能超过 730 天");
    expect(apiMocks.getReviewQualityTrends).toHaveBeenCalledTimes(initialCalls);

    fireEvent.change(fromInput, { target: { value: "2024-01-02" } });
    fireEvent.change(toInput, { target: { value: "2026-01-01" } });
    fireEvent.click(apply);
    await waitFor(() => {
      expect(apiMocks.getReviewQualityTrends).toHaveBeenLastCalledWith({
        scope: "real_trial",
        bucket: "day",
        from: "2024-01-02T00:00:00Z",
        to: "2026-01-01T00:00:00Z",
        limit: 30,
        offset: 0,
      });
    });
  });

  /** 验证无样本时不会把后端占位零值显示成 0% 误报率或零耗时. */
  it("无样本时展示明确语义并将无分母指标显示为破折号", async () => {
    apiMocks.getReviewQualityTrends.mockResolvedValueOnce({
      ...trendResponse({
        scope: "real_trial",
        bucket: "day",
        from: "2027-01-01T00:00:00Z",
        to: "2027-01-02T00:00:00Z",
      }),
      total_buckets: 1,
      items: [trendBucket()],
    });
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);

    expect(await screen.findByText("当前查询范围没有可用样本")).toBeInTheDocument();
    const sampleMeta = screen.getByText("完整范围样本状态").closest("div");
    expect(sampleMeta).not.toBeNull();
    expect(within(sampleMeta as HTMLDivElement).getByText("无样本")).toBeInTheDocument();

    const row = screen.getByText("2027-01-01 00:00 UTC").closest("tr");
    expect(row).not.toBeNull();
    const cells = within(row as HTMLTableRowElement).getAllByRole("cell");
    expect(cells[2]).toHaveTextContent("无样本");
    expect(cells[8]).toHaveTextContent("—");
    expect(cells[10]).toHaveTextContent("—");
    expect(cells[12]).toHaveTextContent("—");
    expect(cells[14]).toHaveTextContent("—");
    expect(cells[20]).toHaveTextContent("—");
    expect(within(row as HTMLTableRowElement).queryByText("0.0%")).not.toBeInTheDocument();
    expect(within(row as HTMLTableRowElement).queryByText("0.00")).not.toBeInTheDocument();
  });

  /** 验证翻页仅改变偏移量, 导出仍使用已应用的完整查询范围和清洗后的文件名. */
  it("趋势翻页保留完整范围并按当前范围执行 CSV 导出", async () => {
    apiMocks.getReviewQualityTrends.mockImplementation(async (query: ReviewQualityTrendQuery) => ({
      ...trendResponse(query),
      total_buckets: 61,
      items: [
        trendBucket({
          bucket_start: query.offset === 30
            ? "2027-01-31T00:00:00Z"
            : "2027-01-01T00:00:00Z",
          bucket_end: query.offset === 30
            ? "2027-02-01T00:00:00Z"
            : "2027-01-02T00:00:00Z",
        }),
      ],
    }));
    let downloadedFilename = "";
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function captureDownload(
      this: HTMLAnchorElement,
    ) {
      downloadedFilename = this.download;
    });
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);
    await screen.findByText("第 1–1 个桶 · 共 61 个");

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => {
      expect(apiMocks.getReviewQualityTrends).toHaveBeenLastCalledWith({
        scope: "real_trial",
        bucket: "day",
        from: "2026-12-16T00:00:00Z",
        to: "2027-01-15T00:00:00Z",
        limit: 30,
        offset: 30,
      });
    });
    expect(await screen.findByText("第 31–31 个桶 · 共 61 个")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "导出 CSV" }));
    await waitFor(() => {
      expect(apiMocks.exportReviewQualityTrendsCsv).toHaveBeenCalledWith(
        expect.objectContaining({
          scope: "real_trial",
          bucket: "day",
          from: "2026-12-16T00:00:00Z",
          to: "2027-01-15T00:00:00Z",
          limit: 30,
          offset: 30,
        }),
      );
    });
    expect(downloadedFilename).toBe("sellerflow-review-quality-trends-20270115T120000Z.csv");
    expect(await screen.findByText(
      "已导出 sellerflow-review-quality-trends-20270115T120000Z.csv",
    )).toBeInTheDocument();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:review-insights-test");
  });

  /** 验证导出 422 中文原因直接展示, 不生成下载也不清空已有趋势. */
  it("CSV 导出失败时保留中文错误且不触发下载", async () => {
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    apiMocks.getReviewQualityTrends.mockResolvedValueOnce({
      ...trendResponse({
        scope: "real_trial",
        bucket: "day",
        from: "2026-12-16T00:00:00Z",
        to: "2027-01-15T00:00:00Z",
      }),
      total_buckets: 1,
      items: [trendBucket({ has_samples: true, sample_status: "has_samples", total_tasks: 1 })],
    });
    apiMocks.exportReviewQualityTrendsCsv.mockRejectedValueOnce(
      new Error("导出范围超过 366 个桶，请缩小查询范围"),
    );
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);
    const exportButton = screen.getByRole("button", { name: "导出 CSV" });
    await waitFor(() => expect(exportButton).toBeEnabled());

    fireEvent.click(exportButton);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "导出范围超过 366 个桶，请缩小查询范围",
    );
    expect(clickSpy).not.toHaveBeenCalled();
    expect(screen.getByText("有样本", { selector: ".review-insights-sample-badge" })).toBeInTheDocument();
  });

  /** 验证运营与只读审计角色只能查看自己的提醒, 不出现扫描或标记入口. */
  it.each(["operator", "auditor"] as const)(
    "%s 角色不显示 SLA 扫描和标记已读操作",
    async (role) => {
      render(<ReviewInsightsCenter session={sessionFor(role)} />);

      expect(await screen.findByText("当前没有审核 SLA 提醒")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "扫描审核 SLA" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "标记已读" })).not.toBeInTheDocument();
      expect(screen.getByText(
        "当前角色可查看提醒；只有管理员和审核员可标记已读。",
      )).toBeInTheDocument();
    },
  );

  /** 验证管理员扫描阈值由前端先校验, 合法提交后刷新个人提醒并展示统计. */
  it("管理员校验扫描阈值后触发幂等 SLA 扫描", async () => {
    render(<ReviewInsightsCenter session={sessionFor("admin")} />);
    await screen.findByText("当前没有审核 SLA 提醒");
    const upcomingInput = screen.getByLabelText("即将到期提醒窗口（分钟）");
    const escalationInput = screen.getByLabelText("升级阈值（分钟）");
    const scanForm = screen.getByRole("button", { name: "扫描审核 SLA" }).closest("form");
    expect(scanForm).not.toBeNull();

    fireEvent.change(upcomingInput, { target: { value: "0" } });
    fireEvent.submit(scanForm as HTMLFormElement);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "即将到期提醒窗口必须是 1 到 10080 之间的整数分钟",
    );
    expect(apiMocks.scanReviewSla).not.toHaveBeenCalled();

    fireEvent.change(upcomingInput, { target: { value: "60" } });
    fireEvent.change(escalationInput, { target: { value: "43201" } });
    fireEvent.submit(scanForm as HTMLFormElement);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "升级阈值必须是 1 到 43200 之间的整数分钟",
    );
    expect(apiMocks.scanReviewSla).not.toHaveBeenCalled();

    fireEvent.change(escalationInput, { target: { value: "120" } });
    fireEvent.submit(scanForm as HTMLFormElement);

    await waitFor(() => {
      expect(apiMocks.scanReviewSla).toHaveBeenCalledWith({
        upcoming_minutes: 60,
        escalation_minutes: 120,
      });
    });
    expect(await screen.findByText(
      "SLA 扫描完成：新建 2 条提醒，幂等跳过 1 条",
    )).toBeInTheDocument();
    expect(screen.getByText("最近扫描：2027-01-15 12:45 UTC")).toBeInTheDocument();
    await waitFor(() => {
      expect(apiMocks.listReviewSlaNotifications).toHaveBeenCalledTimes(2);
    });
  });

  /** 验证未读筛选和分页使用当前用户范围, 每次切换都回到第一页. */
  it("我的提醒按未读筛选分页并在切换筛选后回到第一页", async () => {
    apiMocks.listReviewSlaNotifications.mockImplementation(
      async (options: { unread_only?: boolean; limit?: number; offset?: number } = {}) => {
        if (options.unread_only) {
          return {
            items: [slaRecord({ id: 3, title: "未读筛选结果 · RF-003" })],
            total: 1,
            unread_count: 1,
            limit: 10,
            offset: 0,
          };
        }
        if (options.offset === 10) {
          return {
            items: [slaRecord({ id: 2, title: "第二页提醒 · RF-002" })],
            total: 12,
            unread_count: 12,
            limit: 10,
            offset: 10,
          };
        }
        return {
          items: [slaRecord()],
          total: 12,
          unread_count: 12,
          limit: 10,
          offset: 0,
        };
      },
    );
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);
    await screen.findByText("审核任务即将到期 · RF-001");

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => {
      expect(apiMocks.listReviewSlaNotifications).toHaveBeenLastCalledWith({
        unread_only: false,
        limit: 10,
        offset: 10,
      });
    });
    expect(await screen.findByText("第二页提醒 · RF-002")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("仅看未读"));
    await waitFor(() => {
      expect(apiMocks.listReviewSlaNotifications).toHaveBeenLastCalledWith({
        unread_only: true,
        limit: 10,
        offset: 0,
      });
    });
    expect(await screen.findByText("未读筛选结果 · RF-003")).toBeInTheDocument();
  });

  /** 验证成功标记后更新未读计数, 失败时保留未读状态并展示后端中文原因. */
  it("标记已读成功更新本地状态, 失败时保留未读并显示原因", async () => {
    const first = slaRecord({ id: 11, title: "第一条未读提醒", task_id: "RF-011" });
    const second = slaRecord({ id: 12, title: "第二条未读提醒", task_id: "RF-012" });
    apiMocks.listReviewSlaNotifications.mockResolvedValue({
      items: [first, second],
      total: 2,
      unread_count: 2,
      limit: 10,
      offset: 0,
    });
    apiMocks.markReviewSlaNotificationRead
      .mockResolvedValueOnce({ ...first, read_at: "2027-01-15T13:00:00Z" })
      .mockRejectedValueOnce(new Error("提醒不存在或不属于当前用户"));
    render(<ReviewInsightsCenter session={sessionFor("reviewer")} />);

    const firstItem = (await screen.findByText("第一条未读提醒")).closest("li");
    const secondItem = screen.getByText("第二条未读提醒").closest("li");
    expect(firstItem).not.toBeNull();
    expect(secondItem).not.toBeNull();
    fireEvent.click(within(firstItem as HTMLLIElement).getByRole("button", { name: "标记已读" }));

    await waitFor(() => {
      expect(apiMocks.markReviewSlaNotificationRead).toHaveBeenCalledWith(11);
    });
    expect(await screen.findByText("提醒已标记为已读")).toBeInTheDocument();
    expect(within(firstItem as HTMLLIElement).queryByRole("button", { name: "标记已读" }))
      .not.toBeInTheDocument();
    expect(screen.getByText(/未读 1 条/)).toBeInTheDocument();

    fireEvent.click(within(secondItem as HTMLLIElement).getByRole("button", { name: "标记已读" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "提醒不存在或不属于当前用户",
    );
    expect(within(secondItem as HTMLLIElement).getByText("未读")).toBeInTheDocument();
    expect(within(secondItem as HTMLLIElement).getByRole("button", { name: "标记已读" }))
      .toBeInTheDocument();
  });

  /** 验证会话令牌、商品原文、提示词和反馈理由等非展示字段不会进入页面 DOM. */
  it("页面不渲染会话令牌或接口夹带的敏感业务字段", async () => {
    const sensitiveSession = {
      ...sessionFor("reviewer"),
      cookie: "SESSION_COOKIE_SENTINEL",
      password: "RAW_PASSWORD_SENTINEL",
    } as AuthSession;
    apiMocks.getReviewQualityTrends.mockResolvedValueOnce({
      ...trendResponse({
        scope: "real_trial",
        bucket: "day",
        from: "2026-12-16T00:00:00Z",
        to: "2027-01-15T00:00:00Z",
      }),
      source_text: "PRODUCT_SOURCE_SENTINEL",
      items: [{
        ...trendBucket({
          has_samples: true,
          sample_status: "has_samples",
          total_tasks: 1,
        }),
        prompt_body: "PROMPT_BODY_SENTINEL",
        feedback_reason: "FEEDBACK_REASON_SENTINEL",
      }],
    } as unknown as ReviewQualityTrendResponse);
    apiMocks.listReviewSlaNotifications.mockResolvedValueOnce({
      ...EMPTY_SLA,
      recipient_email: "SECRET_EMAIL_SENTINEL",
    } as unknown as ReviewSlaNotificationListResponse);

    render(<ReviewInsightsCenter session={sensitiveSession} />);
    await screen.findByText("有样本", { selector: ".review-insights-sample-badge" });
    await screen.findByText("当前没有审核 SLA 提醒");

    const pageHtml = document.body.innerHTML;
    expect(pageHtml).not.toContain(SENSITIVE_TOKEN);
    expect(pageHtml).not.toContain("SESSION_COOKIE_SENTINEL");
    expect(pageHtml).not.toContain("RAW_PASSWORD_SENTINEL");
    expect(pageHtml).not.toContain("PRODUCT_SOURCE_SENTINEL");
    expect(pageHtml).not.toContain("PROMPT_BODY_SENTINEL");
    expect(pageHtml).not.toContain("FEEDBACK_REASON_SENTINEL");
    expect(pageHtml).not.toContain("SECRET_EMAIL_SENTINEL");
  });
});
