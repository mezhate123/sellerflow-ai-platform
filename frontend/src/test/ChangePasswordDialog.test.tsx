// 本人改密弹窗测试: 验证当前密码、强度、相同值、确认值、后端失败保留与成功结果交接.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const apiMocks = vi.hoisted(() => ({ changeOwnPassword: vi.fn() }));
vi.mock("../api", async () => ({
  ...(await vi.importActual<typeof import("../api")>("../api")),
  ...apiMocks,
}));

import ChangePasswordDialog from "../components/ChangePasswordDialog";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

/** 按当前密码、新密码和确认值填写三个受控输入. */
function fillPasswords(current: string, next: string, confirm = next): void {
  fireEvent.change(screen.getByLabelText("当前密码"), { target: { value: current } });
  fireEvent.change(screen.getByLabelText("新密码"), { target: { value: next } });
  fireEvent.change(screen.getByLabelText("确认新密码"), { target: { value: confirm } });
}

describe("本人修改密码弹窗", () => {
  it("验证当前密码和新密码后调用接口并把明确结果交给父级", async () => {
    apiMocks.changeOwnPassword.mockResolvedValue({ message: "密码已修改, 请使用新密码重新登录" });
    const onChanged = vi.fn();
    render(<ChangePasswordDialog onClose={vi.fn()} onChanged={onChanged} />);

    fillPasswords("correct-horse-battery-staple", "new-horse-battery-staple");
    fireEvent.click(screen.getByRole("button", { name: "确认修改密码" }));

    await waitFor(() => expect(apiMocks.changeOwnPassword).toHaveBeenCalledWith(
      "correct-horse-battery-staple",
      "new-horse-battery-staple",
    ));
    expect(onChanged).toHaveBeenCalledWith("密码已修改, 请使用新密码重新登录");
  });

  it("本地拦截弱密码、相同密码和确认不一致且不发送请求", async () => {
    render(<ChangePasswordDialog onClose={vi.fn()} onChanged={vi.fn()} />);
    const button = screen.getByRole("button", { name: "确认修改密码" });

    fillPasswords("current-password-123", "short");
    fireEvent.click(button);
    expect(screen.getByRole("alert")).toHaveTextContent("12 到 128");

    fillPasswords("current-password-123", "current-password-123");
    fireEvent.click(button);
    expect(screen.getByRole("alert")).toHaveTextContent("不能与当前密码相同");

    fillPasswords("current-password-123", "new-password-123", "different-password-123");
    fireEvent.click(button);
    expect(screen.getByRole("alert")).toHaveTextContent("两次输入的新密码不一致");
    expect(apiMocks.changeOwnPassword).not.toHaveBeenCalled();
  });

  it("当前密码校验失败时显示中文错误并保留三项输入", async () => {
    apiMocks.changeOwnPassword.mockRejectedValueOnce(new Error("当前密码不正确"));
    const onChanged = vi.fn();
    render(<ChangePasswordDialog onClose={vi.fn()} onChanged={onChanged} />);

    fillPasswords("wrong-current-password", "new-horse-battery-staple");
    fireEvent.click(screen.getByRole("button", { name: "确认修改密码" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("当前密码不正确");
    expect(screen.getByLabelText("当前密码")).toHaveValue("wrong-current-password");
    expect(screen.getByLabelText("新密码")).toHaveValue("new-horse-battery-staple");
    expect(screen.getByLabelText("确认新密码")).toHaveValue("new-horse-battery-staple");
    expect(onChanged).not.toHaveBeenCalled();
  });
});
