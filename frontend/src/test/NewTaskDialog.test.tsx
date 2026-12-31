// 新建任务弹窗测试: 验证任务来源会被明确提交, 真实试用缺少批次时不能生成.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import NewTaskDialog from "../components/NewTaskDialog";

afterEach(cleanup);

describe("新建审核任务的来源选择", () => {
  it("内置样例默认保存为构造样例且不携带真实试用批次", async () => {
    const onCreate = vi.fn(async () => undefined);
    render(<NewTaskDialog onClose={vi.fn()} onCreate={onCreate} />);

    fireEvent.click(screen.getByRole("button", { name: "填入保温杯样例" }));
    fireEvent.click(screen.getByRole("button", { name: "生成审核草稿" }));

    await waitFor(() => expect(onCreate).toHaveBeenCalledWith(expect.objectContaining({
      sku: "BTL-500-BLK",
      data_source: "constructed_sample",
      trial_cohort: null,
    })));
  });

  it("真实试用必须填写批次后才能提交", async () => {
    const onCreate = vi.fn(async () => undefined);
    render(<NewTaskDialog onClose={vi.fn()} onCreate={onCreate} />);

    fireEvent.click(screen.getByRole("button", { name: "填入保温杯样例" }));
    fireEvent.change(screen.getByLabelText("资料真实来源"), { target: { value: "real_trial" } });
    fireEvent.click(screen.getByRole("button", { name: "生成审核草稿" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("真实试用必须填写试用批次");
    expect(onCreate).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("真实试用批次"), {
      target: { value: "2026-12-授权样品试点" },
    });
    fireEvent.click(screen.getByRole("button", { name: "生成审核草稿" }));

    await waitFor(() => expect(onCreate).toHaveBeenCalledWith(expect.objectContaining({
      data_source: "real_trial",
      trial_cohort: "2026-12-授权样品试点",
    })));
  });
});
