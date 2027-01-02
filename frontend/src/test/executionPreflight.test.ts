// 发布前预检协议测试: 验证严格解析、固定中文、批量边界、顺序与敏感信息隔离.
import { describe, expect, it } from "vitest";

import { ApiError } from "../api";
import {
  EXECUTION_PREFLIGHT_BATCH_SIZE,
  EXECUTION_PREFLIGHT_PROTOCOL_ERROR,
  EXECUTION_PREFLIGHT_UNKNOWN_ERROR,
  assertPreflightTaskIds,
  canReplayExistingExecution,
  parseExecutionPreflightResponse,
  preflightErrorMessage,
  preflightIssueSummary,
  splitPreflightTaskIds,
} from "../executionPreflight";
import type {
  ExecutionPreflightIssue,
  ExecutionPreflightItem,
  ExecutionPreflightResponse,
} from "../types";

const SENSITIVE_VALUE =
  "postgresql://preflight:DB_PASSWORD_DO_NOT_LEAK@127.0.0.1/sellerflow";

/** 构造服务端合法预检响应, 原始文案由解析器丢弃并通过前端固定映射替换. */
function response(
  taskIds: string[],
  issueByTask: Record<string, ExecutionPreflightIssue[]> = {},
): ExecutionPreflightResponse {
  const items: ExecutionPreflightItem[] = taskIds.map((taskId) => {
    const issues = issueByTask[taskId] ?? [];
    return {
      listing_task_id: taskId,
      submittable: issues.length === 0,
      issues,
    };
  });
  return {
    platform: "sandbox",
    submittable: items.every((item) => item.submittable),
    items,
  };
}

