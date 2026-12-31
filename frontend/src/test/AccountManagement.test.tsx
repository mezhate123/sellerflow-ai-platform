// 账号管理测试: 验证创建后清空密码、角色更新调用受保护接口和错误展示.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthUser } from "../types";

const apiMocks = vi.hoisted(() => ({ listAuthUsers: vi.fn(), createAuthUser: vi.fn(), updateAuthUser: vi.fn(), resetAuthUserPassword: vi.fn() }));
vi.mock("../api", async () => { const actual = await vi.importActual<typeof import("../api")>("../api"); return { ...actual, ...apiMocks }; });
import AccountManagement from "../components/AccountManagement";

const USER: AuthUser = { id: "user-1", username: "operator1", display_name: "运营一号", role: "operator", active: true, created_at: "2026-12-30T08:00:00+00:00" };
beforeEach(() => { apiMocks.listAuthUsers.mockResolvedValue([USER]); apiMocks.createAuthUser.mockResolvedValue({ ...USER, id: "user-2", username: "newuser", display_name: "新用户", role: "reviewer" }); apiMocks.updateAuthUser.mockResolvedValue({ ...USER, role: "auditor" }); apiMocks.resetAuthUserPassword.mockResolvedValue({ message: "账号 operator1 的密码已重置, 全部会话已撤销并清除失败锁定" }); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("账号管理", () => {
  it("创建账号后清空密码并更新角色", async () => {
    render(<AccountManagement currentUserId="admin-current" />);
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
    render(<AccountManagement currentUserId="admin-current" />);
    await screen.findByText("operator1");
    fireEvent.click(screen.getByRole("button", { name: "停用账号" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("最后一个启用的管理员");
  });

  it("管理员填写新密码和原因重置他人密码, 成功后清空敏感输入并显示结果", async () => {
    render(<AccountManagement currentUserId="admin-current" />);
    await screen.findByText("operator1");
    fireEvent.change(screen.getByLabelText("新密码"), { target: { value: "reset-password-123" } });
    fireEvent.change(screen.getByLabelText("重置原因"), { target: { value: " 用户忘记密码, 已完成身份核验 " } });
    fireEvent.click(screen.getByRole("button", { name: "重置目标账号密码" }));

    await waitFor(() => expect(apiMocks.resetAuthUserPassword).toHaveBeenCalledWith("user-1", {
      new_password: "reset-password-123",
      reason: "用户忘记密码, 已完成身份核验",
    }));
    expect(await screen.findByText(/全部会话已撤销并清除失败锁定/)).toBeInTheDocument();
    expect(screen.getByLabelText("新密码")).toHaveValue("");
    expect(screen.getByLabelText("重置原因")).toHaveValue("");
  });

  it("重置失败时显示中文错误并保留密码和原因供修正", async () => {
    apiMocks.resetAuthUserPassword.mockRejectedValueOnce(new Error("新密码不能与目标账号当前密码相同"));
    render(<AccountManagement currentUserId="admin-current" />);
    await screen.findByText("operator1");
    fireEvent.change(screen.getByLabelText("新密码"), { target: { value: "correct-horse-battery-staple" } });
    fireEvent.change(screen.getByLabelText("重置原因"), { target: { value: "用户忘记密码" } });
    fireEvent.click(screen.getByRole("button", { name: "重置目标账号密码" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("不能与目标账号当前密码相同");
    expect(screen.getByLabelText("新密码")).toHaveValue("correct-horse-battery-staple");
    expect(screen.getByLabelText("重置原因")).toHaveValue("用户忘记密码");
  });

  it("重置表单和行操作不提供管理员重置本人入口", async () => {
    const admin = { ...USER, id: "admin-current", username: "admin", display_name: "管理员", role: "admin" as const };
    apiMocks.listAuthUsers.mockResolvedValue([admin, USER]);
    render(<AccountManagement currentUserId="admin-current" />);
    await screen.findByText("operator1");

    expect(screen.getAllByRole("button", { name: "重置密码" })).toHaveLength(1);
    expect(screen.getByLabelText("重置目标账号")).not.toHaveTextContent("admin · 管理员");
    expect(screen.getByLabelText("重置目标账号")).toHaveTextContent("operator1 · 运营一号");
  });
});
