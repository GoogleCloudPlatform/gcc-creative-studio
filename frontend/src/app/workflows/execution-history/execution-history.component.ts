/**
 * Copyright 2026 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

import {
  Component,
  DestroyRef,
  OnDestroy,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {ActivatedRoute, ParamMap, Router} from '@angular/router';
import {
  combineLatest,
  distinctUntilChanged,
  exhaustMap,
  skip,
  Subscription,
  timer,
} from 'rxjs';
import {AuthService} from '../../common/services/auth.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../../utils/handleMessageSnackbar';
import {RunWorkflowModalComponent} from '../workflow-editor/run-workflow-modal/run-workflow-modal.component';
import {
  isNonTerminalRunStatus,
  NodeTypes,
  QUEUE_REASON_LABELS,
  QueueReason,
  RunListFilter,
  WorkflowBatchSummary,
  WorkflowModel,
  WorkflowRunStatus,
  WorkflowRunStatusEnum,
  WorkflowRunSummary,
  WorkflowStep,
} from '../workflow.models';
import {WorkflowService} from '../workflow.service';
import {BatchExecutionModalComponent} from './batch-execution-modal/batch-execution-modal.component';
import {ExecutionDetailsModalComponent} from './execution-details-modal/execution-details-modal.component';
import {WorkflowExecutionPollingService} from './workflow-execution-polling.service';

export interface ExecutionRunRowViewModel {
  id: string;
  status: WorkflowRunStatus;
  statusLabel: string;
  queuePositionLabel: string | null;
  queueReasonLabel: string | null;
  attemptCount: number;
  startedAt: string | null;
  durationSeconds: number | null;
  lastErrorCategory: string | null;
  lastErrorDetail: string | null;
  canResume: boolean;
  canCancel: boolean;
  snapshotQueryParams: Record<string, string>;
  raw: WorkflowRunSummary;
}

const RUN_STATUS_LABELS: Record<string, string> = {
  [WorkflowRunStatusEnum.QUEUED]: 'Queued',
  [WorkflowRunStatusEnum.RUNNING]: 'Running',
  [WorkflowRunStatusEnum.STEP_FAILED]: 'Retrying Step',
  [WorkflowRunStatusEnum.NEEDS_ATTENTION]: 'Needs Attention',
  [WorkflowRunStatusEnum.COMPLETED]: 'Completed',
  [WorkflowRunStatusEnum.CANCELED]: 'Canceled',
};

/** Run list views: runs not launched from a batch, or batches. */
export type ExecutionViewMode = 'single' | 'batches';

export interface BatchStatusCountViewModel {
  status: string;
  label: string;
  count: number;
}

export interface BatchRowViewModel {
  batchId: string;
  runCount: number;
  submittedAt: string;
  isActive: boolean;
  statusCounts: BatchStatusCountViewModel[];
}

const BATCH_STATUS_ORDER: string[] = [
  WorkflowRunStatusEnum.RUNNING,
  WorkflowRunStatusEnum.STEP_FAILED,
  WorkflowRunStatusEnum.QUEUED,
  WorkflowRunStatusEnum.NEEDS_ATTENTION,
  WorkflowRunStatusEnum.COMPLETED,
  WorkflowRunStatusEnum.CANCELED,
];

const BATCH_POLLING_INTERVAL_MS = 3000;

export function toBatchRowViewModel(
  batch: WorkflowBatchSummary,
): BatchRowViewModel {
  const counts = batch.statusCounts ?? {};
  const known = BATCH_STATUS_ORDER.filter(s => (counts[s] ?? 0) > 0);
  const unknown = Object.keys(counts).filter(
    s => !BATCH_STATUS_ORDER.includes(s) && counts[s] > 0,
  );
  return {
    batchId: batch.batchId,
    runCount: batch.runCount,
    submittedAt: batch.submittedAt,
    isActive: Object.keys(counts).some(
      s => counts[s] > 0 && isNonTerminalRunStatus(s),
    ),
    statusCounts: [...known, ...unknown].map(status => ({
      status,
      label: RUN_STATUS_LABELS[status] ?? status,
      count: counts[status],
    })),
  };
}

