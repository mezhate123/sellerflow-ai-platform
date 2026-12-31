// 审核队列个人保存视图测试: 覆盖持久化、用户隔离、非法输入和本地存储异常.
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TaskQueueControls } from "../components/QueueSidebar";
import {
  MAX_REVIEW_SAVED_VIEW_NAME_LENGTH,
  REVIEW_SAVED_VIEWS_VERSION,
  addReviewSavedView,
  deleteReviewSavedView,
  getReviewSavedViewsStorageKey,
  loadReviewSavedViews,
  renameReviewSavedView,
  type SavedViewsStorage,
} from "../reviewSavedViews";

const FULL_CONTROLS: TaskQueueControls = {
  q: "Bottle",
  dataSource: "test",
  risk: "yes",
  missing: "no",
  sort: "priority_desc",
  assignment: "mine",
  priority: "urgent",
  overdue: "overdue",
};

afterEach(() => {
  window.localStorage.clear();
  vi.restoreAllMocks();
});

/** 创建只提供读写接口的测试存储, 可按需让读取或写入抛出指定异常. */
function createStorage(options: {
  getError?: unknown;
  setError?: unknown;
} = {}): SavedViewsStorage {
  return {
    getItem(key: string): string | null {
      if (options.getError !== undefined) {
        throw options.getError;
      }
      return window.localStorage.getItem(key);
    },
    setItem(key: string, value: string): void {
      if (options.setError !== undefined) {
        throw options.setError;
      }
      window.localStorage.setItem(key, value);
    },
  };
}

