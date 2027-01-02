// 登录会话管理弹窗测试: 验证当前会话标记、单条与批量撤销、失败保留和敏感字段排除.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiMocks = vi.hoisted(() => ({
  listActiveSessions: vi.fn(),
  revokeActiveSession: vi.fn(),
  revokeOtherActiveSessions: vi.fn(),
}));

vi.mock("../api", async () => ({
  ...(await vi.importActual<typeof import("../api")>("../api")),
  ...apiMocks,
}));

import ActiveSessionsDialog from "../components/ActiveSessionsDialog";
import type { ActiveSession } from "../types";

const CURRENT: ActiveSession = {
  session_id: "session-current",
  created_at: "2026-12-31T08:00:00+00:00",
  expires_at: "2026-12-31T20:00:00+00:00",
  is_current: true,
};

const OTHER_ONE: ActiveSession = {
  session_id: "session-other-1",
  created_at: "2026-12-31T07:00:00+00:00",
  expires_at: "2026-12-31T19:00:00+00:00",
  is_current: false,
};

const OTHER_TWO: ActiveSession = {
  session_id: "session-other-2",
  created_at: "2026-12-31T06:00:00+00:00",
  expires_at: "2026-12-31T18:00:00+00:00",
  is_current: false,
};

beforeEach(() => {
  apiMocks.listActiveSessions.mockResolvedValue([CURRENT]);
  apiMocks.revokeActiveSession.mockResolvedValue({ message: "登录会话已撤销", revoked_count: 1 });
  apiMocks.revokeOtherActiveSessions.mockResolvedValue({
    message: "已撤销其他全部活动会话",
    revoked_count: 1,
  });
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe("登录会话管理弹窗", () => {
  it("打开时展示加载态, 加载后标记当前会话且不提供当前会话撤销入口", async () => {
    let resolveList: (items: ActiveSession[]) => void = () => undefined;
    apiMocks.listActiveSessions.mockReturnValue(
      new Promise<ActiveSession[]>((resolve) => {
        resolveList = resolve;
      }),
    );
    render(<ActiveSessionsDialog onClose={vi.fn()} />);

    expect(screen.getByText("正在加载登录会话…")).toBeInTheDocument();
    resolveList([CURRENT, OTHER_ONE, OTHER_TWO]);

    expect(await screen.findByText("当前会话")).toBeInTheDocument();
    expect(screen.getByText("当前浏览器")).toBeInTheDocument();
    expect(screen.getByText("共 3 个有效会话")).toBeInTheDocument();
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    // 第一行是当前浏览器会话, 不出现单条撤销按钮, 避免误撤销当前登录.
    expect(within(rows[0] as HTMLElement).queryByRole("button", { name: /撤销/ })).toBeNull();
    expect(screen.getByRole("button", { name: "撤销其他登录会话 1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "撤销其他登录会话 2" })).toBeInTheDocument();
  });

  it("没有活动会话时显示空状态并禁用批量撤销, 关闭按钮回调父级", async () => {
    apiMocks.listActiveSessions.mockResolvedValue([]);
    const onClose = vi.fn();
    render(<ActiveSessionsDialog onClose={onClose} />);

    expect(await screen.findByText("当前没有活动登录会话")).toBeInTheDocument();
    expect(screen.getByText("共 0 个有效会话")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "撤销其他全部会话" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "关闭" }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("单条撤销成功后展示固定中文提示并以服务端列表重新加载", async () => {
    apiMocks.listActiveSessions
      .mockResolvedValueOnce([CURRENT, OTHER_ONE])
      .mockResolvedValueOnce([CURRENT]);
    render(<ActiveSessionsDialog onClose={vi.fn()} />);

    expect(await screen.findByText("其他登录会话")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "撤销其他登录会话 1" }));

    await waitFor(() =>
      expect(apiMocks.revokeActiveSession).toHaveBeenCalledWith(OTHER_ONE.session_id),
    );
    expect(await screen.findByRole("status")).toHaveTextContent("登录会话已撤销");
    await waitFor(() => expect(apiMocks.listActiveSessions).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("共 1 个有效会话")).toBeInTheDocument();
    expect(screen.queryByText("其他登录会话")).toBeNull();
  });

  it("批量撤销展示实际撤销数量, 刷新后无其他会话时禁用批量按钮", async () => {
    apiMocks.listActiveSessions
      .mockResolvedValueOnce([CURRENT, OTHER_ONE, OTHER_TWO])
      .mockResolvedValueOnce([CURRENT]);
    apiMocks.revokeOtherActiveSessions.mockResolvedValue({
      message: "已撤销其他全部活动会话",
      revoked_count: 2,
    });
    render(<ActiveSessionsDialog onClose={vi.fn()} />);

    expect(await screen.findByText("共 3 个有效会话")).toBeInTheDocument();
    expect(screen.getAllByText("其他登录会话")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "撤销其他全部会话" }));

    await waitFor(() => expect(apiMocks.revokeOtherActiveSessions).toHaveBeenCalledOnce());
    expect(await screen.findByRole("status")).toHaveTextContent(
      "已撤销其他全部活动会话（2 个）",
    );
    await waitFor(() => expect(apiMocks.listActiveSessions).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("共 1 个有效会话")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "撤销其他全部会话" })).toBeDisabled();
    expect(apiMocks.revokeActiveSession).not.toHaveBeenCalled();
  });

  it("单条撤销失败时保留原列表并显示后端中文错误", async () => {
    apiMocks.listActiveSessions.mockResolvedValue([CURRENT, OTHER_ONE]);
    apiMocks.revokeActiveSession.mockRejectedValue(new Error("登录会话不存在"));
    render(<ActiveSessionsDialog onClose={vi.fn()} />);

    await screen.findByText("其他登录会话");
    fireEvent.click(screen.getByRole("button", { name: "撤销其他登录会话 1" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("登录会话不存在");
    expect(screen.getByText("其他登录会话")).toBeInTheDocument();
    expect(screen.getByText("共 2 个有效会话")).toBeInTheDocument();
    expect(apiMocks.listActiveSessions).toHaveBeenCalledTimes(1);
  });

  it("批量撤销失败时保留原列表并显示后端中文错误", async () => {
    apiMocks.listActiveSessions.mockResolvedValue([CURRENT, OTHER_ONE]);
    apiMocks.revokeOtherActiveSessions.mockRejectedValue(
      new Error("CSRF 令牌无效或已过期, 请重新登录后再试"),
    );
    render(<ActiveSessionsDialog onClose={vi.fn()} />);

    await screen.findByText("其他登录会话");
    fireEvent.click(screen.getByRole("button", { name: "撤销其他全部会话" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("CSRF 令牌无效或已过期");
    expect(screen.getByText("其他登录会话")).toBeInTheDocument();
    expect(apiMocks.listActiveSessions).toHaveBeenCalledTimes(1);
  });

  it("即使响应夹带内部字段, 页面也只渲染公开白名单会话信息", async () => {
    const leakySession = {
      ...CURRENT,
      token_hash: "hash-sentinel-123",
      csrf_token: "csrf-sentinel-456",
      cookie: "sellerflow_session=cookie-sentinel-789",
      authorization: "Bearer auth-sentinel-000",
      database_url: "postgresql://db-sentinel-999",
    } as unknown as ActiveSession;
    apiMocks.listActiveSessions.mockResolvedValue([leakySession]);
    render(<ActiveSessionsDialog onClose={vi.fn()} />);

    expect(await screen.findByText("当前会话")).toBeInTheDocument();
    const rendered = document.body.textContent ?? "";
    for (const sentinel of [
      "hash-sentinel-123",
      "csrf-sentinel-456",
      "cookie-sentinel-789",
      "auth-sentinel-000",
      "db-sentinel-999",
      CURRENT.session_id,
    ]) {
      expect(rendered).not.toContain(sentinel);
    }
  });
});