@Component({
  selector: 'app-execution-history',
  templateUrl: './execution-history.component.html',
  styleUrls: ['./execution-history.component.scss'],
})
export class ExecutionHistoryComponent implements OnInit, OnDestroy {
  private readonly pageSize = 20;
  private pollingSubscription: Subscription | null = null;
  private batchPollingSubscription: Subscription | null = null;
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  /** Bumped on every view/workspace reload; older responses are dropped. */
  private loadGeneration = 0;

  readonly workflowId = signal<string | null>(null);
  readonly workflow = signal<WorkflowModel | null>(null);
  readonly runs = signal<WorkflowRunSummary[]>([]);
  /** Alias for `runs` to keep backwards compatibility with existing specs/callers. */
  readonly executions = this.runs;
  readonly isLoading = signal<boolean>(false);
  readonly nextPageToken = signal<string | null>(null);
  readonly currentOffset = signal<number>(0);
  readonly selectedStatus = signal<string>('ALL');
  readonly canRunBatch = signal<boolean>(false);
  /** Workspace the listed runs belong to; runs are not fetched while null. */
  private readonly activeWorkspaceId = signal<number | null>(null);

  /** View + selected batch mirror the `view` / `batch` URL query params. */
  readonly viewMode = signal<ExecutionViewMode>('single');
  readonly selectedBatchId = signal<string | null>(null);
  readonly selectedBatch = signal<WorkflowBatchSummary | null>(null);
  readonly batches = signal<WorkflowBatchSummary[]>([]);
  readonly batchesTotal = signal<number>(0);
  readonly isLoadingBatches = signal<boolean>(false);

  /** True on the Batches view before a batch is opened. */
  readonly showingBatchList = computed<boolean>(
    () => this.viewMode() === 'batches' && this.selectedBatchId() === null,
  );

  readonly batchRows = computed<BatchRowViewModel[]>(() =>
    this.batches().map(toBatchRowViewModel),
  );

  readonly selectedBatchRow = computed<BatchRowViewModel | null>(() => {
    const batch = this.selectedBatch();
    return batch ? toBatchRowViewModel(batch) : null;
  });

  readonly hasMoreBatches = computed<boolean>(
    () => this.batches().length < this.batchesTotal(),
  );

  /** Server filter for the run list currently on screen. */
  readonly runFilter = computed<RunListFilter>(() => {
    const batchId = this.selectedBatchId();
    if (batchId) return {batchId};
    return this.viewMode() === 'single' ? {mode: 'single'} : {};
  });

  readonly returnUrl = computed<string>(() => {
    const id = this.workflowId();
    return id ? `/workflows/${id}/executions` : '/workflows';
  });

  readonly editorQueryParams = computed<Record<string, string>>(() => ({
    returnUrl: this.returnUrl(),
  }));

  readonly runRows = computed<ExecutionRunRowViewModel[]>(() => {
    const retUrl = this.returnUrl();
    return this.runs().map(run => this.toRunRowViewModel(run, retUrl));
  });

  displayedColumns: string[] = [
    'status',
    'id',
    'startTime',
    'duration',
    'actions',
  ];

  constructor(
    private route: ActivatedRoute,
    private workflowService: WorkflowService,
    private pollingService: WorkflowExecutionPollingService,
    private dialog: MatDialog,
    private snackBar: MatSnackBar,
    public authService: AuthService,
  ) {
    this.canRunBatch.set(
      Boolean(
        this.authService?.isUserAdmin?.() ||
          this.authService?.isUserWorkflows?.(),
      ),
    );
    const workspaceState = inject(WorkspaceStateService);
    this.activeWorkspaceId.set(workspaceState.getActiveWorkspaceId());
    // Skip the current value: the initial load is driven by the route params.
    workspaceState.activeWorkspaceId$
      .pipe(distinctUntilChanged(), skip(1), takeUntilDestroyed())
      .subscribe(workspaceId => {
        this.activeWorkspaceId.set(workspaceId);
        this.reloadForWorkspaceChange();
      });
  }

