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

import {WorkflowRunLauncherService} from '../shared/workflow-run-launcher.service';
import {NO_ERRORS_SCHEMA} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {ActivatedRoute, convertToParamMap} from '@angular/router';
import {Subject, of, throwError} from 'rxjs';
import {AuthService} from '../../common/services/auth.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {
  ExecutionResponse,
  WorkflowRunStatusEnum,
  WorkflowRunSummary,
} from '../workflow.models';
import {WorkflowStatusPipe} from '../workflow-status.pipe';
import {WorkflowService} from '../workflow.service';
import {ExecutionHistoryComponent} from './execution-history.component';
import {ExecutionDetailsModalComponent} from './execution-details-modal/execution-details-modal.component';
import {WorkflowExecutionPollingService} from './workflow-execution-polling.service';

describe('ExecutionHistoryComponent', () => {
  let component: ExecutionHistoryComponent;
  let fixture: ComponentFixture<ExecutionHistoryComponent>;
  let workflowServiceSpy: jasmine.SpyObj<WorkflowService>;
  let pollingServiceSpy: jasmine.SpyObj<WorkflowExecutionPollingService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let runLauncherSpy: jasmine.SpyObj<WorkflowRunLauncherService>;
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
      ],
    );
    pollingServiceSpy = jasmine.createSpyObj<WorkflowExecutionPollingService>(
      'WorkflowExecutionPollingService',
      ['pollRuns', 'pollExecutions'],
    );
    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
    runLauncherSpy = jasmine.createSpyObj<WorkflowRunLauncherService>(
      'WorkflowRunLauncherService',
      ['openRun', 'openBatch', 'canRunBatch'],
    );
    runLauncherSpy.canRunBatch.and.returnValue(true);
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

    await TestBed.configureTestingModule({
      declarations: [ExecutionHistoryComponent],
      imports: [WorkflowStatusPipe],
      providers: [
        {
          provide: ActivatedRoute,
          useValue: {
            paramMap: of(convertToParamMap({id: 'wf-123'})),
          },
        },
        {provide: WorkflowService, useValue: workflowServiceSpy},
        {
          provide: WorkflowExecutionPollingService,
          useValue: pollingServiceSpy,
        },
        {provide: MatDialog, useValue: dialogSpy},
        {provide: WorkflowRunLauncherService, useValue: runLauncherSpy},
        {provide: MatSnackBar, useValue: snackBarSpy},
        {provide: AuthService, useValue: authServiceSpy},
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
    );
    expect(component.runRows().length).toBe(3);
  });

  it('should poll runs of the active workspace', () => {
    expect(pollingServiceSpy.pollRuns).toHaveBeenCalledWith(
      'wf-123',
      7,
      20,
      'ALL',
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

  describe('run launching', () => {
    let loadRunsSpy: jasmine.Spy;

    beforeEach(() => {
      loadRunsSpy = spyOn(component, 'loadRuns');
    });

    it('delegates Run to the launcher and reloads runs after a successful run', () => {
      runLauncherSpy.openRun.and.callFake((_workflow, onStart) => {
        onStart?.();
        expect(component.isLoading()).toBeTrue();
        return of({run_id: 'run-1', execution_id: 'run-1'});
      });

      component.runWorkflow();

      expect(runLauncherSpy.openRun).toHaveBeenCalledWith(
        jasmine.objectContaining({id: 'wf-123'}),
        jasmine.any(Function),
      );
      expect(component.isLoading()).toBeFalse();
      expect(loadRunsSpy).toHaveBeenCalledWith(true);
    });

    it('does not reload runs when the run dialog is cancelled', () => {
      runLauncherSpy.openRun.and.returnValue(of(null));

      component.runWorkflow();

      expect(component.isLoading()).toBeFalse();
      expect(loadRunsSpy).not.toHaveBeenCalled();
    });

    it('does not reset isLoading on cancel if loading started while the dialog was open', () => {
      const openRun$ = new Subject<ExecutionResponse | null>();
      runLauncherSpy.openRun.and.returnValue(openRun$.asObservable());

      component.runWorkflow();
      component.isLoading.set(true);

      openRun$.next(null);
      openRun$.complete();

      expect(component.isLoading()).toBeTrue();
      expect(loadRunsSpy).not.toHaveBeenCalled();
    });

    it('delegates Batch run to the launcher and reloads runs after it closes', () => {
      runLauncherSpy.openBatch.and.returnValue(of(false));

      component.openBatchExecution();

      expect(runLauncherSpy.openBatch).toHaveBeenCalledWith(
        jasmine.objectContaining({id: 'wf-123'}),
      );
      expect(loadRunsSpy).toHaveBeenCalledWith(true);
    });
  });
});
