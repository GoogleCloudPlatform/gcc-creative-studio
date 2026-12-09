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

import {CdkDragDrop} from '@angular/cdk/drag-drop';
import {
  ChangeDetectorRef,
  Component,
  DestroyRef,
  NgZone,
  OnDestroy,
  OnInit,
  inject,
  PLATFORM_ID,
  ViewChild,
  ElementRef,
  AfterViewInit,
  HostListener,
  computed,
  signal,
} from '@angular/core';
import {isPlatformBrowser} from '@angular/common';
import {takeUntilDestroyed, toObservable} from '@angular/core/rxjs-interop';
import {
  AbstractControl,
  FormArray,
  FormControl,
  FormGroup,
} from '@angular/forms';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {ActivatedRoute, Router} from '@angular/router';
import {Observable, Subscription, of} from 'rxjs';
import {switchMap, tap, debounceTime, catchError, map} from 'rxjs/operators';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../../utils/handleMessageSnackbar';
import {isSameDefinition} from '../utils/workflow-definition.util';
import {MediaResolutionService} from '../shared/media-resolution.service';
import {
  AvailableOutput,
  EditorMode,
  isNonTerminalRunStatus,
  NodeTypes,
  Point,
  StepEntry,
  StepInputUnlinkEvent,
  StepInputValue,
  StepOutputReference,
  StepState,
  StepStatusEnum,
  WorkflowBase,
  WorkflowCreateDto,
  WorkflowModel,
  WorkflowRunDetail,
  WorkflowRunModel,
  WorkflowRunStatusEnum,
  WorkflowStep,
  WorkflowTemplate,
  WorkflowUpdateDto,
} from '../workflow.models';
// import { STEP_CONFIGS_MAP } from '../shared/step-configs.map'; // Removed as only used by getStepConfig which is now in service (mostly)
// But wait, template calls getStepConfig.
import {STEP_CONFIGS_MAP} from '../shared/step-configs.map'; // Kept for template
import {GENERATE_TEXT_STEP_CONFIG} from './step-components/step-configs/generate-text-step.config';
import {
  isStepOutputReference,
  labelToName,
  removeLinkFromInputValue,
} from '../utils/workflow-step.util';
import {
  DragSourcePort,
  findClosestMagneticPort,
  getMaxAllowedInputs,
  getPortTypeColor,
  getShortType,
  isInputAlreadyLinked,
  isInputPortFull,
  isPortTypeCompatible,
  MagneticPortCandidate,
  PortShortType,
} from '../utils/workflow-magnetic.util';
import {
  getLoopBodies,
  getLoopEndingVisibleStepIds,
  hasForwardCycle,
  isLoopConnectionAllowed,
  LoopGraphStep,
  validateLoopTopology,
} from '../utils/workflow-loop.util';
import {
  getLatestStepOutputs,
  mergeLiveStepEntries,
} from '../utils/step-history.util';
import {
  getLoopLinkedItemsInputType,
  getLoopSourceErrorMessage,
  LOOP_LINKED_ITEMS_INPUT,
} from './step-components/step-configs/loop-step.config';
import {WorkflowService} from '../workflow.service';
import {RunFolderService} from '../shared/run-folder.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {collectStepFolderIds, FolderPathMap} from '../utils/folder-path.util';
import {AddStepModalComponent} from './add-step-modal/add-step-modal.component';
import {RunWorkflowModalComponent} from './run-workflow-modal/run-workflow-modal.component';
import {SaveTemplateModalComponent} from './save-template-modal/save-template-modal.component';

import {WorkflowFormService} from './workflow-form.service';
import {WorkflowFolderTreeStore} from './workflow-folder-tree.store';
import * as d3 from 'd3';

export {Point} from '../workflow.models';

/** Step currently inspected in the execution history sidebar. */
export interface HistorySidebarStep {
  stepId: string;
  type: NodeTypes;
  title: string;
  /** Step `settings.mode` (e.g. image generation mode), if any. */
  mode: string | null;
}

export type Edge = {
  id: string;
  path: string;
  sourceId: string;
  targetId: string;
  sourcePos: Point;
  targetPos: Point;
  color?: string;
  isTargetRunning?: boolean;
};

interface DraggedEdgeCacheEntry {
  index: number;
  pathEl: SVGPathElement | null;
  baseSourcePos: Point;
  baseTargetPos: Point;
  moveSource: boolean;
  moveTarget: boolean;
}