  /** Drops runs and paging from the previous workspace and reloads. */
  private reloadForWorkspaceChange(): void {
    this.stopPolling();
    this.stopBatchPolling();
    this.runs.set([]);
    this.currentOffset.set(0);
    this.nextPageToken.set(null);
    this.isLoading.set(false);
    this.batches.set([]);
    this.batchesTotal.set(0);
    this.isLoadingBatches.set(false);
    if (this.selectedBatchId()) {
      // The open batch belongs to the previous workspace.
      this.backToBatches(true);
      return;
    }
    this.reloadCurrentView();
  }

  ngOnInit(): void {
    combineLatest([this.route.paramMap, this.route.queryParamMap])
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(([params, query]) => {
        const id = params.get('id');
        const idChanged = id !== this.workflowId();
        const viewChanged = this.applyViewFromQuery(query);
        if (idChanged) {
          this.workflowId.set(id);
          this.batches.set([]);
          this.batchesTotal.set(0);
          if (id) this.loadWorkflow();
        }
        if (id && (idChanged || viewChanged)) {
          this.reloadCurrentView();
        }
      });
  }

  /** Copies `view` / `batch` query params into signals; true if changed. */
  private applyViewFromQuery(query: ParamMap): boolean {
    const batchId = query.get('batch') || null;
    const mode: ExecutionViewMode =
      query.get('view') === 'batches' || batchId ? 'batches' : 'single';
    const changed =
      mode !== this.viewMode() || batchId !== this.selectedBatchId();
    if (batchId !== this.selectedBatchId()) {
      this.selectedBatch.set(
        batchId
          ? (this.batches().find(b => b.batchId === batchId) ?? null)
          : null,
      );
    }
    this.viewMode.set(mode);
    this.selectedBatchId.set(batchId);
    return changed;
  }

  /** Loads whatever the current view shows (batch list or run list). */
  private reloadCurrentView(): void {
    this.stopPolling();
    this.stopBatchPolling();
    this.loadGeneration++;
    // Any in-flight load belongs to the previous view and is ignored.
    this.isLoading.set(false);
    this.isLoadingBatches.set(false);
    if (this.showingBatchList()) {
      // Refresh the rows already shown so Back keeps the user's place.
      this.loadBatches(true, Math.max(this.pageSize, this.batches().length));
      return;
    }
    this.runs.set([]);
    this.currentOffset.set(0);
    this.nextPageToken.set(null);
    if (this.selectedBatchId()) this.loadSelectedBatch();
    this.loadRuns(true);
  }

  setViewMode(mode: ExecutionViewMode): void {
    if (mode === this.viewMode() && !this.selectedBatchId()) return;
    this.navigateView({
      view: mode === 'batches' ? 'batches' : null,
      batch: null,
    });
  }

  openBatch(batchId: string): void {
    this.navigateView({view: 'batches', batch: batchId});
  }

  backToBatches(replaceUrl = false): void {
    this.navigateView({view: 'batches', batch: null}, replaceUrl);
  }

  /** User actions push history; automatic redirects replace it. */
  private navigateView(
    queryParams: {
      view: string | null;
      batch: string | null;
    },
    replaceUrl = false,
  ): void {
    this.router
      .navigate([], {
        relativeTo: this.route,
        queryParams,
        queryParamsHandling: 'merge',
        replaceUrl,
      })
      .catch(err => console.error('Failed to change execution view', err));
  }

