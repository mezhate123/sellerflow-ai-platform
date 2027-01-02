// 运营审核工作台根组件: 管理任务队列、当前任务、草稿编辑和审核动作的状态流转.
import { useEffect, useState } from "react";

import {
  createListingTask,
  createListingRevision,
  createListingSourceRevision,
  assignListingTask,
  addListingComment,
  exportApprovedListings,
  exportApprovedListing,
  getAuthSession,
  getErrorMessage,
  getListingTask,
  listListingTasks,
  logoutSession,
  reportMissedListingIssue,
  reopenListingTask,
  restoreListingVersion,
  resolveListingComment,
  saveListingDraft,
  resolveListingIssue,
  submitIssueAccuracyFeedback,
  submitListingReview,
  updateListingPlan,
} from "./api";
import NewTaskDialog from "./components/NewTaskDialog";
import BatchTaskDialog from "./components/BatchTaskDialog";
import AuditCenter from "./components/AuditCenter";
import ExecutionCenter from "./components/ExecutionCenter";
import OverviewPage from "./components/OverviewPage";
import InventoryCenter from "./components/InventoryCenter";
import RuleConfiguration from "./components/RuleConfiguration";
import RuleFeedbackCenter from "./components/RuleFeedbackCenter";
import LoginPage from "./components/LoginPage";
import AccountManagement from "./components/AccountManagement";
import ActiveSessionsDialog from "./components/ActiveSessionsDialog";
import ChangePasswordDialog from "./components/ChangePasswordDialog";
import QueueSidebar, {
  EMPTY_QUEUE_CONTROLS,
  type TaskFilter,
  type TaskQueueControls,
} from "./components/QueueSidebar";
import ReviewWorkspace, { type ReviewBusyAction } from "./components/ReviewWorkspace";
import ReviewInsightsCenter from "./components/ReviewInsightsCenter";
import { formatSearchTerms, parseSearchTerms } from "./format";
import {
  addReviewSavedView,
  deleteReviewSavedView,
  loadReviewSavedViews,
  queueControlsEqual,
  renameReviewSavedView,
  type SavedReviewView,
} from "./reviewSavedViews";
import type {
  CreateTaskInput,
  BatchImportResponse,
  AuthSession,
  FeedbackSection,
  IssueAccuracyFeedbackRecord,
  ListingDraft,
  ListingExportFormat,
  ListingTaskDetail,
  ListingTaskListOptions,
  ListingTaskSummary,
  ReviewAction,
  MissedIssueCategory,
  TaskPlanUpdateRequest,
} from "./types";

// 每页只读取二十条, 让队列筛选与分页在任务增多后仍保持清晰.
const QUEUE_PAGE_SIZE = 20;

/** 根组件先恢复服务端会话, 未登录时只显示登录页, 不加载任何受保护业务数据. */
export default function App() {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [loginNotice, setLoginNotice] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void getAuthSession()
      .then((restored) => { if (!cancelled) { setSession(restored); } })
      .catch(() => { if (!cancelled) { setSession(null); } })
      .finally(() => { if (!cancelled) { setCheckingSession(false); } });
    return () => { cancelled = true; };
  }, []);

  if (checkingSession) {
    return <main className="login-page"><div className="center-state" role="status"><span className="spinner large" aria-hidden="true" /><strong>正在检查登录会话…</strong></div></main>;
  }
  if (session === null) {
    return <LoginPage notice={loginNotice} onLogin={(next) => { setLoginNotice(null); setSession(next); }} />;
  }

  /** 注销成功后卸载整个业务工作台, 清空内存中的任务草稿和可信操作人状态. */
  async function handleLogout() {
    await logoutSession();
    setLoginNotice(null);
    setSession(null);
  }

  /** 改密或管理员重置后服务端已撤销目标会话, 清空工作台并回到登录页展示明确结果. */
  function handleCredentialsChanged(message: string) {
    setLoginNotice(message);
    setSession(null);
  }
  return (
    <Workbench
      key={session.user.id}
      session={session}
      onLogout={() => void handleLogout()}
      onCredentialsChanged={handleCredentialsChanged}
    />
  );
}

interface WorkbenchProps {
  /** 后端验证过的当前登录用户, 业务请求不再接受手填身份作为授权依据. */
  session: AuthSession;
  /** 撤销服务端会话并返回登录页. */
  onLogout: () => void;
  /** 密码变化导致当前会话失效时返回登录页并显示结果说明. */
  onCredentialsChanged: (message: string) => void;
}

