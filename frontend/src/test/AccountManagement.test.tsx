// 账号管理测试: 验证创建后清空密码、角色更新调用受保护接口和错误展示.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthUser } from "../types";

const apiMocks = vi.hoisted(() => ({ listAuthUsers: vi.fn(), createAuthUser: vi.fn(), updateAuthUser: vi.fn() }));
vi.mock("../api", async () => { const actual = await vi.importActual<typeof import("../api")>("../api"); return { ...actual, ...apiMocks }; });
import AccountManagement from "../components/AccountManagement";

const USER: AuthUser = { id: "user-1", username: "operator1", display_name: "运营一号", role: "operator", active: true, created_at: "2026-12-30T08:00:00+00:00" };
beforeEach(() => { apiMocks.listAuthUsers.mockResolvedValue([USER]); apiMocks.createAuthUser.mockResolvedValue({ ...USER, id: "user-2", username: "newuser", display_name: "新用户", role: "reviewer" }); apiMocks.updateAuthUser.mockResolvedValue({ ...USER, role: "auditor" }); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("账号管理", () => {
  it("创建账号后清空密码并更新角色", async () => {
    render(<AccountManagement />);
    await screen.findByText("operator1");
    fireEvent.change(screen.getByLabelText("用户名"), { target: { value: "newuser" } });
    fireEvent.change(screen.getByLabelText("显示名"), { target: { value: "新用户" } });
    fireEvent.change(screen.getByLabelText("初始密码"), { target: { value: "twelve-chars-password" } });
    fireEvent.click(screen.getByRole("button", { name: "创建账号" }));
    await waitFor(() => expect(apiMocks.createAuthUser).toHaveBeenCalledWith(expect.objectContaining({ username: "newuser", password: "twelve-chars-password" })));
    expect(screen.getByLabelText("初始密码")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("operator1 角色"), { target: { value: "auditor" } });
    await waitFor(() => expect(apiMocks.updateAuthUser).toHaveBeenCalledWith("user-1", { role: "auditor" }));
  });

  it("后端拒绝最后管理员停用时显示中文错误", async () => {
    apiMocks.updateAuthUser.mockRejectedValue(new Error("不能停用或降级最后一个启用的管理员"));
    render(<AccountManagement />);
    await screen.findByText("operator1");
    fireEvent.click(screen.getByRole("button", { name: "停用账号" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("最后一个启用的管理员");
  });
});
