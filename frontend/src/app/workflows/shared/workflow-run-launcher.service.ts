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

import {Injectable, inject} from '@angular/core';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {
  Observable,
  ReplaySubject,
  catchError,
  map,
  of,
  switchMap,
  tap,
} from 'rxjs';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../../utils/handleMessageSnackbar';
import {RunWorkflowModalComponent} from '../workflow-editor/run-workflow-modal/run-workflow-modal.component';
import {
  DynamicStepRecord,
  ExecutionResponse,
  NodeTypes,
  WorkflowModel,
  WorkflowRunStatusEnum,
} from '../workflow.models';
import {WorkflowService} from '../workflow.service';
import {AuthService} from '../../common/services/auth.service';
import {
  BatchExecutionModalComponent,
  BatchExecutionModalResult,
  hasSubmittedBatchResults,
} from './batch-execution-modal/batch-execution-modal.component';

/** Invoked right before the execute request is sent. */
export type WorkflowRunStartHook = () => void;

export const RUN_QUEUED_MESSAGE = 'Workflow run queued!';
export const RUN_STARTED_MESSAGE = 'Workflow execution started!';

/**
 * Opens the run / batch-run dialogs for a workflow and sends the run,
 * so every page that launches workflows behaves the same way.
 */
@Injectable({providedIn: 'root'})
export class WorkflowRunLauncherService {
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly workflowService = inject(WorkflowService);
  private readonly authService = inject(AuthService);

  /** Batch execution is restricted to admins and workflows-role users. */
  canRunBatch(): boolean {
    return Boolean(
      this.authService.isUserAdmin() || this.authService.isUserWorkflows(),
    );
  }

  /**
   * Asks for the run inputs and executes the workflow. Emits the execute
   * response, or `null` when the dialog is cancelled or the request fails
   * (the failure is already reported with a toast).
   */
  openRun(
    workflow: WorkflowModel,
    onStart: WorkflowRunStartHook | null = null,
  ): Observable<ExecutionResponse | null> {
    const userInputStep = workflow.steps?.find(
      step => step.type === NodeTypes.USER_INPUT,
    );
    const dialogRef = this.dialog.open<
      RunWorkflowModalComponent,
      unknown,
      DynamicStepRecord | null
    >(RunWorkflowModalComponent, {
      width: '600px',
      data: {userInputStep},
    });

    const result$ = new ReplaySubject<ExecutionResponse | null>(1);

    dialogRef
      .afterClosed()
      .pipe(
        switchMap(result => {
          if (!result) return of(null);
          onStart?.();
          return this.workflowService.executeWorkflow(workflow.id, result).pipe(
            tap(response => {
              const isQueued = response.status === WorkflowRunStatusEnum.QUEUED;
              handleSuccessSnackbar(
                this.snackBar,
                isQueued ? RUN_QUEUED_MESSAGE : RUN_STARTED_MESSAGE,
              );
            }),
            catchError((err: unknown) => {
              handleErrorSnackbar(this.snackBar, err, 'Workflow execution');
              return of(null);
            }),
          );
        }),
      )
      .subscribe({
        next: response => result$.next(response),
        complete: () => result$.complete(),
      });

    return result$.asObservable();
  }

  /**
   * Opens the batch dialog, which submits the batch itself. Emits `true`
   * when a batch was submitted before the dialog closed.
   */
  openBatch(workflow: WorkflowModel): Observable<BatchExecutionModalResult> {
    const dialogRef = this.dialog.open<
      BatchExecutionModalComponent,
      {workflow: WorkflowModel},
      BatchExecutionModalResult
    >(BatchExecutionModalComponent, {
      width: '900px',
      maxWidth: '95vw',
      maxHeight: '90vh',
      data: {workflow},
      panelClass: 'batch-execution-modal',
    });
    return dialogRef
      .afterClosed()
      .pipe(
        map(
          result =>
            result === true ||
            hasSubmittedBatchResults(dialogRef.componentInstance?.results),
        ),
      );
  }
}