  loadBatches(reset = false, limit = this.pageSize): void {
    const id = this.workflowId();
    const workspaceId = this.activeWorkspaceId();
    if (!id || workspaceId === null || this.isLoadingBatches()) return;

    this.isLoadingBatches.set(true);
    const offset = reset ? 0 : this.batches().length;
    const generation = this.loadGeneration;
    this.workflowService.getBatches(id, workspaceId, limit, offset).subscribe({
      next: response => {
        if (!this.isCurrentBatchList(id, workspaceId, generation)) return;
        this.isLoadingBatches.set(false);
        const incoming = response?.data ?? [];
        this.batches.set(reset ? incoming : [...this.batches(), ...incoming]);
        this.batchesTotal.set(response?.count ?? incoming.length);
        this.checkAndStartBatchPolling();
      },
      error: err => {
        console.error('Failed to load workflow batches', err);
        if (!this.isCurrentBatchList(id, workspaceId, generation)) return;
        this.isLoadingBatches.set(false);
        handleErrorSnackbar(this.snackBar, err, 'Load batches');
      },
    });
  }

  loadMoreBatches(): void {
    if (this.hasMoreBatches()) this.loadBatches(false);
  }

  private isCurrentBatchList(
    id: string,
    workspaceId: number,
    generation = this.loadGeneration,
  ): boolean {
    return (
      generation === this.loadGeneration &&
      this.showingBatchList() &&
      id === this.workflowId() &&
      workspaceId === this.activeWorkspaceId()
    );
  }

  /** Header info for the opened batch; leaves the batch if it is not visible. */
  private loadSelectedBatch(): void {
    const id = this.workflowId();
    const batchId = this.selectedBatchId();
    const workspaceId = this.activeWorkspaceId();
    if (!id || !batchId || workspaceId === null) return;
    this.workflowService.getBatch(id, batchId, workspaceId).subscribe({
      next: batch => {
        if (batchId === this.selectedBatchId()) this.selectedBatch.set(batch);
      },
      error: err => {
        if (batchId !== this.selectedBatchId()) return;
        console.error('Failed to load batch', err);
        handleErrorSnackbar(this.snackBar, err, 'Load batch');
        if (err?.status === 404) this.backToBatches(true);
      },
    });
  }

  private checkAndStartBatchPolling(): void {
    const hasActive = this.batchRows().some(row => row.isActive);
    if (!hasActive) {
      this.stopBatchPolling();
      return;
    }
    if (this.batchPollingSubscription) return;
    const id = this.workflowId();
    const workspaceId = this.activeWorkspaceId();
    if (!id || workspaceId === null) return;
    this.batchPollingSubscription = timer(
      BATCH_POLLING_INTERVAL_MS,
      BATCH_POLLING_INTERVAL_MS,
    )
      .pipe(
        exhaustMap(() =>
          this.workflowService.getBatches(
            id,
            workspaceId,
            Math.max(this.pageSize, this.batches().length),
            0,
          ),
        ),
      )
      .subscribe({
        next: response => {
          if (!this.isCurrentBatchList(id, workspaceId)) {
            this.stopBatchPolling();
            return;
          }
          this.batches.set(response?.data ?? []);
          this.batchesTotal.set(response?.count ?? 0);
          if (!this.batchRows().some(row => row.isActive)) {
            this.stopBatchPolling();
          }
        },
        error: err => {
          console.error('Batch polling error', err);
          this.batchPollingSubscription = null;
        },
      });
  }

  private stopBatchPolling(): void {
    this.batchPollingSubscription?.unsubscribe();
    this.batchPollingSubscription = null;
  }

  ngOnDestroy(): void {
    this.stopPolling();
    this.stopBatchPolling();
  }

  loadWorkflow(): void {
    const id = this.workflowId();
    if (!id) return;
    this.workflowService.getWorkflowById(id).subscribe({
      next: workflow => {
        this.workflow.set(workflow as WorkflowModel);
      },
      error: err => {
        console.error('Failed to load workflow details', err);
        handleErrorSnackbar(this.snackBar, err, 'Load workflow details');
      },
    });
  }

