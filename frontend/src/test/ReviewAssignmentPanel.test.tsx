// 负责人面板测试: 验证审核员认领与管理员分配使用服务端账号标识.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ listAuthUsers: vi.fn() }));
vi.mock("../api", async () => ({ ...(await vi.importActual<typeof import("../api")>("../api")), ...mocks }));

import ReviewAssignmentPanel from "../components/ReviewAssignmentPanel";
import type { AuthUser, ListingTaskDetail } from "../types";

const REVIEWER: AuthUser = { id: "u-reviewer", username: "reviewer", display_name: "审核员", role: "reviewer", active: true, created_at: "2026-12-31T00:00:00Z" };
const ADMIN: AuthUser = { id: "u-admin", username: "admin", display_name: "管理员", role: "admin", active: true, created_at: "2026-12-31T00:00:00Z" };
const DETAIL = { id: "task-1", status: "needs_review", assigned_reviewer_id: null, assigned_reviewer_name: null, assigned_at: null } as ListingTaskDetail;

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("任务负责人面板", () => {
  it("审核员可以认领未分配任务", async () => {
    const onAssign = vi.fn(async () => true);
    render(<ReviewAssignmentPanel detail={DETAIL} currentUser={REVIEWER} busy={false} onAssign={onAssign} />);
    fireEvent.click(screen.getByRole("button", { name: "认领给我" }));
    await waitFor(() => expect(onAssign).toHaveBeenCalledWith("u-reviewer", ""));
  });

  it("管理员可从启用账号中选择并分配负责人", async () => {
    mocks.listAuthUsers.mockResolvedValue([ADMIN, REVIEWER, { ...REVIEWER, id: "u-disabled", active: false }]);
    const onAssign = vi.fn(async () => true);
    render(<ReviewAssignmentPanel detail={DETAIL} currentUser={ADMIN} busy={false} onAssign={onAssign} />);
    await screen.findByRole("option", { name: "审核员 · reviewer" });
    expect(screen.queryByRole("option", { name: /u-disabled/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("选择负责人"), { target: { value: "u-reviewer" } });
    fireEvent.change(screen.getByLabelText("分配说明"), { target: { value: "按类目分工" } });
    fireEvent.click(screen.getByRole("button", { name: "分配负责人" }));
    await waitFor(() => expect(onAssign).toHaveBeenCalledWith("u-reviewer", "按类目分工"));
  });
});