describe("审核队列个人保存视图", () => {
  /** 验证八项筛选与排序条件保存后可从浏览器存储完整恢复. */
  it("保存后可刷新恢复完整队列条件", () => {
    const added = addReviewSavedView(
      "user-1",
      [],
      "  高优逾期  ",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(added.ok).toBe(true);
    if (!added.ok) {
      return;
    }

    const loaded = loadReviewSavedViews("user-1", window.localStorage);
    expect(loaded.warning).toBeNull();
    expect(loaded.views).toEqual([
      {
        id: added.affectedView?.id,
        name: "高优逾期",
        controls: FULL_CONTROLS,
      },
    ]);
  });

  /** 验证不同登录用户使用独立存储键, 同名视图互不冲突也互不可见. */
  it("按登录用户隔离视图", () => {
    const first = addReviewSavedView(
      "user-1",
      [],
      "我的视图",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(first.ok).toBe(true);

    const secondBeforeSave = loadReviewSavedViews("user-2", window.localStorage);
    expect(secondBeforeSave.views).toEqual([]);

    const second = addReviewSavedView(
      "user-2",
      secondBeforeSave.views,
      "我的视图",
      { ...FULL_CONTROLS, q: "Lamp", dataSource: "real_trial" },
      window.localStorage,
    );
    expect(second.ok).toBe(true);

    const firstLoaded = loadReviewSavedViews("user-1", window.localStorage);
    const secondLoaded = loadReviewSavedViews("user-2", window.localStorage);
    expect(firstLoaded.views).toHaveLength(1);
    expect(firstLoaded.views[0].controls).toEqual(FULL_CONTROLS);
    expect(secondLoaded.views).toHaveLength(1);
    expect(secondLoaded.views[0].controls).toEqual({
      ...FULL_CONTROLS,
      q: "Lamp",
      dataSource: "real_trial",
    });
    expect(
      getReviewSavedViewsStorageKey("user-1"),
    ).not.toBe(getReviewSavedViewsStorageKey("user-2"));
  });

  /** 验证重命名和删除只影响目标视图, 其余视图保持不变. */
  it("重命名和删除单条视图时保留其他视图", () => {
    const first = addReviewSavedView(
      "user-1",
      [],
      "视图一",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(first.ok).toBe(true);
    if (!first.ok) {
      return;
    }
    const second = addReviewSavedView(
      "user-1",
      first.views,
      "视图二",
      { ...FULL_CONTROLS, q: "Lamp" },
      window.localStorage,
    );
    expect(second.ok).toBe(true);
    if (!second.ok) {
      return;
    }

    const renamed = renameReviewSavedView(
      "user-1",
      second.views,
      first.affectedView!.id,
      "重命名后的视图",
      window.localStorage,
    );
    expect(renamed.ok).toBe(true);
    if (!renamed.ok) {
      return;
    }
    expect(renamed.views.map((view) => view.name)).toEqual([
      "重命名后的视图",
      "视图二",
    ]);

    const deleted = deleteReviewSavedView(
      "user-1",
      renamed.views,
      second.affectedView!.id,
      window.localStorage,
    );
    expect(deleted.ok).toBe(true);
    if (!deleted.ok) {
      return;
    }
    expect(deleted.views).toHaveLength(1);
    expect(deleted.views[0].name).toBe("重命名后的视图");
  });

  /** 验证空名称、超长名称和忽略大小写的重复名称均返回中文错误且不改已有数据. */
  it("拒绝非法新建名称与重复名称并保留已有视图", () => {
    const first = addReviewSavedView(
      "user-1",
      [],
      "Main View",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(first.ok).toBe(true);
    if (!first.ok) {
      return;
    }
    const rawBefore = window.localStorage.getItem(
      getReviewSavedViewsStorageKey("user-1"),
    );

    expect(
      addReviewSavedView(
        "user-1",
        first.views,
        "",
        FULL_CONTROLS,
        window.localStorage,
      ),
    ).toEqual({ ok: false, error: "请输入视图名称。" });
    expect(
      addReviewSavedView(
        "user-1",
        first.views,
        "  main view  ",
        FULL_CONTROLS,
        window.localStorage,
      ),
    ).toEqual({ ok: false, error: "已存在同名视图，请使用其他名称。" });
    expect(
      addReviewSavedView(
        "user-1",
        first.views,
        "字".repeat(MAX_REVIEW_SAVED_VIEW_NAME_LENGTH + 1),
        FULL_CONTROLS,
        window.localStorage,
      ),
    ).toEqual({
      ok: false,
      error: `视图名称不能超过 ${MAX_REVIEW_SAVED_VIEW_NAME_LENGTH} 个字符。`,
    });
    expect(
      window.localStorage.getItem(getReviewSavedViewsStorageKey("user-1")),
    ).toBe(rawBefore);
    expect(loadReviewSavedViews("user-1", window.localStorage).views).toHaveLength(
      1,
    );
  });

  /** 验证重命名同样执行空值、长度和忽略大小写判重, 失败时原名不变. */
  it("拒绝非法重命名并保留所有原名称", () => {
    const first = addReviewSavedView(
      "user-1",
      [],
      "First View",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(first.ok).toBe(true);
    if (!first.ok) {
      return;
    }
    const second = addReviewSavedView(
      "user-1",
      first.views,
      "Second View",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(second.ok).toBe(true);
    if (!second.ok) {
      return;
    }
    const rawBefore = window.localStorage.getItem(
      getReviewSavedViewsStorageKey("user-1"),
    );

    expect(
      renameReviewSavedView(
        "user-1",
        second.views,
        first.affectedView!.id,
        "   ",
        window.localStorage,
      ),
    ).toEqual({ ok: false, error: "请输入视图名称。" });
    expect(
      renameReviewSavedView(
        "user-1",
        second.views,
        first.affectedView!.id,
        "x".repeat(MAX_REVIEW_SAVED_VIEW_NAME_LENGTH + 1),
        window.localStorage,
      ),
    ).toEqual({
      ok: false,
      error: `视图名称不能超过 ${MAX_REVIEW_SAVED_VIEW_NAME_LENGTH} 个字符。`,
    });
    expect(
      renameReviewSavedView(
        "user-1",
        second.views,
        first.affectedView!.id,
        " SECOND VIEW ",
        window.localStorage,
      ),
    ).toEqual({ ok: false, error: "已存在同名视图，请使用其他名称。" });
    expect(
      window.localStorage.getItem(getReviewSavedViewsStorageKey("user-1")),
    ).toBe(rawBefore);
  });

  /** 验证局部损坏数据只忽略无效条目, 返回有效视图与中文警告且不自动覆盖原文. */
  it("局部数据损坏时保留合法视图并提示未覆盖原数据", () => {
    const raw = JSON.stringify({
      version: REVIEW_SAVED_VIEWS_VERSION,
      views: [
        { id: "valid-view", name: "可用视图", controls: FULL_CONTROLS },
        {
          id: "invalid-controls",
          name: "坏条件视图",
          controls: { ...FULL_CONTROLS, risk: "unknown" },
        },
        { id: "valid-view", name: "重复编号", controls: FULL_CONTROLS },
        { id: "duplicate-name", name: "可用视图", controls: FULL_CONTROLS },
      ],
    });
    const key = getReviewSavedViewsStorageKey("user-1");
    window.localStorage.setItem(key, raw);

    const loaded = loadReviewSavedViews("user-1", window.localStorage);
    expect(loaded.views.map((view) => view.name)).toEqual(["可用视图"]);
    expect(loaded.warning).toBe(
      "已忽略部分损坏的本地保存视图数据，其余视图仍可正常使用。",
    );
    expect(window.localStorage.getItem(key)).toBe(raw);
  });

  /** 验证损坏 JSON 被安全忽略并给出中文提示, 原始字符串保持不变. */
  it("损坏 JSON 不导致崩溃且不覆盖原始数据", () => {
    const key = getReviewSavedViewsStorageKey("user-1");
    window.localStorage.setItem(key, '{"version":1,"views":[');

    const loaded = loadReviewSavedViews("user-1", window.localStorage);
    expect(loaded).toEqual({
      views: [],
      warning: "本地保存视图数据已损坏，已忽略且未覆盖原数据。",
    });
    expect(window.localStorage.getItem(key)).toBe('{"version":1,"views":[');
  });

  /** 验证无版本号、旧版本和直接数组都被视为旧数据, 不猜测迁移也不覆盖. */
  it("旧版本或无版本号数据被忽略并给出中文提示", () => {
    const key = getReviewSavedViewsStorageKey("user-1");
    const oldPayloads = [
      JSON.stringify([{ name: "旧数组格式" }]),
      JSON.stringify({ version: 0, views: [] }),
    ];
    for (const raw of oldPayloads) {
      window.localStorage.setItem(key, raw);
      const loaded = loadReviewSavedViews("user-1", window.localStorage);
      expect(loaded).toEqual({
        views: [],
        warning: "本地保存视图数据版本过期或不受支持，已忽略且未覆盖原数据。",
      });
      expect(window.localStorage.getItem(key)).toBe(raw);
    }
  });

  /** 验证存储不可用或读取抛错时返回中文说明, 不冒泡异常. */
  it("处理存储不可用和读取异常", () => {
    expect(loadReviewSavedViews("user-1", null)).toEqual({
      views: [],
      warning: "浏览器本地存储不可用，无法读取保存视图。",
    });
    expect(
      loadReviewSavedViews(
        "user-1",
        createStorage({ getError: new Error("denied") }),
      ),
    ).toEqual({
      views: [],
      warning: "浏览器本地存储不可用，无法读取保存视图。",
    });
  });

  /** 验证普通写入异常返回中文错误, 且存储中的已有视图保持原样. */
  it("普通写入失败时保留已有视图", () => {
    const added = addReviewSavedView(
      "user-1",
      [],
      "稳定视图",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(added.ok).toBe(true);
    if (!added.ok) {
      return;
    }
    const key = getReviewSavedViewsStorageKey("user-1");
    const rawBefore = window.localStorage.getItem(key);

    const failed = renameReviewSavedView(
      "user-1",
      added.views,
      added.affectedView!.id,
      "不应生效",
      createStorage({ setError: new Error("write denied") }),
    );
    expect(failed).toEqual({
      ok: false,
      error: "浏览器本地存储不可用，无法重命名视图，已有视图未受影响。",
    });
    expect(window.localStorage.getItem(key)).toBe(rawBefore);
    expect(loadReviewSavedViews("user-1", window.localStorage).views[0].name).toBe(
      "稳定视图",
    );
  });

  /** 验证配额不足时保存、重命名和删除均给出明确提示且不会破坏已有视图. */
  it("配额不足时所有写操作失败且不破坏已有视图", () => {
    const added = addReviewSavedView(
      "user-1",
      [],
      "配额视图",
      FULL_CONTROLS,
      window.localStorage,
    );
    expect(added.ok).toBe(true);
    if (!added.ok) {
      return;
    }
    const key = getReviewSavedViewsStorageKey("user-1");
    const rawBefore = window.localStorage.getItem(key);
    const quotaStorage = createStorage({
      setError: new DOMException("quota exceeded", "QuotaExceededError"),
    });

    expect(
      addReviewSavedView(
        "user-1",
        added.views,
        "新视图",
        FULL_CONTROLS,
        quotaStorage,
      ),
    ).toEqual({
      ok: false,
      error: "浏览器本地存储空间不足，无法保存视图，已有视图未受影响。",
    });
    expect(
      renameReviewSavedView(
        "user-1",
        added.views,
        added.affectedView!.id,
        "新名称",
        quotaStorage,
      ),
    ).toEqual({
      ok: false,
      error: "浏览器本地存储空间不足，无法重命名视图，已有视图未受影响。",
    });
    expect(
      deleteReviewSavedView(
        "user-1",
        added.views,
        added.affectedView!.id,
        quotaStorage,
      ),
    ).toEqual({
      ok: false,
      error: "浏览器本地存储空间不足，无法删除视图，已有视图未受影响。",
    });
    expect(window.localStorage.getItem(key)).toBe(rawBefore);
    expect(loadReviewSavedViews("user-1", window.localStorage).views).toHaveLength(
      1,
    );
  });
});