  loadRuns(reset = false): void {
    const id = this.workflowId();
    const workspaceId = this.activeWorkspaceId();
    if (
      !id ||
      workspaceId === null ||
      this.isLoading() ||
      this.showingBatchList()
    ) {
      return;
    }

    this.isLoading.set(true);
    const offset = reset ? 0 : this.currentOffset();
    const filter = this.runFilter();
    const status = this.selectedStatus();
    const generation = this.loadGeneration;

    this.workflowService
      .getRuns(id, workspaceId, this.pageSize, offset, status, filter)
      .subscribe({
        next: response => {
          // A workspace switch, view change or new filter superseded it.
          if (!this.isCurrentRunLoad(workspaceId, generation, status, filter)) {
            return;
          }
          const incomingRuns = response?.data ?? response?.runs ?? [];
          if (reset) {
            this.runs.set(incomingRuns);
          } else {
            this.runs.set([...this.runs(), ...incomingRuns]);
          }
          const nextOffset = offset + incomingRuns.length;
          this.currentOffset.set(nextOffset);
          const totalCount = response?.count ?? null;
          const explicitToken =
            response?.next_page_token ??
            response?.nextPageToken ??
            response?.nextPageCursor ??
            null;
          const hasMoreByCount =
            totalCount !== null &&
            nextOffset < totalCount &&
            incomingRuns.length > 0;
          this.nextPageToken.set(
            explicitToken ?? (hasMoreByCount ? String(nextOffset) : null),
          );
          this.isLoading.set(false);

          this.checkAndStartPolling(this.runs());
        },
        error: err => {
          console.error('Failed to load workflow runs', err);
          if (!this.isCurrentRunLoad(workspaceId, generation, status, filter)) {
            return;
          }
          this.isLoading.set(false);
        },
      });
  }

  /** Alias for `loadRuns` for backwards compatibility. */
  loadExecutions(reset = false): void {
    this.loadRuns(reset);
  }

  private isCurrentRunLoad(
    workspaceId: number,
    generation: number,
    status: string,
    filter: RunListFilter,
  ): boolean {
    return (
      generation === this.loadGeneration &&
      workspaceId === this.activeWorkspaceId() &&
      status === this.selectedStatus() &&
      this.isSameFilter(filter, this.runFilter())
    );
  }

  private isSameFilter(a: RunListFilter, b: RunListFilter): boolean {
    return (
      (a.mode ?? null) === (b.mode ?? null) &&
      (a.batchId ?? null) === (b.batchId ?? null)
    );
  }

  /** Refresh button: reloads whichever list is on screen. */
  refresh(): void {
    this.reloadCurrentView();
  }

  loadMore(): void {
    if (this.nextPageToken()) {
      this.loadRuns(false);
    }
  }

  onStatusChange(newStatus?: string): void {
    if (newStatus !== undefined) {
      this.selectedStatus.set(newStatus);
    }
    // Drops any in-flight page of the previous status and restarts polling.
    this.reloadCurrentView();
  }

