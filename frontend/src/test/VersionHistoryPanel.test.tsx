// 多轮修订面板测试: 验证不可变版本时间线、事件和任意版本字段对照.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const versionMocks = vi.hoisted(() => ({
  listListingVersions: vi.fn(),
  getListingVersion: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, ...versionMocks };
});

import VersionHistoryPanel from "../components/VersionHistoryPanel";
import type { ListingVersionDetail } from "../types";

const BASE_DETAIL = {
  task_id: "task-1",
  facts: [],
  review: { missing_fields: [], risk_findings: [], issues: [], requires_human_review: true as const },
};

function versionDetail(version: number, title: string, description: string): ListingVersionDetail {
  return {
    ...BASE_DETAIL,
    version,
    author_type: version === 1 ? "ai" : "human",
    author_name: version === 1 ? "deepseek-flash" : version === 2 ? "运营小王" : "运营小李",
    created_at: `2026-12-30T0${version}:00:00+00:00`,
    draft: {
      title: { text: title, source_fields: ["brand"] },
      key_points: [{ text: "Steel bottle", source_fields: ["material"] }],
      description: { text: description, source_fields: ["material"] },
      search_terms: ["steel bottle"],
      attributes: [{ name: "material", value: "304 steel", source_fields: ["material"] }],
    },
  };
}

const DETAILS = new Map<number, ListingVersionDetail>([
  [1, versionDetail(1, "Original Bottle", "Original description")],
  [2, versionDetail(2, "Revised Bottle", "Original description")],
  [3, versionDetail(3, "Revised Bottle", "Final approved description")],
]);

beforeEach(() => {
  versionMocks.listListingVersions.mockResolvedValue({
    task_id: "task-1",
    current_version: 3,
    approved_version: 3,
    versions: [
      { version: 1, author_type: "ai", author_name: "deepseek-flash", created_at: "2026-12-30T01:00:00+00:00", events: [{ id: 1, event_type: "created", actor: "deepseek-flash", version: 1, occurred_at: "2026-12-30T01:00:00+00:00", comment: null, changed_fields: [] }] },
      { version: 2, author_type: "human", author_name: "运营小王", created_at: "2026-12-30T02:00:00+00:00", events: [{ id: 2, event_type: "draft_edited", actor: "运营小王", version: 2, occurred_at: "2026-12-30T02:00:00+00:00", comment: null, changed_fields: ["title"] }, { id: 3, event_type: "returned", actor: "主管李", version: 2, occurred_at: "2026-12-30T02:10:00+00:00", comment: "补充描述", changed_fields: [] }] },
      { version: 3, author_type: "human", author_name: "运营小李", created_at: "2026-12-30T03:00:00+00:00", events: [{ id: 4, event_type: "draft_edited", actor: "运营小李", version: 3, occurred_at: "2026-12-30T03:00:00+00:00", comment: null, changed_fields: ["description"] }, { id: 5, event_type: "approved", actor: "主管李", version: 3, occurred_at: "2026-12-30T03:10:00+00:00", comment: "定稿", changed_fields: [] }] },
    ],
  });
  versionMocks.getListingVersion.mockImplementation(async (_taskId: string, version: number) => DETAILS.get(version));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("多轮修订时间线与字段对照", () => {
  it("展示每版事件并默认对照 AI 原稿与当前版本", async () => {
    render(<VersionHistoryPanel taskId="task-1" currentVersion={3} refreshToken="3:5" taskStatus="needs_review" onRestoreVersion={vi.fn(async () => true)} />);

    expect(await screen.findByRole("heading", { name: "版本时间线与修订对照" })).toBeInTheDocument();
    expect(await screen.findByText("共 2 个页面字段变化")).toBeInTheDocument();
    expect(screen.getByText("v3 · 人工修订")).toBeInTheDocument();
    expect(screen.getByText("补充描述")).toBeInTheDocument();
    expect(screen.getByText("定稿")).toBeInTheDocument();
    expect(screen.getByDisplayValue("v1 · deepseek-flash")).toBeInTheDocument();
    expect(screen.getByDisplayValue("v3 · 运营小李")).toBeInTheDocument();
    expect(screen.getByText("Original Bottle")).toBeInTheDocument();
    expect(screen.getByText("Final approved description")).toBeInTheDocument();
  });

  it("选择其他目标版本后会重新读取对应不可变版本", async () => {
    render(<VersionHistoryPanel taskId="task-1" currentVersion={3} refreshToken="3:5" taskStatus="needs_review" onRestoreVersion={vi.fn(async () => true)} />);
    expect(await screen.findByText("共 2 个页面字段变化")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("对照目标"), { target: { value: "2" } });

    await waitFor(() => expect(versionMocks.getListingVersion).toHaveBeenCalledWith("task-1", 2));
    expect(await screen.findByText("共 1 个页面字段变化")).toBeInTheDocument();
    expect(screen.getByText("Revised Bottle")).toBeInTheDocument();
  });

  it("版本接口失败时显示可读错误而不影响当前草稿", async () => {
    versionMocks.listListingVersions.mockRejectedValue(new Error("版本读取失败"));
    render(<VersionHistoryPanel taskId="task-1" currentVersion={3} refreshToken="3:5" taskStatus="needs_review" onRestoreVersion={vi.fn(async () => true)} />);

    expect(await screen.findByText("版本读取失败")).toBeInTheDocument();
  });

  it("待审核任务可填写原因把历史版本恢复为新稿", async () => {
    const onRestoreVersion = vi.fn(async () => true);
    render(<VersionHistoryPanel taskId="task-1" currentVersion={3} refreshToken="3:5" taskStatus="needs_review" onRestoreVersion={onRestoreVersion} />);
    expect(await screen.findByText("共 2 个页面字段变化")).toBeInTheDocument();

    const restoreButtons = screen.getAllByRole("button", { name: "恢复为新稿" });
    expect(restoreButtons).toHaveLength(2);
    fireEvent.click(restoreButtons[0]);
    expect(screen.getByText("把 v1 恢复为新草稿")).toBeInTheDocument();
    const confirm = screen.getByRole("button", { name: "确认恢复为新稿" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("恢复原因（至少 2 个字符）"), {
      target: { value: "恢复原稿后重新审核" },
    });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);

    await waitFor(() => expect(onRestoreVersion).toHaveBeenCalledWith(1, "恢复原稿后重新审核"));
    await waitFor(() => expect(screen.queryByText("把 v1 恢复为新草稿")).not.toBeInTheDocument());
  });

  it("已通过或已退回任务不提供历史恢复入口", async () => {
    render(<VersionHistoryPanel taskId="task-1" currentVersion={3} refreshToken="3:5" taskStatus="approved" onRestoreVersion={vi.fn(async () => true)} />);
    expect(await screen.findByText("共 2 个页面字段变化")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "恢复为新稿" })).not.toBeInTheDocument();
  });
});