/** 已认证的 SellerFlow AI 工作台, 负责业务页面状态与 API 交互. */
function Workbench({ session, onLogout, onCredentialsChanged }: WorkbenchProps) {
  const [view, setView] = useState<
    "overview" | "review" | "review_insights" | "executions" | "inventory"
    | "audit" | "feedback" | "rules" | "accounts"
  >("overview");
  const [filter, setFilter] = useState<TaskFilter>("needs_review");
  const [queueControls, setQueueControls] = useState<TaskQueueControls>(EMPTY_QUEUE_CONTROLS);
  // 个人视图只在进入工作台时按当前登录用户读取一次, 不触发任何后端请求.
  const [savedViewsState, setSavedViewsState] = useState(() =>
    loadReviewSavedViews(session.user.id),
  );
  const [activeSavedViewId, setActiveSavedViewId] = useState<string | null>(null);
  const [queuePage, setQueuePage] = useState(0);
  const [queueTotal, setQueueTotal] = useState(0);
  const [selectedForExport, setSelectedForExport] = useState<Set<string>>(new Set());
  const [queueExporting, setQueueExporting] = useState(false);
  const [queueExportError, setQueueExportError] = useState<string | null>(null);
  const [tasks, setTasks] = useState<ListingTaskSummary[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ListingTaskDetail | null>(null);
  const [draft, setDraft] = useState<ListingDraft | null>(null);
  const [searchTermsText, setSearchTermsText] = useState("");
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailReloadKey, setDetailReloadKey] = useState(0);
  const [dirty, setDirty] = useState(false);

  // 显示名只作为界面提示; 后端始终从 HttpOnly Cookie 会话解析真实操作人.
  const operator = session.user.display_name;
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState<ReviewBusyAction>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [newTaskOpen, setNewTaskOpen] = useState(false);
  const [batchTaskOpen, setBatchTaskOpen] = useState(false);
  const [changePasswordOpen, setChangePasswordOpen] = useState(false);
  const [activeSessionsOpen, setActiveSessionsOpen] = useState(false);

  // 队列加载: 筛选条件或刷新标记变化时重新请求, 并在可能时保持当前选中任务.
  useEffect(() => {
    let cancelled = false;
    setListLoading(true);
    setListError(null);
    const options: ListingTaskListOptions = {
      limit: QUEUE_PAGE_SIZE,
      offset: queuePage * QUEUE_PAGE_SIZE,
      sort: queueControls.sort,
    };
    if (queueControls.q.trim()) {
      options.q = queueControls.q.trim();
    }
    if (queueControls.dataSource) {
      options.data_source = queueControls.dataSource;
    }
    if (queueControls.risk !== "any") {
      options.has_risk = queueControls.risk === "yes";
    }
    if (queueControls.missing !== "any") {
      options.has_missing_fields = queueControls.missing === "yes";
    }
    if (queueControls.assignment !== "any") {
      options.assignment = queueControls.assignment;
    }
    if (queueControls.priority) {
      options.priority = queueControls.priority;
    }
    if (queueControls.overdue !== "any") {
      options.overdue = queueControls.overdue === "overdue";
    }
    void listListingTasks(filter === "all" ? null : filter, options)
      .then((response) => {
        if (cancelled) {
          return;
        }
        setQueueTotal(response.total);
        // 状态变化或任务移出筛选后, 若当前页已空则自动回到最后一个有效页.
        if (response.items.length === 0 && response.total > 0 && queuePage > 0) {
          setTasks([]);
          setQueuePage(Math.max(0, Math.ceil(response.total / QUEUE_PAGE_SIZE) - 1));
          return;
        }
        setTasks(response.items);
        setSelectedId((current) => {
          if (current !== null && response.items.some((task) => task.id === current)) {
            return current;
          }
          return response.items[0]?.id ?? null;
        });
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setListError(getErrorMessage(caught));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setListLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [filter, queueControls, queuePage, refreshKey]);

  // 详情加载: 选中任务变化时读取最新版本和操作历史, 切换时丢弃上一任务的本地编辑.
  useEffect(() => {
    setActionError(null);
    setComment("");
    if (selectedId === null) {
      setDetail(null);
      setDraft(null);
      setSearchTermsText("");
      setDirty(false);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    void getListingTask(selectedId)
      .then((task) => {
        if (cancelled) {
          return;
        }
        setDetail(task);
        setDraft(task.draft);
        setSearchTermsText(formatSearchTerms(task.draft.search_terms));
        setDirty(false);
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setDetailError(getErrorMessage(caught));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setDetailLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, detailReloadKey]);

  /** 切换前若存在未保存修改, 通过浏览器确认框防止误丢工作. */
  function confirmDiscardDirty(): boolean {
    return !dirty || window.confirm("当前草稿有未保存修改，确定放弃这些修改吗？");
  }

  /** 选择另一条审核任务. */
  function selectTask(taskId: string) {
    if (taskId === selectedId || !confirmDiscardDirty()) {
      return;
    }
    setNotice(null);
    setActionError(null);
    setSelectedId(taskId);
  }

  /** 切换队列状态筛选. */
  function changeFilter(nextFilter: TaskFilter) {
    if (nextFilter === filter || !confirmDiscardDirty()) {
      return;
    }
    setNotice(null);
    setActionError(null);
    setSelectedForExport(new Set());
    setQueueExportError(null);
    setFilter(nextFilter);
    setQueuePage(0);
  }

  /** 应用队列搜索、来源、风险、缺失或排序条件, 并回到第一页. */
  function changeQueueControls(nextControls: TaskQueueControls) {
    if (!confirmDiscardDirty()) {
      return;
    }
    const controlsChanged = !queueControlsEqual(queueControls, nextControls);
    setNotice(null);
    setActionError(null);
    setSelectedForExport(new Set());
    setQueueExportError(null);
    setQueueControls(nextControls);
    setQueuePage(0);
    if (controlsChanged) {
      setActiveSavedViewId(null);
    }
  }

  /** 保存当前八项队列条件为个人视图; 写入失败时保留原列表与当前视图标记. */
  function saveCurrentView(name: string): string | null {
    const result = addReviewSavedView(
      session.user.id,
      savedViewsState.views,
      name,
      queueControls,
    );
    if (!result.ok) {
      return result.error;
    }
    setSavedViewsState({ views: result.views, warning: null });
    if (result.affectedView) {
      setActiveSavedViewId(result.affectedView.id);
    }
    return null;
  }

  /** 重命名个人视图并保留当前激活关系; 失败时不修改界面中的旧名称. */
  function renameSavedView(viewId: string, name: string): string | null {
    const result = renameReviewSavedView(
      session.user.id,
      savedViewsState.views,
      viewId,
      name,
    );
    if (!result.ok) {
      return result.error;
    }
    setSavedViewsState({ views: result.views, warning: null });
    return null;
  }

  /** 删除个人视图; 删除当前视图后清除激活标记, 写入失败时保持全部状态不变. */
  function deleteSavedView(viewId: string): string | null {
    const result = deleteReviewSavedView(
      session.user.id,
      savedViewsState.views,
      viewId,
    );
    if (!result.ok) {
      return result.error;
    }
    setSavedViewsState({ views: result.views, warning: null });
    if (activeSavedViewId === viewId) {
      setActiveSavedViewId(null);
    }
    return null;
  }

  /** 应用完整的八项保存条件并恢复第一页; 状态页签保持独立不变. */
  function applySavedView(savedView: SavedReviewView) {
    if (!confirmDiscardDirty()) {
      return;
    }
    setNotice(null);
    setActionError(null);
    setSelectedForExport(new Set());
    setQueueExportError(null);
    setQueueControls({ ...savedView.controls });
    setQueuePage(0);
    setActiveSavedViewId(savedView.id);
  }

  /** 切换审核队列页码; 有未保存草稿时先确认再丢弃. */
  function changeQueuePage(nextPage: number) {
    if (nextPage === queuePage || nextPage < 0 || !confirmDiscardDirty()) {
      return;
    }
    setNotice(null);
    setActionError(null);
    setQueuePage(nextPage);
  }

  /** 勾选或取消一个已批准任务, 用于批量交接导出. */
  function toggleExportSelection(taskId: string) {
    setQueueExportError(null);
    setSelectedForExport((current) => {
      const next = new Set(current);
      if (next.has(taskId)) {
        next.delete(taskId);
      } else {
        next.add(taskId);
      }
      return next;
    });
  }

  /** 批量选择或取消当前页任务, 其他页已选任务保持不变. */
  function selectPageForExport(taskIds: string[], selected: boolean) {
    setQueueExportError(null);
    setSelectedForExport((current) => {
      const next = new Set(current);
      for (const taskId of taskIds) {
        if (selected) {
          next.add(taskId);
        } else {
          next.delete(taskId);
        }
      }
      return next;
    });
  }

  /** 将所选定稿一次下载为 CSV/JSON; 后端校验全部任务后才生成文件. */
  async function handleBatchExport(format: ListingExportFormat) {
    if (selectedForExport.size === 0 || queueExporting) {
      return;
    }
    setQueueExporting(true);
    setQueueExportError(null);
    setNotice(null);
    try {
      const download = await exportApprovedListings([...selectedForExport], format);
      const url = URL.createObjectURL(download.blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = download.filename;
      link.click();
      URL.revokeObjectURL(url);
      setNotice(`已批量导出 ${selectedForExport.size} 个定稿：${download.filename}`);
    } catch (caught) {
      setQueueExportError(getErrorMessage(caught));
    } finally {
      setQueueExporting(false);
    }
  }

  /** 同时刷新队列和当前任务详情. */
  function refreshAll() {
    setRefreshKey((value) => value + 1);
    setDetailReloadKey((value) => value + 1);
  }

  /** 打开新建任务窗口前检查未保存修改. */
  function openNewTask() {
    if (!confirmDiscardDirty()) {
      return;
    }
    setNotice(null);
    setActionError(null);
    setNewTaskOpen(true);
  }

  /** 接收编辑器的草稿副本并标记为未保存. */
  function changeDraft(nextDraft: ListingDraft) {
    setDraft(nextDraft);
    setDirty(true);
    setActionError(null);
  }

  /** 用后端返回的最新任务更新当前详情和编辑区, 并清除未保存标记. */
  function applyUpdatedDetail(updated: ListingTaskDetail) {
    setDetail(updated);
    setDraft(updated.draft);
    setSearchTermsText(formatSearchTerms(updated.draft.search_terms));
    setDirty(false);
  }

  /** 保存人工修改为新版本; 保存失败时保留用户正在编辑的内容. */
  async function handleSave() {
    if (detail === null || draft === null) {
      return;
    }
    const editorName = operator.trim();
    if (!editorName) {
      setActionError("请先填写当前操作人。");
      return;
    }
    const searchTerms = parseSearchTerms(searchTermsText);
    if (searchTerms.length === 0) {
      setActionError("搜索关键词至少保留一项。");
      return;
    }
    setBusy("save");
    setActionError(null);
    setNotice(null);
    try {
      const updated = await saveListingDraft(detail.id, editorName, {
        ...draft,
        search_terms: searchTerms,
      });
      applyUpdatedDetail(updated);
      setNotice(`修改已保存为版本 v${updated.current_version}，检查报告已重新计算。`);
      setRefreshKey((value) => value + 1);
    } catch (caught) {
      setActionError(getErrorMessage(caught));
    } finally {
      setBusy(null);
    }
  }

  /** 提交通过或退回结论; 未保存修改和退回原因在本函数中先行拦截. */
  async function handleReview(action: ReviewAction) {
    if (detail === null) {
      return;
    }
    const reviewerName = operator.trim();
    if (!reviewerName) {
      setActionError("请先填写当前操作人。");
      return;
    }
    if (dirty) {
      setActionError("草稿有未保存修改，请先点击“保存修改”再提交审核结论。");
      return;
    }
    if (action === "return" && !comment.trim()) {
      setActionError("退回修改时必须填写原因。");
      return;
    }

    setBusy(action === "approve" ? "approve" : "return");
    setActionError(null);
    setNotice(null);
    try {
      const updated = await submitListingReview(
        detail.id,
        action,
        reviewerName,
        comment.trim(),
      );
      applyUpdatedDetail(updated);
      setComment("");
      setNotice(
        action === "approve"
          ? `任务 ${updated.sku} 已通过，内部定稿版本为 v${updated.approved_version}。`
          : `任务 ${updated.sku} 已退回，退回原因已写入操作历史。`,
      );
      // 通过或退回后任务会离开待审核筛选, 刷新队列后自动选择下一条.
      setRefreshKey((value) => value + 1);
    } catch (caught) {
      setActionError(getErrorMessage(caught));
    } finally {
      setBusy(null);
    }
  }

  /** 重新打开已退回任务并切回待审核队列, 保留原退回历史后继续修订. */
  async function handleReopen() {
    if (detail === null) {
      return;
    }
    const reason = comment.trim();
    if (reason.length < 2) {
      setActionError("重新打开修订时必须填写至少 2 个字符的原因。");
      return;
    }
    setBusy("reopen");
    setActionError(null);
    setNotice(null);
    try {
      const updated = await reopenListingTask(detail.id, reason);
      setFilter("needs_review");
      setQueueControls(EMPTY_QUEUE_CONTROLS);
      setActiveSavedViewId(null);
      setSelectedForExport(new Set());
      setQueuePage(0);
      setSelectedId(updated.id);
      applyUpdatedDetail(updated);
      setComment("");
      setNotice(`任务 ${updated.sku} 已重新打开，可修改草稿或直接进入下一轮审核。`);
      setRefreshKey((value) => value + 1);
    } catch (caught) {
      setActionError(getErrorMessage(caught));
    } finally {
      setBusy(null);
    }
  }

  /** 下载已批准定稿并由浏览器保存为 JSON/CSV 交接文件. */
  async function handleExport(format: ListingExportFormat) {
    if (detail === null || detail.status !== "approved") {
      return;
    }
    setBusy("export");
    setActionError(null);
    setNotice(null);
    try {
      const download = await exportApprovedListing(detail.id, format);
      const url = URL.createObjectURL(download.blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = download.filename;
      link.click();
      URL.revokeObjectURL(url);
      setNotice(`已生成 ${download.filename}，请按内部数据管理要求交接使用。`);
    } catch (caught) {
      setActionError(getErrorMessage(caught));
    } finally {
      setBusy(null);
    }
  }

  /** 把历史版本恢复为新的待审核草稿, 成功后刷新当前稿和版本时间线. */
  async function handleRestoreVersion(version: number, reason: string): Promise<boolean> {
    if (detail === null) {
      return false;
    }
    if (reason.trim().length < 2) {
      setActionError("恢复历史版本时必须填写至少 2 个字符的原因。");
      return false;
    }
    setBusy("restore");
    setActionError(null);
    setNotice(null);
    try {
      const updated = await restoreListingVersion(detail.id, version, reason.trim());
      applyUpdatedDetail(updated);
      setNotice(`历史版本 v${version} 已恢复为新的 v${updated.current_version}，检查报告已重新计算。`);
      setRefreshKey((value) => value + 1);
      return true;
    } catch (caught) {
      setActionError(getErrorMessage(caught));
      return false;
    } finally {
      setBusy(null);
    }
  }

  /** 从已批准定稿复制新修订任务, 自动切换到待审核队列并打开新任务. */
  async function handleCreateRevision(reason: string, newSku: string | null): Promise<boolean> {
    if (detail === null || detail.status !== "approved") return false;
    setBusy("revision");
    setActionError(null);
    try {
      const revised = await createListingRevision(detail.id, reason, newSku);
      setFilter("needs_review");
      setQueueControls(EMPTY_QUEUE_CONTROLS);
      setActiveSavedViewId(null);
      setQueuePage(0);
      setSelectedId(revised.id);
      applyUpdatedDetail(revised);
      setNotice(`已从定稿创建新的待审核任务 ${revised.sku}，当前版本 v1。`);
      setRefreshKey((value) => value + 1);
      return true;
    } catch (caught) {
      setActionError(getErrorMessage(caught));
      return false;
    } finally { setBusy(null); }
  }

  /** 用更新后的商品资料派生新任务, 自动切换到待审核队列并打开新任务. */
  async function handleCreateSourceRevision(input: {
    reason: string;
    productName: string;
    sourceText: string;
    newSku: string | null;
  }): Promise<boolean> {
    if (detail === null) return false;
    setBusy("source-revision");
    setActionError(null);
    try {
      const derived = await createListingSourceRevision(detail.id, {
        reason: input.reason,
        product_name: input.productName,
        source_text: input.sourceText,
        new_sku: input.newSku,
      });
      setFilter("needs_review");
      setQueueControls(EMPTY_QUEUE_CONTROLS);
      setActiveSavedViewId(null);
      setQueuePage(0);
      setSelectedId(derived.id);
      applyUpdatedDetail(derived);
      setNotice(`已用更新后的商品资料派生新任务 ${derived.sku}，当前版本 v1。`);
      setRefreshKey((value) => value + 1);
      return true;
    } catch (caught) {
      setActionError(getErrorMessage(caught));
      return false;
    } finally {
      setBusy(null);
    }
  }

  /** 从派生任务跳回来源任务; 有未保存草稿时先确认, 不改变当前队列筛选. */
  function handleOpenRelatedTask(taskId: string) {
    if (!taskId || taskId === selectedId || !confirmDiscardDirty()) return;
    setNotice(null);
    setActionError(null);
    setSelectedId(taskId);
  }

  /** 更新任务负责人并刷新详情和“我的待办”队列. */
  async function handleAssign(assigneeUserId: string | null, reason: string): Promise<boolean> {
    if (detail === null) return false;
    setBusy("assign");
    setActionError(null);
    try {
      const updated = await assignListingTask(detail.id, assigneeUserId, reason);
      applyUpdatedDetail(updated);
      setNotice(updated.assigned_reviewer_name ? `任务已分配给 ${updated.assigned_reviewer_name}。` : "任务负责人已取消。");
      setRefreshKey((value) => value + 1);
      return true;
    } catch (caught) {
      setActionError(getErrorMessage(caught));
      return false;
    } finally {
      setBusy(null);
    }
  }

  /** 保存任务优先级/截止时间并刷新详情、SLA 筛选结果和个人工作台数据. */
  async function handleUpdatePlan(input: TaskPlanUpdateRequest): Promise<boolean> {
    if (detail === null) return false;
    setBusy("plan");
    setActionError(null);
    setNotice(null);
    try {
      const updated = await updateListingPlan(detail.id, input);
      applyUpdatedDetail(updated);
      setNotice("任务计划已保存，审核状态和草稿版本保持不变。");
      setRefreshKey((value) => value + 1);
      return true;
    } catch (caught) {
      setActionError(getErrorMessage(caught));
      return false;
    } finally {
      setBusy(null);
    }
  }

  /** 追加任务协作备注并刷新任务详情. */
  async function handleAddComment(body: string): Promise<boolean> {
    if (detail === null) return false;
    setBusy("comment"); setActionError(null);
    try { applyUpdatedDetail(await addListingComment(detail.id, body)); setNotice("跟进备注已保存。"); return true; }
    catch (caught) { setActionError(getErrorMessage(caught)); return false; }
    finally { setBusy(null); }
  }

  /** 标记跟进备注已解决并刷新详情. */
  async function handleResolveComment(commentId: number, note: string): Promise<boolean> {
    if (detail === null) return false;
    setBusy("comment"); setActionError(null);
    try { applyUpdatedDetail(await resolveListingComment(detail.id, commentId, note)); setNotice("跟进备注已标记为解决。"); return true; }
    catch (caught) { setActionError(getErrorMessage(caught)); return false; }
    finally { setBusy(null); }
  }

  /** 记录审核人对当前版本问题的明确处理结论, 并刷新审批门禁状态. */
  async function handleResolveIssue(
    issueId: string,
    decision: "accepted_risk" | "not_applicable",
    reason: string,
  ) {
    if (detail === null) {
      return;
    }
    if (reason.trim().length < 2) {
      setActionError("处理问题时必须填写至少 2 个字符的理由。");
      return;
    }
    setBusy("resolve");
    setActionError(null);
    setNotice(null);
    try {
      applyUpdatedDetail(await resolveListingIssue(detail.id, issueId, decision, reason.trim()));
      setNotice("问题处理结论已保存，审批门禁已按当前版本重新计算。");
    } catch (caught) {
      setActionError(getErrorMessage(caught));
    } finally {
      setBusy(null);
    }
  }

  /** 保存审核人对规则准确性的判断; 返回值供表单只在成功时清空输入. */
  async function handleClassifyIssue(
    issueId: string,
    classification: IssueAccuracyFeedbackRecord["classification"],
    note: string,
  ): Promise<boolean> {
    if (detail === null) {
      return false;
    }
    setBusy("feedback");
    setActionError(null);
    setNotice(null);
    try {
      applyUpdatedDetail(
        await submitIssueAccuracyFeedback(detail.id, issueId, classification, note),
      );
      setNotice(
        classification === "false_positive"
          ? "误报反馈已保存，审批门禁不会因此自动解除。"
          : "已确认该问题在当前商品语境下有效，并计入试用指标。",
      );
      return true;
    } catch (caught) {
      setActionError(getErrorMessage(caught));
      return false;
    } finally {
      setBusy(null);
    }
  }

  /** 保存现有规则没有发现的疑似漏报, 供后续规则调整和回归测试使用. */
  async function handleReportMissedIssue(input: {
    category: MissedIssueCategory;
    section: FeedbackSection;
    excerpt: string;
    note: string;
  }): Promise<boolean> {
    if (detail === null) {
      return false;
    }
    setBusy("feedback");
    setActionError(null);
    setNotice(null);
    try {
      applyUpdatedDetail(await reportMissedListingIssue(detail.id, input));
      setNotice("疑似漏报已保存，将作为规则评估线索保留在任务详情中。");
      return true;
    } catch (caught) {
      setActionError(getErrorMessage(caught));
      return false;
    } finally {
      setBusy(null);
    }
  }

  /** 创建新任务成功后直接打开它, 并切换到待审核队列. */
  async function handleCreate(input: CreateTaskInput) {
    const created = await createListingTask(input);
    setFilter("needs_review");
    setQueueControls(EMPTY_QUEUE_CONTROLS);
    setActiveSavedViewId(null);
    setSelectedForExport(new Set());
    setQueuePage(0);
    setSelectedId(created.id);
    applyUpdatedDetail(created);
    setComment("");
    setActionError(null);
    setNotice(`任务 ${created.sku} 已生成并保存，请核对原文依据和英文草稿。`);
    setNewTaskOpen(false);
    setRefreshKey((value) => value + 1);
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            SF
          </div>
          <div>
            <h1>SellerFlow AI</h1>
            <p>跨境电商运营审核工作台</p>
          </div>
        </div>
        <nav className="primary-nav" aria-label="主导航">
          <button type="button" className={view === "overview" ? "active" : ""} onClick={() => setView("overview")}>运营总览</button>
          <button type="button" className={view === "review" ? "active" : ""} onClick={() => setView("review")}>审核工作台</button>
          <button type="button" className={view === "review_insights" ? "active" : ""} onClick={() => setView("review_insights")}>审核洞察</button>
          <button type="button" className={view === "executions" ? "active" : ""} onClick={() => setView("executions")}>平台执行中心 <span>PLATFORM</span></button>
          <button type="button" className={view === "inventory" ? "active" : ""} onClick={() => setView("inventory")}>库存中心</button>
          <button type="button" className={view === "audit" ? "active" : ""} onClick={() => setView("audit")}>审计中心</button>
          <button type="button" className={view === "feedback" ? "active" : ""} onClick={() => setView("feedback")}>规则反馈</button>
          <button type="button" className={view === "rules" ? "active" : ""} onClick={() => setView("rules")}>规则配置</button>
          {session.user.role === "admin" ? <button type="button" className={view === "accounts" ? "active" : ""} onClick={() => setView("accounts")}>账号管理</button> : null}
        </nav>
        <div className="topbar-meta">
          <span className="market-chip">Amazon US · 英文草稿</span>
          <span className="environment-chip">
            <i aria-hidden="true" /> {session.user.display_name} · {session.user.role}
          </span>
          <button className="account-sessions-button" type="button" onClick={() => setActiveSessionsOpen(true)}>登录会话</button>
          <button className="account-password-button" type="button" onClick={() => setChangePasswordOpen(true)}>修改密码</button>
          <button className="logout-button" type="button" onClick={onLogout}>退出登录</button>
        </div>
      </header>

      {view === "review" && notice ? (
        <div className="toast" role="status">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} aria-label="关闭提示">
            ✕
          </button>
        </div>
      ) : null}

      {view === "overview" ? <OverviewPage onOpenReview={(nextFilter) => { setFilter(nextFilter); setQueuePage(0); setView("review"); }} onOpenTask={(taskId) => { setFilter("all"); setQueueControls(EMPTY_QUEUE_CONTROLS); setActiveSavedViewId(null); setQueuePage(0); setSelectedId(taskId); setView("review"); }} onOpenExecutions={() => setView("executions")} onOpenInventory={() => setView("inventory")} onOpenAudit={() => setView("audit")} /> : view === "review_insights" ? <ReviewInsightsCenter session={session} /> : view === "accounts" && session.user.role === "admin" ? <AccountManagement currentUserId={session.user.id} /> : view === "rules" ? <RuleConfiguration operator={operator} /> : view === "audit" ? <AuditCenter onOpenDomain={(domain) => setView(domain === "execution" ? "executions" : domain === "rules" ? "rules" : domain === "auth" ? (session.user.role === "admin" ? "accounts" : "audit") : domain)} /> : view === "feedback" ? <RuleFeedbackCenter canTriage={session.user.role === "admin"} onOpenTask={(taskId) => { setFilter("all"); setQueueControls(EMPTY_QUEUE_CONTROLS); setActiveSavedViewId(null); setQueuePage(0); setSelectedId(taskId); setView("review"); }} /> : view === "inventory" ? <InventoryCenter onOpenExecutions={() => setView("executions")} /> : view === "review" ? <div className="app-body">
        <QueueSidebar
          filter={filter}
          tasks={tasks}
          selectedId={selectedId}
          loading={listLoading}
          error={listError}
          total={queueTotal}
          page={queuePage}
          pageSize={QUEUE_PAGE_SIZE}
          controls={queueControls}
          currentUserId={session.user.id}
          selectedForExport={selectedForExport}
          exporting={queueExporting}
          exportError={queueExportError}
          savedViews={savedViewsState.views}
          activeSavedViewId={activeSavedViewId}
          savedViewsWarning={savedViewsState.warning}
          onFilterChange={changeFilter}
          onControlsChange={changeQueueControls}
          onPageChange={changeQueuePage}
          onSelect={selectTask}
          onRefresh={refreshAll}
          onNewTask={openNewTask}
          onBatchImport={() => setBatchTaskOpen(true)}
          onToggleExport={toggleExportSelection}
          onSelectPageForExport={selectPageForExport}
          onBatchExport={(format) => void handleBatchExport(format)}
          onSaveView={saveCurrentView}
          onApplyView={applySavedView}
          onRenameView={renameSavedView}
          onDeleteView={deleteSavedView}
        />

        <main className="main-content">
          {detailLoading ? (
            <div className="center-state" role="status">
              <span className="spinner large" aria-hidden="true" />
              <strong>正在读取审核任务…</strong>
              <span>加载原文依据、当前草稿和操作历史</span>
            </div>
          ) : null}

          {!detailLoading && detailError ? (
            <div className="center-state error-state" role="alert">
              <strong>任务详情加载失败</strong>
              <span>{detailError}</span>
              <button className="secondary-button" type="button" onClick={refreshAll}>
                重新加载
              </button>
            </div>
          ) : null}

          {!detailLoading && !detailError && detail && draft ? (
            <ReviewWorkspace
              detail={detail}
              draft={draft}
              searchTermsText={searchTermsText}
              operator={operator}
              currentUser={session.user}
              comment={comment}
              busy={busy}
              dirty={dirty}
              actionError={actionError}
              onDraftChange={changeDraft}
              onSearchTermsTextChange={setSearchTermsText}
              onOperatorChange={() => undefined}
              onCommentChange={setComment}
              onSave={() => void handleSave()}
              onApprove={() => void handleReview("approve")}
              onReturn={() => void handleReview("return")}
              onReopen={() => void handleReopen()}
              onExport={(format) => void handleExport(format)}
              onRestoreVersion={handleRestoreVersion}
              onAssign={handleAssign}
              onUpdatePlan={handleUpdatePlan}
              onAddComment={handleAddComment}
              onResolveComment={handleResolveComment}
              onCreateRevision={handleCreateRevision}
              onCreateSourceRevision={handleCreateSourceRevision}
              onOpenTask={handleOpenRelatedTask}
              onResolveIssue={(issueId, decision, reason) => void handleResolveIssue(issueId, decision, reason)}
              onClassifyIssue={handleClassifyIssue}
              onReportMissedIssue={handleReportMissedIssue}
            />
          ) : null}

          {!detailLoading && !detailError && (!detail || !draft) ? (
            <div className="center-state empty-state">
              <div className="empty-illustration" aria-hidden="true">
                ✓
              </div>
              <strong>{filter === "needs_review" ? "待审核任务已全部处理" : "请选择一条审核任务"}</strong>
              <span>
                从左侧队列选择任务查看原文依据和英文草稿，或者新建一条商品上架审核任务。
              </span>
              <button className="primary-button" type="button" onClick={openNewTask}>
                ＋ 新建审核任务
              </button>
            </div>
          ) : null}
        </main>
      </div> : <main className="execution-page"><ExecutionCenter operator={operator} onOperatorChange={() => undefined} /></main>}

      {newTaskOpen ? <NewTaskDialog onClose={() => setNewTaskOpen(false)} onCreate={handleCreate} /> : null}
      {batchTaskOpen ? <BatchTaskDialog onClose={() => setBatchTaskOpen(false)} onComplete={(result: BatchImportResponse) => { setNotice(`批量导入完成：成功 ${result.created_count} 条，失败 ${result.failed_count} 条。`); setFilter("needs_review"); setQueuePage(0); setRefreshKey((value) => value + 1); }} /> : null}
      {changePasswordOpen ? <ChangePasswordDialog onClose={() => setChangePasswordOpen(false)} onChanged={onCredentialsChanged} /> : null}
      {activeSessionsOpen ? <ActiveSessionsDialog onClose={() => setActiveSessionsOpen(false)} /> : null}
    </div>
  );
}
