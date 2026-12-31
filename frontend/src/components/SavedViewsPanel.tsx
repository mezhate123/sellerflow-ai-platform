// 审核队列个人保存视图面板: 管理命名视图的保存、应用、重命名和删除交互.
import { useState, type FormEvent } from "react";

import type { SavedReviewView } from "../reviewSavedViews";

/** 保存视图面板的受控属性; 持久化与失败回滚由父级统一处理. */
export interface SavedViewsPanelProps {
  /** 当前登录用户已保存的视图列表. */
  views: SavedReviewView[];
  /** 当前正在使用的已保存视图编号; 手动改动队列条件后由父级清空. */
  activeViewId: string | null;
  /** 本地数据损坏、版本过期或存储不可用时的中文提示. */
  loadWarning: string | null;
  /** 队列加载期间禁用视图操作, 避免保存过渡中的条件. */
  disabled: boolean;
  /** 保存当前队列条件; 成功返回 null, 失败返回中文错误且不改变已有视图. */
  onSave: (name: string) => string | null;
  /** 应用一条已保存视图. */
  onApply: (view: SavedReviewView) => void;
  /** 重命名一条视图; 成功返回 null, 失败返回中文错误且保留原名. */
  onRename: (viewId: string, name: string) => string | null;
  /** 删除一条视图; 成功返回 null, 失败返回中文错误且保留原视图. */
  onDelete: (viewId: string) => string | null;
}

/** 个人保存视图面板; 折叠时仍明确显示当前视图并保留加载警告. */
export default function SavedViewsPanel({
  views,
  activeViewId,
  loadWarning,
  disabled,
  onSave,
  onApply,
  onRename,
  onDelete,
}: SavedViewsPanelProps) {
  const [expanded, setExpanded] = useState(false);
  const [newViewName, setNewViewName] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const activeView = views.find((view) => view.id === activeViewId) ?? null;

  /** 提交新视图名称; 失败时保留输入并展示中文错误, 便于用户直接修正. */
  function submitNewView(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const error = onSave(newViewName);
    if (error) {
      setActionError(error);
      return;
    }
    setNewViewName("");
    setActionError(null);
  }

  /** 进入单条视图的内联重命名状态, 并关闭其他错误提示. */
  function beginRename(view: SavedReviewView) {
    setRenamingId(view.id);
    setRenameDraft(view.name);
    setActionError(null);
  }

  /** 提交内联重命名; 失败时保留编辑状态和原视图, 让用户修正后重试. */
  function submitRename(event: FormEvent<HTMLFormElement>, viewId: string) {
    event.preventDefault();
    const error = onRename(viewId, renameDraft);
    if (error) {
      setActionError(error);
      return;
    }
    setRenamingId(null);
    setRenameDraft("");
    setActionError(null);
  }

  /** 应用视图并退出重命名状态, 失败确认由父级在应用前完成. */
  function applyView(view: SavedReviewView) {
    setRenamingId(null);
    setRenameDraft("");
    setActionError(null);
    onApply(view);
  }

  /** 删除视图; 写入失败时保留原列表并给出中文错误. */
  function deleteView(viewId: string) {
    const error = onDelete(viewId);
    if (error) {
      setActionError(error);
      return;
    }
    if (renamingId === viewId) {
      setRenamingId(null);
      setRenameDraft("");
    }
    setActionError(null);
  }

  return (
    <section className="saved-views-panel" aria-labelledby="saved-views-title">
      <div className="saved-views-head">
        <div className="saved-views-heading">
          <span id="saved-views-title">个人保存视图</span>
          <span className="saved-views-count">{views.length}</span>
        </div>
        <button
          className="saved-views-toggle"
          type="button"
          aria-expanded={expanded}
          aria-controls="saved-views-body"
          onClick={() => setExpanded((current) => !current)}
        >
          {expanded ? "收起" : "管理"}
        </button>
      </div>

      {activeView ? (
        <p className="saved-views-current" role="status">
          当前视图：<strong>{activeView.name}</strong>
        </p>
      ) : null}

      {loadWarning ? (
        <p className="saved-views-warning" role="alert">
          {loadWarning}
        </p>
      ) : null}

      {actionError ? (
        <p className="saved-views-error" role="alert">
          {actionError}
        </p>
      ) : null}

      {expanded ? (
        <div className="saved-views-body" id="saved-views-body">
          <form className="saved-view-save" onSubmit={submitNewView}>
            <input
              value={newViewName}
              onChange={(event) => {
                setNewViewName(event.target.value);
                setActionError(null);
              }}
              disabled={disabled}
              placeholder="视图名称"
              aria-label="视图名称"
            />
            <button className="secondary-button" type="submit" disabled={disabled}>
              保存
            </button>
          </form>

          {views.length === 0 ? (
            <p className="saved-views-empty">暂无已保存视图</p>
          ) : (
            <ul className="saved-views-list" aria-label="已保存视图列表">
              {views.map((savedView) => {
                const isActive = savedView.id === activeViewId;
                const isRenaming = savedView.id === renamingId;
                return (
                  <li
                    className={`saved-view-item${isActive ? " active" : ""}`}
                    key={savedView.id}
                  >
                    {isRenaming ? (
                      <form
                        className="saved-view-rename"
                        onSubmit={(event) => submitRename(event, savedView.id)}
                      >
                        <input
                          value={renameDraft}
                          onChange={(event) => {
                            setRenameDraft(event.target.value);
                            setActionError(null);
                          }}
                          disabled={disabled}
                          aria-label={`重命名视图 ${savedView.name}`}
                          autoFocus
                        />
                        <div className="saved-view-actions">
                          <button
                            className="saved-view-action"
                            type="submit"
                            disabled={disabled}
                          >
                            保存名称
                          </button>
                          <button
                            className="saved-view-action muted"
                            type="button"
                            onClick={() => {
                              setRenamingId(null);
                              setRenameDraft("");
                              setActionError(null);
                            }}
                            disabled={disabled}
                          >
                            取消
                          </button>
                        </div>
                      </form>
                    ) : (
                      <>
                        <div className="saved-view-row">
                          <span className="saved-view-name" title={savedView.name}>
                            {savedView.name}
                          </span>
                          {isActive ? (
                            <span className="saved-view-badge">当前</span>
                          ) : null}
                        </div>
                        <div className="saved-view-actions">
                          <button
                            className="saved-view-action"
                            type="button"
                            onClick={() => applyView(savedView)}
                            disabled={disabled}
                            aria-label={`应用视图 ${savedView.name}`}
                          >
                            应用
                          </button>
                          <button
                            className="saved-view-action"
                            type="button"
                            onClick={() => beginRename(savedView)}
                            disabled={disabled}
                            aria-label={`重命名视图 ${savedView.name}`}
                          >
                            重命名
                          </button>
                          <button
                            className="saved-view-action danger"
                            type="button"
                            onClick={() => deleteView(savedView.id)}
                            disabled={disabled}
                            aria-label={`删除视图 ${savedView.name}`}
                          >
                            删除
                          </button>
                        </div>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      ) : null}
    </section>
  );
}