describe("发布前预检协议解析", () => {
  /** 单条和 50 条合法响应均应按请求原序返回, 并保留前端固定结构. */
  it("接受 1 项和 50 项合法响应并保持请求顺序", () => {
    const singleTaskIds = ["task-single"];
    const fiftyTaskIds = Array.from(
      { length: EXECUTION_PREFLIGHT_BATCH_SIZE },
      (_, index) => `task-${index + 1}`,
    );

    const single = parseExecutionPreflightResponse(
      response(singleTaskIds),
      "sandbox",
      singleTaskIds,
    );
    const fifty = parseExecutionPreflightResponse(
      response(fiftyTaskIds),
      "sandbox",
      fiftyTaskIds,
    );

    expect(single.submittable).toBe(true);
    expect(single.items.map((item) => item.listing_task_id)).toEqual(singleTaskIds);
    expect(fifty.items.map((item) => item.listing_task_id)).toEqual(fiftyTaskIds);
  });

  /** 顶层缺字段、额外字段、平台不符、数量或顺序不一致都属于协议异常. */
  it("拒绝顶层字段错误、平台不符、数量不符和顺序漂移", () => {
    const valid = response(["task-a"]);
    const malformed: unknown[] = [
      { platform: "sandbox", submittable: true },
      { ...valid, request_body: SENSITIVE_VALUE },
      { ...valid, platform: "shopify" },
      response(["task-a", "task-b"]),
      {
        ...valid,
        items: [{ ...valid.items[0]!, listing_task_id: "task-b" }],
      },
    ];

    for (const value of malformed) {
      expect(() =>
        parseExecutionPreflightResponse(value, "sandbox", ["task-a"]),
      ).toThrow(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
    }
  });

  /** 条目缺字段或夹带额外字段时必须拒绝, 不能把原响应透传给页面. */
  it("拒绝条目缺字段和额外字段", () => {
    const valid = response(["task-a"]);
    const missingSubmittable = {
      ...valid,
      items: [{ listing_task_id: "task-a", issues: [] }],
    };
    const extraField = {
      ...valid,
      items: [{ ...valid.items[0]!, product_source: SENSITIVE_VALUE }],
    };

    expect(() =>
      parseExecutionPreflightResponse(missingSubmittable, "sandbox", ["task-a"]),
    ).toThrow(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
    expect(() =>
      parseExecutionPreflightResponse(extraField, "sandbox", ["task-a"]),
    ).toThrow(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
  });

  /** 顶层结论必须等于逐项结论的全部与, 条目结论必须等于无问题. */
  it("拒绝顶层或条目布尔结论矛盾", () => {
    const validIssue: ExecutionPreflightIssue = {
      code: "listing_task_not_found",
      message: "服务端自由文案",
    };
    const topClaimsSubmittable = {
      ...response(["task-a"], { "task-a": [validIssue] }),
      submittable: true,
    };
    const topClaimsBlocked = {
      ...response(["task-a"]),
      submittable: false,
    };
    const itemClaimsSubmittable = {
      ...response(["task-a"], { "task-a": [validIssue] }),
      items: [
        {
          ...response(["task-a"], { "task-a": [validIssue] }).items[0]!,
          submittable: true,
        },
      ],
    };

    for (const value of [topClaimsSubmittable, topClaimsBlocked, itemClaimsSubmittable]) {
      expect(() =>
        parseExecutionPreflightResponse(value, "sandbox", ["task-a"]),
      ).toThrow(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
    }
  });

  /** 同一任务出现重复问题码属于不稳定响应, 应在清洗前直接阻断. */
  it("拒绝同一条目内的重复问题码", () => {
    const duplicate = {
      ...response(["task-a"], {
        "task-a": [
          { code: "effective_execution_exists", message: "第一条" },
          { code: "effective_execution_exists", message: "第二条" },
        ],
      }),
    };

    expect(() =>
      parseExecutionPreflightResponse(duplicate, "sandbox", ["task-a"]),
    ).toThrow(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
  });

  /** 已知代码映射固定中文, 多个未知代码折叠为单个安全阻断项. */
  it("丢弃后端文案并把未知代码折叠为固定中文阻断项", () => {
    const raw = response(["task-a"], {
      "task-a": [
        {
          code: "approved_version_not_current",
          message: `Authorization: Bearer ${SENSITIVE_VALUE}`,
        },
        {
          code: "future_backend_code_a",
          message: `Cookie: session=${SENSITIVE_VALUE}`,
        },
        {
          code: "future_backend_code_b",
          message: SENSITIVE_VALUE,
        },
      ] as unknown as ExecutionPreflightIssue[],
    });

    const parsed = parseExecutionPreflightResponse(raw, "sandbox", ["task-a"]);
    const item = parsed.items[0]!;
    const summary = preflightIssueSummary(item);

    expect(parsed.submittable).toBe(false);
    expect(item.issues).toEqual([
      {
        code: "approved_version_not_current",
        message: "已批准版本不是当前版本",
      },
      {
        code: "unknown_preflight_issue",
        message: "发布前预检发现未识别的阻断问题",
      },
    ]);
    expect(summary).toBe(
      "已批准版本不是当前版本；发布前预检发现未识别的阻断问题",
    );
    expect(summary).not.toContain(SENSITIVE_VALUE);
  });
});

describe("发布前预检参数与幂等读回边界", () => {
  /** 单次请求允许 1 至 50 项, 51 项必须由调用方稳定拆分后再发送. */
  it("校验 1 项和 50 项边界并拒绝 51 项单次请求", () => {
    const one = ["task-1"];
    const fifty = Array.from(
      { length: EXECUTION_PREFLIGHT_BATCH_SIZE },
      (_, index) => `task-${index + 1}`,
    );
    const fiftyOne = [...fifty, "task-51"];

    expect(() => assertPreflightTaskIds(one)).not.toThrow();
    expect(() => assertPreflightTaskIds(fifty)).not.toThrow();
    expect(() => assertPreflightTaskIds(fiftyOne)).toThrow(
      EXECUTION_PREFLIGHT_PROTOCOL_ERROR,
    );
  });

  /** 批量入口按 50 项稳定分片, 保持批次内部与批次之间的原始顺序. */
  it("把 51 项稳定拆成 50 项和 1 项", () => {
    const taskIds = Array.from({ length: 51 }, (_, index) => `task-${index + 1}`);

    const chunks = splitPreflightTaskIds(taskIds);

    expect(chunks.map((chunk) => chunk.length)).toEqual([50, 1]);
    expect(chunks.flat()).toEqual(taskIds);
  });

  /** 空编号、非法字符和重复编号必须在本地拒绝, 避免发出歧义请求. */
  it("拒绝空编号、非法编号和重复编号", () => {
    expect(() => assertPreflightTaskIds([])).toThrow(
      EXECUTION_PREFLIGHT_PROTOCOL_ERROR,
    );
    expect(() => assertPreflightTaskIds(["task/with space"])).toThrow(
      EXECUTION_PREFLIGHT_PROTOCOL_ERROR,
    );
    expect(() => assertPreflightTaskIds(["task-a", "task-a"])).toThrow(
      EXECUTION_PREFLIGHT_PROTOCOL_ERROR,
    );
    expect(() => splitPreflightTaskIds(["task-a", "task-a"])).toThrow(
      EXECUTION_PREFLIGHT_PROTOCOL_ERROR,
    );
  });

  /** 只有旧幂等键仍存在且唯一阻断原因是已有有效执行时, 才允许读回旧结果. */
  it("仅在旧幂等键存在且唯一命中有效执行时允许读回", () => {
    const effectiveOnly = {
      listing_task_id: "task-a",
      submittable: false,
      issues: [
        {
          code: "effective_execution_exists" as const,
          message: "该草稿已有有效执行任务",
        },
      ],
    };
    const additionalIssue = {
      ...effectiveOnly,
      issues: [
        ...effectiveOnly.issues,
        {
          code: "approved_payload_invalid" as const,
          message: "定稿无法构造可提交的平台白名单载荷",
        },
      ],
    };

    expect(canReplayExistingExecution(effectiveOnly, true)).toBe(true);
    expect(canReplayExistingExecution(effectiveOnly, false)).toBe(false);
    expect(canReplayExistingExecution(additionalIssue, true)).toBe(false);
    expect(
      canReplayExistingExecution(
        { listing_task_id: "task-a", submittable: true, issues: [] },
        true,
      ),
    ).toBe(false);
  });
});

describe("发布前预检错误信息隔离", () => {
  /** 认证、权限、参数和服务异常统一转换为固定中文, 不回显底层响应正文. */
  it("把各类异常转换为固定中文且不泄露敏感内容", () => {
    const messages = [
      preflightErrorMessage(new ApiError(401, `Authorization: ${SENSITIVE_VALUE}`)),
      preflightErrorMessage(new ApiError(403, `Cookie: ${SENSITIVE_VALUE}`)),
      preflightErrorMessage(new ApiError(422, `request=${SENSITIVE_VALUE}`)),
      preflightErrorMessage(new ApiError(503, SENSITIVE_VALUE)),
      preflightErrorMessage(new Error(`DATABASE_URL=${SENSITIVE_VALUE}`)),
      preflightErrorMessage(new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR)),
    ];

    expect(messages[0]).toContain("未通过身份或权限校验");
    expect(messages[1]).toContain("未通过身份或权限校验");
    expect(messages[2]).toBe("发布前预检请求参数无效，已阻止提交。");
    expect(messages[3]).toBe(EXECUTION_PREFLIGHT_UNKNOWN_ERROR);
    expect(messages[4]).toBe(EXECUTION_PREFLIGHT_UNKNOWN_ERROR);
    expect(messages[5]).toBe(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
    for (const message of messages) {
      expect(message).not.toContain(SENSITIVE_VALUE);
      expect(message).not.toContain("DB_PASSWORD_DO_NOT_LEAK");
    }
  });
});