@Component({
  selector: 'app-workflow-editor',
  templateUrl: './workflow-editor.component.html',
  styleUrls: ['./workflow-editor.component.scss'],
  providers: [WorkflowFormService, WorkflowFolderTreeStore],
})
export class WorkflowEditorComponent
  implements OnInit, AfterViewInit, OnDestroy
{
  private platformId = inject(PLATFORM_ID);
  private cdr = inject(ChangeDetectorRef);
  private ngZone = inject(NgZone);
  // --- Component Mode & State ---
  EditorMode = EditorMode;
  mode: EditorMode = EditorMode.Create;
  NodeTypes = NodeTypes;
  workflowId: string | null = null;
  runId: string | null = null;
  readonly readonly = signal<boolean>(false);
  readonly snapshotMismatch = signal<boolean>(false);

  // --- Data ---
  workflow: WorkflowModel | null = null;
  workflowRun: WorkflowRunModel | null = null;
  displayedWorkflow: WorkflowModel | WorkflowBase | null = null;

  // --- UI State ---
  // workflowForm handled by service
  get workflowForm() {
    return this.formService.workflowForm;
  }
  get isUserInputCollapsed(): boolean {
    return !!this.workflowForm?.get('userInput.collapsed')?.value;
  }
  toggleUserInputCollapse(event: MouseEvent): void {
    event.stopPropagation();
    const control = this.workflowForm?.get('userInput.collapsed');
    if (this.isReadOnly) {
      control?.setValue(!control.value, {emitEvent: false});
      setTimeout(() => this.updateEdges(), 0);
      return;
    }
    if (control) {
      control.setValue(!control.value);
      control.markAsDirty();
    }
    this.workflowForm?.markAsDirty();
    this.saveHistoryState();
    setTimeout(() => this.updateEdges(), 0);
  }
  onStepCollapseChange(): void {
    if (this.isReadOnly) {
      setTimeout(() => this.updateEdges(), 0);
      return;
    }
    this.workflowForm.markAsDirty();
    this.saveHistoryState();
    setTimeout(() => this.updateEdges(), 0);
  }
  get hasWorkflowName(): boolean {
    const name = this.workflowForm?.get('name')?.value;
    return typeof name === 'string' && name.trim().length > 0;
  }
  /**
   * True while the workflow has never been persisted (no saved id yet).
   * Running is blocked in that state because the first save navigates from
   * `/workflows/new` to `/workflows/edit/:id`, which destroys this editor
   * instance before the run could be tracked.
   */
  get isUnsavedWorkflow(): boolean {
    return !this.workflowId;
  }
  get isRunDisabled(): boolean {
    return (
      this.isLoading ||
      this.isUnsavedWorkflow ||
      !this.stepsArray ||
      this.stepsArray.length === 0 ||
      !this.hasWorkflowName
    );
  }
  isLoading = false;
  submitted = false;
  errorMessage: string | null = null;
  selectedStepIndex: number | null = null;
  showWelcomeView = false;
  readonly isInitialWelcome = signal<boolean>(true);
  readonly conflictBannerMessage = signal<string | null>(null);
  readonly highlightedNodeIds = signal<Set<string>>(new Set<string>());
  readonly highlightedDefinitionIds = signal<Set<string>>(new Set<string>());
  private highlightTimer: ReturnType<typeof setTimeout> | null = null;
  private addOutputFitTimer: ReturnType<typeof setTimeout> | null = null;

  readonly highlightedNodeMap = computed<Record<string, boolean>>(() => {
    const map: Record<string, boolean> = {};
    this.highlightedNodeIds().forEach(id => {
      map[id] = true;
    });
    return map;
  });

  readonly highlightedDefinitionMap = computed<Record<string, boolean>>(() => {
    const map: Record<string, boolean> = {};
    this.highlightedDefinitionIds().forEach(id => {
      map[id] = true;
    });
    return map;
  });
  get selectedStep(): any | null {
    if (this.selectedStepIndex === null) return null;
    // stepsArray is accessed via getter now
    if (
      !this.stepsArray ||
      this.selectedStepIndex < 0 ||
      this.selectedStepIndex >= this.stepsArray.length
    ) {
      return null;
    }
    return this.stepsArray.at(this.selectedStepIndex).value;
  }

  get selectedStepExecution(): any | null {
    if (!this.selectedStep || !this.executionStepEntries) return null;
    const entry = this.executionStepEntries.find(
      e => e.step_id === this.selectedStep.stepId,
    );
    return entry ? entry : null;
  }
  // availableOutputsPerStep is now an observable, but template expects array.
  // We can subscribe to it or usage async pipe.
  // For minimal template change, we'll subscribe.
  availableOutputsPerStep: AvailableOutput[][] = [];
  previousOutputDefinitions: any[] = [];

  private destroyRef = inject(DestroyRef);
  private formService = inject(WorkflowFormService);

  private mainSubscription!: Subscription;
  private pollingSubscription?: Subscription;
  currentExecutionId: string | null = null;
  private currentExecutionWorkspaceId: number | null = null;
  initialExecutionId: string | null = null;
  currentExecutionState: string | null = null;
  executionStepEntries: StepEntry[] = [];
  /** Signal mirror of {@link executionStepEntries} used by the history sidebar. */
  readonly executionEntries = signal<StepEntry[]>([]);
  /** Map of step ID -> whether any other step consumes one of its outputs. */
  readonly linkedOutputStepMap = signal<Record<string, boolean>>({});
  /**
   * Map of step ID -> whether its `loop_ending` output port is shown: the step
   * is inside a Loop body or its `loop_ending` output is already wired.
   */
  readonly loopEndingVisibleStepMap = signal<Record<string, boolean>>({});
  readonly historySidebarStep = signal<HistorySidebarStep | null>(null);
  readonly historySidebarEntry = computed<StepEntry | null>(() => {
    const step = this.historySidebarStep();
    if (!step) return null;
    return this.executionEntries().find(e => e.step_id === step.stepId) ?? null;
  });
  /** Resolved paths of the folders used by the inspected step's history. */
  readonly folderPaths = signal<FolderPathMap>(new Map());
  private readonly runFolderService = inject(RunFolderService);
  private readonly workspaceStateService = inject(WorkspaceStateService);
  /**
   * Sorted unique folder ids of the inspected step's inputs. Equality by
   * content so live polling updates only refetch when the ids change.
   */
  private readonly historySidebarFolderIds = computed<number[]>(
    () => {
      const entry = this.historySidebarEntry();
      if (!entry) return [];
      const ids = entry.history.flatMap(h =>
        collectStepFolderIds(h.step_inputs),
      );
      return [...new Set(ids)].sort((a, b) => a - b);
    },
    {equal: (a, b) => a.length === b.length && a.every((id, i) => id === b[i])},
  );
  mediaUrlMap = new Map<string, string>();
  loadedMedia = new Set<string>();
  returnUrl: string | null = null;

  // --- Canvas Properties ---
  @ViewChild('canvasContainer', {static: false}) canvasContainer!: ElementRef;
  @ViewChild('canvasContent', {static: false}) canvasContent!: ElementRef;

  nodePositions: {[stepId: string]: Point} = {};
  edges: Edge[] = [];
  activeDragWire: {path: string} | null = null;
  dragSourcePort: DragSourcePort | null = null;
  magneticTargetPort: {
    stepId: string;
    inputName: string;
    position: Point;
    type?: string;
  } | null = null;
  candidateMagneticPorts: MagneticPortCandidate[] = [];

  get activeDragWireColor(): string {
    if (this.dragSourcePort) {
      return this.getTypeColor(
        this.dragSourcePort.type ||
          this.getOutputType(
            this.dragSourcePort.stepId,
            this.dragSourcePort.outputName,
          ),
      );
    }
    return '#63b3ed';
  }

  selectedNodeId: string | null = null;

  historyStack: any[] = [];
  historyIndex = -1;

  @HostListener('document:keydown', ['$event'])
  onDocumentKeydown(event: KeyboardEvent): void {
    if (this.isReadOnly) return;

    if (event.key === 'Escape') {
      if (this.dragSourcePort) {
        this.dragSourcePort = null;
        this.activeDragWire = null;
        this.magneticTargetPort = null;
        this.candidateMagneticPorts = [];
        return;
      }
    }

    const target = event.target as HTMLElement;
    if (
      target &&
      (target.tagName === 'INPUT' ||
        target.tagName === 'TEXTAREA' ||
        target.isContentEditable)
    ) {
      return;
    }

    if (event.ctrlKey || event.metaKey) {
      if (event.key.toLowerCase() === 'z') {
        if (event.shiftKey) {
          this.redo();
        } else {
          this.undo();
        }
        event.preventDefault();
      } else if (event.key.toLowerCase() === 'y') {
        this.redo();
        event.preventDefault();
      }
    }
  }

  saveHistoryState() {
    const currentState = {
      form: this.workflowForm.getRawValue(),
      positions: JSON.parse(JSON.stringify(this.nodePositions)),
    };
    const currentStateString = JSON.stringify(currentState);

    // Deep equality check to prevent saving duplicate states or race conditions with undo/redo
    if (this.historyStack.length > 0 && this.historyIndex >= 0) {
      const lastStateString = JSON.stringify(
        this.historyStack[this.historyIndex],
      );
      if (currentStateString === lastStateString) {
        return;
      }
    }

    if (this.historyIndex < this.historyStack.length - 1) {
      this.historyStack = this.historyStack.slice(0, this.historyIndex + 1);
    }
    this.historyStack.push(JSON.parse(currentStateString));
    this.historyIndex++;
  }

  undo() {
    if (this.historyIndex > 0) {
      this.historyIndex--;
      this.applyHistoryState();
    }
  }

  redo() {
    if (this.historyIndex < this.historyStack.length - 1) {
      this.historyIndex++;
      this.applyHistoryState();
    }
  }

  private applyHistoryState(): void {
    const state = this.historyStack[this.historyIndex];
    this.formService.patchData(state.form);
    this.nodePositions = JSON.parse(JSON.stringify(state.positions));
    this.workflowForm.markAsDirty();
    setTimeout(() => this.updateEdges(), 0);
  }

  onCanvasMouseDown(event: MouseEvent): void {
    const target = event.target as HTMLElement;
    if (
      target.closest('.user-input-node') ||
      target.closest('app-generic-step')
    ) {
      return;
    }
    this.selectedNodeId = null;
  }

  private currentTransform = d3.zoomIdentity;
  private zoomBehavior!: d3.ZoomBehavior<Element, unknown>;

  // Node dragging state
  private draggingNodeId: string | null = null;
  private dragOffset: Point = {x: 0, y: 0};
  private dragStartNodePos: Point = {x: 0, y: 0};
  private pendingDragPos: Point | null = null;
  private latestDragClientPos: Point | null = null;
  private dragContainerRect: DOMRect | null = null;
  private draggedNodeElement: HTMLElement | null = null;
  private dragNodesContainerElement: HTMLElement | null = null;
  private dragConnectedEdges: DraggedEdgeCacheEntry[] = [];
  private dragRafId: number | null = null;
  private windowListenersAttached = false;

  private readonly boundWindowMouseMove = (event: MouseEvent): void => {
    this.onMouseMove(event);
  };

  private readonly boundWindowMouseUp = (): void => {
    if (this.draggingNodeId || this.dragSourcePort) {
      this.ngZone.run(() => this.onMouseUp());
    }
  };

  constructor(
    private route: ActivatedRoute,
    private router: Router,
    private workflowService: WorkflowService,
    private dialog: MatDialog,
    private snackBar: MatSnackBar,
    private mediaResolutionService: MediaResolutionService,
  ) {
    this.watchHistorySidebarFolderPaths();
  }

  /**
   * Resolves the folder paths of the inspected step whenever its folder ids
   * change. A newer selection cancels the pending request; ids that fail to
   * resolve keep their `Folder #<id>` label.
   */
  private watchHistorySidebarFolderPaths(): void {
    toObservable(this.historySidebarFolderIds)
      .pipe(
        switchMap(ids =>
          ids.length === 0
            ? of(null)
            : this.runFolderService
                .resolveFolderPaths(ids, this.historySidebarWorkspaceId())
                .pipe(catchError(() => of(null))),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe(resolved => {
        if (!resolved) return;
        this.folderPaths.update(paths => new Map([...paths, ...resolved]));
      });
  }

  /** Workspace of the opened run, else the active workspace. */
  private historySidebarWorkspaceId(): number | null {
    return (
      this.currentExecutionWorkspaceId ??
      this.workflowRun?.workspaceId ??
      this.workspaceStateService.getActiveWorkspaceId()
    );
  }

  get stepsArray(): FormArray {
    return this.formService.stepsArray;
  }

  get outputDefinitionsArray(): FormArray {
    return this.formService.outputDefinitionsArray;
  }

  asFormGroup(control: AbstractControl): FormGroup {
    return control as FormGroup;
  }

  getShortType(type: string): PortShortType {
    return getShortType(type);
  }

  getTypeColor(type: string): string {
    return getPortTypeColor(type);
  }

  ngOnInit(): void {
    // Initialize form immediately with empty/default data
    this.formService.initForm();
    this.loadNodePositions();

    this.workflowForm.valueChanges
      .pipe(debounceTime(500), takeUntilDestroyed(this.destroyRef))
      .subscribe(() => {
        if (this.isReadOnly) return;
        if (
          this.currentExecutionState &&
          !isNonTerminalRunStatus(this.currentExecutionState) &&
          this.currentExecutionState !== 'ACTIVE'
        ) {
          this.currentExecutionState = null;
        }
        this.saveHistoryState();
      });

    // Subscribe to available outputs from service
    this.formService.availableOutputsPerStep$.subscribe(outputs => {
      this.availableOutputsPerStep = outputs;
    });

    this.formService.loopLinksRemoved$
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(() => this.updateEdges());

    this.route.queryParamMap
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(params => {
        this.returnUrl = params.get('returnUrl');
        const selectedRunId = params.get('runId') || params.get('executionId');
        if (selectedRunId) {
          this.enterReadOnlyMode();
          this.initialExecutionId = selectedRunId;
          // Skip the refetch when the URL was just synced to a run this
          // component started and is already polling (see openRunModal).
          const alreadyTracking =
            selectedRunId === this.currentExecutionId &&
            !!this.pollingSubscription;
          if (this.workflowId && this.displayedWorkflow && !alreadyTracking) {
            this.onExecutionSelected(selectedRunId);
          }
        } else {
          this.exitReadOnlyMode();
          this.initialExecutionId = null;
          this.currentExecutionId = null;
          this.currentExecutionWorkspaceId = null;
          this.currentExecutionState = null;
          this.executionStepEntries = [];
          this.executionEntries.set([]);
          this.historySidebarStep.set(null);
          this.stopPollingExecution();

          if (this.displayedWorkflow) {
            this.loadAndSetData();
          }
        }
      });

    this.mainSubscription = this.route.paramMap
      .pipe(
        tap(() => (this.isLoading = true)),
        switchMap(params => {
          this.workflowId = params.get('workflowId');
          if (this.workflowId) {
            this.mode = EditorMode.Edit;
            return this.workflowService.getWorkflowById(this.workflowId);
          } else {
            this.mode = EditorMode.Create;
            return of(null);
          }
        }),
      )
      .subscribe({
        next: (data: WorkflowModel | WorkflowRunModel | null) => {
          if (this.mode === EditorMode.Edit) {
            this.isInitialWelcome.set(false);
            this.workflow = data as WorkflowModel;
            this.displayedWorkflow = this.workflow;
            if (this.displayedWorkflow) {
              this.loadAndSetData();
              if (this.isReadOnly) {
                this.enterReadOnlyMode();
              }
              if (this.initialExecutionId) {
                this.onExecutionSelected(this.initialExecutionId);
              }
            }
          } else {
            // Create mode: open the welcome view to select a starting template or blank canvas
            this.isInitialWelcome.set(true);
            this.openWelcomeView(true);
          }
          this.isLoading = false;
        },
        error: err => {
          console.error('Failed to load workflow data', err);
          this.errorMessage = 'Failed to load workflow data.';
          this.isLoading = false;
        },
      });

    // Initialize and subscribe to user input changes
    // syncOutputs moved to service
    this.previousOutputDefinitions = this.outputDefinitionsArray.getRawValue();
    if (isPlatformBrowser(this.platformId)) {
      this.outputDefinitionsArray.valueChanges.subscribe(currentValues => {
        this.handleOutputRenames(currentValues);
        this.formService.syncOutputs(); // Trigger sync in service if needed, although service might handle specific adds/removes
        this.previousOutputDefinitions = currentValues;
      });
    }
  }

  private loadAndSetData() {
    this.formService.patchData(this.displayedWorkflow);
    this.loadNodePositions(this.displayedWorkflow);
    setTimeout(() => this.updateEdges(), 100);
  }

  private domObserver?: MutationObserver;
  private initialEdgesTimer: ReturnType<typeof setTimeout> | null = null;

  private scheduleUpdateEdges(delayMs: number): void {
    if (this.initialEdgesTimer !== null) {
      clearTimeout(this.initialEdgesTimer);
    }
    this.initialEdgesTimer = setTimeout(() => {
      this.initialEdgesTimer = null;
      this.updateEdges();
    }, delayMs);
  }

  ngAfterViewInit(): void {
    if (isPlatformBrowser(this.platformId)) {
      if (!this.windowListenersAttached) {
        this.windowListenersAttached = true;
        this.ngZone.runOutsideAngular(() => {
          window.addEventListener('mousemove', this.boundWindowMouseMove, {
            passive: true,
          });
          window.addEventListener('mouseup', this.boundWindowMouseUp);
        });
      }

      if (this.canvasContainer) {
        this.initZoom();
        // Use setTimeout to ensure initial render is complete before updating edges
        this.scheduleUpdateEdges(100);

        const nodesContainer =
          this.canvasContent.nativeElement.querySelector('.nodes-container');
        if (nodesContainer) {
          this.domObserver = new MutationObserver(() => {
            if (this.draggingNodeId) return;
            this.updateEdges();
          });
          this.domObserver.observe(nodesContainer, {
            childList: true,
            subtree: true,
          });
        }
      }
    }
  }

  ngOnDestroy(): void {
    if (isPlatformBrowser(this.platformId)) {
      if (this.windowListenersAttached) {
        window.removeEventListener('mousemove', this.boundWindowMouseMove);
        window.removeEventListener('mouseup', this.boundWindowMouseUp);
        this.windowListenersAttached = false;
      }
      if (this.dragRafId !== null) {
        cancelAnimationFrame(this.dragRafId);
        this.dragRafId = null;
      }
    }
    if (this.initialEdgesTimer !== null) {
      clearTimeout(this.initialEdgesTimer);
      this.initialEdgesTimer = null;
    }
    this.resetNodeDragState();
    if (this.domObserver) {
      this.domObserver.disconnect();
    }
    if (this.highlightTimer !== null) {
      clearTimeout(this.highlightTimer);
      this.highlightTimer = null;
    }
    if (this.addOutputFitTimer !== null) {
      clearTimeout(this.addOutputFitTimer);
      this.addOutputFitTimer = null;
    }
    this.mainSubscription?.unsubscribe();
  }

  private initZoom(): void {
    this.zoomBehavior = d3
      .zoom()
      .scaleExtent([0.1, 4])
      .on('zoom', event => {
        this.currentTransform = event.transform;

        // Transform the inner layer for nodes and edges
        d3.select(
          this.canvasContent.nativeElement.querySelector('.transform-layer'),
        ).style(
          'transform',
          `translate(${event.transform.x}px, ${event.transform.y}px) scale(${event.transform.k})`,
        );
        // Move the background grid to create an infinite canvas effect
        d3.select(this.canvasContent.nativeElement)
          .style(
            'background-position',
            `${event.transform.x}px ${event.transform.y}px`,
          )
          .style(
            'background-size',
            `${20 * event.transform.k}px ${20 * event.transform.k}px`,
          );
      });

    d3.select(this.canvasContainer.nativeElement)
      .call(this.zoomBehavior as any)
      .on('dblclick.zoom', null);
  }

  // --- Canvas Logic ---

  loadNodePositions(
    sourceWorkflow?: WorkflowModel | WorkflowBase | WorkflowTemplate | null,
  ): void {
    const dbPositions: {[stepId: string]: Point} = {};
    if (sourceWorkflow && Array.isArray(sourceWorkflow.steps)) {
      sourceWorkflow.steps.forEach((step: WorkflowStep) => {
        if (
          step.stepId &&
          step.position &&
          typeof step.position.x === 'number' &&
          typeof step.position.y === 'number'
        ) {
          dbPositions[step.stepId] = {
            x: step.position.x,
            y: step.position.y,
          };
        }
      });
    }

    this.nodePositions = {
      ...dbPositions,
    };

    // Assign defaults for missing nodes
    if (!this.nodePositions['user_input']) {
      let centerX = 100;
      let centerY = 100;
      if (isPlatformBrowser(this.platformId)) {
        centerX = window.innerWidth / 2 - 200; // 400px width / 2
        centerY = window.innerHeight / 2 - 150; // Approximate height / 2
      }
      this.nodePositions['user_input'] = {
        x: centerX > 0 ? centerX : 100,
        y: centerY > 0 ? centerY : 100,
      };
    }
    this.stepsArray.controls.forEach((control, index) => {
      const stepId = control.get('stepId')?.value;
      if (stepId && !this.nodePositions[stepId]) {
        this.nodePositions[stepId] = {x: 100 + index * 300, y: 100};
      }
    });
  }

  getNodePosition(stepId: string): Point {
    return this.nodePositions[stepId] || {x: 100, y: 100};
  }

  getStepExecution(stepId: string): StepEntry | null {
    if (!this.executionStepEntries) return null;
    return this.executionStepEntries.find(e => e.step_id === stepId) || null;
  }

  /**
   * Selects a step and, when execution data exists for it, opens the
   * execution history sidebar.
   */
  onStepClick(index: number, stepId: string): void {
    this.selectedStepIndex = index;
    this.selectedNodeId = stepId;
    if (!this.isReadOnly) {
      return;
    }
    if (this.historySidebarStep()?.stepId === stepId) {
      this.historySidebarStep.set(null);
      return;
    }
    if (!this.getStepExecution(stepId)) {
      this.historySidebarStep.set(null);
      return;
    }
    const type = this.getStepType(stepId) as NodeTypes;
    const mode = this.stepsArray.at(index)?.get('settings.mode')?.value;
    this.historySidebarStep.set({
      stepId,
      type,
      title: this.getStepConfig(type)?.title ?? stepId,
      mode: typeof mode === 'string' ? mode : null,
    });
  }

  closeHistorySidebar(): void {
    this.historySidebarStep.set(null);
  }

  /** Minimal step graph (including user input) used for loop-aware analysis. */
  private getGraphSteps(): LoopGraphStep[] {
    return this.stepsArray.getRawValue().map(
      (step: LoopGraphStep): LoopGraphStep => ({
        stepId: step.stepId,
        type: step.type,
        inputs: step.inputs ?? null,
      }),
    );
  }

  /** Rejects wires violating loop rules (post-loop continuation, nesting). */
  private isLoopWireAllowed(
    sourceStepId: string,
    sourceOutput: string,
    targetStepId: string,
    targetInput: string,
  ): boolean {
    return isLoopConnectionAllowed(this.getGraphSteps(), {
      sourceStepId,
      sourceOutput,
      targetStepId,
      targetInput,
    });
  }

  trackByEdge(_index: number, edge: Edge): string {
    return edge.id;
  }

  trackByStep(index: number, control: AbstractControl): string {
    return (
      (control.get('stepId')?.value as string | undefined) || String(index)
    );
  }

  onNodeMouseDown(event: MouseEvent, stepId: string): void {
    if (this.isReadOnly || event.button !== 0) return;
    this.selectedNodeId = stepId;

    // Only allow dragging from the step header, excluding header buttons
    const target = event.target as HTMLElement;
    if (!target.closest('.step-header') || target.closest('button')) {
      return;
    }

    this.resetNodeDragState();
    this.draggingNodeId = stepId;

    // Calculate initial offset and cache drag geometry once on mousedown
    const nodeEl = event.currentTarget as HTMLElement;
    const rect = nodeEl.getBoundingClientRect();
    const startPos = this.getNodePosition(stepId);

    this.dragOffset = {
      x: (event.clientX - rect.left) / this.currentTransform.k,
      y: (event.clientY - rect.top) / this.currentTransform.k,
    };
    this.dragStartNodePos = {x: startPos.x, y: startPos.y};
    this.pendingDragPos = null;
    this.latestDragClientPos = null;
    this.draggedNodeElement = nodeEl;
    this.dragContainerRect =
      this.canvasContainer?.nativeElement?.getBoundingClientRect() ?? null;
    this.dragNodesContainerElement =
      this.canvasContent?.nativeElement?.querySelector('.nodes-container') ??
      null;

    this.dragNodesContainerElement?.classList.add('is-dragging-node');
    nodeEl.classList.add('is-dragging');

    const pathById = new Map<string, SVGPathElement>();
    const svgEl =
      this.canvasContent?.nativeElement?.querySelector('.edges-layer');
    if (svgEl) {
      svgEl.querySelectorAll('path[data-edge-id]').forEach((el: Element) => {
        const edgeId = el.getAttribute('data-edge-id');
        if (edgeId) {
          pathById.set(edgeId, el as SVGPathElement);
        }
      });
    }

    this.dragConnectedEdges = [];
    this.edges.forEach((edge, index) => {
      if (edge.sourceId === stepId || edge.targetId === stepId) {
        this.dragConnectedEdges.push({
          index,
          pathEl: pathById.get(edge.id) ?? null,
          baseSourcePos: {x: edge.sourcePos.x, y: edge.sourcePos.y},
          baseTargetPos: {x: edge.targetPos.x, y: edge.targetPos.y},
          moveSource: edge.sourceId === stepId,
          moveTarget: edge.targetId === stepId,
        });
      }
    });

    event.stopPropagation();
  }

  getCurrentLocked(): {stepId: string; inputName: string} | null {
    return this.magneticTargetPort
      ? {
          stepId: this.magneticTargetPort.stepId,
          inputName: this.magneticTargetPort.inputName,
        }
      : null;
  }

  onMouseMove(event: MouseEvent): void {
    if (this.draggingNodeId) {
      this.latestDragClientPos = {x: event.clientX, y: event.clientY};
      if (this.dragRafId === null) {
        if (
          isPlatformBrowser(this.platformId) &&
          typeof requestAnimationFrame === 'function'
        ) {
          this.dragRafId = requestAnimationFrame(() => {
            this.dragRafId = null;
            this.flushNodeDragFrame();
          });
        } else {
          this.flushNodeDragFrame();
        }
      }
    }

    if (this.dragSourcePort) {
      if (NgZone.isInAngularZone()) {
        this.updateActiveDragWire(event);
      } else {
        this.ngZone.run(() => this.updateActiveDragWire(event));
      }
    }
  }

  private flushNodeDragFrame(): void {
    if (!this.draggingNodeId || !this.latestDragClientPos) return;
    const containerRect =
      this.dragContainerRect ??
      this.canvasContainer?.nativeElement?.getBoundingClientRect();
    if (!containerRect) return;

    const x =
      (this.latestDragClientPos.x -
        containerRect.left -
        this.currentTransform.x) /
        this.currentTransform.k -
      this.dragOffset.x;
    const y =
      (this.latestDragClientPos.y -
        containerRect.top -
        this.currentTransform.y) /
        this.currentTransform.k -
      this.dragOffset.y;

    this.pendingDragPos = {x, y};
    const dx = x - this.dragStartNodePos.x;
    const dy = y - this.dragStartNodePos.y;

    if (this.draggedNodeElement) {
      this.draggedNodeElement.style.transform = `translate3d(${dx}px, ${dy}px, 0)`;
    }

    for (const entry of this.dragConnectedEdges) {
      const src = entry.moveSource
        ? {x: entry.baseSourcePos.x + dx, y: entry.baseSourcePos.y + dy}
        : entry.baseSourcePos;
      const tgt = entry.moveTarget
        ? {x: entry.baseTargetPos.x + dx, y: entry.baseTargetPos.y + dy}
        : entry.baseTargetPos;
      const path = this.createBezierPath(src, tgt);
      if (entry.pathEl) {
        entry.pathEl.setAttribute('d', path);
      }
      const cachedEdge = this.edges[entry.index];
      if (cachedEdge) {
        cachedEdge.path = path;
        cachedEdge.sourcePos = src;
        cachedEdge.targetPos = tgt;
      }
    }
  }

  private resetNodeDragState(): void {
    if (this.dragRafId !== null && isPlatformBrowser(this.platformId)) {
      cancelAnimationFrame(this.dragRafId);
      this.dragRafId = null;
    }
    if (this.draggedNodeElement) {
      this.draggedNodeElement.style.transform = '';
      this.draggedNodeElement.classList.remove('is-dragging');
      this.draggedNodeElement = null;
    }
    if (this.dragNodesContainerElement) {
      this.dragNodesContainerElement.classList.remove('is-dragging-node');
      this.dragNodesContainerElement = null;
    }
    this.draggingNodeId = null;
    this.pendingDragPos = null;
    this.latestDragClientPos = null;
    this.dragContainerRect = null;
    this.dragConnectedEdges = [];
  }

  private updateActiveDragWire(event: MouseEvent): void {
    if (!this.dragSourcePort) return;
    const containerRect =
      this.canvasContainer.nativeElement.getBoundingClientRect();

    // Target position is the mouse position in canvas space
    const targetX =
      (event.clientX - containerRect.left - this.currentTransform.x) /
      this.currentTransform.k;
    const targetY =
      (event.clientY - containerRect.top - this.currentTransform.y) /
      this.currentTransform.k;

    const pointerPos: Point = {x: targetX, y: targetY};

    // Source position is the port position
    const sourcePos = this.getPortPosition(
      this.dragSourcePort.stepId,
      this.dragSourcePort.outputName,
      'output',
    );

    if (sourcePos) {
      const sourceType = this.dragSourcePort.type;
      const currentLocked = this.getCurrentLocked();

      const closestCandidate = findClosestMagneticPort(
        pointerPos,
        this.candidateMagneticPorts,
        sourceType,
        currentLocked,
      );

      if (closestCandidate) {
        this.magneticTargetPort = {
          stepId: closestCandidate.stepId,
          inputName: closestCandidate.portName,
          position: closestCandidate.position,
          type: closestCandidate.type,
        };
        this.activeDragWire = {
          path: this.createBezierPath(sourcePos, closestCandidate.position),
        };
      } else {
        this.magneticTargetPort = null;
        this.activeDragWire = {
          path: this.createBezierPath(sourcePos, pointerPos),
        };
      }
    }
  }

  onMouseUp(): void {
    if (this.draggingNodeId) {
      if (this.dragRafId !== null && isPlatformBrowser(this.platformId)) {
        cancelAnimationFrame(this.dragRafId);
        this.dragRafId = null;
      }
      if (this.latestDragClientPos) {
        this.flushNodeDragFrame();
      }
      if (this.pendingDragPos) {
        this.nodePositions[this.draggingNodeId] = this.pendingDragPos;
        if (this.draggedNodeElement) {
          this.draggedNodeElement.style.left = `${this.pendingDragPos.x}px`;
          this.draggedNodeElement.style.top = `${this.pendingDragPos.y}px`;
        }
      }
      this.resetNodeDragState();
      this.updateEdges();
      this.saveHistoryState();
      this.workflowForm.markAsDirty();
    }
    if (this.dragSourcePort) {
      const currentLocked = this.getCurrentLocked();
      if (currentLocked) {
        this.onPortDrop(currentLocked, currentLocked.stepId);
      }
      this.dragSourcePort = null;
      this.activeDragWire = null;
      this.magneticTargetPort = null;
      this.candidateMagneticPorts = [];
    }
  }

  onPortDragStart(event: {
    stepId: string;
    outputName: string;
    mouseEvent: MouseEvent;
  }): void {
    if (this.isReadOnly) {
      return;
    }
    const sourceType = this.getOutputType(event.stepId, event.outputName);
    this.dragSourcePort = {
      stepId: event.stepId,
      outputName: event.outputName,
      type: sourceType,
    };
    this.magneticTargetPort = null;
    this.candidateMagneticPorts = this.collectMagneticCandidatePorts(
      event.stepId,
      event.outputName,
    );
    event.mouseEvent.stopPropagation();
    // Prevent default to avoid text selection while dragging
    event.mouseEvent.preventDefault();
  }

  getDynamicInputs(
    config: any,
    inputsGroup?: FormGroup | null,
  ): Array<{name: string; label: string; type: string}> {
    const dynamicInputs: Array<{
      name: string;
      label: string;
      type: string;
    }> = [];
    if (
      !inputsGroup ||
      !config?.inputs ||
      config.type !== NodeTypes.GENERATE_TEXT
    ) {
      return dynamicInputs;
    }

    const configuredNames = new Set(config.inputs.map((i: any) => i.name));
    const promptVal = inputsGroup.get('prompt')?.value;
    const isPromptLinked =
      config.type === NodeTypes.GENERATE_TEXT &&
      isStepOutputReference(promptVal);

    Object.keys(inputsGroup.controls).forEach(controlName => {
      if (!configuredNames.has(controlName)) {
        if (isPromptLinked) {
          return;
        }
        dynamicInputs.push({
          name: controlName,
          label: controlName,
          type: 'text',
        });
      }
    });

    return dynamicInputs;
  }

  collectMagneticCandidatePorts(
    sourceStepId: string,
    sourceOutputName?: string,
  ): MagneticPortCandidate[] {
    const candidates: MagneticPortCandidate[] = [];
    if (!isPlatformBrowser(this.platformId)) return candidates;

    const sourceType = sourceOutputName
      ? this.getOutputType(sourceStepId, sourceOutputName)
      : null;

    this.stepsArray.controls.forEach(stepControl => {
      const stepId = stepControl.get('stepId')?.value;
      if (!stepId || stepId === sourceStepId) return;

      const stepType = stepControl.get('type')?.value;
      const config = this.getStepConfig(stepType);
      if (!config?.inputs) return;

      const inputsGroup = stepControl.get('inputs') as FormGroup;
      const settingsGroup = stepControl.get('settings') as FormGroup;
      const modelValue = settingsGroup?.get('model')?.value;

      const allInputs = [
        ...config.inputs,
        ...this.getDynamicInputs(config, inputsGroup),
      ];

      allInputs.forEach((input: any) => {
        // Skip candidate if input control is disabled in the form
        if (inputsGroup) {
          const control = inputsGroup.get(input.name);
          if (control?.disabled) {
            return;
          }
        }

        const inputType = this.getInputType(stepControl, input);

        // Skip candidate if type is incompatible
        if (sourceType && !isPortTypeCompatible(sourceType, inputType)) {
          return;
        }

        // Skip candidate if the wire would violate loop topology rules
        if (
          sourceOutputName &&
          !this.isLoopWireAllowed(
            sourceStepId,
            sourceOutputName,
            stepId,
            input.name,
          )
        ) {
          return;
        }

        // Block if this input is already linked to the same source output or full
        if (inputsGroup) {
          const currentVal = inputsGroup.get(input.name)?.value;
          if (
            sourceOutputName &&
            isInputAlreadyLinked(currentVal, sourceStepId, sourceOutputName)
          ) {
            return;
          }

          if (isInputPortFull(currentVal, input.name, modelValue, inputType)) {
            return;
          }
        }

        const portEl = document.querySelector(
          `[data-node-id="${stepId}"][data-port-name="${input.name}"][data-port-type="input"]`,
        );
        if (portEl) {
          const pos = this.getPortPosition(stepId, input.name, 'input');
          if (pos) {
            candidates.push({
              stepId,
              portName: input.name,
              type: inputType,
              position: pos,
            });
          }
        }
      });
    });

    return candidates;
  }

  onPortDrop(
    event: {stepId: string; inputName: string},
    targetStepId: string,
  ): void {
    if (this.dragSourcePort) {
      // Prevent linking to the same node (self-connection)
      if (this.dragSourcePort.stepId === targetStepId) {
        this.dragSourcePort = null;
        this.activeDragWire = null;
        this.magneticTargetPort = null;
        this.candidateMagneticPorts = [];
        return;
      }

      // Connect dragSourcePort to event target
      const stepForm = this.findStepForm(targetStepId);
      if (stepForm) {
        const inputs = stepForm.get('inputs') as FormGroup;
        if (inputs && inputs.contains(event.inputName)) {
          const control = inputs.get(event.inputName);
          const currentVal: StepInputValue = control?.value;
          const newValue: StepOutputReference = {
            step: this.dragSourcePort.stepId,
            output: this.dragSourcePort.outputName,
          };
          if (this.dragSourcePort.stepId === NodeTypes.USER_INPUT) {
            const sourceOutputName = this.dragSourcePort.outputName;
            const definitionControl = this.outputDefinitionsArray.controls.find(
              def => def.get('name')?.value === sourceOutputName,
            );
            const definitionId: string | null =
              definitionControl?.get('id')?.value ?? null;
            if (definitionId) {
              newValue._definitionId = definitionId;
            }
          }

          const stepType = stepForm.get('type')?.value;
          const config = this.getStepConfig(stepType);
          let inputConfig = config?.inputs?.find(
            (i: any) => i.name === event.inputName,
          );
          if (
            !inputConfig &&
            stepType === NodeTypes.GENERATE_TEXT &&
            inputs.contains(event.inputName)
          ) {
            inputConfig = {
              name: event.inputName,
              label: event.inputName,
              type: 'text',
            };
          }
          const inputType = inputConfig
            ? this.getInputType(stepForm, inputConfig)
            : null;

          // Type Compatibility Check: Reject incompatible connections (e.g. TXT source to IMG target)
          const sourceType =
            this.dragSourcePort.type ||
            this.getOutputType(
              this.dragSourcePort.stepId,
              this.dragSourcePort.outputName,
            );
          if (!isPortTypeCompatible(sourceType, inputType)) {
            this.dragSourcePort = null;
            this.activeDragWire = null;
            this.magneticTargetPort = null;
            this.candidateMagneticPorts = [];
            return;
          }

          // Block duplicate same portOut-portIN link, and loop rule violations
          if (
            isInputAlreadyLinked(
              currentVal,
              this.dragSourcePort.stepId,
              this.dragSourcePort.outputName,
            ) ||
            !this.isLoopWireAllowed(
              this.dragSourcePort.stepId,
              this.dragSourcePort.outputName,
              targetStepId,
              event.inputName,
            )
          ) {
            this.dragSourcePort = null;
            this.activeDragWire = null;
            this.magneticTargetPort = null;
            this.candidateMagneticPorts = [];
            return;
          }

          const modelValue = stepForm.get('settings.model')?.value;
          // Block connection if target input port is already full
          if (
            isInputPortFull(currentVal, event.inputName, modelValue, inputType)
          ) {
            this.dragSourcePort = null;
            this.activeDragWire = null;
            this.magneticTargetPort = null;
            this.candidateMagneticPorts = [];
            return;
          }

          const maxAllowed = getMaxAllowedInputs(
            event.inputName,
            modelValue,
            inputType,
          );
          if (maxAllowed > 1) {
            if (Array.isArray(currentVal)) {
              control?.setValue([...currentVal, newValue]);
            } else if (
              currentVal &&
              typeof currentVal === 'object' &&
              Object.keys(currentVal).length > 0
            ) {
              control?.setValue([currentVal, newValue]);
            } else {
              control?.setValue([newValue]);
            }
          } else {
            control?.setValue(newValue);
          }
          control?.markAsDirty();
          this.updateEdges();
          this.saveHistoryState();
        }
      }
      this.dragSourcePort = null;
      this.activeDragWire = null;
      this.magneticTargetPort = null;
      this.candidateMagneticPorts = [];
    }
  }

  onUnlinkInput(event: StepInputUnlinkEvent): void {
    if (this.isReadOnly) return;
    const stepForm = this.findStepForm(event.stepId);
    const control = stepForm?.get('inputs')?.get(event.inputName);
    if (!control) return;
    control.setValue(removeLinkFromInputValue(control.value, event.ref));
    control.markAsDirty();
    this.updateEdges();
    this.saveHistoryState();
  }

  /**
   * Returns the step form group whose `stepId` matches the given id, or null
   * when no such step exists.
   */
  private findStepForm(stepId: string): FormGroup | null {
    return (
      (this.stepsArray.controls.find(c => c.get('stepId')?.value === stepId) as
        | FormGroup
        | undefined) ?? null
    );
  }

  private updateEdges(): void {
    if (this.draggingNodeId) return;
    if (this.initialEdgesTimer !== null) {
      clearTimeout(this.initialEdgesTimer);
      this.initialEdgesTimer = null;
    }
    this.edges = [];
    const linkedOutputs: Record<string, boolean> = {};
    const seenEdgeIds = new Map<string, number>();

    const transformLayer =
      isPlatformBrowser(this.platformId) && this.canvasContent?.nativeElement
        ? (this.canvasContent.nativeElement.querySelector(
            '.transform-layer',
          ) as HTMLElement | null)
        : null;
    const layerRect = transformLayer
      ? transformLayer.getBoundingClientRect()
      : null;
    const portPositionCache = new Map<string, Point | null>();

    const resolveCachedPortPosition = (
      stepId: string,
      portName: string,
      type: 'input' | 'output',
    ): Point | null => {
      const cacheKey = `${type}:${stepId}:${portName}`;
      if (portPositionCache.has(cacheKey)) {
        return portPositionCache.get(cacheKey) ?? null;
      }
      const pos = this.getPortPosition(
        stepId,
        portName,
        type,
        transformLayer,
        layerRect,
      );
      portPositionCache.set(cacheKey, pos);
      return pos;
    };

    // Basic wire computation: iterate over all steps and their inputs
    this.stepsArray.controls.forEach(stepControl => {
      const targetId = stepControl.get('stepId')?.value;
      const targetStatus = stepControl.get('status')?.value;
      const isTargetRunning = targetStatus === StepStatusEnum.RUNNING;
      const inputs = stepControl.get('inputs')?.value;

      if (inputs) {
        Object.keys(inputs).forEach(inputName => {
          let val = inputs[inputName];
          if (!val) return;

          // Normalize to array for easier processing
          if (!Array.isArray(val)) {
            val = [val];
          }

          val.forEach((item: any) => {
            if (item && typeof item === 'object' && item.step && item.output) {
              const sourceId = item.step;
              linkedOutputs[sourceId] = true;

              const sourcePos = resolveCachedPortPosition(
                sourceId,
                item.output,
                'output',
              );
              const targetPos = resolveCachedPortPosition(
                targetId,
                inputName,
                'input',
              );

              if (sourcePos && targetPos) {
                const baseId = `${sourceId}:${item.output}->${targetId}:${inputName}`;
                const count = seenEdgeIds.get(baseId) ?? 0;
                seenEdgeIds.set(baseId, count + 1);
                const id = count === 0 ? baseId : `${baseId}#${count}`;

                this.edges.push({
                  id,
                  sourceId,
                  targetId,
                  sourcePos,
                  targetPos,
                  path: this.createBezierPath(sourcePos, targetPos),
                  color: this.getTypeColor(
                    this.getOutputType(sourceId, item.output),
                  ),
                  isTargetRunning,
                });
              }
            }
          });
        });
      }
    });
    this.linkedOutputStepMap.set(linkedOutputs);
    this.updateLoopEndingVisibility();
  }

  /**
   * Recomputes which steps expose a `loop_ending` output port. A port that
   * becomes visible is wired on the next edge refresh, which the nodes
   * container DOM observer triggers once the port element is rendered.
   */
  private updateLoopEndingVisibility(): void {
    const visible: Record<string, boolean> = {};
    getLoopEndingVisibleStepIds(this.getGraphSteps()).forEach(stepId => {
      visible[stepId] = true;
    });
    this.loopEndingVisibleStepMap.set(visible);
  }

  private getOutputType(stepId: string, outputName: string): string {
    return this.formService.getOutputType(stepId, outputName);
  }

  /**
   * Resolves the port type of a step input. The Loop `linked_items` port is
   * typed by the step's `item_type`; every other input uses its static config.
   */
  private getInputType(
    stepControl: AbstractControl,
    input: {name: string; type: string},
  ): string {
    if (
      stepControl.get('type')?.value === NodeTypes.LOOP &&
      input.name === LOOP_LINKED_ITEMS_INPUT
    ) {
      const settings = stepControl.get('settings') as FormGroup | null;
      return getLoopLinkedItemsInputType(settings?.getRawValue() ?? null);
    }
    return input.type;
  }

  private getPortPosition(
    stepId: string,
    portName: string,
    type: 'input' | 'output',
    cachedTransformLayer?: HTMLElement | null,
    cachedLayerRect?: DOMRect | null,
  ): Point | null {
    if (!isPlatformBrowser(this.platformId)) return null;

    const transformLayer =
      cachedTransformLayer ??
      (this.canvasContent?.nativeElement?.querySelector(
        '.transform-layer',
      ) as HTMLElement | null) ??
      null;
    const layerRect =
      cachedLayerRect ??
      (transformLayer ? transformLayer.getBoundingClientRect() : null);

    // Wait, the port element should have data attributes
    const portEl = document.querySelector(
      `[data-node-id="${stepId}"][data-port-name="${portName}"][data-port-type="${type}"]`,
    );

    if (portEl && transformLayer && layerRect) {
      const portRect = portEl.getBoundingClientRect();

      // The transformLayer has transform: scale(k), so getBoundingClientRect() returns scaled dimensions.
      // To find the unscaled position inside the transform layer:
      const x =
        (portRect.left + portRect.width / 2 - layerRect.left) /
        this.currentTransform.k;
      const y =
        (portRect.top + portRect.height / 2 - layerRect.top) /
        this.currentTransform.k;

      return {x, y};
    }

    // Fallback logic
    if (this.canvasContent?.nativeElement && transformLayer && layerRect) {
      const cardEl = this.canvasContent.nativeElement.querySelector(
        stepId === NodeTypes.USER_INPUT
          ? '.user-input-node'
          : `app-generic-step[data-node-id="${stepId}"] .step-card`,
      );
      if (cardEl) {
        const cardRect = cardEl.getBoundingClientRect();
        const cardLeft =
          (cardRect.left - layerRect.left) / this.currentTransform.k;
        const cardTop =
          (cardRect.top - layerRect.top) / this.currentTransform.k;
        const cardWidth = cardRect.width / this.currentTransform.k;
        const cardHeight = cardRect.height / this.currentTransform.k;

        if (type === 'input') {
          return {x: cardLeft, y: cardTop + cardHeight / 2};
        } else {
          return {x: cardLeft + cardWidth, y: cardTop + cardHeight / 2};
        }
      }
    }

    const nodePos = this.getNodePosition(stepId);
    if (!nodePos) return null;
    const NODE_WIDTH = 400;
    const HEADER_HEIGHT = 54;

    if (type === 'input') {
      return {x: nodePos.x, y: nodePos.y + HEADER_HEIGHT / 2};
    } else {
      return {x: nodePos.x + NODE_WIDTH, y: nodePos.y + HEADER_HEIGHT / 2};
    }
  }

  private createBezierPath(source: Point, target: Point): string {
    // Standard horizontal S-curve
    const dist = Math.abs(target.x - source.x) * 0.5;
    const cp1x = source.x + dist;
    const cp1y = source.y;
    const cp2x = target.x - dist;
    const cp2y = target.y;
    return `M ${source.x},${source.y} C ${cp1x},${cp1y} ${cp2x},${cp2y} ${target.x},${target.y}`;
  }

  resolveMediaUrls(details: any): void {
    if (!details || !details.step_entries) return;

    const stepTypeMap = new Map<string, NodeTypes | string>();
    // In workflow editor, we have the form, so we can get types from there or from the loaded workflow.
    // Ideally we use the current form state to get types, or the workflow definition if available.
    // But details.step_entries has step_id.
    // We can iterate over stepsArray to build the map.
    this.stepsArray.controls.forEach(control => {
      const stepId = control.get('stepId')?.value;
      const type = control.get('type')?.value;
      if (stepId && type) {
        stepTypeMap.set(stepId, type);
      }
    });

    this.mediaResolutionService.resolveMediaUrls(
      details.step_entries,
      stepTypeMap,
      this.mediaUrlMap,
    );
  }

  isImageOutput(stepId: string): boolean {
    const type = this.getStepType(stepId);
    return type === NodeTypes.IMAGE || type === NodeTypes.CROP_IMAGE;
  }

  getStepType(stepId: string): NodeTypes | string | undefined {
    // Check if it's the user input step
    if (stepId === NodeTypes.USER_INPUT) return NodeTypes.USER_INPUT;

    // Find in steps array
    const step = this.stepsArray.controls.find(
      c => c.get('stepId')?.value === stepId,
    );
    return step ? step.get('type')?.value : undefined;
  }

  // ... (rest of the component logic will be updated in subsequent steps)

  getStepConfig(type: string) {
    if (!type) return undefined;
    return (STEP_CONFIGS_MAP as any)[type];
  }

  get isReadOnly(): boolean {
    return this.readonly();
  }

  private enterReadOnlyMode(): void {
    if (!this.readonly()) {
      this.readonly.set(true);
    }
    this.workflowForm?.disable({emitEvent: false});
  }

  private exitReadOnlyMode(): void {
    this.readonly.set(false);
    this.workflowForm?.enable({emitEvent: false});
    this.snapshotMismatch.set(false);
  }

  dismissSnapshotMismatchBanner(): void {
    this.snapshotMismatch.set(false);
  }

  onEditWorkflow(): void {
    if (!this.workflowId || !isPlatformBrowser(this.platformId)) return;
    this.navigateToUrl(`/workflows/edit/${this.workflowId}`);
  }

  protected navigateToUrl(url: string): void {
    window.location.assign(url);
  }

  // ... (rest of the component: ngOnDestroy, initForm, addStepToForm, etc. remains the same)

  addOutput(name = '', type = 'text', id?: string): void {
    if (this.isReadOnly) return;
    this.formService.addOutputDefinition(name, type, id);
    // Programmatic FormArray push/removeAt never marks the form dirty.
    this.workflowForm.markAsDirty();
    if (!isPlatformBrowser(this.platformId)) {
      return;
    }
    if (this.addOutputFitTimer !== null) {
      clearTimeout(this.addOutputFitTimer);
    }
    this.addOutputFitTimer = setTimeout(() => {
      this.addOutputFitTimer = null;
      this.cdr.detectChanges();
      this.ensureUserInputClearsBottomToolbar();
    }, 50);
  }

  private ensureUserInputClearsBottomToolbar(): void {
    if (!this.canvasContainer?.nativeElement || !this.zoomBehavior) {
      return;
    }
    const containerEl = this.canvasContainer.nativeElement as HTMLElement;
    const nodeEl = containerEl.querySelector(
      '.user-input-node',
    ) as HTMLElement | null;
    if (!nodeEl) {
      return;
    }
    const nodeRect = nodeEl.getBoundingClientRect();
    const toolbarEl = containerEl.querySelector(
      '.add-btn-wrapper',
    ) as HTMLElement | null;
    const toolbarRect = toolbarEl?.getBoundingClientRect();
    const containerBottom =
      containerEl.getBoundingClientRect().bottom ||
      containerEl.clientHeight ||
      window.innerHeight ||
      800;
    const safeBottom =
      toolbarRect && toolbarRect.height > 0 && toolbarRect.top > 0
        ? toolbarRect.top - 16
        : containerBottom - 180;
    const overlap = nodeRect.bottom - safeBottom;
    if (overlap <= 0) {
      return;
    }
    if (this.stepsArray.length === 0) {
      this.fitView(200);
      return;
    }
    const targetTransform = d3.zoomIdentity
      .translate(this.currentTransform.x, this.currentTransform.y - overlap)
      .scale(this.currentTransform.k);
    const transformFn = this.zoomBehavior.transform as unknown as (
      transitionOrSelection: unknown,
      transform: d3.ZoomTransform,
    ) => void;
    transformFn(
      d3.select(containerEl).transition().duration(200),
      targetTransform,
    );
  }

  removeOutput(index: number): void {
    if (this.isReadOnly) return;
    this.formService.removeOutputDefinition(index);
    this.workflowForm.markAsDirty();
  }

  // syncOutputs and updateAvailableOutputs removed, handled by service

  private handleOutputRenames(currentDefinitions: any[]) {
    if (this.isLoading) return;

    const prevMap = new Map(this.previousOutputDefinitions.map(d => [d.id, d]));

    currentDefinitions.forEach(newDef => {
      const oldDef = prevMap.get(newDef.id);
      if (oldDef && oldDef.name !== newDef.name) {
        this.formService.updateStepReferences(
          this.stepsArray.controls,
          newDef.id,
          newDef.name,
        );
      }
    });
  }

  openAddStepModal() {
    const dialogRef = this.dialog.open(AddStepModalComponent, {
      width: '600px',
      panelClass: 'node-palette-dialog',
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) this.addStepToForm(result);
    });
  }

  addStepToForm(type: string, existingData?: any) {
    this.formService.addStep(type, existingData);
    this.workflowForm.markAsDirty();
    // Give it a default position near the center of the current view
    setTimeout(() => {
      const stepIndex = this.stepsArray.length - 1;
      const stepId = this.stepsArray.at(stepIndex).get('stepId')?.value;
      if (stepId) {
        if (existingData?.position) {
          this.nodePositions[stepId] = {
            x: existingData.position.x,
            y: existingData.position.y,
          };
        } else {
          // Find view center
          const viewCenterX =
            -this.currentTransform.x / this.currentTransform.k + 200;
          const viewCenterY =
            -this.currentTransform.y / this.currentTransform.k + 200;
          this.nodePositions[stepId] = {x: viewCenterX, y: viewCenterY};
        }
      }
    });
  }

  // createFormGroupFromData removed, handled by service

  cloneStep(index: number) {
    const stepControl = this.stepsArray.at(index);
    if (!stepControl) return;

    const stepData = JSON.parse(JSON.stringify(stepControl.value));

    // Generate new ID and reset status
    stepData.stepId = `node_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`;
    stepData.status = StepStatusEnum.IDLE;
    stepData.outputs = {}; // Reset outputs for the cloned step

    // Reset linked inputs so they don't clone the same exact wires if that's undesired?
    // Actually, preserving them is fine, it will just wire up to the same sources!

    const oldStepId = stepControl.get('stepId')?.value;
    const oldPos = this.nodePositions[oldStepId] || {x: 0, y: 0};

    // Offset the cloned node slightly
    const newPos = {x: oldPos.x + 40, y: oldPos.y + 40};
    this.nodePositions[stepData.stepId] = newPos;
    stepData.position = newPos;

    this.formService.addStep(stepData.type, stepData);
    this.workflowForm.markAsDirty();
    this.saveHistoryState();
  }

  deleteStep(index: number) {
    const deletedStepId = this.formService.deleteStep(index);
    this.formService.updateAfterDelete(); // Trigger update in service
    this.workflowForm.markAsDirty();

    // Update selectedStepIndex
    if (this.selectedStepIndex === index) {
      this.selectedStepIndex = null;
    } else if (
      this.selectedStepIndex !== null &&
      this.selectedStepIndex > index
    ) {
      this.selectedStepIndex--;
    }

    // Clear dependents and node position
    if (deletedStepId) {
      delete this.nodePositions[deletedStepId];
      this.clearDependents(deletedStepId);
    }
    this.saveHistoryState();
    this.updateEdges();
  }

  private clearDependents(deletedStepId: string) {
    this.stepsArray.controls.forEach(stepControl => {
      const inputs = stepControl.get('inputs') as FormGroup;
      if (!inputs) return;

      Object.keys(inputs.controls).forEach(inputKey => {
        const control = inputs.get(inputKey);
        const value = control?.value;

        if (Array.isArray(value)) {
          const newValue = value.filter(
            (v: any) =>
              !(v && typeof v === 'object' && v.step === deletedStepId),
          );
          if (newValue.length !== value.length) {
            control?.setValue(newValue);
            control?.markAsDirty();
            control?.updateValueAndValidity();
          }
        } else if (
          value &&
          typeof value === 'object' &&
          value.step === deletedStepId
        ) {
          control?.setValue(null);
          control?.markAsDirty();
          control?.updateValueAndValidity();
        }
      });
    });
  }

  dropStep(event: CdkDragDrop<string[]>) {
    this.formService.moveStep(event.previousIndex, event.currentIndex);
    this.workflowForm.markAsDirty();

    // Update selectedStepIndex if it was affected
    if (this.selectedStepIndex !== null) {
      if (this.selectedStepIndex === event.previousIndex) {
        this.selectedStepIndex = event.currentIndex;
      } else if (
        event.previousIndex < this.selectedStepIndex &&
        event.currentIndex >= this.selectedStepIndex
      ) {
        this.selectedStepIndex--;
      } else if (
        event.previousIndex > this.selectedStepIndex &&
        event.currentIndex <= this.selectedStepIndex
      ) {
        this.selectedStepIndex++;
      }
    }
  }

  /**
   * Executes the unified workflow validation and persistence pipeline.
   * Reused across save(), run(), and saveAsNewTemplate() to guarantee that
   * any persisted workflow or saved template is a verified, correct working version.
   *
   * @param force - When true, forces a save even if the workflow is pristine.
   * @returns An Observable emitting the validated and saved WorkflowModel, or null if validation/saving failed.
   */
  saveWorkflow(force = false): Observable<WorkflowModel | null> {
    this.submitted = true;
    if (this.workflowForm.invalid) {
      this.workflowForm.markAllAsTouched();
      const loopSourceError =
        this.stepsArray.controls
          .map(stepControl => getLoopSourceErrorMessage(stepControl))
          .find(message => message !== null) ?? null;
      handleErrorSnackbar(
        this.snackBar,
        new Error(
          loopSourceError ??
            'Please fill in all required workflow fields before saving.',
        ),
        'Save workflow',
      );
      return of(null);
    }

    const formValue = this.workflowForm.getRawValue();
    const steps = this.prepareSteps(formValue);

    if (this.hasCycle(steps)) {
      handleErrorSnackbar(
        this.snackBar,
        new Error(
          'Cycle detected in workflow steps. Please fix before saving.',
        ),
        'Save workflow',
      );
      return of(null);
    }

    const loopError = validateLoopTopology(steps);
    if (loopError) {
      handleErrorSnackbar(this.snackBar, new Error(loopError), 'Save workflow');
      return of(null);
    }

    // If form is pristine, not forced, and already has an existing ID, return current state directly
    if (this.workflowForm.pristine && this.workflowId && !force) {
      const currentWorkflow: WorkflowModel = {
        id: this.workflowId,
        name: formValue.name,
        description: formValue.description || '',
        steps: steps,
        userId: formValue.userId || '',
        createdAt:
          (this.workflow as WorkflowModel)?.createdAt ||
          new Date().toISOString(),
        updatedAt:
          (this.workflow as WorkflowModel)?.updatedAt ||
          new Date().toISOString(),
      };
      return of(currentWorkflow);
    }

    this.isLoading = true;
    this.errorMessage = null;

    let request$: Observable<any>;

    if (this.mode === EditorMode.Edit && formValue.id) {
      const updateDto: WorkflowUpdateDto = {
        name: formValue.name,
        description: formValue.description || '',
        steps: steps,
      };
      request$ = this.workflowService.updateWorkflow(formValue.id, updateDto);
    } else {
      const createDto: WorkflowCreateDto = {
        name: formValue.name,
        description: formValue.description || '',
        steps: steps,
      };
      request$ = this.workflowService.createWorkflow(createDto);
    }

    return request$.pipe(
      tap({
        next: response => {
          this.isLoading = false;
          this.workflowForm.markAsPristine();

          // If we were in Create mode, switch to Edit mode with the new ID
          if (this.mode === EditorMode.Create && response && response.id) {
            this.mode = EditorMode.Edit;
            this.workflowId = response.id;
            this.workflowForm.patchValue({id: response.id});
            // Update URL without reloading
            void this.router.navigate(['/workflows', 'edit', response.id], {
              replaceUrl: true,
            });
          }
        },
        error: err => {
          this.isLoading = false;
          console.error('Failed to save workflow', err);
          if (err?.status === 409) {
            this.handleRunsInFlightConflict();
            return;
          }
          const errorMsg =
            err.error?.detail ||
            err.error?.message ||
            'Failed to save workflow.';
          this.errorMessage = errorMsg;
          handleErrorSnackbar(
            this.snackBar,
            {message: errorMsg},
            'Save workflow',
          );
        },
      }),
      map(response => {
        const resultWorkflow: WorkflowModel = {
          id: response?.id || this.workflowId || formValue.id || 'wf-id',
          name: response?.name || formValue.name,
          description: response?.description ?? formValue.description ?? '',
          steps: response?.steps || steps,
          userId: response?.userId ?? formValue.userId ?? '',
          createdAt: response?.createdAt || new Date().toISOString(),
          updatedAt: response?.updatedAt || new Date().toISOString(),
        };
        if (response) {
          // Keep the baseline used for run-snapshot comparisons in sync with
          // the definition that was just persisted.
          this.workflow = resultWorkflow;
          this.displayedWorkflow = resultWorkflow;
        }
        return resultWorkflow;
      }),
      catchError(() => of(null)),
    );
  }

  navigateToExecutionHistory(): void {
    const id = this.workflowId || this.workflowForm?.get('id')?.value;
    this.conflictBannerMessage.set(null);
    if (id) {
      void this.router.navigate(['/workflows', id, 'executions']);
    }
  }

  dismissConflictBanner(): void {
    this.conflictBannerMessage.set(null);
  }

  private handleRunsInFlightConflict(): void {
    const conflictMsg =
      'Cannot save workflow: runs in flight — wait for active/queued runs to finish or cancel them in Execution History.';
    this.errorMessage = conflictMsg;
    this.conflictBannerMessage.set(conflictMsg);

    const snackRef = this.snackBar.open(conflictMsg, 'Open Execution History', {
      duration: 8000,
      panelClass: ['error-snackbar'],
    });
    snackRef?.onAction?.()?.subscribe(() => {
      this.navigateToExecutionHistory();
    });
  }

  saveAsNewTemplate(): void {
    const formValue = this.workflowForm.getRawValue();
    const steps = this.prepareSteps(formValue);

    if (steps.length === 0) {
      handleErrorSnackbar(
        this.snackBar,
        new Error('Cannot save an empty workflow as a template.'),
        'Save template',
      );
      return;
    }

    if (this.hasCycle(steps)) {
      handleErrorSnackbar(
        this.snackBar,
        new Error(
          'Cycle detected in workflow steps. Please fix before saving as template.',
        ),
        'Save template',
      );
      return;
    }

    const loopError = validateLoopTopology(steps);
    if (loopError) {
      handleErrorSnackbar(this.snackBar, new Error(loopError), 'Save template');
      return;
    }

    this.isLoading = true;
    const validationPayload: WorkflowBase = {
      name: formValue.name || 'Template',
      description: formValue.description || '',
      steps: steps,
    };

    this.workflowService.validateWorkflow(validationPayload).subscribe({
      next: () => {
        this.isLoading = false;
        this.openSaveTemplateDialog(validationPayload);
      },
      error: err => {
        this.isLoading = false;
        console.error('Workflow validation failed', err);
        const errorMsg =
          err.error?.detail ||
          err.error?.message ||
          'Workflow validation failed. Please check your workflow structure.';
        handleErrorSnackbar(
          this.snackBar,
          {message: errorMsg},
          'Validate workflow',
        );
      },
    });
  }

  private openSaveTemplateDialog(workflow: WorkflowBase): void {
    const dialogRef = this.dialog.open(SaveTemplateModalComponent, {
      width: '520px',
      data: {
        defaultName: workflow.name || 'Workflow',
        defaultDescription: workflow.description || '',
        steps: workflow.steps,
      },
    });

    dialogRef
      .afterClosed()
      .subscribe((createdTemplate: WorkflowTemplate | null | undefined) => {
        if (!createdTemplate) {
          return;
        }

        handleSuccessSnackbar(
          this.snackBar,
          `Template "${createdTemplate.name}" saved successfully.`,
        );
      });
  }

  save(): void {
    if (this.workflowForm.pristine) return;
    this.saveWorkflow(true).subscribe();
  }

  run(): void {
    if (this.isRunDisabled) {
      return;
    }
    this.saveWorkflow(false).subscribe(savedWorkflow => {
      if (!savedWorkflow) {
        return;
      }
      const userInputStep = savedWorkflow.steps?.find(
        s => s.type === NodeTypes.USER_INPUT,
      );
      if (savedWorkflow.id) {
        this.openRunModal(savedWorkflow.id, userInputStep);
      }
    });
  }

  openWelcomeView(isInitial = false): void {
    this.isInitialWelcome.set(isInitial);
    this.showWelcomeView = true;
  }

  closeWelcomeView(): void {
    if (
      this.isInitialWelcome() &&
      this.mode === EditorMode.Create &&
      this.stepsArray.length === 0
    ) {
      this.goBack();
    } else {
      this.showWelcomeView = false;
    }
  }

  onTemplateSelected(template: WorkflowTemplate | null): void {
    this.showWelcomeView = false;
    const isAppendToWorkflow = !this.isInitialWelcome() && template;

    if (isAppendToWorkflow) {
      this.insertTemplateIntoCanvas(template);
      return;
    }

    this.isInitialWelcome.set(false);
    this.mode = EditorMode.Create;
    this.workflowId = null;
    this.displayedWorkflow = null;

    if (!template) {
      // User selected "Blank workflow"
      this.formService.initForm();
      this.nodePositions = {};
      this.edges = [];
      this.selectedStepIndex = null;
      this.selectedNodeId = null;
      this.loadNodePositions();
      this.saveHistoryState();
      setTimeout(() => {
        this.updateEdges();
        this.fitView(0);
      }, 100);
      return;
    }

    // User selected a predefined or user template on initial welcome
    const templateData = {
      ...template,
      id: '', // Starts as an unsaved new workflow
      name: '',
      description: '',
    };
    this.formService.patchData(templateData);
    this.workflowForm.markAsDirty();

    this.nodePositions = {};
    this.loadNodePositions(template);

    this.selectedStepIndex = null;
    this.selectedNodeId = null;
    this.saveHistoryState();
    setTimeout(() => this.updateEdges(), 100);
  }

  insertTemplateIntoCanvas(template: WorkflowTemplate): void {
    const VERTICAL_MARGIN = 140;

    // 1. Collect existing node IDs & calculate bottom-most Y bounding box
    const existingStepIds = new Set<string>([NodeTypes.USER_INPUT]);
    this.stepsArray.controls.forEach(control => {
      const stepId = control.get('stepId')?.value as string | null;
      if (stepId) {
        existingStepIds.add(stepId);
      }
    });

    let maxExistingBottomY = -Infinity;
    existingStepIds.forEach(id => {
      const pos = this.getNodePosition(id);
      const dims = this.getNodeDimensions(id);
      const bottomY = pos.y + dims.height;
      if (bottomY > maxExistingBottomY) {
        maxExistingBottomY = bottomY;
      }
    });
    if (!Number.isFinite(maxExistingBottomY)) {
      maxExistingBottomY = 540;
    }

    let referenceX: number;
    if (this.stepsArray.controls.length > 0) {
      let minStepX = Infinity;
      this.stepsArray.controls.forEach(control => {
        const stepId = control.get('stepId')?.value as string | null;
        if (stepId) {
          const pos = this.getNodePosition(stepId);
          if (pos.x < minStepX) {
            minStepX = pos.x;
          }
        }
      });
      referenceX = Number.isFinite(minStepX)
        ? minStepX
        : this.getNodePosition(NodeTypes.USER_INPUT).x + 500;
    } else {
      referenceX = this.getNodePosition(NodeTypes.USER_INPUT).x + 500;
    }

    // 2. Merge parameters & insert steps via WorkflowFormService
    const {insertedStepIds, addedDefinitionIds, stepPositionMap} =
      this.formService.insertTemplateData(template, existingStepIds);

    // 3. Calculate top-left anchor of incoming template steps
    let minTemplateX = Infinity;
    let minTemplateY = Infinity;
    insertedStepIds.forEach(stepId => {
      const pos = stepPositionMap[stepId];
      if (pos) {
        if (pos.x < minTemplateX) minTemplateX = pos.x;
        if (pos.y < minTemplateY) minTemplateY = pos.y;
      }
    });
    if (!Number.isFinite(minTemplateX)) minTemplateX = 0;
    if (!Number.isFinite(minTemplateY)) minTemplateY = 0;

    const deltaX = referenceX - minTemplateX;
    const deltaY = maxExistingBottomY + VERTICAL_MARGIN - minTemplateY;

    // 4. Assign new positions to inserted nodes ONLY (existing nodePositions remain untouched)
    insertedStepIds.forEach(stepId => {
      const origPos = stepPositionMap[stepId] || {x: 0, y: 0};
      const newPos: Point = {
        x: origPos.x + deltaX,
        y: origPos.y + deltaY,
      };
      this.nodePositions[stepId] = newPos;

      const control = this.stepsArray.controls.find(
        c => c.get('stepId')?.value === stepId,
      );
      if (control) {
        control.get('position')?.setValue(newPos, {emitEvent: false});
      }
    });

    // 5. Mark dirty, save undo/redo state, trigger 5s highlight, update edges & fit view
    this.workflowForm.markAsDirty();
    this.saveHistoryState();
    this.triggerHighlight(insertedStepIds, addedDefinitionIds);

    setTimeout(() => {
      this.updateEdges();
      this.fitView();
    }, 100);
  }

  fitView(durationMs = 500): void {
    if (
      !isPlatformBrowser(this.platformId) ||
      !this.canvasContainer?.nativeElement ||
      !this.zoomBehavior
    ) {
      return;
    }

    const allNodeIds: string[] = [NodeTypes.USER_INPUT];
    this.stepsArray.controls.forEach(control => {
      const stepId = control.get('stepId')?.value as string | null;
      if (stepId) {
        allNodeIds.push(stepId);
      }
    });

    if (allNodeIds.length === 0) {
      return;
    }

    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;

    allNodeIds.forEach(id => {
      const pos = this.getNodePosition(id);
      const dims = this.getNodeDimensions(id);
      if (pos.x < minX) minX = pos.x;
      if (pos.y < minY) minY = pos.y;
      if (pos.x + dims.width > maxX) maxX = pos.x + dims.width;
      if (pos.y + dims.height > maxY) maxY = pos.y + dims.height;
    });

    if (!Number.isFinite(minX) || !Number.isFinite(minY)) {
      return;
    }

    const boundsWidth = Math.max(maxX - minX, 400);
    const boundsHeight = Math.max(maxY - minY, 400);

    const containerEl = this.canvasContainer.nativeElement as HTMLElement;
    const vw = containerEl.clientWidth || window.innerWidth || 1200;
    const vh = containerEl.clientHeight || window.innerHeight || 800;

    const PADDING_X = 100;
    const PADDING_TOP = 152;
    const PADDING_BOTTOM = 180;

    const availableWidth = Math.max(vw - 2 * PADDING_X, 200);
    const availableHeight = Math.max(vh - PADDING_TOP - PADDING_BOTTOM, 200);

    const scaleX = availableWidth / boundsWidth;
    const scaleY = availableHeight / boundsHeight;
    const rawScale = Math.min(scaleX, scaleY);
    const k = Math.min(Math.max(rawScale, 0.15), 1.0);

    const cx = minX + boundsWidth / 2;
    const cy = minY + boundsHeight / 2;

    const tx = vw / 2 - cx * k;
    const ty = PADDING_TOP + availableHeight / 2 - cy * k;

    const targetTransform = d3.zoomIdentity.translate(tx, ty).scale(k);
    const selection = d3.select(containerEl);

    const transformFn = this.zoomBehavior.transform as unknown as (
      transitionOrSelection: unknown,
      transform: d3.ZoomTransform,
    ) => void;

    if (durationMs > 0) {
      transformFn(selection.transition().duration(durationMs), targetTransform);
    } else {
      transformFn(selection, targetTransform);
    }
  }

  triggerHighlight(stepIds: string[], definitionIds: string[] = []): void {
    if (this.highlightTimer !== null) {
      clearTimeout(this.highlightTimer);
      this.highlightTimer = null;
    }

    this.highlightedNodeIds.set(new Set(stepIds));
    this.highlightedDefinitionIds.set(new Set(definitionIds));

    this.highlightTimer = setTimeout(() => {
      this.highlightedNodeIds.set(new Set());
      this.highlightedDefinitionIds.set(new Set());
      this.highlightTimer = null;
    }, 5000);
  }

  isNodeHighlighted(stepId: string): boolean {
    return this.highlightedNodeIds().has(stepId);
  }

  private getNodeDimensions(nodeId: string): {width: number; height: number} {
    const defaultWidth = 400;
    const defaultHeight = 440;
    if (
      !isPlatformBrowser(this.platformId) ||
      !this.canvasContent?.nativeElement
    ) {
      return {width: defaultWidth, height: defaultHeight};
    }
    const scale = this.currentTransform?.k || 1;
    let el: HTMLElement | null = null;
    if (nodeId === NodeTypes.USER_INPUT) {
      el = this.canvasContent.nativeElement.querySelector('.user-input-node');
    } else {
      el =
        this.canvasContent.nativeElement.querySelector(
          `app-generic-step[data-node-id="${nodeId}"] .step-card`,
        ) ||
        this.canvasContent.nativeElement.querySelector(
          `[data-node-id="${nodeId}"]`,
        );
    }
    if (el) {
      if (el.offsetWidth > 0 && el.offsetHeight > 0) {
        return {
          width: el.offsetWidth,
          height: el.offsetHeight,
        };
      }
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        return {
          width: rect.width / scale,
          height: rect.height / scale,
        };
      }
    }
    return {width: defaultWidth, height: defaultHeight};
  }

  goBack(): void {
    if (this.returnUrl) {
      void this.router.navigateByUrl(this.returnUrl);
    } else {
      void this.router.navigate(['/workflows']);
    }
  }

  private prepareSteps(formValue: any): any[] {
    const steps = formValue.steps.map((step: any) => {
      const newStep = {...step};
      const pos = this.nodePositions[newStep.stepId] || newStep.position;
      if (pos && typeof pos.x === 'number' && typeof pos.y === 'number') {
        newStep.position = {x: pos.x, y: pos.y};
      } else {
        newStep.position = {x: 100, y: 100};
      }
      newStep.collapsed = Boolean(newStep.collapsed);
      if (newStep.inputs) {
        const newInputs = {...newStep.inputs};
        Object.keys(newInputs).forEach(key => {
          const val = newInputs[key];

          if (Array.isArray(val)) {
            // Handle array inputs (e.g. multiple images)
            newInputs[key] = val.map(item => this.cleanInputValue(item));
          } else if (val && typeof val === 'object') {
            // Handle single object inputs
            newInputs[key] = this.cleanInputValue(val);
          }
        });

        if (newStep.type === NodeTypes.GENERATE_VIDEO) {
          delete newInputs['input_audio'];
        }

        // If generate_text step has a linked/non-fixed prompt, do not save dynamic variables
        if (newStep.type === NodeTypes.GENERATE_TEXT) {
          const promptVal = newInputs['prompt'];
          const isPromptFixed = typeof promptVal === 'string';

          if (!isPromptFixed) {
            const baseNames = new Set(
              GENERATE_TEXT_STEP_CONFIG.inputs.map(i => i.name.toLowerCase()),
            );
            Object.keys(newInputs).forEach(k => {
              if (!baseNames.has(k.toLowerCase())) {
                delete newInputs[k];
              }
            });
          }
        }

        newStep.inputs = newInputs;
      }
      if (newStep.settings) {
        const newSettings = {...newStep.settings};
        if (newStep.type === NodeTypes.IMAGE) {
          const mode = newSettings['mode'] || 'generate_image';
          const supportsBrand =
            mode === 'generate_image' || mode === 'edit_image';
          if (!supportsBrand) {
            newSettings['brand_guidelines'] = false;
            newSettings['brand_guideline_id'] = null;
            newSettings['apply_brand_style_on_edit'] = false;
            newSettings['include_brand_reference_assets'] = false;
            newSettings['brand_asset_ids'] = null;
          } else if (!newSettings['brand_guidelines']) {
            newSettings['brand_guideline_id'] = null;
            newSettings['apply_brand_style_on_edit'] = false;
            newSettings['include_brand_reference_assets'] = false;
            newSettings['brand_asset_ids'] = null;
          } else {
            if (mode !== 'edit_image') {
              newSettings['apply_brand_style_on_edit'] = false;
            } else {
              newSettings['apply_brand_style_on_edit'] = Boolean(
                newSettings['apply_brand_style_on_edit'],
              );
            }
            const includeAssets = Boolean(
              newSettings['include_brand_reference_assets'],
            );
            newSettings['include_brand_reference_assets'] = includeAssets;
            newSettings['brand_asset_ids'] =
              includeAssets && Array.isArray(newSettings['brand_asset_ids'])
                ? newSettings['brand_asset_ids']
                : null;
          }
        } else if (newStep.type === NodeTypes.GENERATE_VIDEO) {
          const inputMode = newSettings['input_mode'];
          const incompatibleMode =
            inputMode === 'Frames to Video' || inputMode === 'Extend Video';
          if (!newSettings['brand_guidelines']) {
            newSettings['brand_guideline_id'] = null;
            newSettings['include_brand_reference_assets'] = false;
            newSettings['brand_asset_ids'] = null;
          } else if (incompatibleMode) {
            newSettings['include_brand_reference_assets'] = false;
            newSettings['brand_asset_ids'] = null;
          } else {
            const includeAssets = Boolean(
              newSettings['include_brand_reference_assets'],
            );
            newSettings['include_brand_reference_assets'] = includeAssets;
            newSettings['brand_asset_ids'] =
              includeAssets && Array.isArray(newSettings['brand_asset_ids'])
                ? newSettings['brand_asset_ids']
                : null;
          }
        } else if (
          newStep.type === NodeTypes.GENERATE_TEXT ||
          newStep.type === NodeTypes.GENERATE_AUDIO
        ) {
          if (!newSettings['brand_guidelines']) {
            newSettings['brand_guideline_id'] = null;
          }
        }
        newStep.settings = newSettings;
      }
      return newStep;
    });

    // Transform user input outputs keys from display name to identifier
    const userInputOutputs: any = {};
    if (formValue.userInput && formValue.userInput.outputs) {
      Object.keys(formValue.userInput.outputs).forEach(key => {
        const cleanKey = labelToName(key);
        userInputOutputs[cleanKey] = formValue.userInput.outputs[key];
      });
    }

    const userInputPos =
      this.nodePositions[NodeTypes.USER_INPUT] || formValue.userInput?.position;

    const user_input_step: any = {
      ...formValue.userInput,
      outputs: userInputOutputs,
      stepId: `${NodeTypes.USER_INPUT}`,
      type: NodeTypes.USER_INPUT,
      status: StepStatusEnum.IDLE,
      collapsed: Boolean(formValue.userInput?.collapsed),
    };
    if (
      userInputPos &&
      typeof userInputPos.x === 'number' &&
      typeof userInputPos.y === 'number'
    ) {
      user_input_step.position = {
        x: userInputPos.x,
        y: userInputPos.y,
      };
    } else {
      user_input_step.position = {
        x: 100,
        y: 100,
      };
    }
    return [user_input_step, ...steps];
  }

  /** Detects forward cycles, ignoring Loop `loop_ending` back-edges. */
  private hasCycle(steps: LoopGraphStep[]): boolean {
    return hasForwardCycle(steps);
  }

  private cleanInputValue(val: any): any {
    if (!val || typeof val !== 'object') return val;

    let newVal = {...val};

    // Handle _definitionId removal
    if (newVal._definitionId) {
      const {_definitionId, ...rest} = newVal;
      newVal = rest;
    }

    // Handle user input name transformation (display -> identifier)
    if (newVal.step === NodeTypes.USER_INPUT && newVal.output) {
      newVal = {...newVal, output: labelToName(newVal.output)};
    }

    return newVal;
  }

  openRunModal(workflowId: string, userInputStep: any) {
    const dialogRef = this.dialog.open(RunWorkflowModalComponent, {
      width: '600px',
      data: {userInputStep},
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        this.currentExecutionState = WorkflowRunStatusEnum.RUNNING;
        this.stepsArray.controls.forEach(control => {
          control.patchValue({status: StepStatusEnum.PENDING});
        });

        this.isLoading = true;
        this.workflowService.executeWorkflow(workflowId, result).subscribe({
          next: res => {
            this.enterReadOnlyMode();
            const createdRunId =
              res.run_id ??
              res.runId ??
              res.execution_id ??
              res.executionId ??
              '';
            this.currentExecutionId = createdRunId;
            this.currentExecutionWorkspaceId = null;
            this.currentExecutionState =
              res.status || WorkflowRunStatusEnum.RUNNING;
            this.isLoading = false;
            const isQueued = res.status === WorkflowRunStatusEnum.QUEUED;
            handleSuccessSnackbar(
              this.snackBar,
              isQueued ? 'Workflow run queued!' : 'Workflow execution started!',
            );
            if (createdRunId) {
              this.startPollingExecution(workflowId, createdRunId);
              this.syncRunUrl(createdRunId);
            }
          },
          error: err => {
            console.error('Failed to execute workflow', err);
            this.errorMessage = 'Failed to execute workflow';
            this.isLoading = false;
            handleErrorSnackbar(this.snackBar, err, 'Workflow execution');
          },
        });
      }
    });
  }

  /**
   * Reflects a freshly started run in the URL (same shape as the execution
   * history "snapshot" links) so a reload or shared link reopens the run in
   * read-only mode instead of the editable workflow.
   */
  private syncRunUrl(runId: string): void {
    void this.router
      .navigate([], {
        relativeTo: this.route,
        queryParams: {runId, executionId: runId},
        queryParamsHandling: 'merge',
        replaceUrl: true,
      })
      .catch(err => console.error('Failed to update run URL', err));
  }

  onExecutionSelected(runOrExecutionId: string): void {
    if (!this.workflowId) return;

    this.currentExecutionId = runOrExecutionId;
    this.currentExecutionWorkspaceId = null;
    this.isLoading = true;
    this.snapshotMismatch.set(false);

    this.workflowService
      .getRunDetails(this.workflowId, runOrExecutionId)
      .subscribe({
        next: details => {
          this.handleExecutionUpdate(details);
          const snapshot =
            details.workflow_snapshot ?? details.workflowSnapshot ?? null;
          this.snapshotMismatch.set(
            !!snapshot &&
              !!this.displayedWorkflow &&
              !isSameDefinition(snapshot, this.displayedWorkflow),
          );
          this.isLoading = false;

          const status = details.status ?? details.state;
          if (isNonTerminalRunStatus(status)) {
            this.startPollingExecution(this.workflowId!, runOrExecutionId);
          }
        },
        error: err => {
          console.error('Failed to load run details', err);
          this.snapshotMismatch.set(false);
          handleErrorSnackbar(this.snackBar, err, 'Load run details');
          this.isLoading = false;
        },
      });
  }

  private stopPollingExecution(): void {
    if (this.pollingSubscription) {
      this.pollingSubscription.unsubscribe();
      this.pollingSubscription = undefined;
    }
  }

  private startPollingExecution(workflowId: string, runId: string): void {
    this.stopPollingExecution();

    this.pollingSubscription = this.workflowService
      .pollRunDetails(workflowId, runId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: details => {
          this.handleExecutionUpdate(details);
        },
        error: err => {
          console.error('Polling error', err);
        },
      });
  }

  private handleExecutionUpdate(details: WorkflowRunDetail): void {
    const runStatus = details.status ?? details.state ?? '';
    this.currentExecutionState = runStatus;
    this.currentExecutionWorkspaceId =
      details.workspace_id ?? details.workspaceId ?? null;
    this.executionStepEntries = this.buildStepEntriesFromRunDetails(details);
    this.executionEntries.set(this.executionStepEntries);
    this.updateStepStatuses(this.executionStepEntries);
    this.resolveMediaUrls({step_entries: this.executionStepEntries});

    if (runStatus && !isNonTerminalRunStatus(runStatus)) {
      if (
        runStatus === WorkflowRunStatusEnum.COMPLETED ||
        runStatus === 'SUCCEEDED'
      ) {
        handleSuccessSnackbar(
          this.snackBar,
          'Workflow completed successfully!',
        );
      } else if (runStatus === WorkflowRunStatusEnum.NEEDS_ATTENTION) {
        const errDetail =
          details.last_error_detail ??
          details.lastErrorDetail ??
          'Workflow run paused and needs attention.';
        handleErrorSnackbar(
          this.snackBar,
          {message: errDetail},
          'Workflow Run',
        );
      } else {
        handleErrorSnackbar(
          this.snackBar,
          {message: `Workflow ${runStatus.toLowerCase()}`},
          'Workflow Execution',
        );
      }
    }

    setTimeout(() => this.updateEdges(), 0);
  }

  /**
   * Merges live `step_states` (including `"<step_id>#<n>"` loop iteration keys)
   * into history-based step entries with loop-aware aggregate states.
   */
  private buildStepEntriesFromRunDetails(
    details: WorkflowRunDetail,
  ): StepEntry[] {
    return mergeLiveStepEntries(details, getLoopBodies(this.getGraphSteps()));
  }

  private updateStepStatuses(stepEntries: StepEntry[]): void {
    const statusByStep = new Map<string, string>();
    const outputsByStep = new Map<string, Record<string, unknown>>();

    for (const entry of stepEntries) {
      if (entry.state) {
        statusByStep.set(entry.step_id, entry.state);
      }
      const latestOutputs = getLatestStepOutputs(entry);
      if (Object.keys(latestOutputs).length > 0) {
        outputsByStep.set(entry.step_id, latestOutputs);
      }
    }

    if (statusByStep.size === 0 && outputsByStep.size === 0) {
      return;
    }

    this.stepsArray.controls.forEach(control => {
      const stepId = control.get('stepId')?.value;
      if (!stepId) return;

      const rawState = statusByStep.get(stepId);
      if (rawState) {
        control.patchValue(
          {status: this.mapStepStateToUiStatus(rawState)},
          {emitEvent: false},
        );
      }

      const stepOutputs = outputsByStep.get(stepId);
      if (stepOutputs) {
        const outputsCtrl = control.get('outputs');
        if (outputsCtrl instanceof FormGroup) {
          for (const [key, val] of Object.entries(stepOutputs)) {
            if (outputsCtrl.contains(key)) {
              outputsCtrl.get(key)?.setValue(val, {emitEvent: false});
            } else {
              outputsCtrl.addControl(key, new FormControl(val), {
                emitEvent: false,
              });
            }
          }
        } else {
          control.patchValue({outputs: stepOutputs}, {emitEvent: false});
        }
      }
    });
  }

  private mapStepStateToUiStatus(rawState: string): StepStatusEnum {
    switch (rawState.toUpperCase()) {
      case 'RUNNING':
      case 'IN_PROGRESS':
      case 'STATE_IN_PROGRESS':
        return StepStatusEnum.RUNNING;
      case 'COMPLETED':
      case 'SUCCEEDED':
      case 'STATE_SUCCEEDED':
        return StepStatusEnum.COMPLETED;
      case 'FAILED':
      case 'STATE_FAILED':
      case 'STEP_FAILED':
      case 'NEEDS_ATTENTION':
        return StepStatusEnum.FAILED;
      case 'PENDING':
      case 'QUEUED':
        return StepStatusEnum.PENDING;
      default:
        return StepStatusEnum.IDLE;
    }
  }

  // populateFormFromData and resetFormForNew removed, handled by service patchData and initForm

  // getStepIcon removed, use StepIconPipe in template
}
