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

import {NO_ERRORS_SCHEMA} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {
  ActivatedRoute,
  convertToParamMap,
  ParamMap,
  Router,
} from '@angular/router';
import {BehaviorSubject, filter, of, throwError} from 'rxjs';
import {AuthService} from '../../common/services/auth.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {
  RunListFilter,
  WorkflowBatchListResponse,
  WorkflowBatchSummary,
  WorkflowRunStatusEnum,
  WorkflowRunSummary,
} from '../workflow.models';
import {WorkflowStatusPipe} from '../workflow-status.pipe';
import {WorkflowService} from '../workflow.service';
import {
  ExecutionHistoryComponent,
  toBatchRowViewModel,
} from './execution-history.component';
import {ExecutionDetailsModalComponent} from './execution-details-modal/execution-details-modal.component';
import {WorkflowExecutionPollingService} from './workflow-execution-polling.service';

const SINGLE: RunListFilter = {mode: 'single'};

describe('ExecutionHistoryComponent', () => {
  let queryParams$: BehaviorSubject<ParamMap>;
  let routerSpy: jasmine.SpyObj<Router>;
  let component: ExecutionHistoryComponent;
  let fixture: ComponentFixture<ExecutionHistoryComponent>;
  let workflowServiceSpy: jasmine.SpyObj<WorkflowService>;
  let pollingServiceSpy: jasmine.SpyObj<WorkflowExecutionPollingService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let snackBarSpy: jasmine.SpyObj<MatSnackBar>;
  let authServiceSpy: jasmine.SpyObj<AuthService>;
  let workspaceState: WorkspaceStateService;

  const mockRuns: WorkflowRunSummary[] = [
    {
      id: 'run-queued-1',
      workflow_id: 'wf-123',
      status: WorkflowRunStatusEnum.QUEUED,
      queue_reason: 'concurrency_capped',
      queue_position: 2,
      attempt_count: 0,
      started_at: '2026-04-19T12:00:00Z',
    },
    {
      id: 'run-attention-1',
      workflow_id: 'wf-123',
      status: WorkflowRunStatusEnum.NEEDS_ATTENTION,
      attempt_count: 3,
      last_error_category: 'SAFETY_BLOCK',
      last_error_detail: 'Blocked by safety filter',
      started_at: '2026-04-19T11:50:00Z',
    },
    {
      id: 'run-completed-1',
      workflow_id: 'wf-123',
      status: WorkflowRunStatusEnum.COMPLETED,
      attempt_count: 1,
      started_at: '2026-04-19T11:00:00Z',
      completed_at: '2026-04-19T11:00:15Z',
    },
  ];

  beforeEach(async () => {
    workflowServiceSpy = jasmine.createSpyObj<WorkflowService>(
      'WorkflowService',
      [
        'getWorkflowById',
        'getRuns',
        'resumeRun',
        'cancelRun',
        'executeWorkflow',
        'getBatches',
        'getBatch',
      ],
    );
    pollingServiceSpy = jasmine.createSpyObj<WorkflowExecutionPollingService>(
      'WorkflowExecutionPollingService',
      ['pollRuns', 'pollExecutions'],
    );
    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
    snackBarSpy = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);
    authServiceSpy = jasmine.createSpyObj<AuthService>('AuthService', [
      'isUserAdmin',
      'isUserWorkflows',
    ]);

    authServiceSpy.isUserAdmin.and.returnValue(true);
    authServiceSpy.isUserWorkflows.and.returnValue(true);

    workflowServiceSpy.getWorkflowById.and.returnValue(
      of({
        id: 'wf-123',
        name: 'Test Workflow',
        description: 'Desc',
        createdAt: '2026-04-19T00:00:00Z',
        updatedAt: '2026-04-19T00:00:00Z',
        userId: '1',
        steps: [],
      }),
    );
    workflowServiceSpy.getRuns.and.returnValue(
      of({runs: mockRuns, next_page_token: null}),
    );
    pollingServiceSpy.pollRuns.and.returnValue(of(mockRuns));

    queryParams$ = new BehaviorSubject<ParamMap>(convertToParamMap({}));
    routerSpy = jasmine.createSpyObj<Router>('Router', ['navigate']);
    // Simulate the router: navigating updates the query params stream.
    routerSpy.navigate.and.callFake((_commands, extras) => {
      const current: Record<string, string> = {};
      for (const key of queryParams$.value.keys) {
        current[key] = queryParams$.value.get(key) as string;
      }
      const next = {...current, ...(extras?.queryParams ?? {})};
      const cleaned: Record<string, string> = {};
      for (const [k, v] of Object.entries(next)) {
        if (v !== null && v !== undefined) cleaned[k] = String(v);
      }
      queryParams$.next(convertToParamMap(cleaned));
      return Promise.resolve(true);
    });

    await TestBed.configureTestingModule({
      declarations: [ExecutionHistoryComponent],
      imports: [WorkflowStatusPipe],
      providers: [
        {
          provide: ActivatedRoute,
          useValue: {
            paramMap: of(convertToParamMap({id: 'wf-123'})),
            queryParamMap: queryParams$,
          },
        },
        {provide: WorkflowService, useValue: workflowServiceSpy},
        {
          provide: WorkflowExecutionPollingService,
          useValue: pollingServiceSpy,
        },
        {provide: MatDialog, useValue: dialogSpy},
        {provide: MatSnackBar, useValue: snackBarSpy},
        {provide: AuthService, useValue: authServiceSpy},
        {provide: Router, useValue: routerSpy},
      ],
      schemas: [NO_ERRORS_SCHEMA],
    }).compileComponents();

    workspaceState = TestBed.inject(WorkspaceStateService);
    workspaceState.setActiveWorkspaceId(7);
    fixture = TestBed.createComponent(ExecutionHistoryComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create and load runs via getRuns', () => {
    expect(component).toBeTruthy();
    expect(workflowServiceSpy.getRuns).toHaveBeenCalledOnceWith(
      'wf-123',
      7,
      20,
      0,
      'ALL',
      SINGLE,
    );
    expect(component.runRows().length).toBe(3);
  });

  it('should poll runs of the active workspace', () => {
    expect(pollingServiceSpy.pollRuns).toHaveBeenCalledWith(
      'wf-123',
      7,
      20,
      'ALL',
      SINGLE,
    );
  });

  it('should clear runs and reload page 1 when the active workspace changes', () => {
    const nextRuns = [mockRuns[2]];
    component.currentOffset.set(40);
    workflowServiceSpy.getRuns.calls.reset();
    workflowServiceSpy.getRuns.and.returnValue(
      of({runs: nextRuns, next_page_token: null}),
    );

    workspaceState.setActiveWorkspaceId(8);

    expect(workflowServiceSpy.getRuns).toHaveBeenCalledOnceWith(
      'wf-123',
      8,
      20,
      0,
      'ALL',
      SINGLE,
    );
    expect(component.runs()).toEqual(nextRuns);
    expect(component.currentOffset()).toBe(1);
  });

  it('should not reload when the same workspace is emitted again', () => {
    workflowServiceSpy.getRuns.calls.reset();

    workspaceState.setActiveWorkspaceId(7);

    expect(workflowServiceSpy.getRuns).not.toHaveBeenCalled();
  });

  it('should not fetch runs while no workspace is active and load once one is', () => {
    workflowServiceSpy.getRuns.calls.reset();

    workspaceState.setActiveWorkspaceId(null);

    expect(workflowServiceSpy.getRuns).not.toHaveBeenCalled();
    expect(component.runs()).toEqual([]);
    expect(component.isLoading()).toBeFalse();

    workspaceState.setActiveWorkspaceId(9);

    expect(workflowServiceSpy.getRuns).toHaveBeenCalledOnceWith(
      'wf-123',
      9,
      20,
      0,
      'ALL',
      SINGLE,
    );
  });

  it('should not fetch runs on init when no workspace is active', () => {
    workspaceState.setActiveWorkspaceId(null);
    workflowServiceSpy.getRuns.calls.reset();

    const nullWorkspaceFixture = TestBed.createComponent(
      ExecutionHistoryComponent,
    );
    nullWorkspaceFixture.detectChanges();

    expect(workflowServiceSpy.getRuns).not.toHaveBeenCalled();
    expect(nullWorkspaceFixture.componentInstance.runs()).toEqual([]);
    expect(nullWorkspaceFixture.componentInstance.isLoading()).toBeFalse();
  });

  it('should compute queue position, queue reason label, attempt count, and action eligibility', () => {
    const rows = component.runRows();
    const queuedRow = rows[0];
    expect(queuedRow.queuePositionLabel).toBe('#2 in queue');
    expect(queuedRow.queueReasonLabel).toBe('Waiting on workflow slot');
    expect(queuedRow.canCancel).toBeTrue();
    expect(queuedRow.canResume).toBeFalse();

    const attentionRow = rows[1];
    expect(attentionRow.attemptCount).toBe(3);
    expect(attentionRow.lastErrorCategory).toBe('SAFETY_BLOCK');
    expect(attentionRow.canResume).toBeTrue();
    expect(attentionRow.canCancel).toBeTrue();

    const completedRow = rows[2];
    expect(completedRow.durationSeconds).toBe(15);
    expect(completedRow.canResume).toBeFalse();
    expect(completedRow.canCancel).toBeFalse();
  });

  it('should filter runs when status changes', () => {
    workflowServiceSpy.getRuns.calls.reset();
    component.onStatusChange(WorkflowRunStatusEnum.NEEDS_ATTENTION);

    expect(component.selectedStatus()).toBe(
      WorkflowRunStatusEnum.NEEDS_ATTENTION,
    );
    expect(workflowServiceSpy.getRuns).toHaveBeenCalledWith(
      'wf-123',
      7,
      20,
      0,
      WorkflowRunStatusEnum.NEEDS_ATTENTION,
      SINGLE,
    );
  });

  it('should call workflowService.resumeRun when resumeRun is invoked', () => {
    workflowServiceSpy.resumeRun.and.returnValue(
      of({
        run_id: 'run-attention-1',
        status: WorkflowRunStatusEnum.RUNNING,
        execution_id: 'exec-new',
        queue_reason: null,
        queue_position: null,
      }),
    );

    const mockEvent = jasmine.createSpyObj<Event>('Event', ['stopPropagation']);
    component.resumeRun('run-attention-1', mockEvent);

    expect(mockEvent.stopPropagation).toHaveBeenCalled();
    expect(workflowServiceSpy.resumeRun).toHaveBeenCalledWith(
      'wf-123',
      'run-attention-1',
    );
  });

  it('should open ExecutionDetailsModalComponent with openResumeForm=true on HTTP 422 from resumeRun', () => {
    workflowServiceSpy.resumeRun.and.returnValue(
      throwError(() => ({
        status: 422,
        error: {missing_inputs: ['prompt']},
      })),
    );
    dialogSpy.open.and.returnValue({
      afterClosed: () => of({updated: true}),
    } as never);

    component.resumeRun('run-attention-1');

    expect(dialogSpy.open).toHaveBeenCalledWith(
      ExecutionDetailsModalComponent,
      jasmine.objectContaining({
        data: {
          workflowId: 'wf-123',
          runId: 'run-attention-1',
          executionId: 'run-attention-1',
          openResumeForm: true,
        },
      }),
    );
  });

  it('should call workflowService.cancelRun when cancelRun is invoked', () => {
    workflowServiceSpy.cancelRun.and.returnValue(
      of({
        run_id: 'run-queued-1',
        status: WorkflowRunStatusEnum.CANCELED,
      }),
    );

    const mockEvent = jasmine.createSpyObj<Event>('Event', ['stopPropagation']);
    component.cancelRun('run-queued-1', mockEvent);

    expect(mockEvent.stopPropagation).toHaveBeenCalled();
    expect(workflowServiceSpy.cancelRun).toHaveBeenCalledWith(
      'wf-123',
      'run-queued-1',
    );
  });

  describe('Single workflows | Batches views', () => {
    const batches: WorkflowBatchSummary[] = [
      {
        batchId: 'batch-a',
        workflowId: 'wf-123',
        submittedAt: '2026-12-01T10:00:00Z',
        runCount: 3,
        statusCounts: {completed: 2, running: 1},
      },
      {
        batchId: 'batch-b',
        workflowId: 'wf-123',
        submittedAt: '2026-11-30T10:00:00Z',
        runCount: 1,
        statusCounts: {completed: 1},
      },
    ];

    beforeEach(() => {
      workflowServiceSpy.getBatches.and.returnValue(
        of({count: 2, data: batches}),
      );
      workflowServiceSpy.getBatch.and.returnValue(of(batches[0]));
    });

    it('defaults to the Single workflows view and hides batch runs', () => {
      expect(component.viewMode()).toBe('single');
      expect(component.runFilter()).toEqual({mode: 'single'});
      expect(workflowServiceSpy.getBatches).not.toHaveBeenCalled();
    });

    it('switching to Batches updates the URL and lists batches only', () => {
      workflowServiceSpy.getRuns.calls.reset();
      pollingServiceSpy.pollRuns.calls.reset();

      component.setViewMode('batches');

      expect(routerSpy.navigate).toHaveBeenCalledWith(
        [],
        jasmine.objectContaining({
          queryParams: {view: 'batches', batch: null},
          queryParamsHandling: 'merge',
        }),
      );
      expect(component.showingBatchList()).toBeTrue();
      expect(workflowServiceSpy.getBatches).toHaveBeenCalledOnceWith(
        'wf-123',
        7,
        20,
        0,
      );
      expect(workflowServiceSpy.getRuns).not.toHaveBeenCalled();
      expect(component.batchRows().map(r => r.batchId)).toEqual([
        'batch-a',
        'batch-b',
      ]);
      expect(component.hasMoreBatches()).toBeFalse();
    });

    it('opening a batch shows its runs with the same filters and a header', () => {
      component.setViewMode('batches');
      workflowServiceSpy.getRuns.calls.reset();
      pollingServiceSpy.pollRuns.calls.reset();

      component.openBatch('batch-a');

      expect(queryParams$.value.get('batch')).toBe('batch-a');
      expect(component.showingBatchList()).toBeFalse();
      expect(component.selectedBatchRow()?.runCount).toBe(3);
      expect(workflowServiceSpy.getBatch).toHaveBeenCalledWith(
        'wf-123',
        'batch-a',
        7,
      );
      expect(workflowServiceSpy.getRuns).toHaveBeenCalledWith(
        'wf-123',
        7,
        20,
        0,
        'ALL',
        {batchId: 'batch-a'},
      );
      // Polling stays scoped to the opened batch.
      expect(pollingServiceSpy.pollRuns).toHaveBeenCalledWith(
        'wf-123',
        7,
        20,
        'ALL',
        {batchId: 'batch-a'},
      );

      component.onStatusChange(WorkflowRunStatusEnum.COMPLETED);
      expect(workflowServiceSpy.getRuns).toHaveBeenCalledWith(
        'wf-123',
        7,
        20,
        0,
        WorkflowRunStatusEnum.COMPLETED,
        {batchId: 'batch-a'},
      );
    });

    it('back to batches refreshes the rows already loaded', () => {
      component.setViewMode('batches');
      component.openBatch('batch-a');
      workflowServiceSpy.getBatches.calls.reset();

      component.backToBatches();

      expect(queryParams$.value.get('batch')).toBeNull();
      expect(component.showingBatchList()).toBeTrue();
      expect(workflowServiceSpy.getBatches).toHaveBeenCalledOnceWith(
        'wf-123',
        7,
        20,
        0,
      );
    });

    it('restores a deep-linked batch from the URL', () => {
      workflowServiceSpy.getRuns.calls.reset();

      queryParams$.next(convertToParamMap({batch: 'batch-b'}));

      expect(component.viewMode()).toBe('batches');
      expect(component.selectedBatchId()).toBe('batch-b');
      expect(workflowServiceSpy.getRuns).toHaveBeenCalledWith(
        'wf-123',
        7,
        20,
        0,
        'ALL',
        {batchId: 'batch-b'},
      );
    });

    it('leaves a batch that is not visible (404)', () => {
      workflowServiceSpy.getBatch.and.returnValue(
        throwError(() => ({status: 404})),
      );

      queryParams$.next(convertToParamMap({view: 'batches', batch: 'gone'}));

      expect(queryParams$.value.get('batch')).toBeNull();
      expect(component.showingBatchList()).toBeTrue();
      // Automatic redirect replaces history so browser Back is not stuck.
      expect(routerSpy.navigate).toHaveBeenCalledWith(
        [],
        jasmine.objectContaining({replaceUrl: true}),
      );
    });

    it('drops a stale load-more page after the view was reloaded', () => {
      const pending = new BehaviorSubject<WorkflowBatchListResponse | null>(
        null,
      );
      workflowServiceSpy.getBatches.and.returnValue(
        of({count: 3, data: batches}),
      );
      component.setViewMode('batches');
      // Start a load-more that never resolves until we say so.
      workflowServiceSpy.getBatches.and.returnValue(
        pending.pipe(filter(Boolean)) as never,
      );
      component.loadMoreBatches();
      component.openBatch('batch-a');
      workflowServiceSpy.getBatches.and.returnValue(
        of({count: 3, data: batches}),
      );
      component.backToBatches();

      pending.next({count: 3, data: [{...batches[0], batchId: 'stale'}]});

      expect(component.batches().map(b => b.batchId)).toEqual([
        'batch-a',
        'batch-b',
      ]);
    });

    it('ignores a run page that arrives after the status changed', () => {
      const pending = new BehaviorSubject<unknown>(null);
      workflowServiceSpy.getRuns.and.returnValue(
        pending.pipe(filter(Boolean)) as never,
      );
      component.onStatusChange(WorkflowRunStatusEnum.QUEUED);
      workflowServiceSpy.getRuns.and.returnValue(
        of({runs: [mockRuns[2]], next_page_token: null}),
      );
      component.onStatusChange(WorkflowRunStatusEnum.COMPLETED);

      pending.next({runs: mockRuns, next_page_token: null});

      expect(component.runs()).toEqual([mockRuns[2]]);
      expect(component.isLoading()).toBeFalse();
    });

    it('returns to the batch list when the workspace changes inside a batch', () => {
      component.openBatch('batch-a');

      workspaceState.setActiveWorkspaceId(8);

      expect(component.selectedBatchId()).toBeNull();
      expect(workflowServiceSpy.getBatches).toHaveBeenCalledWith(
        'wf-123',
        8,
        20,
        0,
      );
    });

    it('load more appends the next page of batches', () => {
      workflowServiceSpy.getBatches.and.returnValue(
        of({count: 3, data: batches}),
      );
      component.setViewMode('batches');
      expect(component.hasMoreBatches()).toBeTrue();

      workflowServiceSpy.getBatches.and.returnValue(
        of({count: 3, data: [{...batches[1], batchId: 'batch-c'}]}),
      );
      component.loadMoreBatches();

      expect(workflowServiceSpy.getBatches).toHaveBeenCalledWith(
        'wf-123',
        7,
        20,
        2,
      );
      expect(component.batches().length).toBe(3);
      expect(component.hasMoreBatches()).toBeFalse();
    });

    it('shows an error and keeps going when batches fail to load', () => {
      const errorSpy = spyOn(console, 'error');
      workflowServiceSpy.getBatches.and.returnValue(
        throwError(() => ({status: 500})),
      );
      component.setViewMode('batches');
      expect(component.isLoadingBatches()).toBeFalse();
      expect(component.batches()).toEqual([]);
      expect(errorSpy).toHaveBeenCalledWith(
        'Failed to load workflow batches',
        jasmine.objectContaining({status: 500}),
      );
    });

    it('builds batch rows with ordered status counts and activity', () => {
      const row = toBatchRowViewModel({
        batchId: 'x',
        workflowId: 'wf',
        submittedAt: '2026-12-01T10:00:00Z',
        runCount: 4,
        statusCounts: {completed: 2, queued: 1, mystery: 1},
      });
      expect(row.isActive).toBeTrue();
      expect(row.statusCounts.map(s => s.label)).toEqual([
        'Queued',
        'Completed',
        'mystery',
      ]);
      const done = toBatchRowViewModel({...batches[1]});
      expect(done.isActive).toBeFalse();
    });
  });
});
