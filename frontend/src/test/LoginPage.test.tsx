// 登录页测试: 验证凭据提交、失败清空密码和成功会话交接.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiMocks = vi.hoisted(() => ({ loginSession: vi.fn() }));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, loginSession: apiMocks.loginSession };
});

import LoginPage from "../components/LoginPage";

beforeEach(() => {
  apiMocks.loginSession.mockResolvedValue({
    user: {
      id: "user-1",
      username: "reviewer1",
      display_name: "审核一号",
      role: "reviewer",
      active: true,
      created_at: "2026-12-30T08:00:00+00:00",
    },
    csrf_token: "csrf-token",
    expires_at: "2026-12-31T08:00:00+00:00",
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("登录页", () => {
  it("改密后重新登录时显示服务端一次性结果说明", () => {
    render(<LoginPage onLogin={vi.fn()} notice="密码已修改, 请使用新密码重新登录" />);

    expect(screen.getByRole("status")).toHaveTextContent("密码已修改, 请使用新密码重新登录");
  });

  it("提交用户名密码并把可信会话交给工作台", async () => {
    const onLogin = vi.fn();
    render(<LoginPage onLogin={onLogin} />);
    fireEvent.change(screen.getByLabelText("用户名"), { target: { value: " reviewer1 " } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "valid-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    await waitFor(() => expect(apiMocks.loginSession).toHaveBeenCalledWith("reviewer1", "valid-password"));
    expect(onLogin).toHaveBeenCalledWith(expect.objectContaining({ csrf_token: "csrf-token" }));
  });

  it("后端拒绝登录时显示中文错误并清空密码", async () => {
    apiMocks.loginSession.mockRejectedValue(new Error("用户名或密码错误"));
    const onLogin = vi.fn();
    render(<LoginPage onLogin={onLogin} />);
    fireEvent.change(screen.getByLabelText("用户名"), { target: { value: "reviewer1" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "wrong-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("用户名或密码错误");
    expect(screen.getByLabelText("密码")).toHaveValue("");
    expect(onLogin).not.toHaveBeenCalled();
  });
});
