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

import {TestBed} from '@angular/core/testing';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {Observable, Subject, of, throwError} from 'rxjs';
import {NotificationService} from '../../common/services/notification.service';
import {useTestBedAppInjector} from '../../testing/app-injector.testing';
import {AuthService} from '../../common/services/auth.service';
import {RunWorkflowModalComponent} from '../workflow-editor/run-workflow-modal/run-workflow-modal.component';
import {
  ExecutionResponse,
  NodeTypes,
  WorkflowModel,
  WorkflowRunStatusEnum,
  WorkflowStep,
} from '../workflow.models';
import {WorkflowService} from '../workflow.service';
import {BatchExecutionModalComponent} from './batch-execution-modal/batch-execution-modal.component';
import {
  RUN_QUEUED_MESSAGE,
  RUN_STARTED_MESSAGE,
  WorkflowRunLauncherService,
} from './workflow-run-launcher.service';

describe('WorkflowRunLauncherService', () => {
  let service: WorkflowRunLauncherService;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let workflowServiceSpy: jasmine.SpyObj<WorkflowService>;
  let notificationSpy: jasmine.SpyObj<NotificationService>;

  const userInputStep = {
    stepId: 'user_input',
    type: NodeTypes.USER_INPUT,
    outputs: {prompt: {type: 'text'}},
  } as unknown as WorkflowStep;
  const workflow = {
    id: 'wf-1',
    userId: 'user-1',
    name: 'Workflow',
    description: '',
    createdAt: '2026-09-01T10:00:00Z',
    updatedAt: '2026-09-01T10:00:00Z',
    steps: [userInputStep],
  } as WorkflowModel;
  const runArgs = {prompt: 'a cat'};

  const mockDialogClose = <T>(result: T): void => {
    const afterClosed: Observable<T> = of(result);
    dialogSpy.open.and.returnValue({afterClosed: () => afterClosed} as never);
  };

  const collect = <T>(source: Observable<T>): T[] => {
    const values: T[] = [];
    source.subscribe(value => values.push(value));
    return values;
  };

  let authServiceSpy: jasmine.SpyObj<AuthService>;

  beforeEach(() => {
    authServiceSpy = jasmine.createSpyObj<AuthService>('AuthService', [
      'isUserAdmin',
      'isUserWorkflows',
    ]);
    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
    workflowServiceSpy = jasmine.createSpyObj<WorkflowService>(
      'WorkflowService',
      ['executeWorkflow'],
    );
    notificationSpy = jasmine.createSpyObj<NotificationService>(
      'NotificationService',
      ['show'],
    );
    TestBed.configureTestingModule({
      providers: [
        {provide: MatDialog, useValue: dialogSpy},
        {provide: WorkflowService, useValue: workflowServiceSpy},
        {provide: NotificationService, useValue: notificationSpy},
        {provide: AuthService, useValue: authServiceSpy},
        {
          provide: MatSnackBar,
          useValue: jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']),
        },
      ],
    });
    useTestBedAppInjector();
    service = TestBed.inject(WorkflowRunLauncherService);
  });

  describe('openRun', () => {
    it('opens the run dialog with the USER_INPUT step', () => {
      mockDialogClose(null);

      collect(service.openRun(workflow));

      expect(dialogSpy.open).toHaveBeenCalledWith(
        RunWorkflowModalComponent,
        jasmine.objectContaining({data: {userInputStep}}),
      );
    });

    it('executes with the dialog result and toasts "queued" for queued runs', () => {
      mockDialogClose(runArgs);
      const response: ExecutionResponse = {
        run_id: 'run-1',
        execution_id: 'run-1',
        status: WorkflowRunStatusEnum.QUEUED,
      };
      workflowServiceSpy.executeWorkflow.and.returnValue(of(response));
      const onStart = jasmine.createSpy('onStart');

      const values = collect(service.openRun(workflow, onStart));

      expect(onStart).toHaveBeenCalledTimes(1);
      expect(workflowServiceSpy.executeWorkflow).toHaveBeenCalledWith(
        'wf-1',
        runArgs,
      );
      expect(values).toEqual([response]);
      const [message, kind] = notificationSpy.show.calls.mostRecent().args;
      expect(message).toBe(RUN_QUEUED_MESSAGE);
      expect(kind).toBe('success');
    });

    it('toasts "started" for runs that start right away', () => {
      mockDialogClose(runArgs);
      workflowServiceSpy.executeWorkflow.and.returnValue(
        of({
          run_id: 'run-1',
          execution_id: 'run-1',
          status: WorkflowRunStatusEnum.RUNNING,
        }),
      );

      collect(service.openRun(workflow));

      const [message] = notificationSpy.show.calls.mostRecent().args;
      expect(message).toBe(RUN_STARTED_MESSAGE);
    });

    it('sends nothing and shows no toast when the dialog is cancelled', () => {
      mockDialogClose(null);
      const onStart = jasmine.createSpy('onStart');

      const values = collect(service.openRun(workflow, onStart));

      expect(values).toEqual([null]);
      expect(onStart).not.toHaveBeenCalled();
      expect(workflowServiceSpy.executeWorkflow).not.toHaveBeenCalled();
      expect(notificationSpy.show).not.toHaveBeenCalled();
    });

    it('shows an error toast and emits null when the request fails', () => {
      mockDialogClose(runArgs);
      workflowServiceSpy.executeWorkflow.and.returnValue(
        throwError(() => new Error('No active workspace ID found.')),
      );

      const values = collect(service.openRun(workflow));

      expect(values).toEqual([null]);
      expect(notificationSpy.show).toHaveBeenCalledTimes(1);
      const [, kind] = notificationSpy.show.calls.mostRecent().args;
      expect(kind).toBe('error');
    });

    it('completes execution and shows toast even if the caller unsubscribes while in flight', () => {
      mockDialogClose(runArgs);
      const response$ = new Subject<ExecutionResponse>();
      let unsubscribed = false;
      workflowServiceSpy.executeWorkflow.and.returnValue(
        new Observable<ExecutionResponse>(subscriber => {
          const innerSub = response$.subscribe(subscriber);
          return () => {
            unsubscribed = true;
            innerSub.unsubscribe();
          };
        }),
      );

      const callerSub = service.openRun(workflow).subscribe();
      callerSub.unsubscribe();

      expect(unsubscribed).toBeFalse();

      response$.next({
        run_id: 'run-1',
        execution_id: 'run-1',
        status: WorkflowRunStatusEnum.RUNNING,
      });
      response$.complete();

      expect(notificationSpy.show).toHaveBeenCalledTimes(1);
      const [message, kind] = notificationSpy.show.calls.mostRecent().args;
      expect(message).toBe(RUN_STARTED_MESSAGE);
      expect(kind).toBe('success');
    });
  });

  describe('openBatch', () => {
    it('opens the batch dialog with the workflow', () => {
      mockDialogClose(undefined);

      const values = collect(service.openBatch(workflow));

      expect(dialogSpy.open).toHaveBeenCalledWith(
        BatchExecutionModalComponent,
        jasmine.objectContaining({data: {workflow}}),
      );
      expect(values).toEqual([false]);
    });

    it('emits true when a batch was submitted', () => {
      mockDialogClose(true);

      expect(collect(service.openBatch(workflow))).toEqual([true]);
    });

    it('emits true when dismissed via Escape or backdrop after submitting a batch', () => {
      const afterClosed: Observable<undefined> = of(undefined);
      dialogSpy.open.and.returnValue({
        afterClosed: () => afterClosed,
        componentInstance: {
          results: [
            {rowIndex: 0, status: 'FAILED'},
            {rowIndex: 1, status: 'SUCCESS'},
          ],
        },
      } as never);

      expect(collect(service.openBatch(workflow))).toEqual([true]);
    });

    it('emits false when closed via button and every batch row failed', () => {
      const afterClosed: Observable<boolean> = of(false);
      dialogSpy.open.and.returnValue({
        afterClosed: () => afterClosed,
        componentInstance: {
          results: [
            {rowIndex: 0, status: 'FAILED'},
            {rowIndex: 1, status: 'FAILED'},
          ],
        },
      } as never);

      expect(collect(service.openBatch(workflow))).toEqual([false]);
    });

    it('emits false when dismissed via Escape or backdrop and every batch row failed', () => {
      const afterClosed: Observable<undefined> = of(undefined);
      dialogSpy.open.and.returnValue({
        afterClosed: () => afterClosed,
        componentInstance: {
          results: [
            {rowIndex: 0, status: 'FAILED'},
            {rowIndex: 1, status: 'FAILED'},
          ],
        },
      } as never);

      expect(collect(service.openBatch(workflow))).toEqual([false]);
    });
  });

  describe('canRunBatch', () => {
    const canRunBatchFor = (
      isAdmin: boolean,
      isWorkflows: boolean,
    ): boolean => {
      authServiceSpy.isUserAdmin.and.returnValue(isAdmin);
      authServiceSpy.isUserWorkflows.and.returnValue(isWorkflows);
      return service.canRunBatch();
    };

    it('allows admins', () => {
      expect(canRunBatchFor(true, false)).toBeTrue();
    });

    it('allows workflows-role users', () => {
      expect(canRunBatchFor(false, true)).toBeTrue();
    });

    it('denies users without admin or workflows role', () => {
      expect(canRunBatchFor(false, false)).toBeFalse();
    });
  });
});