  openDetails(runId: string, openResumeForm = false): void {
    const id = this.workflowId();
    if (!id) return;

    const dialogRef = this.dialog.open(ExecutionDetailsModalComponent, {
      width: '840px',
      maxWidth: '92vw',
      maxHeight: '90vh',
      data: {
        workflowId: id,
        runId,
        executionId: runId,
        openResumeForm,
      },
      panelClass: 'execution-details-modal',
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result?.updated) {
        this.loadRuns(true);
      }
    });
  }

  resumeRun(runId: string, event?: Event): void {
    event?.stopPropagation();
    const id = this.workflowId();
    if (!id) return;

    this.workflowService.resumeRun(id, runId).subscribe({
      next: () => {
        handleSuccessSnackbar(this.snackBar, 'Workflow run resumed!');
        this.loadRuns(true);
      },
      error: err => {
        if (err?.status === 422) {
          this.openDetails(runId, true);
          return;
        }
        handleErrorSnackbar(this.snackBar, err, 'Resume workflow run');
      },
    });
  }

  cancelRun(runId: string, event?: Event): void {
    event?.stopPropagation();
    const id = this.workflowId();
    if (!id) return;

    this.workflowService.cancelRun(id, runId).subscribe({
      next: () => {
        handleSuccessSnackbar(this.snackBar, 'Workflow run canceled.');
        this.loadRuns(true);
      },
      error: err => {
        handleErrorSnackbar(this.snackBar, err, 'Cancel workflow run');
      },
    });
  }

  openBatchExecution(): void {
    const id = this.workflowId();
    if (!id) return;

    const currentWorkflow = this.workflow();
    if (!currentWorkflow) {
      this.workflowService.getWorkflowById(id).subscribe({
        next: wf => {
          const workflowModel = wf as WorkflowModel;
          this.workflow.set(workflowModel);
          this.openBatchDialog(workflowModel);
        },
        error: err => {
          handleErrorSnackbar(this.snackBar, err, 'Load workflow');
        },
      });
    } else {
      this.openBatchDialog(currentWorkflow);
    }
  }

  private openBatchDialog(workflow: WorkflowModel): void {
    const dialogRef = this.dialog.open(BatchExecutionModalComponent, {
      width: '900px',
      maxWidth: '95vw',
      maxHeight: '90vh',
      data: {
        workflow,
      },
      panelClass: 'batch-execution-modal',
    });

    dialogRef.afterClosed().subscribe(() => {
      this.reloadCurrentView();
    });
  }

  runWorkflow(): void {
    const id = this.workflowId();
    if (!id || this.isLoading()) return;

    const currentWorkflow = this.workflow();
    if (currentWorkflow) {
      this.openRunDialog(currentWorkflow);
    } else {
      this.isLoading.set(true);
      this.workflowService.getWorkflowById(id).subscribe({
        next: workflow => {
          const workflowModel = workflow as WorkflowModel;
          this.isLoading.set(false);
          this.workflow.set(workflowModel);
          this.openRunDialog(workflowModel);
        },
        error: err => {
          this.isLoading.set(false);
          handleErrorSnackbar(this.snackBar, err, 'Load workflow');
        },
      });
    }
  }

  private openRunDialog(workflow: WorkflowModel): void {
    const id = this.workflowId();
    if (!id) return;

    const userInputStep = workflow.steps?.find(
      (s: WorkflowStep) => s.type === NodeTypes.USER_INPUT,
    );

    const dialogRef = this.dialog.open(RunWorkflowModalComponent, {
      width: '600px',
      data: {userInputStep},
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        this.isLoading.set(true);
        this.workflowService.executeWorkflow(id, result).subscribe({
          next: res => {
            this.isLoading.set(false);
            const isQueued = res.status === WorkflowRunStatusEnum.QUEUED;
            handleSuccessSnackbar(
              this.snackBar,
              isQueued ? 'Workflow run queued!' : 'Workflow execution started!',
            );
            this.loadRuns(true);
          },
          error: err => {
            this.isLoading.set(false);
            handleErrorSnackbar(this.snackBar, err, 'Workflow execution');
          },
        });
      }
    });
  }

  private startPolling(): void {
    const id = this.workflowId();
    const workspaceId = this.activeWorkspaceId();
    if (
      (this.pollingSubscription && !this.pollingSubscription.closed) ||
      !id ||
      workspaceId === null
    ) {
      return;
    }

    const sub = new Subscription();
    this.pollingSubscription = sub;
    sub.add(
      this.pollingService
        .pollRuns(
          id,
          workspaceId,
          this.pageSize,
          this.selectedStatus(),
          this.runFilter(),
        )
        .subscribe({
          next: updatedRuns => this.handlePollingUpdate(updatedRuns),
          error: err => console.error('Polling error', err),
          complete: () => {
            this.pollingSubscription = null;
          },
        }),
    );
  }

  private stopPolling(): void {
    if (this.pollingSubscription) {
      this.pollingSubscription.unsubscribe();
      this.pollingSubscription = null;
    }
  }

  private checkAndStartPolling(runs: WorkflowRunSummary[]): void {
    const hasActive = runs.some(r => isNonTerminalRunStatus(r.status));
    if (hasActive) {
      this.startPolling();
    } else {
      this.stopPolling();
    }
  }

  private handlePollingUpdate(updatedRuns: WorkflowRunSummary[]): void {
    if (!updatedRuns || updatedRuns.length === 0) return;

    const existing = this.runs();
    const currentIds = new Set(existing.map(r => r.id));
    const newRuns = updatedRuns.filter(r => !currentIds.has(r.id));

    const merged = existing.map(run => {
      const updated = updatedRuns.find(u => u.id === run.id);
      return updated ? updated : run;
    });

    this.runs.set(newRuns.length > 0 ? [...newRuns, ...merged] : merged);
    const hasActive = updatedRuns.some(r => isNonTerminalRunStatus(r.status));
    if (!hasActive) {
      this.stopPolling();
    }
  }

  private toRunRowViewModel(
    run: WorkflowRunSummary,
    returnUrl: string,
  ): ExecutionRunRowViewModel {
    const status = run.status;
    const statusLabel = RUN_STATUS_LABELS[status] ?? status;

    const queuePosition = run.queue_position ?? run.queuePosition ?? null;
    const queuePositionLabel =
      status === WorkflowRunStatusEnum.QUEUED &&
      queuePosition !== null &&
      queuePosition > 0
        ? `#${queuePosition} in queue`
        : null;

    const queueReason = (run.queue_reason ??
      run.queueReason ??
      null) as QueueReason | null;
    const queueReasonLabel =
      status === WorkflowRunStatusEnum.QUEUED && queueReason
        ? (QUEUE_REASON_LABELS[queueReason] ?? queueReason)
        : null;

    const attemptCount = run.attempt_count ?? run.attemptCount ?? 0;
    const startedAt =
      run.started_at ??
      run.startedAt ??
      run.created_at ??
      run.createdAt ??
      null;

    let durationSeconds: number | null = run.duration ?? null;
    const completedAt = run.completed_at ?? run.completedAt ?? null;
    if (durationSeconds === null && startedAt && completedAt) {
      const startMs = Date.parse(startedAt);
      const endMs = Date.parse(completedAt);
      if (!Number.isNaN(startMs) && !Number.isNaN(endMs) && endMs >= startMs) {
        durationSeconds = Math.round((endMs - startMs) / 1000);
      }
    }

    const lastErrorCategory =
      run.last_error_category ?? run.lastErrorCategory ?? null;
    const lastErrorDetail =
      run.last_error_detail ?? run.lastErrorDetail ?? null;

    const canResume = status === WorkflowRunStatusEnum.NEEDS_ATTENTION;
    const canCancel =
      status === WorkflowRunStatusEnum.QUEUED ||
      status === WorkflowRunStatusEnum.RUNNING ||
      status === WorkflowRunStatusEnum.STEP_FAILED ||
      status === WorkflowRunStatusEnum.NEEDS_ATTENTION;

    return {
      id: run.id,
      status,
      statusLabel,
      queuePositionLabel,
      queueReasonLabel,
      attemptCount,
      startedAt,
      durationSeconds,
      lastErrorCategory,
      lastErrorDetail,
      canResume,
      canCancel,
      snapshotQueryParams: {
        runId: run.id,
        executionId: run.id,
        returnUrl,
      },
      raw: run,
    };
  }
}
