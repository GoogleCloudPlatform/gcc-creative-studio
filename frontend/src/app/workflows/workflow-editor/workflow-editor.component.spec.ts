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
  Input,
  NgZone,
  NO_ERRORS_SCHEMA,
  PLATFORM_ID,
} from '@angular/core';
import {
  ComponentFixture,
  TestBed,
  discardPeriodicTasks,
  fakeAsync,
  flush,
  tick,
} from '@angular/core/testing';
import {
  AbstractControl,
  FormBuilder,
  FormGroup,
  ReactiveFormsModule,
} from '@angular/forms';
import {MatDialog} from '@angular/material/dialog';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatInputModule} from '@angular/material/input';
import {MatMenuModule} from '@angular/material/menu';
import {MatSelectModule} from '@angular/material/select';
import {MatSnackBar} from '@angular/material/snack-bar';
import {MatTooltip, MatTooltipModule} from '@angular/material/tooltip';
import {By} from '@angular/platform-browser';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {ActivatedRoute, Router} from '@angular/router';
import {Observable, Subject, of, throwError} from 'rxjs';
import {MediaResolutionService} from '../shared/media-resolution.service';
import {RunFolderService} from '../shared/run-folder.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {FolderPathMap} from '../utils/folder-path.util';
import {collectReferenceEdges} from '../utils/workflow-loop.util';
import {
  DynamicStepRecord,
  EditorMode,
  NodeTypes,
  StepInputUnlinkEvent,
  StepEntry,
  StepOutputReference,
  StepStatusEnum,
  WorkflowRunModel,
  WorkflowTemplate,
  WorkflowRunStatusEnum,
} from '../workflow.models';
import {WorkflowStatusPipe} from '../workflow-status.pipe';
import {WorkflowService} from '../workflow.service';
import {
  loopItemsTextValidator,
  loopLinkedItemsRequiredValidator,
} from './step-components/step-configs/loop-step.config';
import {SaveTemplateModalComponent} from './save-template-modal/save-template-modal.component';
import {WorkflowEditorComponent} from './workflow-editor.component';
import {WorkflowFormService} from './workflow-form.service';
import {WorkflowFolderTreeStore} from './workflow-folder-tree.store';
import {FolderService} from '../../common/services/folder.service';

/** Captures the folder paths the editor forwards to the history sidebar. */
@Component({selector: 'app-step-history-sidebar', template: ''})
class StepHistorySidebarStubComponent {
  @Input() folderPaths: FolderPathMap | null = null;
}

describe('WorkflowEditorComponent - Magnetic Connection Snapping', () => {
  let component: WorkflowEditorComponent;
  let runFolderServiceSpy: jasmine.SpyObj<RunFolderService>;
  let workspaceStateStub: {
    getActiveWorkspaceId: jasmine.Spy<() => number | null>;
  };
  let fixture: ComponentFixture<WorkflowEditorComponent>;
  let formService: WorkflowFormService;
  let fb: FormBuilder;

  beforeEach(async () => {
    const activatedRouteMock = {
      snapshot: {
        paramMap: {
          get: (key: string) => null,
        },
        queryParamMap: {
          get: (key: string) => null,
        },
      },
      queryParams: of({}),
      params: of({}),
      queryParamMap: of({
        get: (key: string) => null,
      }),
      paramMap: of({
        get: (key: string) => null,
      }),
    };

    const routerMock = {
      navigate: jasmine
        .createSpy('navigate')
        .and.returnValue(Promise.resolve(true)),
    };

    const workflowServiceMock = {
      getWorkflow: jasmine.createSpy('getWorkflow').and.returnValue(of(null)),
      getWorkflowById: jasmine
        .createSpy('getWorkflowById')
        .and.returnValue(of(null)),
      createWorkflow: jasmine
        .createSpy('createWorkflow')
        .and.returnValue(of({})),
      updateWorkflow: jasmine
        .createSpy('updateWorkflow')
        .and.returnValue(of({})),
      executeWorkflow: jasmine
        .createSpy('executeWorkflow')
        .and.returnValue(of({})),
      getRunDetails: jasmine.createSpy('getRunDetails').and.returnValue(of({})),
      pollRunDetails: jasmine
        .createSpy('pollRunDetails')
        .and.returnValue(of({})),
      createTemplate: jasmine
        .createSpy('createTemplate')
        .and.returnValue(of({id: 'tpl-1', name: 'Saved Template', steps: []})),
      getUserTemplates: jasmine
        .createSpy('getUserTemplates')
        .and.returnValue(of([])),
      deleteTemplate: jasmine
        .createSpy('deleteTemplate')
        .and.returnValue(of({message: 'Deleted'})),
      getPredefinedTemplates: jasmine
        .createSpy('getPredefinedTemplates')
        .and.returnValue([]),
      validateWorkflow: jasmine
        .createSpy('validateWorkflow')
        .and.returnValue(of({valid: true, message: 'Valid'})),
    };

    const dialogMock = {
      open: jasmine.createSpy('open'),
    };

    const snackBarMock = {
      open: jasmine.createSpy('open'),
    };

    const mediaResolutionMock = {
      resolveMediaUrls: jasmine.createSpy('resolveMediaUrls'),
    };

    runFolderServiceSpy = jasmine.createSpyObj<RunFolderService>(
      'RunFolderService',
      ['resolveFolderPaths'],
    );
    runFolderServiceSpy.resolveFolderPaths.and.returnValue(of(new Map()));
    workspaceStateStub = {
      getActiveWorkspaceId: jasmine
        .createSpy<() => number | null>('getActiveWorkspaceId')
        .and.returnValue(null),
    };

    await TestBed.configureTestingModule({
      declarations: [WorkflowEditorComponent, StepHistorySidebarStubComponent],
      imports: [
        ReactiveFormsModule,
        MatFormFieldModule,
        MatSelectModule,
        MatInputModule,
        MatMenuModule,
        MatTooltipModule,
        NoopAnimationsModule,
        WorkflowStatusPipe,
      ],
      providers: [
        FormBuilder,
        WorkflowFormService,
        {provide: PLATFORM_ID, useValue: 'browser'},
        {provide: ActivatedRoute, useValue: activatedRouteMock},
        {provide: Router, useValue: routerMock},
        {provide: WorkflowService, useValue: workflowServiceMock},
        {provide: MatDialog, useValue: dialogMock},
        {provide: MatSnackBar, useValue: snackBarMock},
        {provide: MediaResolutionService, useValue: mediaResolutionMock},
        {provide: RunFolderService, useValue: runFolderServiceSpy},
        {provide: WorkspaceStateService, useValue: workspaceStateStub},
        {
          provide: FolderService,
          useValue: jasmine.createSpyObj<FolderService>('FolderService', [
            'getFolderTree',
          ]),
        },
      ],
      schemas: [NO_ERRORS_SCHEMA],
    }).compileComponents();

    fb = TestBed.inject(FormBuilder);
    fixture = TestBed.createComponent(WorkflowEditorComponent);
    component = fixture.componentInstance;
    formService = (component as any).formService;
    fixture.detectChanges();
  });

  describe('collapsing nodes in read-only mode', () => {
    beforeEach(() => {
      component.readonly.set(true);
      component.workflowForm.markAsPristine();
    });

    it('flips the user input collapsed value without dirtying the form or pushing history', fakeAsync(() => {
      const updateEdgesSpy = spyOn(component as any, 'updateEdges');
      const control = component.workflowForm.get('userInput.collapsed');
      const initialValue = !!control?.value;
      const initialHistoryLength = component.historyStack.length;

      component.toggleUserInputCollapse(new MouseEvent('click'));
      tick();

      expect(component.isUserInputCollapsed).toBe(!initialValue);
      expect(component.workflowForm.pristine).toBeTrue();
      expect(component.historyStack.length).toBe(initialHistoryLength);
      expect(updateEdgesSpy).toHaveBeenCalled();
    }));

    it('refreshes edges on step collapse change without dirtying the form or pushing history', fakeAsync(() => {
      const updateEdgesSpy = spyOn(component as any, 'updateEdges');
      const initialHistoryLength = component.historyStack.length;

      component.onStepCollapseChange();
      tick();

      expect(component.workflowForm.pristine).toBeTrue();
      expect(component.historyStack.length).toBe(initialHistoryLength);
      expect(updateEdgesSpy).toHaveBeenCalled();
    }));
  });

  it('should initialize component', () => {
    expect(component).toBeTruthy();
    expect(component.dragSourcePort).toBeNull();
    expect(component.magneticTargetPort).toBeNull();
  });

  it('shows the move drag cursor on the workflow parameters header', () => {
    const header = (fixture.nativeElement as HTMLElement).querySelector(
      '.user-input-node .step-header',
    ) as HTMLElement | null;
    expect(header).not.toBeNull();
    expect(getComputedStyle(header as HTMLElement).cursor).toBe('move');
  });

  it('provides the folder tree store at the editor level only', () => {
    const editorStore = fixture.debugElement.injector.get(
      WorkflowFolderTreeStore,
    );
    expect(editorStore).toBeInstanceOf(WorkflowFolderTreeStore);
    expect(TestBed.inject(WorkflowFolderTreeStore, null)).toBeNull();
  });

  it('should initialize dragSourcePort and candidateMagneticPorts on onPortDragStart', () => {
    const mouseEvent = new MouseEvent('mousedown');
    spyOn(mouseEvent, 'stopPropagation');
    spyOn(mouseEvent, 'preventDefault');

    component.onPortDragStart({
      stepId: 'user_input',
      outputName: 'prompt',
      mouseEvent,
    });

    expect(component.dragSourcePort).not.toBeNull();
    expect(component.dragSourcePort?.stepId).toBe('user_input');
    expect(component.dragSourcePort?.outputName).toBe('prompt');
    expect(mouseEvent.stopPropagation).toHaveBeenCalled();
    expect(mouseEvent.preventDefault).toHaveBeenCalled();
  });

  it('should cancel active drag wire when Escape key is pressed', () => {
    component.dragSourcePort = {
      stepId: 'step_1',
      outputName: 'out1',
      type: 'text',
    };
    component.activeDragWire = {path: 'M 0 0 L 10 10'};
    component.magneticTargetPort = {
      stepId: 'step_2',
      inputName: 'in1',
      position: {x: 100, y: 100},
    };

    const escapeEvent = new KeyboardEvent('keydown', {key: 'Escape'});
    component.onDocumentKeydown(escapeEvent);

    expect(component.dragSourcePort).toBeNull();
    expect(component.activeDragWire).toBeNull();
    expect(component.magneticTargetPort).toBeNull();
    expect(component.candidateMagneticPorts.length).toBe(0);
  });

  it('should auto-connect on mouseup when magneticTargetPort is active', () => {
    spyOn(component, 'onPortDrop');

    component.dragSourcePort = {
      stepId: 'step_1',
      outputName: 'out1',
      type: 'text',
    };
    component.magneticTargetPort = {
      stepId: 'step_2',
      inputName: 'prompt',
      position: {x: 200, y: 150},
    };

    component.onMouseUp();

    expect(component.onPortDrop).toHaveBeenCalledWith(
      {stepId: 'step_2', inputName: 'prompt'},
      'step_2',
    );
    expect(component.dragSourcePort).toBeNull();
    expect(component.magneticTargetPort).toBeNull();
    expect(component.activeDragWire).toBeNull();
  });

  it('should clear drag state on mouseup without connecting when no magnetic target is locked', () => {
    spyOn(component, 'onPortDrop');

    component.dragSourcePort = {
      stepId: 'step_1',
      outputName: 'out1',
      type: 'text',
    };
    component.magneticTargetPort = null;

    component.onMouseUp();

    expect(component.onPortDrop).not.toHaveBeenCalled();
    expect(component.dragSourcePort).toBeNull();
    expect(component.activeDragWire).toBeNull();
  });

  it('should return stepId and inputName when magneticTargetPort is set', () => {
    component.magneticTargetPort = {
      stepId: 'step_2',
      inputName: 'prompt',
      position: {x: 200, y: 150},
    };

    expect(component.getCurrentLocked()).toEqual({
      stepId: 'step_2',
      inputName: 'prompt',
    });
  });

  it('should return null from getCurrentLocked when no magnetic target is set', () => {
    component.magneticTargetPort = null;

    expect(component.getCurrentLocked()).toBeNull();
  });

  it('should block self-connection to the same node in onPortDrop', () => {
    component.dragSourcePort = {
      stepId: 'step_1',
      outputName: 'out1',
      type: 'text',
    };

    component.onPortDrop({stepId: 'step_1', inputName: 'in1'}, 'step_1');

    expect(component.dragSourcePort).toBeNull();
    expect(component.activeDragWire).toBeNull();
  });

  it('should block duplicate connection if target input is already linked to the same portOut', () => {
    const step1Form = fb.group({
      stepId: ['step_target'],
      type: ['image'],
      inputs: fb.group({
        prompt: [{step: 'step_source', output: 'prompt_out'}],
      }),
    });
    component.stepsArray.push(step1Form);

    component.dragSourcePort = {
      stepId: 'step_source',
      outputName: 'prompt_out',
      type: 'text',
    };

    component.onPortDrop(
      {stepId: 'step_target', inputName: 'prompt'},
      'step_target',
    );

    expect(component.dragSourcePort).toBeNull();
    expect(step1Form.get('inputs')?.get('prompt')?.value).toEqual({
      step: 'step_source',
      output: 'prompt_out',
    });
  });

  it('should block connection from text source to image target in onPortDrop and clear active drag wire', () => {
    const stepTargetForm = fb.group({
      stepId: ['step_image_node'],
      type: ['image'],
      inputs: fb.group({
        prompt: [''],
        input_images: [null],
      }),
    });
    component.stepsArray.push(stepTargetForm);

    component.dragSourcePort = {
      stepId: 'step_text_node',
      outputName: 'generated_text',
      type: 'text',
    };
    component.activeDragWire = {path: 'M 0 0 L 100 100'};

    component.onPortDrop(
      {stepId: 'step_image_node', inputName: 'input_images'},
      'step_image_node',
    );

    expect(component.dragSourcePort).toBeNull();
    expect(component.activeDragWire).toBeNull();
    expect(component.magneticTargetPort).toBeNull();
    expect(component.candidateMagneticPorts.length).toBe(0);
    // Input must remain null (not connected)
    expect(stepTargetForm.get('inputs')?.get('input_images')?.value).toBeNull();
  });

  it('should allow connection from text source to prompt input in onPortDrop', () => {
    const stepTargetForm = fb.group({
      stepId: ['step_image_node'],
      type: ['image'],
      inputs: fb.group({
        prompt: [''],
        input_images: [null],
      }),
    });
    component.stepsArray.push(stepTargetForm);

    component.dragSourcePort = {
      stepId: 'step_text_node',
      outputName: 'generated_text',
      type: 'text',
    };

    component.onPortDrop(
      {stepId: 'step_image_node', inputName: 'prompt'},
      'step_image_node',
    );

    expect(component.dragSourcePort).toBeNull();
    expect(stepTargetForm.get('inputs')?.get('prompt')?.value as any).toEqual({
      step: 'step_text_node',
      output: 'generated_text',
    });
  });

  it('should keep a canvas-linked user input reference in sync when the parameter is renamed', () => {
    const definitionId = 'def-city';
    const originalName = 'City';
    const renamedName = 'Destination City';
    formService.addOutputDefinition(originalName, 'text', definitionId);

    const promptControl = fb.control<StepOutputReference | null>(null);
    const stepTargetForm = fb.group({
      stepId: ['step_image_node'],
      type: ['image'],
      inputs: fb.group({
        prompt: promptControl,
        input_images: [null],
      }),
    });
    component.stepsArray.push(stepTargetForm);

    component.dragSourcePort = {
      stepId: NodeTypes.USER_INPUT,
      outputName: originalName,
      type: 'text',
    };

    component.onPortDrop(
      {stepId: 'step_image_node', inputName: 'prompt'},
      'step_image_node',
    );

    expect(promptControl.value).toEqual({
      step: NodeTypes.USER_INPUT,
      output: originalName,
      _definitionId: definitionId,
    });

    const definitionControl = component.outputDefinitionsArray.controls.find(
      def => def.get('id')?.value === definitionId,
    );
    expect(component.isLoading).toBeFalse();
    definitionControl?.get('name')?.setValue(renamedName);

    const renamedValue = promptControl.value;
    expect(renamedValue?.output).toBe(renamedName);
    expect(renamedValue?._definitionId).toBe(definitionId);
  });

  it('should allow connection from image source to image input in onPortDrop', () => {
    const stepTargetForm = fb.group({
      stepId: ['step_image_node'],
      type: ['image'],
      inputs: fb.group({
        prompt: [''],
        input_images: [null],
      }),
    });
    component.stepsArray.push(stepTargetForm);

    component.dragSourcePort = {
      stepId: 'step_image_source',
      outputName: 'generated_image',
      type: 'image',
    };

    component.onPortDrop(
      {stepId: 'step_image_node', inputName: 'input_images'},
      'step_image_node',
    );

    expect(component.dragSourcePort).toBeNull();
    expect(
      stepTargetForm.get('inputs')?.get('input_images')?.value as any,
    ).toEqual([
      {
        step: 'step_image_source',
        output: 'generated_image',
      },
    ]);
  });

  it('should block connecting a 3rd image when target input allows maximum 2 images in onPortDrop', () => {
    const stepTargetForm = fb.group({
      stepId: ['step_image_node'],
      type: ['image'],
      settings: fb.group({
        model: ['gemini-2.5-flash-image'],
      }),
      inputs: fb.group({
        prompt: [''],
        input_images: [
          [
            {step: 'source_1', output: 'img_1'},
            {step: 'source_2', output: 'img_2'},
          ],
        ],
      }),
    });
    component.stepsArray.push(stepTargetForm);

    component.dragSourcePort = {
      stepId: 'source_3',
      outputName: 'img_3',
      type: 'image',
    };
    component.activeDragWire = {path: 'M 0 0 L 100 100'};

    component.onPortDrop(
      {stepId: 'step_image_node', inputName: 'input_images'},
      'step_image_node',
    );

    expect(component.dragSourcePort).toBeNull();
    expect(component.activeDragWire).toBeNull();
    // Input must still have only 2 images (3rd image is blocked)
    const currentVal = stepTargetForm.get('inputs')?.get('input_images')?.value;
    expect(currentVal?.length).toBe(2);
    expect(currentVal).toEqual([
      {step: 'source_1', output: 'img_1'},
      {step: 'source_2', output: 'img_2'},
    ]);
  });

  it('should exclude full target input ports in collectMagneticCandidatePorts', () => {
    const stepTargetForm = fb.group({
      stepId: ['step_image_node'],
      type: ['image'],
      settings: fb.group({
        model: ['gemini-2.5-flash-image'],
      }),
      inputs: fb.group({
        prompt: [''],
        input_images: [
          [
            {step: 'source_1', output: 'img_1'},
            {step: 'source_2', output: 'img_2'},
          ],
        ],
      }),
    });
    component.stepsArray.push(stepTargetForm);

    spyOn(document, 'querySelector').and.returnValue({} as any);
    spyOn<any>(component, 'getPortPosition').and.returnValue({x: 100, y: 100});

    const candidates = component.collectMagneticCandidatePorts(
      'source_3',
      'img_3',
    );

    expect(candidates.find(c => c.portName === 'input_images')).toBeUndefined();
  });

  it('should include enabled video input ports and ignore legacy input_audio in collectMagneticCandidatePorts', () => {
    const videoStepForm = fb.group({
      stepId: ['step_video_node'],
      type: [NodeTypes.GENERATE_VIDEO],
      settings: fb.group({
        model: ['gemini-omni-1.2-flash'],
        input_mode: ['Ingredients to Video'],
      }),
      inputs: fb.group({
        prompt: [''],
        input_images: [null],
        input_video: [null],
        input_audio: [null],
      }),
    });
    component.stepsArray.push(videoStepForm);

    spyOn(document, 'querySelector').and.returnValue({} as any);
    spyOn<any>(component, 'getPortPosition').and.returnValue({x: 200, y: 300});

    const videoCandidates = component.collectMagneticCandidatePorts(
      'source_node',
      'generated_video',
    );
    expect(
      videoCandidates.find(c => c.portName === 'input_video'),
    ).toBeDefined();

    const audioCandidates = component.collectMagneticCandidatePorts(
      'source_audio_node',
      'generated_audio',
    );
    expect(
      audioCandidates.find(c => c.portName === 'input_audio'),
    ).toBeUndefined();
  });

  it('should exclude disabled video input ports in collectMagneticCandidatePorts', () => {
    const videoControl = fb.control({value: null, disabled: true});
    const videoStepForm = fb.group({
      stepId: ['step_video_node'],
      type: [NodeTypes.GENERATE_VIDEO],
      settings: fb.group({
        model: ['veo-3.1-generate-001'],
      }),
      inputs: fb.group({
        prompt: [''],
        input_video: videoControl,
      }),
    });
    component.stepsArray.push(videoStepForm);

    spyOn(document, 'querySelector').and.returnValue({} as any);
    spyOn<any>(component, 'getPortPosition').and.returnValue({x: 200, y: 300});

    const videoCandidates = component.collectMagneticCandidatePorts(
      'source_node',
      'generated_video',
    );
    expect(
      videoCandidates.find(c => c.portName === 'input_video'),
    ).toBeUndefined();
  });

  it('should allow up to 3 connections to input_video on Omni 1.2 and reject a 4th in onPortDrop', () => {
    const videoStepForm = fb.group({
      stepId: ['step_video_node'],
      type: [NodeTypes.GENERATE_VIDEO],
      settings: fb.group({
        model: ['gemini-omni-1.2-flash'],
        input_mode: ['Ingredients to Video'],
      }),
      inputs: fb.group({
        prompt: [''],
        input_video: [null],
      }),
    });
    component.stepsArray.push(videoStepForm);

    for (let i = 1; i <= 4; i++) {
      component.dragSourcePort = {
        stepId: `step_video_source_${i}`,
        outputName: 'generated_video',
        type: 'video',
      };
      component.onPortDrop(
        {stepId: 'step_video_node', inputName: 'input_video'},
        'step_video_node',
      );
    }

    expect(component.dragSourcePort).toBeNull();
    expect(
      videoStepForm.get('inputs')?.get('input_video')?.value as any,
    ).toEqual([
      {step: 'step_video_source_1', output: 'generated_video'},
      {step: 'step_video_source_2', output: 'generated_video'},
      {step: 'step_video_source_3', output: 'generated_video'},
    ]);
  });

  it('should strip legacy input_audio on GENERATE_VIDEO steps in addStep, getDynamicInputs, and prepareSteps', () => {
    formService.addStep(NodeTypes.GENERATE_VIDEO, {
      stepId: 'legacy_video_step',
      type: NodeTypes.GENERATE_VIDEO,
      settings: {
        model: 'gemini-omni-1.2-flash',
        input_mode: 'Ingredients to Video',
      },
      inputs: {
        prompt: 'hello',
        input_audio: {step: 'audio_1', output: 'generated_audio'},
      },
      outputs: {generated_video: {type: 'video'}},
    });

    const addedCtrl = component.stepsArray.controls.find(
      c => c.get('stepId')?.value === 'legacy_video_step',
    ) as FormGroup;
    expect(addedCtrl.get('inputs')?.get('input_audio')).toBeNull();

    // Even if a legacy control is present on a FormGroup, getDynamicInputs and prepareSteps ignore it
    (addedCtrl.get('inputs') as FormGroup).addControl(
      'input_audio',
      fb.control({step: 'audio_1', output: 'generated_audio'}),
    );
    const config = component.getStepConfig(NodeTypes.GENERATE_VIDEO);
    expect(
      component.getDynamicInputs(config, addedCtrl.get('inputs') as FormGroup),
    ).toEqual([]);

    const prepared = (component as any).prepareSteps(
      component.workflowForm.getRawValue(),
    );
    const preparedVideo = prepared.find(
      (s: any) => s.stepId === 'legacy_video_step',
    );
    expect(preparedVideo.inputs.input_audio).toBeUndefined();
  });

  it('should support adding video output definition to user input node and connecting it to video input', () => {
    formService.addOutputDefinition('User Video', 'video');
    const lastDef = component.outputDefinitionsArray.at(
      component.outputDefinitionsArray.length - 1,
    );
    expect(lastDef.get('type')?.value).toBe('video');
    expect(lastDef.get('name')?.value).toBe('User Video');

    const stepVideoForm = fb.group({
      stepId: ['step_video_node'],
      type: [NodeTypes.GENERATE_VIDEO],
      inputs: fb.group({
        prompt: [''],
        input_video: [null],
      }),
    });
    component.stepsArray.push(stepVideoForm);

    component.dragSourcePort = {
      stepId: 'user_input',
      outputName: 'User Video',
      type: 'video',
    };

    component.onPortDrop(
      {stepId: 'step_video_node', inputName: 'input_video'},
      'step_video_node',
    );

    expect(
      stepVideoForm.get('inputs')?.get('input_video')?.value as any,
    ).toEqual({
      step: 'user_input',
      output: 'User Video',
      _definitionId: lastDef.get('id')?.value,
    });
  });

  it('should allow connection from text source to dynamic prompt variable input in onPortDrop', () => {
    const textStepForm = fb.group({
      stepId: ['step_text_node'],
      type: [NodeTypes.GENERATE_TEXT],
      inputs: fb.group({
        prompt: ['A <animal> wearing a <hat>'],
        animal: [null],
        hat: [null],
      }),
    });
    component.stepsArray.push(textStepForm);

    component.dragSourcePort = {
      stepId: 'step_text_source',
      outputName: 'generated_text',
      type: 'text',
    };

    component.onPortDrop(
      {stepId: 'step_text_node', inputName: 'animal'},
      'step_text_node',
    );

    expect(component.dragSourcePort).toBeNull();
    expect(textStepForm.get('inputs')?.get('animal')?.value as any).toEqual({
      step: 'step_text_source',
      output: 'generated_text',
    });
  });

  it('should not save dynamic prompt variables in prepareSteps when prompt is linked', () => {
    const formValue = {
      name: 'Test Workflow',
      description: 'Test description',
      userInput: {
        outputs: {},
      },
      steps: [
        {
          stepId: 'text_step_linked',
          type: NodeTypes.GENERATE_TEXT,
          inputs: {
            prompt: {step: 'upstream_step', output: 'generated_text'},
            animal: 'Lion',
            input_images: null,
            input_videos: null,
          },
          settings: {model: 'gemini-3-flash-preview'},
          outputs: {generated_text: {type: 'text'}},
        },
      ],
    };

    const preparedSteps = (component as any).prepareSteps(formValue);
    const textStep = preparedSteps.find(
      (s: any) => s.stepId === 'text_step_linked',
    );
    expect(textStep.inputs.prompt).toEqual({
      step: 'upstream_step',
      output: 'generated_text',
    });
    // 'animal' dynamic variable should be omitted from saved step inputs
    expect(textStep.inputs.animal).toBeUndefined();
    expect(textStep.inputs.input_images).toBeNull();
  });

  it('should return dynamic inputs in getDynamicInputs', () => {
    const config = {
      type: NodeTypes.GENERATE_TEXT,
      inputs: [{name: 'prompt', label: 'Prompt', type: 'text'}],
    };
    const inputsGroup = fb.group({
      prompt: ['A photo of a <animal> and <color> flower'],
      animal: [''],
      color: [''],
    });

    const dynamicInputs = component.getDynamicInputs(config, inputsGroup);
    expect(dynamicInputs).toEqual([
      {name: 'animal', label: 'animal', type: 'text'},
      {name: 'color', label: 'color', type: 'text'},
    ]);
  });

  it('should return empty list in getDynamicInputs when prompt is linked for generate_text', () => {
    const config = {
      type: NodeTypes.GENERATE_TEXT,
      inputs: [{name: 'prompt', label: 'Prompt', type: 'text'}],
    };
    const inputsGroup = fb.group({
      prompt: [{step: 'step_prev', output: 'text_out'}],
      animal: [''],
    });

    const dynamicInputs = component.getDynamicInputs(config, inputsGroup);
    expect(dynamicInputs).toEqual([]);
  });

  describe('Loop Linked Items wiring', () => {
    type StepSeed = {
      stepId: string;
      type: NodeTypes;
      inputs?: DynamicStepRecord;
      settings?: DynamicStepRecord;
    };

    const addStep = (seed: StepSeed): void =>
      formService.addStep(seed.type, {
        stepId: seed.stepId,
        type: seed.type,
        status: StepStatusEnum.IDLE,
        position: {x: 0, y: 0},
        collapsed: false,
        inputs: seed.inputs ?? {},
        outputs: {},
        settings: seed.settings ?? {},
      });

    const findStep = (stepId: string): FormGroup =>
      component.stepsArray.controls.find(
        c => c.get('stepId')?.value === stepId,
      ) as FormGroup;

    const imageRef = (stepId: string): StepOutputReference => ({
      step: stepId,
      output: 'generated_image',
    });

    function addLoop(
      mode: string,
      inputs: DynamicStepRecord = {},
      stepId = 'loop_1',
    ): FormGroup {
      addStep({
        stepId,
        type: NodeTypes.LOOP,
        inputs: {
          folder: null,
          items_text: null,
          linked_items: null,
          loop_ending: null,
          ...inputs,
        },
        settings: {mode, item_type: 'image'},
      });
      return findStep(stepId);
    }

    function addSources(): void {
      ['img_a', 'img_b', 'img_c'].forEach(stepId =>
        addStep({stepId, type: NodeTypes.IMAGE}),
      );
      addStep({stepId: 'vid_a', type: NodeTypes.GENERATE_VIDEO});
      addStep({stepId: 'txt_1', type: NodeTypes.GENERATE_TEXT});
    }

    function drop(sourceStepId: string, outputName: string): void {
      component.dragSourcePort = {stepId: sourceStepId, outputName};
      component.onPortDrop(
        {stepId: 'loop_1', inputName: 'linked_items'},
        'loop_1',
      );
    }

    const linkedItemsValue = (): unknown =>
      findStep('loop_1').get('inputs.linked_items')?.value;

    beforeEach(() => {
      addSources();
    });

    it('appends dropped image outputs to linked_items in link order', () => {
      addLoop('linked_items');

      ['img_a', 'img_b', 'img_c'].forEach(stepId =>
        drop(stepId, 'generated_image'),
      );

      expect(linkedItemsValue()).toEqual([
        imageRef('img_a'),
        imageRef('img_b'),
        imageRef('img_c'),
      ]);
    });

    it('rejects a video output while item_type is image', () => {
      addLoop('linked_items');

      drop('vid_a', 'generated_video');

      expect(linkedItemsValue()).toBeNull();
      expect(component.dragSourcePort).toBeNull();
    });

    it('accepts a video output once item_type is video', () => {
      const loop = addLoop('linked_items');
      loop.get('settings.item_type')?.setValue('video');

      drop('vid_a', 'generated_video');

      expect(linkedItemsValue()).toEqual([
        {step: 'vid_a', output: 'generated_video'},
      ]);
    });

    it('rejects linking the same step output twice', () => {
      addLoop('linked_items', {linked_items: [imageRef('img_a')]});

      drop('img_a', 'generated_image');

      expect(linkedItemsValue()).toEqual([imageRef('img_a')]);
    });

    it('rejects the 101st link', () => {
      const fullLinks = Array.from({length: 100}, (_, index) =>
        imageRef(`img_${index}`),
      );
      addLoop('linked_items', {linked_items: fullLinks});

      drop('img_c', 'generated_image');

      expect((linkedItemsValue() as StepOutputReference[]).length).toBe(100);
    });

    it('appends a wire after existing gallery picks, keeping the order', () => {
      const assetPick = {sourceAssetId: 7, previewUrl: ''};
      addLoop('linked_items', {linked_items: [assetPick]});

      drop('img_a', 'generated_image');

      expect(linkedItemsValue()).toEqual([assetPick, imageRef('img_a')]);
    });

    it('rejects a drop when wires and gallery picks already total 100', () => {
      const mixed = [
        ...Array.from({length: 99}, (_, index) => imageRef(`img_${index}`)),
        {sourceAssetId: 7, previewUrl: ''},
      ];
      addLoop('linked_items', {linked_items: mixed});

      drop('img_c', 'generated_image');

      expect(linkedItemsValue()).toEqual(mixed);
    });

    it('rejects a body step of another loop feeding linked_items', () => {
      addLoop('folder', {loop_ending: imageRef('edit_1')}, 'loop_a');
      addStep({
        stepId: 'edit_1',
        type: NodeTypes.IMAGE,
        inputs: {input_images: [{step: 'loop_a', output: 'current_item'}]},
      });
      addLoop('linked_items');

      drop('edit_1', 'generated_image');

      expect(linkedItemsValue()).toBeNull();
    });

    describe('magnetic candidates', () => {
      beforeEach(() => {
        spyOn(document, 'querySelector').and.returnValue(
          document.createElement('div'),
        );
        spyOn<any>(component, 'getPortPosition').and.returnValue({
          x: 10,
          y: 10,
        });
      });

      const linkedItemsCandidate = (sourceStepId: string, output: string) =>
        component
          .collectMagneticCandidatePorts(sourceStepId, output)
          .find(c => c.stepId === 'loop_1' && c.portName === 'linked_items');

      it('offers linked_items for a matching type with the dynamic port type', () => {
        addLoop('linked_items');
        expect(linkedItemsCandidate('img_a', 'generated_image')?.type).toBe(
          'image',
        );
      });

      it('hides linked_items for a different media type', () => {
        addLoop('linked_items');
        expect(
          linkedItemsCandidate('vid_a', 'generated_video'),
        ).toBeUndefined();
      });

      it('hides linked_items outside Linked Items mode (disabled control)', () => {
        const loop = addLoop('folder');
        loop.get('inputs.linked_items')?.disable();
        expect(
          linkedItemsCandidate('img_a', 'generated_image'),
        ).toBeUndefined();
      });
    });

    describe('save validation', () => {
      let consoleErrorSpy: jasmine.Spy;

      beforeEach(() => {
        consoleErrorSpy = spyOn(console, 'error');
      });

      const expectSaveBlockedWith = (message: string): void => {
        let result: unknown = 'not emitted';
        component.saveWorkflow(true).subscribe(value => (result = value));
        expect(result).toBeNull();
        expect(consoleErrorSpy).toHaveBeenCalledWith(
          'Save workflow error:',
          jasmine.objectContaining({message}),
        );
      };

      it('blocks Save with zero links in Linked Items mode', () => {
        const loop = addLoop('linked_items');
        const linkedItems = loop.get('inputs.linked_items');
        linkedItems?.setValidators(loopLinkedItemsRequiredValidator);
        linkedItems?.updateValueAndValidity();

        expectSaveBlockedWith('Add at least one item to the Loop.');
      });

      it('blocks Save with a separator-only fixed items_text', () => {
        const loop = addLoop('text_input', {items_text: ' , '});
        const itemsText = loop.get('inputs.items_text');
        itemsText?.setValidators(loopItemsTextValidator);
        itemsText?.updateValueAndValidity();

        expectSaveBlockedWith('Enter at least one item.');
      });
    });

    it('drops the upstream -> Loop edge after leaving Text Input mode with a linked items_text', () => {
      spyOn<any>(component, 'getPortPosition').and.returnValue({x: 5, y: 5});
      const loop = addLoop('text_input', {
        items_text: {step: 'txt_1', output: 'generated_text'},
      });
      const textEdgeExists = (): boolean =>
        collectReferenceEdges(component.stepsArray.getRawValue()).some(
          edge =>
            edge.sourceStepId === 'txt_1' && edge.targetStepId === 'loop_1',
        );
      (component as any).updateEdges();
      expect(component.edges.some(e => e.sourceId === 'txt_1')).toBeTrue();
      expect(textEdgeExists()).toBeTrue();

      loop.get('settings.mode')?.setValue('folder');

      expect(textEdgeExists()).toBeFalse();
      expect(component.edges.some(e => e.sourceId === 'txt_1')).toBeFalse();
    });
  });

  describe('Workflow Templates Integration', () => {
    it('should open and close welcome view', () => {
      component.mode = EditorMode.Edit;
      component.openWelcomeView();
      expect(component.showWelcomeView).toBeTrue();

      component.closeWelcomeView();
      expect(component.showWelcomeView).toBeFalse();
    });

    it('should navigate back if closeWelcomeView is called in initial empty create mode', () => {
      component.mode = EditorMode.Create;
      spyOn(component, 'goBack');

      component.closeWelcomeView();

      expect(component.goBack).toHaveBeenCalled();
    });

    it('should not render header when welcome view is showing', () => {
      component.showWelcomeView = true;
      fixture.detectChanges();

      const headerEl = fixture.nativeElement.querySelector(
        'header.header-section',
      );
      expect(headerEl).toBeNull();

      component.showWelcomeView = false;
      fixture.detectChanges();

      const visibleHeaderEl = fixture.nativeElement.querySelector(
        'header.header-section',
      );
      expect(visibleHeaderEl).not.toBeNull();
    });

    it('should not render add-btn-wrapper when welcome view is showing', () => {
      component.mode = EditorMode.Create;
      component.showWelcomeView = true;
      fixture.detectChanges();

      const addBtnWrapper =
        fixture.nativeElement.querySelector('.add-btn-wrapper');
      expect(addBtnWrapper).toBeNull();

      component.showWelcomeView = false;
      fixture.detectChanges();

      const visibleAddBtnWrapper =
        fixture.nativeElement.querySelector('.add-btn-wrapper');
      expect(visibleAddBtnWrapper).not.toBeNull();
    });

    it('should reset canvas when blank workflow is selected', () => {
      component.showWelcomeView = true;
      component.onTemplateSelected(null);

      expect(component.showWelcomeView).toBeFalse();
      expect(component.stepsArray.length).toBe(0);
      expect(component.workflowForm.get('name')?.value).toBe(
        'Untitled Workflow',
      );
    });

    it('should populate form and positions when a template is selected', () => {
      const mockTemplate: any = {
        id: 'tpl-100',
        name: 'Human Model Outfit Editor',
        description: 'Edits suit or dress color',
        steps: [
          {
            stepId: 'user_input',
            type: NodeTypes.USER_INPUT,
            position: {x: 80, y: 150},
            outputs: {model_image: {type: 'image'}},
            inputs: {},
            settings: {},
          },
          {
            stepId: 'gen_text',
            type: NodeTypes.GENERATE_TEXT,
            position: {x: 450, y: 150},
            inputs: {prompt: 'Prompt'},
            outputs: {generated_text: {type: 'text'}},
            settings: {model: 'gemini-3.8-flash', temperature: 0.7},
          },
        ],
      };

      component.onTemplateSelected(mockTemplate);

      expect(component.showWelcomeView).toBeFalse();
      expect(component.workflowForm.get('name')?.value).toBe('');
      expect(component.hasWorkflowName).toBeFalse();
      expect(component.workflowForm.get('description')?.value).toBe('');
      expect(component.nodePositions['gen_text']).toEqual({x: 450, y: 150});
      expect(component.workflowForm.dirty).toBeTrue();
    });

    it('should disable Run button when workflow has no name and enable when name is provided', () => {
      const mockTemplate: any = {
        id: 'tpl-100',
        name: 'Human Model Outfit Editor',
        description: 'Edits suit or dress color',
        steps: [
          {
            stepId: 'user_input',
            type: NodeTypes.USER_INPUT,
            outputs: {model_image: {type: 'image'}},
            inputs: {},
            settings: {},
          },
          {
            stepId: 'gen_text',
            type: NodeTypes.GENERATE_TEXT,
            inputs: {prompt: 'Prompt'},
            outputs: {generated_text: {type: 'text'}},
            settings: {model: 'gemini-3.8-flash', temperature: 0.7},
          },
        ],
      };

      component.onTemplateSelected(mockTemplate);
      fixture.detectChanges();

      expect(component.hasWorkflowName).toBeFalse();
      expect(component.isRunDisabled).toBeTrue();
      const runBtn = fixture.nativeElement.querySelector('#workflow-run-btn');
      expect(runBtn.disabled).toBeTrue();

      // Set only whitespace name
      component.workflowForm.get('name')?.setValue('   ');
      fixture.detectChanges();
      expect(component.hasWorkflowName).toBeFalse();
      expect(component.isRunDisabled).toBeTrue();
      expect(runBtn.disabled).toBeTrue();

      // Set valid name: still disabled while the workflow has never been saved
      component.workflowForm.get('name')?.setValue('My Brand New Workflow');
      fixture.detectChanges();
      expect(component.hasWorkflowName).toBeTrue();
      expect(component.isUnsavedWorkflow).toBeTrue();
      expect(component.isRunDisabled).toBeTrue();
      expect(runBtn.disabled).toBeTrue();

      // Once persisted, Run becomes available
      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-saved-1';
      fixture.detectChanges();
      expect(component.isUnsavedWorkflow).toBeFalse();
      expect(component.isRunDisabled).toBeFalse();
      expect(runBtn.disabled).toBeFalse();
    });

    it('should not call saveWorkflow or createWorkflow when run is called without a workflow name', () => {
      const workflowService = TestBed.inject(WorkflowService);
      (workflowService.createWorkflow as jasmine.Spy).calls.reset();
      spyOn(component, 'saveWorkflow').and.callThrough();

      component.workflowForm.get('name')?.setValue('');
      expect(component.isRunDisabled).toBeTrue();
      component.run();

      expect(component.saveWorkflow).not.toHaveBeenCalled();
      expect(workflowService.createWorkflow).not.toHaveBeenCalled();
    });

    describe('Run on unsaved workflows', () => {
      const runnableTemplate: WorkflowTemplate = {
        id: 'tpl-run-guard',
        name: 'Run Guard Template',
        description: '',
        steps: [
          {
            stepId: 'gen_text',
            type: NodeTypes.GENERATE_TEXT,
            inputs: {prompt: 'Prompt'},
            outputs: {generated_text: {type: 'text'}},
            settings: {model: 'gemini-3.8-flash', temperature: 0.7},
          },
        ],
      } as unknown as WorkflowTemplate;

      beforeEach(() => {
        component.onTemplateSelected(runnableTemplate);
        component.workflowForm.get('name')?.setValue('Unsaved Workflow');
        fixture.detectChanges();
      });

      it('should disable Run in Create mode even with steps and a name', () => {
        expect(component.mode).toBe(EditorMode.Create);
        expect(component.stepsArray.length).toBeGreaterThan(0);
        expect(component.hasWorkflowName).toBeTrue();
        expect(component.isUnsavedWorkflow).toBeTrue();
        expect(component.isRunDisabled).toBeTrue();
        const runBtn = fixture.nativeElement.querySelector('#workflow-run-btn');
        expect(runBtn.disabled).toBeTrue();
      });

      it('should enable Run in Edit mode once the workflow has an id', () => {
        component.mode = EditorMode.Edit;
        component.workflowId = 'wf-existing-1';
        fixture.detectChanges();

        expect(component.isUnsavedWorkflow).toBeFalse();
        expect(component.isRunDisabled).toBeFalse();
        const runBtn = fixture.nativeElement.querySelector('#workflow-run-btn');
        expect(runBtn.disabled).toBeFalse();
      });

      it('should not save, create or navigate when run is called on an unsaved workflow', () => {
        const workflowService = TestBed.inject(WorkflowService);
        const createSpy = workflowService.createWorkflow as jasmine.Spy;
        createSpy.calls.reset();
        const navigateSpy = TestBed.inject(Router).navigate as jasmine.Spy;
        navigateSpy.calls.reset();
        const saveSpy = spyOn(component, 'saveWorkflow').and.callThrough();

        component.run();

        expect(saveSpy).not.toHaveBeenCalled();
        expect(createSpy).not.toHaveBeenCalled();
        expect(navigateSpy).not.toHaveBeenCalled();
      });

      it('should only enable the explanatory tooltip while the workflow is unsaved', () => {
        const tooltipWrapper = fixture.debugElement.query(
          By.css('#workflow-run-btn-wrapper'),
        );
        const tooltip = tooltipWrapper.injector.get(MatTooltip);
        expect(tooltip.message).toBe('Save the workflow before running it');
        expect(tooltip.disabled).toBeFalse();

        component.mode = EditorMode.Edit;
        component.workflowId = 'wf-existing-2';
        fixture.detectChanges();
        expect(tooltip.disabled).toBeTrue();
      });
    });

    it('should open SaveTemplateModalComponent with workflow steps when saveAsNewTemplate succeeds without saving workflow', () => {
      const dialog = TestBed.inject(MatDialog);
      const workflowService = TestBed.inject(WorkflowService);
      (workflowService.createWorkflow as jasmine.Spy).calls.reset();
      (workflowService.updateWorkflow as jasmine.Spy).calls.reset();
      (workflowService.validateWorkflow as jasmine.Spy).calls.reset();
      const createdTemplate = {
        id: 'tmpl-1',
        name: 'My Blueprint',
        description: 'Desc',
        steps: [],
      };
      (dialog.open as jasmine.Spy).and.returnValue({
        afterClosed: () => of(createdTemplate),
      });

      component.saveAsNewTemplate();

      expect(workflowService.validateWorkflow).toHaveBeenCalled();
      expect(workflowService.createWorkflow).not.toHaveBeenCalled();
      expect(workflowService.updateWorkflow).not.toHaveBeenCalled();
      expect(dialog.open).toHaveBeenCalledWith(
        SaveTemplateModalComponent,
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            steps: jasmine.any(Array),
          }),
        }),
      );
    });

    it('should handle when save template dialog is cancelled', () => {
      const dialog = TestBed.inject(MatDialog);
      const workflowService = TestBed.inject(WorkflowService);
      (workflowService.createTemplate as jasmine.Spy).calls.reset();
      (dialog.open as jasmine.Spy).and.returnValue({
        afterClosed: () => of(null),
      });

      component.saveAsNewTemplate();

      expect(dialog.open).toHaveBeenCalled();
      expect(workflowService.createTemplate).not.toHaveBeenCalled();
    });

    it('should not open save template dialog when steps are empty', () => {
      const dialog = TestBed.inject(MatDialog);
      (dialog.open as jasmine.Spy).calls.reset();
      spyOn<any>(component, 'prepareSteps').and.returnValue([]);

      component.saveAsNewTemplate();

      expect(dialog.open).not.toHaveBeenCalled();
    });

    it('should not open save template dialog when cycle is detected', () => {
      const dialog = TestBed.inject(MatDialog);
      (dialog.open as jasmine.Spy).calls.reset();
      spyOn<any>(component, 'hasCycle').and.returnValue(true);

      component.saveAsNewTemplate();

      expect(dialog.open).not.toHaveBeenCalled();
    });

    it('should not open save template dialog when validateWorkflow fails', () => {
      const dialog = TestBed.inject(MatDialog);
      const workflowService = TestBed.inject(WorkflowService);
      (dialog.open as jasmine.Spy).calls.reset();
      (workflowService.validateWorkflow as jasmine.Spy).and.returnValue(
        throwError(() => ({error: {detail: 'Invalid structure'}})),
      );

      component.saveAsNewTemplate();

      expect(dialog.open).not.toHaveBeenCalled();
    });

    it('should not save workflow when form is pristine during save()', () => {
      const workflowService = TestBed.inject(WorkflowService);
      (workflowService.createWorkflow as jasmine.Spy).calls.reset();
      (workflowService.updateWorkflow as jasmine.Spy).calls.reset();
      component.workflowForm.markAsPristine();

      component.save();

      expect(workflowService.createWorkflow).not.toHaveBeenCalled();
      expect(workflowService.updateWorkflow).not.toHaveBeenCalled();
    });
  });

  describe('Node Coordinates Persistence (Workflows & Templates)', () => {
    it('should include node coordinates from nodePositions in prepareSteps for user_input and all steps', () => {
      component.addStepToForm(NodeTypes.IMAGE, {
        stepId: 'step_img_1',
        type: NodeTypes.IMAGE,
        inputs: {prompt: 'test'},
        outputs: {},
        settings: {},
      });

      component.nodePositions = {
        user_input: {x: 120, y: 220},
        step_img_1: {x: 540, y: 310},
      };

      const formValue = component.workflowForm.getRawValue();
      const prepared = (component as any).prepareSteps(formValue);

      const userInputStep = prepared.find(
        (s: any) => s.stepId === 'user_input',
      );
      const imgStep = prepared.find((s: any) => s.stepId === 'step_img_1');

      expect(userInputStep.position).toEqual({x: 120, y: 220});
      expect(imgStep.position).toEqual({x: 540, y: 310});
    });

    it('should load node positions from step.position when loading a workflow from database', () => {
      const savedWorkflow: any = {
        id: 'wf-db-coords',
        name: 'Saved Workflow',
        description: '',
        userId: '1',
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
        steps: [
          {
            stepId: 'user_input',
            type: NodeTypes.USER_INPUT,
            position: {x: 150, y: 250},
            inputs: {},
            outputs: {},
            settings: {definitions: []},
          },
          {
            stepId: 'gen_txt_1',
            type: NodeTypes.GENERATE_TEXT,
            position: {x: 600, y: 250},
            inputs: {prompt: 'hello'},
            outputs: {},
            settings: {model: 'gemini-3-flash-preview', temperature: 0.7},
          },
        ],
      };

      component.displayedWorkflow = savedWorkflow;
      (component as any).loadAndSetData();

      expect(component.nodePositions['user_input']).toEqual({x: 150, y: 250});
      expect(component.nodePositions['gen_txt_1']).toEqual({x: 600, y: 250});
    });

    it('should load node positions from step.position when selecting a user template', () => {
      const userTemplate: any = {
        id: 'tmpl-user-1',
        name: 'User Saved Template',
        description: 'Has step.position on steps',
        steps: [
          {
            stepId: 'user_input',
            type: NodeTypes.USER_INPUT,
            position: {x: 90, y: 140},
            inputs: {},
            outputs: {},
            settings: {definitions: []},
          },
          {
            stepId: 'step_video_1',
            type: NodeTypes.GENERATE_VIDEO,
            position: {x: 490, y: 140},
            inputs: {prompt: 'video prompt'},
            outputs: {},
            settings: {model: 'veo-3.1-generate-001'},
          },
        ],
      };

      component.onTemplateSelected(userTemplate);

      expect(component.nodePositions['user_input']).toEqual({x: 90, y: 140});
      expect(component.nodePositions['step_video_1']).toEqual({x: 490, y: 140});
    });

    it('should mark workflowForm as dirty when node drag ends in onMouseUp so save() persists coordinates', () => {
      const workflowService = TestBed.inject(WorkflowService);
      (workflowService.createWorkflow as jasmine.Spy).calls.reset();

      component.workflowForm.patchValue({name: 'Dirty Drag Workflow'});
      component.workflowForm.markAsPristine();
      expect(component.workflowForm.pristine).toBeTrue();

      // Simulate dragging a node and releasing mouse
      (component as any).draggingNodeId = 'user_input';
      component.nodePositions['user_input'] = {x: 333, y: 444};
      component.onMouseUp();

      expect(component.workflowForm.dirty).toBeTrue();

      component.save();
      expect(workflowService.createWorkflow).toHaveBeenCalledWith(
        jasmine.objectContaining({
          steps: jasmine.arrayContaining([
            jasmine.objectContaining({
              stepId: 'user_input',
              position: {x: 333, y: 444},
            }),
          ]),
        }),
      );
    });
  });

  describe('Template Insertion into Active Canvas', () => {
    const sampleTemplateToInsert: WorkflowTemplate = {
      id: 'tmpl-active-insert',
      name: 'Insertable Template',
      description: 'Template for active workflow insertion',
      steps: [
        {
          stepId: 'user_input',
          type: NodeTypes.USER_INPUT,
          status: StepStatusEnum.IDLE,
          position: {x: 0, y: 0},
          collapsed: false,
          inputs: {},
          outputs: {City: {type: 'text'}},
          settings: {
            definitions: [{id: 'def_city', name: 'City', type: 'text'}],
          },
        },
        {
          stepId: 'inserted_step_1',
          type: NodeTypes.GENERATE_TEXT,
          status: StepStatusEnum.IDLE,
          position: {x: 100, y: 50},
          collapsed: false,
          inputs: {
            prompt: 'Weather in <city>',
            city: {
              step: 'user_input',
              output: 'City',
              _definitionId: 'def_city',
            },
          },
          outputs: {generated_text: {type: 'text'}},
          settings: {model: 'gemini-4-hydrogen'},
        },
        {
          stepId: 'inserted_step_2',
          type: NodeTypes.IMAGE,
          status: StepStatusEnum.IDLE,
          position: {x: 450, y: 120},
          collapsed: false,
          inputs: {
            prompt: {step: 'inserted_step_1', output: 'generated_text'},
          },
          outputs: {generated_image: {type: 'image'}},
          settings: {mode: 'generate_image'},
        },
      ],
    };

    it('should set isInitialWelcome to false when openWelcomeView(false) is called from toolbar', () => {
      component.isInitialWelcome.set(true);
      component.openWelcomeView(false);

      expect(component.isInitialWelcome()).toBeFalse();
      expect(component.showWelcomeView).toBeTrue();
    });

    it('should preserve existing node coordinates and place new template nodes below maxExistingBottomY + 140', fakeAsync(() => {
      // Set up an active workflow with an existing step
      component.isInitialWelcome.set(false);
      component.nodePositions['user_input'] = {x: 100, y: 100};
      formService.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'existing_step',
        type: NodeTypes.GENERATE_TEXT,
        status: StepStatusEnum.IDLE,
        position: {x: 600, y: 200},
        inputs: {},
        outputs: {},
        settings: {},
      });
      component.nodePositions['existing_step'] = {x: 600, y: 200};

      spyOn(component, 'fitView');

      component.onTemplateSelected(sampleTemplateToInsert);

      // Existing node coordinates MUST NOT be modified
      expect(component.nodePositions['user_input']).toEqual({x: 100, y: 100});
      expect(component.nodePositions['existing_step']).toEqual({
        x: 600,
        y: 200,
      });

      // Default fallback node height in test env is 440.
      // existing_step is at y=200 => bottom is 200 + 440 = 640.
      // With VERTICAL_MARGIN = 140, top-most template node (inserted_step_1, minTemplateY=50)
      // must be placed at y = 640 + 140 = 780.
      // inserted_step_2 (orig y=120, dy=+70) must be placed at y = 780 + 70 = 850.
      expect(component.nodePositions['inserted_step_1'].y).toBe(780);
      expect(component.nodePositions['inserted_step_2'].y).toBe(850);

      // Relative X difference between inserted_step_1 (x=100) and inserted_step_2 (x=450) preserved (dx = 350)
      expect(
        component.nodePositions['inserted_step_2'].x -
          component.nodePositions['inserted_step_1'].x,
      ).toBe(350);

      tick(100);
      expect(component.fitView).toHaveBeenCalled();
      tick(5000);
    }));

    it('should highlight newly inserted nodes immediately and clear highlight after 5000ms', fakeAsync(() => {
      component.isInitialWelcome.set(false);
      component.nodePositions['user_input'] = {x: 100, y: 100};
      spyOn(component, 'fitView');

      component.onTemplateSelected(sampleTemplateToInsert);

      // Immediately highlighted
      expect(component.isNodeHighlighted('inserted_step_1')).toBeTrue();
      expect(component.isNodeHighlighted('inserted_step_2')).toBeTrue();
      expect(component.highlightedNodeMap()['inserted_step_1']).toBeTrue();
      expect(component.highlightedNodeMap()['inserted_step_2']).toBeTrue();

      // Still highlighted at 4999ms
      tick(4999);
      expect(component.isNodeHighlighted('inserted_step_1')).toBeTrue();

      // Cleared at 5000ms
      tick(1);
      expect(component.isNodeHighlighted('inserted_step_1')).toBeFalse();
      expect(component.isNodeHighlighted('inserted_step_2')).toBeFalse();
      expect(component.highlightedNodeMap()['inserted_step_1']).toBeUndefined();
      discardPeriodicTasks();
    }));
  });

  describe('Node Collapsed State & Serialization', () => {
    it('should toggle userInput collapsed state, mark form dirty, save history, and update edges', fakeAsync(() => {
      spyOn(component, 'saveHistoryState');
      spyOn<any>(component, 'updateEdges');

      expect(component.isUserInputCollapsed).toBeFalse();

      const mouseEvent = new MouseEvent('click');
      spyOn(mouseEvent, 'stopPropagation');

      component.toggleUserInputCollapse(mouseEvent);

      expect(mouseEvent.stopPropagation).toHaveBeenCalled();
      expect(component.isUserInputCollapsed).toBeTrue();
      expect(
        component.workflowForm.get('userInput.collapsed')?.value,
      ).toBeTrue();
      expect(component.workflowForm.dirty).toBeTrue();
      expect(component.saveHistoryState).toHaveBeenCalled();

      tick(500);
      expect((component as any).updateEdges).toHaveBeenCalled();
      discardPeriodicTasks();
    }));

    it('should mark form dirty, save history, and update edges on step collapse change', fakeAsync(() => {
      spyOn(component, 'saveHistoryState');
      spyOn<any>(component, 'updateEdges');

      component.onStepCollapseChange();

      expect(component.workflowForm.dirty).toBeTrue();
      expect(component.saveHistoryState).toHaveBeenCalled();

      tick(500);
      expect((component as any).updateEdges).toHaveBeenCalled();
      discardPeriodicTasks();
    }));

    it('should save history immediately when a wire is successfully connected', () => {
      spyOn(component, 'saveHistoryState');
      const promptControl = fb.control<StepOutputReference | null>(null);
      const stepTargetForm = fb.group({
        stepId: ['step_image_node'],
        type: ['image'],
        inputs: fb.group({
          prompt: promptControl,
          input_images: [null],
        }),
      });
      component.stepsArray.push(stepTargetForm);
      component.dragSourcePort = {
        stepId: 'step_text_node',
        outputName: 'generated_text',
        type: 'text',
      };

      component.onPortDrop(
        {stepId: 'step_image_node', inputName: 'prompt'},
        'step_image_node',
      );

      expect(promptControl.value).toEqual({
        step: 'step_text_node',
        output: 'generated_text',
      });
      expect(component.saveHistoryState).toHaveBeenCalledTimes(1);
    });

    it('should not save history when a wire drop is rejected', () => {
      spyOn(component, 'saveHistoryState');
      component.dragSourcePort = {
        stepId: 'step_1',
        outputName: 'out1',
        type: 'text',
      };

      component.onPortDrop({stepId: 'step_1', inputName: 'in1'}, 'step_1');

      expect(component.dragSourcePort).toBeNull();
      expect(component.saveHistoryState).not.toHaveBeenCalled();
    });

    it('should serialize collapsed state for user_input and generic steps in prepareSteps', () => {
      component.workflowForm.get('userInput.collapsed')?.setValue(true);

      formService.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'text_step_1',
        type: NodeTypes.GENERATE_TEXT,
        collapsed: true,
        inputs: {},
        outputs: {},
        settings: {},
      });

      formService.addStep(NodeTypes.IMAGE, {
        stepId: 'image_step_1',
        type: NodeTypes.IMAGE,
        collapsed: false,
        inputs: {},
        outputs: {},
        settings: {},
      });

      const rawValue = component.workflowForm.getRawValue();
      const prepared = (component as any).prepareSteps(rawValue);

      const userInputStep = prepared.find(
        (s: any) => s.stepId === NodeTypes.USER_INPUT,
      );
      const textStep = prepared.find((s: any) => s.stepId === 'text_step_1');
      const imageStep = prepared.find((s: any) => s.stepId === 'image_step_1');

      expect(userInputStep.collapsed).toBeTrue();
      expect(textStep.collapsed).toBeTrue();
      expect(imageStep.collapsed).toBeFalse();
    });

    it('should preserve collapsed state when saving as a template', () => {
      const dialog = TestBed.inject(MatDialog);
      (dialog.open as jasmine.Spy).and.returnValue({
        afterClosed: () => of(null),
      });
      const workflowService = TestBed.inject(WorkflowService);
      component.workflowForm.get('userInput.collapsed')?.setValue(true);
      formService.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'collapsed_step',
        type: NodeTypes.GENERATE_TEXT,
        collapsed: true,
        inputs: {prompt: 'Hello'},
        outputs: {},
        settings: {},
      });

      component.saveAsNewTemplate();

      expect(workflowService.validateWorkflow).toHaveBeenCalled();
      const validatedPayload = (
        workflowService.validateWorkflow as jasmine.Spy
      ).calls.mostRecent().args[0];
      const userInput = validatedPayload.steps.find(
        (s: any) => s.stepId === NodeTypes.USER_INPUT,
      );
      const textStep = validatedPayload.steps.find(
        (s: any) => s.stepId === 'collapsed_step',
      );
      expect(userInput.collapsed).toBeTrue();
      expect(textStep.collapsed).toBeTrue();
    });

    it('should calculate port positions using card element bounding box when node is collapsed', () => {
      const transformLayer =
        component.canvasContent.nativeElement.querySelector('.transform-layer');
      const mockCard = document.createElement('div');
      mockCard.className = 'step-card';
      const mockGenericStep = document.createElement('app-generic-step');
      mockGenericStep.setAttribute('data-node-id', 'step_dom_collapsed');
      mockGenericStep.appendChild(mockCard);
      transformLayer.appendChild(mockGenericStep);

      spyOn(transformLayer, 'getBoundingClientRect').and.returnValue({
        left: 100,
        top: 50,
        width: 1000,
        height: 800,
      } as DOMRect);

      spyOn(mockCard, 'getBoundingClientRect').and.returnValue({
        left: 300,
        top: 150,
        width: 400,
        height: 54,
      } as DOMRect);

      const inputPos = (component as any).getPortPosition(
        'step_dom_collapsed',
        'prompt',
        'input',
      );
      const outputPos = (component as any).getPortPosition(
        'step_dom_collapsed',
        'generated_text',
        'output',
      );

      // Relative to layerRect (100, 50) at scale k=1: left=200, top=100, width=400, height=54
      expect(inputPos).toEqual({x: 200, y: 127});
      expect(outputPos).toEqual({x: 600, y: 127});

      transformLayer.removeChild(mockGenericStep);
    });

    it('should fallback to nodePositions when card element is not in DOM yet', () => {
      component.nodePositions['step_collapsed'] = {x: 300, y: 200};

      // When card element is not in DOM, fallback uses NODE_WIDTH=400, HEADER_HEIGHT=54
      const inputPos = (component as any).getPortPosition(
        'step_collapsed',
        'prompt',
        'input',
      );
      const outputPos = (component as any).getPortPosition(
        'step_collapsed',
        'generated_text',
        'output',
      );

      expect(inputPos).toEqual({x: 300, y: 227});
      expect(outputPos).toEqual({x: 700, y: 227});
    });
  });

  describe('onUnlinkInput', () => {
    /** Private editor members the specs need to stub or observe. */
    interface WorkflowEditorInternals {
      updateEdges(): void;
      getPortPosition(
        stepId: string,
        portName: string,
        portType: string,
      ): {x: number; y: number} | null;
    }

    const imageStepId = 'image_step_1';
    const inputName = 'input_images';
    const refA: StepOutputReference = {
      step: 'src_a',
      output: 'generated_image',
    };
    const refB: StepOutputReference = {
      step: 'src_b',
      output: 'generated_image',
    };
    const unlinkEvent: StepInputUnlinkEvent = {
      stepId: imageStepId,
      inputName,
      ref: refA,
    };
    let editorInternals: WorkflowEditorInternals;

    /** Looks the control up by step id; undo rebuilds the steps array. */
    function findInputControl(): AbstractControl | null {
      const stepForm = component.stepsArray.controls.find(
        control => control.get('stepId')?.value === imageStepId,
      );
      return stepForm?.get(`inputs.${inputName}`) ?? null;
    }

    beforeEach(() => {
      editorInternals = component as unknown as WorkflowEditorInternals;
      spyOn(editorInternals, 'getPortPosition').and.returnValue({x: 5, y: 5});
      formService.addStep(NodeTypes.IMAGE, {
        stepId: imageStepId,
        type: NodeTypes.IMAGE,
        collapsed: false,
        inputs: {[inputName]: [refA, refB]},
        outputs: {},
        settings: {},
      });
      editorInternals.updateEdges();
      component.saveHistoryState();
    });

    it('removes only the selected reference from the input', () => {
      component.onUnlinkInput(unlinkEvent);

      expect(findInputControl()?.value).toEqual([refB]);
    });

    it('marks the input control as dirty', () => {
      component.onUnlinkInput(unlinkEvent);

      expect(findInputControl()?.dirty).toBeTrue();
    });

    it('calls updateEdges', () => {
      const updateEdgesSpy = spyOn(
        editorInternals,
        'updateEdges',
      ).and.callThrough();

      component.onUnlinkInput(unlinkEvent);

      expect(updateEdgesSpy).toHaveBeenCalled();
    });

    it('calls saveHistoryState once', () => {
      const saveHistoryStateSpy = spyOn(
        component,
        'saveHistoryState',
      ).and.callThrough();

      component.onUnlinkInput(unlinkEvent);

      expect(saveHistoryStateSpy).toHaveBeenCalledTimes(1);
    });

    it('drops the edge count by 1', () => {
      const edgeCountBefore = component.edges.length;

      component.onUnlinkInput(unlinkEvent);

      expect(component.edges.length).toBe(edgeCountBefore - 1);
    });

    it('restores the reference on undo', fakeAsync(() => {
      const edgeCountBefore = component.edges.length;
      component.onUnlinkInput(unlinkEvent);

      component.undo();
      tick(500);

      expect(findInputControl()?.value).toEqual([refA, refB]);
      expect(component.edges.length).toBe(edgeCountBefore);
      discardPeriodicTasks();
    }));

    it('does nothing in read-only mode', () => {
      component.readonly.set(true);
      const updateEdgesSpy = spyOn(editorInternals, 'updateEdges');
      const saveHistoryStateSpy = spyOn(component, 'saveHistoryState');

      component.onUnlinkInput(unlinkEvent);

      const control = findInputControl();
      expect(control?.value).toEqual([refA, refB]);
      expect(control?.dirty).toBeFalse();
      expect(updateEdgesSpy).not.toHaveBeenCalled();
      expect(saveHistoryStateSpy).not.toHaveBeenCalled();
    });
  });

  describe('step card readonly state', () => {
    it('passes the readonly state to the step cards', () => {
      formService.addStep(NodeTypes.IMAGE, {
        stepId: 'image_step_mode',
        type: NodeTypes.IMAGE,
        inputs: {},
        outputs: {},
        settings: {},
      });
      component.isLoading = false;
      component.readonly.set(true);
      fixture.detectChanges();

      // Step cards are not declared in this TestBed, so the bound input lands
      // on the host element as its `readOnly` DOM property.
      const stepCard = fixture.nativeElement.querySelector(
        'app-generic-step[data-node-id="image_step_mode"]',
      ) as (HTMLElement & {readOnly: boolean}) | null;
      expect(stepCard).not.toBeNull();
      expect(stepCard?.readOnly).toBeTrue();
    });
  });

  describe('Runs in Flight (HTTP 409) & Workflow Run Polling', () => {
    it('should surface runs-in-flight conflict banner on HTTP 409 when saving workflow and navigate to Execution History', () => {
      const workflowService = TestBed.inject(WorkflowService);
      const router = TestBed.inject(Router);
      (workflowService.updateWorkflow as jasmine.Spy).and.returnValue(
        throwError(() => ({
          status: 409,
          error: {detail: 'Active runs in flight'},
        })),
      );

      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-conflict-1';
      component.workflowForm.patchValue({
        id: 'wf-conflict-1',
        name: 'Updated Name',
      });
      component.workflowForm.markAsDirty();

      component.save();
      fixture.detectChanges();

      expect(component.conflictBannerMessage()).toContain('runs in flight');
      expect(component.conflictBannerMessage()).toContain('Execution History');
      expect(component.errorMessage).toContain('runs in flight');

      const bannerEl = fixture.nativeElement.querySelector(
        '#runs-in-flight-conflict-banner',
      );
      expect(bannerEl).not.toBeNull();

      component.navigateToExecutionHistory();
      expect(component.conflictBannerMessage()).toBeNull();
      expect(router.navigate).toHaveBeenCalledWith([
        '/workflows',
        'wf-conflict-1',
        'executions',
      ]);
    });

    it('should map step_states from getRunDetails onto step form controls and start polling while run is non-terminal', () => {
      const workflowService = TestBed.inject(WorkflowService);
      component.workflowId = 'wf-run-1';
      formService.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'step_text_1',
        type: NodeTypes.GENERATE_TEXT,
        status: StepStatusEnum.IDLE,
        inputs: {},
        outputs: {},
        settings: {},
      });
      formService.addStep(NodeTypes.IMAGE, {
        stepId: 'step_img_1',
        type: NodeTypes.IMAGE,
        status: StepStatusEnum.IDLE,
        inputs: {},
        outputs: {},
        settings: {},
      });

      const runDetail = {
        id: 'run-101',
        workflow_id: 'wf-run-1',
        status: 'step_failed',
        step_states: {
          step_text_1: {
            status: 'COMPLETED',
            attempts: 1,
            outputs: {generated_text: 'Cached text output'},
            last_error: null,
          },
          step_img_1: {
            status: 'RUNNING',
            attempts: 2,
            outputs: {},
            last_error: {
              category: 'TRANSIENT',
              detail: '503 Service Unavailable',
            },
          },
        },
      };

      (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
        of(runDetail),
      );
      (workflowService.pollRunDetails as jasmine.Spy).and.returnValue(
        of({
          ...runDetail,
          status: 'completed',
          step_states: {
            ...runDetail.step_states,
            step_img_1: {
              status: 'COMPLETED',
              attempts: 2,
              outputs: {generated_image: 999},
              last_error: null,
            },
          },
        }),
      );

      component.onExecutionSelected('run-101');

      expect(workflowService.getRunDetails).toHaveBeenCalledWith(
        'wf-run-1',
        'run-101',
      );
      expect(workflowService.pollRunDetails).toHaveBeenCalledWith(
        'wf-run-1',
        'run-101',
      );

      const textStepCtrl = component.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'step_text_1',
      );
      const imgStepCtrl = component.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'step_img_1',
      );
      expect(textStepCtrl?.get('status')?.value).toBe(StepStatusEnum.COMPLETED);
      expect(textStepCtrl?.get('outputs')?.value).toEqual({
        generated_text: 'Cached text output',
      });
      expect(imgStepCtrl?.get('status')?.value).toBe(StepStatusEnum.COMPLETED);
      expect(imgStepCtrl?.get('outputs')?.value).toEqual({
        generated_image: 999,
      });
    });

    it('should keep terminal run status and not push history when polling updates step statuses', fakeAsync(() => {
      const workflowService = TestBed.inject(WorkflowService);
      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-run-terminal';
      formService.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'step_text_1',
        type: NodeTypes.GENERATE_TEXT,
        status: StepStatusEnum.IDLE,
        inputs: {},
        outputs: {},
        settings: {},
      });
      tick(600);

      (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
        of({
          id: 'run-terminal',
          workflow_id: 'wf-run-terminal',
          status: WorkflowRunStatusEnum.COMPLETED,
          step_states: {
            step_text_1: {
              status: 'COMPLETED',
              attempts: 1,
              outputs: {generated_text: 'Final text'},
              last_error: null,
            },
          },
        }),
      );
      const historyLengthBeforeUpdate = component.historyStack.length;

      component.onExecutionSelected('run-terminal');
      tick(600);

      const textStepCtrl = component.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'step_text_1',
      );
      expect(component.currentExecutionState).toBe(
        WorkflowRunStatusEnum.COMPLETED,
      );
      expect(component.historyStack.length).toBe(historyLengthBeforeUpdate);
      expect(textStepCtrl?.get('status')?.value).toBe(StepStatusEnum.COMPLETED);
      flush();
      discardPeriodicTasks();
    }));

    describe('Loop workflows', () => {
      function addLoopWorkflow(): void {
        formService.addStep(NodeTypes.LOOP, {
          stepId: 'loop_1',
          type: NodeTypes.LOOP,
          status: StepStatusEnum.IDLE,
          inputs: {
            folder: 42,
            loop_ending: {step: 'gen_image', output: 'loop_ending'},
          },
          outputs: {},
          settings: {mode: 'folder', item_type: 'image'},
        });
        formService.addStep(NodeTypes.IMAGE, {
          stepId: 'gen_image',
          type: NodeTypes.IMAGE,
          status: StepStatusEnum.IDLE,
          inputs: {input_images: {step: 'loop_1', output: 'current_item'}},
          outputs: {},
          settings: {mode: 'edit_image'},
        });
      }

      const loopRunDetail = {
        id: 'run-loop',
        workflow_id: 'wf-loop',
        status: 'running',
        step_states: {
          loop_1: {
            status: 'COMPLETED',
            inputs: {mode: 'folder', folder_name: 'Photos', item_type: 'image'},
            outputs: {items: [101, 102], total_iterations: 2},
          },
          'gen_image#0': {
            status: 'COMPLETED',
            inputs: {input_images: 101},
            outputs: {generated_image: [501]},
          },
          'gen_image#1': {status: 'RUNNING'},
        },
      };

      it('groups iteration keys into history and keeps the Loop running', () => {
        const workflowService = TestBed.inject(WorkflowService);
        component.workflowId = 'wf-loop';
        addLoopWorkflow();
        (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
          of(loopRunDetail),
        );
        (workflowService.pollRunDetails as jasmine.Spy).and.returnValue(
          of(loopRunDetail),
        );

        component.onExecutionSelected('run-loop');

        const genImage = component.getStepExecution('gen_image');
        expect(genImage?.history.length).toBe(1);
        expect(genImage?.total_iterations).toBe(2);
        expect(component.getStepExecution('gen_image#0')).toBeNull();

        const loopCtrl = component.stepsArray.controls.find(
          c => c.get('stepId')?.value === 'loop_1',
        );
        const imgCtrl = component.stepsArray.controls.find(
          c => c.get('stepId')?.value === 'gen_image',
        );
        expect(loopCtrl?.get('status')?.value).toBe(StepStatusEnum.RUNNING);
        expect(imgCtrl?.get('status')?.value).toBe(StepStatusEnum.RUNNING);
        expect(imgCtrl?.get('outputs.generated_image')?.value).toEqual([501]);
      });

      it('opens the history sidebar for a step with execution data', () => {
        const workflowService = TestBed.inject(WorkflowService);
        component.workflowId = 'wf-loop';
        addLoopWorkflow();
        (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
          of(loopRunDetail),
        );
        (workflowService.pollRunDetails as jasmine.Spy).and.returnValue(
          of(loopRunDetail),
        );
        component.onExecutionSelected('run-loop');

        const imgIndex = component.stepsArray.controls.findIndex(
          c => c.get('stepId')?.value === 'gen_image',
        );
        component.readonly.set(true);
        component.onStepClick(imgIndex, 'gen_image');

        expect(component.historySidebarStep()?.type).toBe(NodeTypes.IMAGE);
        expect(component.historySidebarStep()?.mode).toBe('edit_image');
        expect(component.historySidebarEntry()?.step_id).toBe('gen_image');

        component.closeHistorySidebar();
        expect(component.historySidebarEntry()).toBeNull();
      });

      it('does not open the sidebar without execution data', () => {
        addLoopWorkflow();
        component.onStepClick(0, 'loop_1');
        expect(component.historySidebarStep()).toBeNull();
        expect(component.selectedNodeId).toBe('loop_1');
      });

      it('does not treat the loop_ending back-edge as a cycle', () => {
        addLoopWorkflow();
        const steps = component.stepsArray.getRawValue();
        expect(component['hasCycle'](steps)).toBeFalse();
      });

      describe('Loop Ending port visibility', () => {
        function addOutsideImageStep(inputs: Record<string, unknown>): void {
          formService.addStep(NodeTypes.IMAGE, {
            stepId: 'outside_image',
            type: NodeTypes.IMAGE,
            status: StepStatusEnum.IDLE,
            inputs,
            outputs: {},
            settings: {mode: 'generate_image'},
          });
        }

        it('shows the port for steps inside a loop body', () => {
          addLoopWorkflow();
          component['updateEdges']();
          const visibleMap = component.loopEndingVisibleStepMap();
          expect(visibleMap['gen_image']).toBeTrue();
          expect(visibleMap['loop_1']).toBeUndefined();
        });

        it('hides the port for steps outside any loop body', () => {
          addLoopWorkflow();
          addOutsideImageStep({prompt: 'static prompt'});
          component['updateEdges']();
          expect(
            component.loopEndingVisibleStepMap()['outside_image'],
          ).toBeUndefined();
        });

        it('shows the port for an outside step whose loop_ending is wired', () => {
          addLoopWorkflow();
          addOutsideImageStep({prompt: 'static prompt'});
          const loopCtrl = component.stepsArray.controls.find(
            c => c.get('stepId')?.value === 'loop_1',
          );
          loopCtrl
            ?.get('inputs.loop_ending')
            ?.setValue({step: 'outside_image', output: 'loop_ending'});
          component['updateEdges']();
          expect(
            component.loopEndingVisibleStepMap()['outside_image'],
          ).toBeTrue();
        });

        it('hides the port for every step when there is no loop', () => {
          addOutsideImageStep({prompt: 'static prompt'});
          component['updateEdges']();
          expect(component.loopEndingVisibleStepMap()).toEqual({});
        });
      });
    });
  });

  describe('history sidebar folder paths', () => {
    const RUN_WORKSPACE_ID = 42;
    const ACTIVE_WORKSPACE_ID = 7;
    const STEP_ID = 'gen_image';

    const buildEntry = (folderIds: number[]): StepEntry => ({
      step_id: STEP_ID,
      state: 'COMPLETED',
      history: folderIds.map(id => ({
        step_inputs: {output_folder: id},
        step_outputs: {},
      })),
    });

    /** Opens the sidebar on `entry` and lets the folder id watcher react. */
    const inspect = (entry: StepEntry): void => {
      component.executionEntries.set([entry]);
      component.historySidebarStep.set({
        stepId: STEP_ID,
        type: NodeTypes.IMAGE,
        title: STEP_ID,
        mode: null,
      });
      refresh();
    };

    const refresh = (): void => {
      TestBed.flushEffects();
      fixture.detectChanges();
    };

    const sidebarStub = (): StepHistorySidebarStubComponent | null => {
      const debugEl = fixture.debugElement.query(
        By.directive(StepHistorySidebarStubComponent),
      );
      return (
        (debugEl?.componentInstance as StepHistorySidebarStubComponent) ?? null
      );
    };

    const selectRun = (workspaceId: number | null): void => {
      component.workflowId = 'wf-1';
      (
        TestBed.inject(WorkflowService).getRunDetails as jasmine.Spy
      ).and.returnValue(
        of({
          id: 'run-1',
          workflow_id: 'wf-1',
          workspace_id: workspaceId,
          status: WorkflowRunStatusEnum.COMPLETED,
          step_entries: [],
        }),
      );
      component.onExecutionSelected('run-1');
    };

    beforeEach(() => {
      component.workflowRun = null;
      workspaceStateStub.getActiveWorkspaceId.and.returnValue(
        ACTIVE_WORKSPACE_ID,
      );
      selectRun(RUN_WORKSPACE_ID);
    });

    it('resolves sorted unique folder ids in the loaded run workspace', () => {
      const resolved: FolderPathMap = new Map([
        [3, 'Shoes'],
        [9, 'Shoes / Summer'],
      ]);
      runFolderServiceSpy.resolveFolderPaths.and.returnValue(of(resolved));

      inspect(buildEntry([9, 3, 9]));

      expect(runFolderServiceSpy.resolveFolderPaths).toHaveBeenCalledOnceWith(
        [3, 9],
        RUN_WORKSPACE_ID,
      );
      const folderPaths = component.folderPaths();
      expect(folderPaths).toEqual(resolved);
      expect(sidebarStub()?.folderPaths).toBe(folderPaths);
    });

    it('does not request folder paths when the step has no folder ids', () => {
      inspect(buildEntry([]));

      expect(runFolderServiceSpy.resolveFolderPaths).not.toHaveBeenCalled();
      expect(component.folderPaths().size).toBe(0);
    });

    it('does not refetch when a polling update keeps the same folder ids', () => {
      inspect(buildEntry([3]));
      component.executionEntries.set([buildEntry([3, 3])]);
      refresh();

      expect(runFolderServiceSpy.resolveFolderPaths).toHaveBeenCalledTimes(1);
    });

    it('cancels a pending request when the folder ids change', () => {
      const firstResponse = new Subject<FolderPathMap>();
      const secondResponse = new Subject<FolderPathMap>();
      let firstSubscribed = false;
      const firstRequest = new Observable<FolderPathMap>(subscriber => {
        firstSubscribed = true;
        const subscription = firstResponse.subscribe(subscriber);
        return () => {
          firstSubscribed = false;
          subscription.unsubscribe();
        };
      });
      runFolderServiceSpy.resolveFolderPaths.and.returnValues(
        firstRequest,
        secondResponse,
      );

      inspect(buildEntry([3]));
      expect(firstSubscribed).toBeTrue();

      component.executionEntries.set([buildEntry([3, 5])]);
      refresh();
      expect(firstSubscribed).toBeFalse();

      const secondPaths: FolderPathMap = new Map([
        [3, 'Shoes'],
        [5, 'Hats'],
      ]);
      firstResponse.next(new Map([[3, 'Stale']]));
      secondResponse.next(secondPaths);

      expect(runFolderServiceSpy.resolveFolderPaths).toHaveBeenCalledTimes(2);
      expect(component.folderPaths()).toEqual(secondPaths);
    });

    it('keeps the existing folder paths when the request fails', () => {
      const knownPaths: FolderPathMap = new Map([[3, 'Shoes']]);
      component.folderPaths.set(knownPaths);
      runFolderServiceSpy.resolveFolderPaths.and.returnValue(
        throwError(() => new Error('boom')),
      );

      inspect(buildEntry([5]));

      expect(runFolderServiceSpy.resolveFolderPaths).toHaveBeenCalledTimes(1);
      expect(component.folderPaths()).toBe(knownPaths);
    });

    it('falls back to the active workspace without an opened run', () => {
      selectRun(null);
      component.workflowRun = null;
      workspaceStateStub.getActiveWorkspaceId.and.returnValue(
        ACTIVE_WORKSPACE_ID,
      );

      inspect(buildEntry([3]));

      expect(runFolderServiceSpy.resolveFolderPaths).toHaveBeenCalledOnceWith(
        [3],
        ACTIVE_WORKSPACE_ID,
      );
    });
  });

  describe('Read-only mode', () => {
    type EditorWithProtected = Omit<
      WorkflowEditorComponent,
      'displayedWorkflow'
    > & {
      navigateToUrl: (url: string) => void;
      draggingNodeId: string | null;
      currentTransform: {x: number; y: number; k: number};
      displayedWorkflow: DynamicStepRecord | null;
    };

    const getEditor = (): EditorWithProtected =>
      component as unknown as EditorWithProtected;

    it('enters read-only mode with disabled pristine form when runId query param is present', () => {
      const route = TestBed.inject(ActivatedRoute) as unknown as {
        queryParamMap: Observable<{get: (key: string) => string | null}>;
        paramMap: Observable<{get: (key: string) => string | null}>;
      };
      route.paramMap = of({
        get: (key: string) => (key === 'id' ? 'wf-1' : null),
      });
      route.queryParamMap = of({
        get: (key: string) => (key === 'runId' ? 'run-99' : null),
      });

      component.ngOnInit();

      expect(component.isReadOnly).toBeTrue();
      expect(component.workflowForm.disabled).toBeTrue();
      expect(component.workflowForm.pristine).toBeTrue();
    });

    it('exits read-only mode when the runId query param is removed', () => {
      const route = TestBed.inject(ActivatedRoute) as unknown as {
        queryParamMap: Observable<{get: (key: string) => string | null}>;
      };
      const queryParams$ = new Subject<{
        get: (key: string) => string | null;
      }>();
      route.queryParamMap = queryParams$;

      component.ngOnInit();
      queryParams$.next({
        get: (key: string) => (key === 'runId' ? 'run-99' : null),
      });
      expect(component.readonly()).toBeTrue();
      expect(component.workflowForm.disabled).toBeTrue();

      component.snapshotMismatch.set(true);
      queryParams$.next({get: () => null});

      expect(component.readonly()).toBeFalse();
      expect(component.workflowForm.enabled).toBeTrue();
      expect(component.snapshotMismatch()).toBeFalse();
    });

    it('never enters read-only mode in Create mode', () => {
      expect(component.mode).toBe(EditorMode.Create);
      expect(component.isReadOnly).toBeFalse();
      expect(component.workflowForm.enabled).toBeTrue();
    });

    it('enters read-only mode after executeWorkflow succeeds in openRunModal', () => {
      const dialog = TestBed.inject(MatDialog);
      const workflowService = TestBed.inject(WorkflowService);
      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-exec-1';
      (dialog.open as jasmine.Spy).and.returnValue({
        afterClosed: () => of({prompt: 'hello'}),
      });
      (workflowService.executeWorkflow as jasmine.Spy).and.returnValue(
        of({execution_id: 'exec-1'}),
      );

      component.openRunModal(component.workflowId, {});

      expect(component.isReadOnly).toBeTrue();
      expect(component.workflowForm.disabled).toBeTrue();
    });

    it('syncs the URL to the new run after executeWorkflow succeeds', () => {
      const dialog = TestBed.inject(MatDialog);
      const workflowService = TestBed.inject(WorkflowService);
      const navigateSpy = TestBed.inject(Router).navigate as jasmine.Spy;
      navigateSpy.calls.reset();
      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-exec-2';
      (dialog.open as jasmine.Spy).and.returnValue({
        afterClosed: () => of({prompt: 'hello'}),
      });
      (workflowService.executeWorkflow as jasmine.Spy).and.returnValue(
        of({run_id: 'run-42'}),
      );

      component.openRunModal(component.workflowId, {});

      expect(navigateSpy).toHaveBeenCalledWith(
        [],
        jasmine.objectContaining({
          queryParams: {runId: 'run-42', executionId: 'run-42'},
          queryParamsHandling: 'merge',
          replaceUrl: true,
        }),
      );
    });

    it('stays editable when executeWorkflow fails or run modal is cancelled', () => {
      const dialog = TestBed.inject(MatDialog);
      const workflowService = TestBed.inject(WorkflowService);
      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-exec-2';

      (dialog.open as jasmine.Spy).and.returnValue({
        afterClosed: () => of(null),
      });
      component.openRunModal(component.workflowId, {});
      expect(component.isReadOnly).toBeFalse();

      (dialog.open as jasmine.Spy).and.returnValue({
        afterClosed: () => of({prompt: 'hello'}),
      });
      (workflowService.executeWorkflow as jasmine.Spy).and.returnValue(
        throwError(() => new Error('Run failed')),
      );
      component.openRunModal(component.workflowId, {});
      expect(component.isReadOnly).toBeFalse();
    });

    it('hides Templates/Run/Save and shows Edit workflow button that calls navigateToUrl', () => {
      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-edit-42';
      component.isLoading = false;
      component.showWelcomeView = false;
      component.readonly.set(true);
      fixture.detectChanges();

      const hostEl = fixture.nativeElement as HTMLElement;
      const editBtn = hostEl.querySelector(
        '#workflow-edit-btn',
      ) as HTMLElement | null;
      expect(editBtn).not.toBeNull();
      expect(hostEl.querySelector('#workflow-run-btn')).toBeNull();
      expect(hostEl.querySelector('#workflow-save-btn')).toBeNull();
      expect(hostEl.querySelector('#workflow-templates-btn')).toBeNull();

      const navigateSpy = spyOn(getEditor(), 'navigateToUrl');
      component.onEditWorkflow();
      expect(navigateSpy).toHaveBeenCalledOnceWith(
        '/workflows/edit/wf-edit-42',
      );
    });

    it('keeps user-input node visible with add/remove disabled in read-only mode', () => {
      component.isLoading = false;
      component.showWelcomeView = false;
      component.addOutput();
      component.readonly.set(true);
      fixture.detectChanges();

      const hostEl = fixture.nativeElement as HTMLElement;
      const userInputNode = hostEl.querySelector('.user-input-node');
      expect(userInputNode).not.toBeNull();
      expect(userInputNode?.classList.contains('readonly-node')).toBeTrue();

      const addParamBtn = userInputNode?.querySelector(
        'button[mat-stroked-button]',
      ) as HTMLButtonElement | null;
      const removeParamBtn = userInputNode?.querySelector(
        '.definition-row button[color="warn"]',
      ) as HTMLButtonElement | null;
      expect(addParamBtn?.disabled).toBeTrue();
      expect(removeParamBtn?.disabled).toBeTrue();
    });

    it('keeps Fit View enabled and disables Undo, Redo, and Add Node in read-only mode', () => {
      component.isLoading = false;
      component.showWelcomeView = false;
      component.historyStack = ['s0', 's1', 's2'];
      component.historyIndex = 1;
      component.readonly.set(true);
      fixture.detectChanges();

      const hostEl = fixture.nativeElement as HTMLElement;
      const fitViewBtn = hostEl.querySelector(
        '#workflow-fit-view-btn',
      ) as HTMLButtonElement | null;
      const undoBtn = hostEl.querySelector(
        '#workflow-undo-btn',
      ) as HTMLButtonElement | null;
      const redoBtn = hostEl.querySelector(
        '#workflow-redo-btn',
      ) as HTMLButtonElement | null;
      const addNodeBtn = hostEl.querySelector('#workflow-add-node-btn') as
        | (HTMLElement & {disabled: boolean})
        | null;

      expect(fitViewBtn?.disabled).toBeFalse();
      expect(undoBtn?.disabled).toBeTrue();
      expect(redoBtn?.disabled).toBeTrue();
      expect(addNodeBtn?.disabled).toBeTrue();
    });

    it('toggles historySidebarStep on step click in read-only mode and is a no-op in edit mode', () => {
      formService.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'step_click_1',
        type: NodeTypes.GENERATE_TEXT,
        inputs: {},
        outputs: {},
        settings: {},
      });
      const entries: StepEntry[] = [
        {
          step_id: 'step_click_1',
          state: StepStatusEnum.COMPLETED,
          history: [],
        },
      ];
      component.executionStepEntries = entries;
      component.executionEntries.set(entries);

      component.readonly.set(false);
      component.onStepClick(0, 'step_click_1');
      expect(component.historySidebarStep()).toBeNull();

      component.readonly.set(true);
      component.onStepClick(0, 'step_click_1');
      expect(component.historySidebarStep()?.stepId).toBe('step_click_1');

      component.onStepClick(0, 'step_click_1');
      expect(component.historySidebarStep()).toBeNull();
    });

    it('ignores node drag in read-only mode and outside .step-header, and drags from .step-header in edit mode', () => {
      const card = document.createElement('div');
      const header = document.createElement('div');
      header.className = 'step-header';
      const body = document.createElement('div');
      body.className = 'step-body';
      card.appendChild(header);
      card.appendChild(body);
      document.body.appendChild(card);

      try {
        const makeEvent = (target: HTMLElement): MouseEvent =>
          ({
            target,
            button: 0,
            currentTarget: card,
            clientX: 100,
            clientY: 100,
            stopPropagation: jasmine.createSpy('stopPropagation'),
          }) as unknown as MouseEvent;

        component.readonly.set(true);
        component.onNodeMouseDown(makeEvent(header), 'step_1');
        expect(getEditor().draggingNodeId).toBeNull();

        component.readonly.set(false);
        component.onNodeMouseDown(makeEvent(body), 'step_1');
        expect(getEditor().draggingNodeId).toBeNull();

        component.onNodeMouseDown(makeEvent(header), 'step_1');
        expect(getEditor().draggingNodeId).toBe('step_1');
      } finally {
        card.remove();
      }
    });

    it('does not change currentTransform on canvas double-click', () => {
      component.isLoading = false;
      component.showWelcomeView = false;
      fixture.detectChanges();

      const canvas = fixture.nativeElement.querySelector(
        '.canvas-content',
      ) as HTMLElement | null;
      const {x, y, k} = getEditor().currentTransform;
      canvas?.dispatchEvent(new MouseEvent('dblclick', {bubbles: true}));

      const after = getEditor().currentTransform;
      expect({x: after.x, y: after.y, k: after.k}).toEqual({x, y, k});
    });

    it('shows snapshot mismatch banner when snapshot differs, hides when same or missing, and hides on dismiss', () => {
      const workflowService = TestBed.inject(WorkflowService);
      component.isLoading = false;
      component.showWelcomeView = false;
      component.workflowId = 'wf-snap-1';
      const currentWorkflow: DynamicStepRecord = {
        steps: [
          {
            stepId: 'step_1',
            type: NodeTypes.GENERATE_TEXT,
            inputs: {},
            settings: {model: 'gemini-2.5-flash'},
          },
        ],
      };
      getEditor().displayedWorkflow = currentWorkflow;

      // Snapshot differs -> banner shown
      (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
        of({
          id: 'run-diff',
          status: WorkflowRunStatusEnum.COMPLETED,
          step_entries: [],
          workflow_snapshot: {
            steps: [
              {
                stepId: 'step_1',
                type: NodeTypes.GENERATE_TEXT,
                inputs: {},
                settings: {model: 'gemini-2.0-flash'},
              },
            ],
          },
        }),
      );
      component.onExecutionSelected('run-diff');
      fixture.detectChanges();

      const hostEl = fixture.nativeElement as HTMLElement;
      expect(component.snapshotMismatch()).toBeTrue();
      const banner = hostEl.querySelector(
        '#workflow-snapshot-mismatch-banner',
      ) as HTMLElement | null;
      expect(banner).not.toBeNull();
      // Rendered in the right-anchored overlay, stacked under the header.
      const bannerLayer = banner?.closest('.editor-banners') as HTMLElement;
      const header = hostEl.querySelector('header.header-section') as Element;
      const overlay = bannerLayer.closest('.editor-top-right') as HTMLElement;
      expect(overlay).not.toBeNull();
      expect(header.closest('.editor-top-right')).toBe(overlay);
      expect(getComputedStyle(overlay).position).toBe('absolute');
      const headerRect = header.getBoundingClientRect();
      const layerRect = bannerLayer.getBoundingClientRect();
      expect(layerRect.top).toBeGreaterThanOrEqual(headerRect.bottom);
      expect(Math.round(layerRect.right)).toBe(Math.round(headerRect.right));

      // Dismiss banner -> hidden
      const dismissBtn = hostEl.querySelector(
        '#dismiss-snapshot-mismatch-banner-btn',
      ) as HTMLButtonElement | null;
      dismissBtn?.click();
      fixture.detectChanges();
      expect(component.snapshotMismatch()).toBeFalse();
      expect(
        hostEl.querySelector('#workflow-snapshot-mismatch-banner'),
      ).toBeNull();

      // Snapshot matches -> hidden
      (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
        of({
          id: 'run-same',
          status: WorkflowRunStatusEnum.COMPLETED,
          step_entries: [],
          workflow_snapshot: currentWorkflow,
        }),
      );
      component.onExecutionSelected('run-same');
      fixture.detectChanges();
      expect(component.snapshotMismatch()).toBeFalse();

      // Snapshot missing -> hidden
      (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
        of({
          id: 'run-empty',
          status: WorkflowRunStatusEnum.COMPLETED,
          step_entries: [],
        }),
      );
      component.onExecutionSelected('run-empty');
      fixture.detectChanges();
      expect(component.snapshotMismatch()).toBeFalse();
    });

    it('clears a previous snapshot mismatch when loading the selected run fails', () => {
      const workflowService = TestBed.inject(WorkflowService);
      (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
        throwError(() => new Error('boom')),
      );
      component.workflowId = 'wf-1';
      component.snapshotMismatch.set(true);

      component.onExecutionSelected('run-failing');

      expect(component.snapshotMismatch()).toBeFalse();
    });

    it('clears a previous snapshot mismatch while the selected run is loading', () => {
      const workflowService = TestBed.inject(WorkflowService);
      (workflowService.getRunDetails as jasmine.Spy).and.returnValue(
        new Subject(),
      );
      component.workflowId = 'wf-1';
      component.snapshotMismatch.set(true);

      component.onExecutionSelected('run-pending');

      expect(component.snapshotMismatch()).toBeFalse();
    });

    it('compares run snapshots against the latest saved definition after a save', () => {
      const workflowService = TestBed.inject(WorkflowService);
      const savedSteps = [
        {
          stepId: 'step_1',
          type: NodeTypes.GENERATE_TEXT,
          inputs: {},
          settings: {model: 'gemini-2.5-flash'},
        },
      ];
      getEditor().displayedWorkflow = {
        steps: [{...savedSteps[0], settings: {model: 'gemini-2.0-flash'}}],
      };
      (workflowService.updateWorkflow as jasmine.Spy).and.returnValue(
        of({
          id: 'wf-saved-1',
          name: 'Saved',
          description: '',
          steps: savedSteps,
          userId: 'u1',
          createdAt: '2026-01-01T00:00:00Z',
          updatedAt: '2026-01-01T00:00:00Z',
        }),
      );
      component.mode = EditorMode.Edit;
      component.workflowId = 'wf-saved-1';
      component.workflowForm.patchValue({id: 'wf-saved-1', name: 'Saved'});

      component.saveWorkflow(true).subscribe();

      const getRunDetails = workflowService.getRunDetails as jasmine.Spy;
      getRunDetails.and.returnValue(
        of({
          id: 'run-latest',
          status: WorkflowRunStatusEnum.COMPLETED,
          step_entries: [],
          workflow_snapshot: {steps: savedSteps},
        }),
      );
      component.onExecutionSelected('run-latest');
      expect(component.snapshotMismatch()).toBeFalse();

      getRunDetails.and.returnValue(
        of({
          id: 'run-older',
          status: WorkflowRunStatusEnum.COMPLETED,
          step_entries: [],
          workflow_snapshot: {
            steps: [{...savedSteps[0], settings: {model: 'gemini-2.0-flash'}}],
          },
        }),
      );
      component.onExecutionSelected('run-older');
      expect(component.snapshotMismatch()).toBeTrue();
    });
  });

  describe('Workflow parameter dirty tracking', () => {
    it('should mark a saved workflow dirty when a parameter is added', () => {
      component.workflowForm.markAsPristine();

      component.addOutput('Brand Name', 'text');

      expect(component.workflowForm.dirty).toBeTrue();
    });

    it('should mark a saved workflow dirty when a parameter is removed', () => {
      component.addOutput('Brand Name', 'text');
      component.workflowForm.markAsPristine();
      const lastIndex = component.outputDefinitionsArray.length - 1;

      component.removeOutput(lastIndex);

      expect(component.workflowForm.dirty).toBeTrue();
    });
  });

  describe('Read-only header', () => {
    it('should truncate the title and description and expose the full text as tooltips', () => {
      const longName = 'A very long workflow name '.repeat(10).trim();
      const longDescription = 'A very long description '.repeat(10).trim();
      component.showWelcomeView = false;
      component.displayedWorkflow = {
        ...(component.displayedWorkflow ?? {}),
        name: longName,
        description: longDescription,
      } as typeof component.displayedWorkflow;
      (component as any).readonly.set(true);
      fixture.detectChanges();

      const title = fixture.debugElement.query(
        By.css('#workflow-readonly-title'),
      );
      const description = fixture.debugElement.query(
        By.css('#workflow-readonly-description'),
      );
      const titleStyle = getComputedStyle(title.nativeElement);
      const descriptionStyle = getComputedStyle(description.nativeElement);

      expect(titleStyle.whiteSpace).toBe('nowrap');
      expect(titleStyle.textOverflow).toBe('ellipsis');
      expect(descriptionStyle.whiteSpace).toBe('nowrap');
      expect(descriptionStyle.textOverflow).toBe('ellipsis');
      expect(title.injector.get(MatTooltip).message).toBe(longName);
      expect(description.injector.get(MatTooltip).message).toBe(
        longDescription,
      );

      const editBtn = fixture.debugElement.query(By.css('#workflow-edit-btn'));
      expect(getComputedStyle(editBtn.nativeElement).whiteSpace).toBe('nowrap');
    });
  });

  describe('fitView bottom clearance and addOutput framing', () => {
    interface EditorTestInternals {
      canvasContainer: {nativeElement: HTMLElement};
      currentTransform: {x: number; y: number; k: number};
      zoomBehavior: {
        transform: (sel: unknown, t: {x: number; y: number; k: number}) => void;
      };
      getNodeDimensions: (id: string) => {width: number; height: number};
    }

    it('reserves at least 180px bottom clearance in fitView so nodes stay above the floating Add Node bar', () => {
      const container = document.createElement('div');
      Object.defineProperty(container, 'clientWidth', {value: 1280});
      Object.defineProperty(container, 'clientHeight', {value: 720});
      let appliedTransform: {x: number; y: number; k: number} | null = null;
      const internals = component as unknown as EditorTestInternals;
      internals.canvasContainer = {nativeElement: container};
      internals.zoomBehavior = {
        transform: (_sel: unknown, t: {x: number; y: number; k: number}) => {
          appliedTransform = t;
        },
      };
      spyOn(component, 'getNodePosition').and.returnValue({x: 0, y: 0});
      spyOn(internals, 'getNodeDimensions').and.returnValue({
        width: 400,
        height: 460,
      });

      component.fitView(0);

      expect(appliedTransform).not.toBeNull();
      const topEdge = appliedTransform!.y;
      const bottomEdge = appliedTransform!.y + 460 * appliedTransform!.k;
      // Floating top header bar occupies ~136px; keep >= 152px top clearance.
      expect(topEdge).toBeGreaterThanOrEqual(151);
      // Floating Add Node + Fit View controls occupy ~124-140px at bottom; keep >= 180px clearance.
      expect(720 - bottomEdge).toBeGreaterThanOrEqual(179);
    });

    it('prefers unscaled offsetWidth/offsetHeight in getNodeDimensions so in-flight zoom transitions do not skew fitView', () => {
      const content = document.createElement('div');
      const userInputNode = document.createElement('div');
      userInputNode.className = 'user-input-node';
      Object.defineProperty(userInputNode, 'offsetWidth', {value: 400});
      Object.defineProperty(userInputNode, 'offsetHeight', {value: 580});
      spyOn(userInputNode, 'getBoundingClientRect').and.returnValue({
        width: 300,
        height: 435,
      } as DOMRect);
      content.appendChild(userInputNode);

      const internals = component as unknown as EditorTestInternals & {
        canvasContent: {nativeElement: HTMLElement};
      };
      internals.canvasContent = {nativeElement: content};
      internals.currentTransform = {x: 0, y: 0, k: 0.92};

      expect(internals.getNodeDimensions(NodeTypes.USER_INPUT)).toEqual({
        width: 400,
        height: 580,
      });
    });

    it('calls fitView when addOutput pushes User Input into the bottom toolbar clearance on a blank workflow and clears pending timer on destroy', fakeAsync(() => {
      const container = document.createElement('div');
      Object.defineProperty(container, 'clientHeight', {value: 720});
      const userInputNode = document.createElement('div');
      userInputNode.className = 'user-input-node';
      spyOn(userInputNode, 'getBoundingClientRect').and.returnValue({
        bottom: 620,
      } as DOMRect);
      container.appendChild(userInputNode);

      const internals = component as unknown as EditorTestInternals;
      internals.canvasContainer = {nativeElement: container};
      internals.zoomBehavior = {transform: jasmine.createSpy()};
      const fitSpy = spyOn(component, 'fitView');

      component.addOutput('Extra Param', 'text');
      tick(50);

      expect(fitSpy).toHaveBeenCalledOnceWith(200);

      // Scheduling another addOutput and destroying before tick clears timer cleanly without throwing.
      fitSpy.calls.reset();
      component.addOutput('Another Param', 'text');
      component.ngOnDestroy();
      tick(60);
      expect(fitSpy).not.toHaveBeenCalled();
      discardPeriodicTasks();
    }));

    it('pans upward by only the overlap delta preserving zoom when steps already exist', fakeAsync(() => {
      const container = document.createElement('div');
      Object.defineProperty(container, 'clientHeight', {value: 720});
      const userInputNode = document.createElement('div');
      userInputNode.className = 'user-input-node';
      // safeBottom fallback is 720 - 180 = 540, so bottom 600 => overlap 60.
      spyOn(userInputNode, 'getBoundingClientRect').and.returnValue({
        bottom: 600,
      } as DOMRect);
      container.appendChild(userInputNode);

      let appliedTransform: {x: number; y: number; k: number} | null = null;
      const internals = component as unknown as EditorTestInternals;
      internals.canvasContainer = {nativeElement: container};
      internals.currentTransform = {x: 100, y: 80, k: 0.85};
      internals.zoomBehavior = {
        transform: (_sel: unknown, t: {x: number; y: number; k: number}) => {
          appliedTransform = t;
        },
      };
      component.stepsArray.push(
        TestBed.inject(FormBuilder).group({stepId: 'step_1'}),
      );
      const fitSpy = spyOn(component, 'fitView');

      component.addOutput('Extra Param', 'text');
      tick(50);

      expect(fitSpy).not.toHaveBeenCalled();
      expect(appliedTransform).not.toBeNull();
      expect(appliedTransform!.x).toBe(100);
      expect(appliedTransform!.y).toBe(20);
      expect(appliedTransform!.k).toBe(0.85);
      discardPeriodicTasks();
    }));

    it('uses scoped .add-btn-wrapper top when laid out and ignores zero-height hidden toolbar rects', fakeAsync(() => {
      const container = document.createElement('div');
      Object.defineProperty(container, 'clientHeight', {value: 720});
      spyOn(container, 'getBoundingClientRect').and.returnValue({
        bottom: 720,
      } as DOMRect);
      const userInputNode = document.createElement('div');
      userInputNode.className = 'user-input-node';
      spyOn(userInputNode, 'getBoundingClientRect').and.returnValue({
        bottom: 610,
      } as DOMRect);
      const toolbar = document.createElement('div');
      toolbar.className = 'add-btn-wrapper';
      const toolbarRectSpy = spyOn(
        toolbar,
        'getBoundingClientRect',
      ).and.returnValue({top: 590, height: 106} as DOMRect);
      container.appendChild(userInputNode);
      container.appendChild(toolbar);

      let appliedTransform: {x: number; y: number; k: number} | null = null;
      const internals = component as unknown as EditorTestInternals;
      internals.canvasContainer = {nativeElement: container};
      internals.currentTransform = {x: 50, y: 100, k: 1};
      internals.zoomBehavior = {
        transform: (_sel: unknown, t: {x: number; y: number; k: number}) => {
          appliedTransform = t;
        },
      };
      component.stepsArray.push(
        TestBed.inject(FormBuilder).group({stepId: 'step_1'}),
      );

      // safeBottom = 590 - 16 = 574; bottom 610 => overlap = 36 => y = 100 - 36 = 64.
      component.addOutput('Extra Param', 'text');
      tick(50);
      expect(appliedTransform!.y).toBe(64);

      // Zero-height hidden toolbar falls back to containerBottom - 180 = 540 => overlap = 70 => y = 30.
      appliedTransform = null;
      toolbarRectSpy.and.returnValue({top: 0, height: 0} as DOMRect);
      component.addOutput('Second Param', 'text');
      tick(50);
      expect(appliedTransform!.y).toBe(30);
      discardPeriodicTasks();
    }));
  });

  describe('Node dragging performance on large graphs', () => {
    /**
     * Drag only starts from a node's header, so pointer-down events target it.
     * Step bodies are not rendered under NO_ERRORS_SCHEMA, so a header stub is
     * attached to the node host when none exists.
     */
    const stepHeaderOf = (nodeEl: HTMLElement): HTMLElement => {
      const existingHeader = nodeEl.querySelector<HTMLElement>('.step-header');
      if (existingHeader) return existingHeader;
      const header = document.createElement('div');
      header.className = 'step-header';
      nodeEl.appendChild(header);
      return header;
    };

    function buildLargeChain(nodeCount: number): void {
      component.nodePositions['user_input'] = {x: 50, y: 100};
      for (let i = 0; i < nodeCount; i++) {
        const stepId = `perf_step_${i}`;
        const prevStepId = i === 0 ? null : `perf_step_${i - 1}`;
        formService.addStep(NodeTypes.GENERATE_TEXT, {
          stepId,
          type: NodeTypes.GENERATE_TEXT,
          status: StepStatusEnum.IDLE,
          position: {x: 100 + i * 120, y: 100},
          inputs: prevStepId
            ? {prompt: {step: prevStepId, output: 'generated_text'}}
            : {prompt: 'start'},
          outputs: {},
          settings: {mode: 'generate_text'},
        });
        component.nodePositions[stepId] = {x: 100 + i * 120, y: 100};
      }
      fixture.detectChanges();
      (component as any).updateEdges();
      fixture.detectChanges();
    }

    it('avoids per-mousemove edge rebuilds, layout thrashing, and NgZone entry on >20 nodes', async () => {
      buildLargeChain(25);
      // Drain the initial MutationObserver microtask from building the 25 nodes
      await Promise.resolve();
      expect(component.edges.length).toBe(24);

      const ngZone = TestBed.inject(NgZone);
      const mouseMoveInZoneFlags: boolean[] = [];
      const origOnMouseMove = component.onMouseMove.bind(component);
      spyOn(component, 'onMouseMove').and.callFake((e: MouseEvent) => {
        mouseMoveInZoneFlags.push(NgZone.isInAngularZone());
        origOnMouseMove(e);
      });
      const flushInZoneFlags: boolean[] = [];
      const origFlush = (component as any).flushNodeDragFrame.bind(component);
      spyOn<any>(component, 'flushNodeDragFrame').and.callFake(() => {
        flushInZoneFlags.push(NgZone.isInAngularZone());
        origFlush();
      });
      const scheduledRafCallbacks: FrameRequestCallback[] = [];
      const rafScheduledInZoneFlags: boolean[] = [];
      const rafSpy = spyOn(window, 'requestAnimationFrame').and.callFake(
        (cb: FrameRequestCallback) => {
          rafScheduledInZoneFlags.push(NgZone.isInAngularZone());
          scheduledRafCallbacks.push(cb);
          return scheduledRafCallbacks.length;
        },
      );

      const canvasEl = (component as any).canvasContent
        .nativeElement as HTMLElement;
      const nodesContainer = canvasEl.querySelector(
        '.nodes-container',
      ) as HTMLElement;
      const svgPathsBefore = Array.from(
        canvasEl.querySelectorAll('.transform-layer > svg > path'),
      ) as SVGPathElement[];
      expect(svgPathsBefore.length).toBe(24);
      const stationaryPath = svgPathsBefore[0];
      const stationaryPathDBefore = stationaryPath.getAttribute('d');
      const incomingPath = svgPathsBefore[9];
      const outgoingPath = svgPathsBefore[10];
      const incomingPathDBefore = incomingPath.getAttribute('d');
      const outgoingPathDBefore = outgoingPath.getAttribute('d');

      const draggedEl = canvasEl.querySelector(
        'app-generic-step[data-node-id="perf_step_10"]',
      ) as HTMLElement;
      expect(draggedEl).toBeTruthy();

      const updateEdgesSpy = spyOn<any>(
        component,
        'updateEdges',
      ).and.callThrough();
      const getNodePosSpy = spyOn(
        component,
        'getNodePosition',
      ).and.callThrough();
      const rectSpy = spyOn(
        Element.prototype,
        'getBoundingClientRect',
      ).and.callThrough();

      // Idle mousemove should run outside NgZone and not trigger template reads
      mouseMoveInZoneFlags.length = 0;
      window.dispatchEvent(
        new MouseEvent('mousemove', {clientX: 300, clientY: 200}),
      );
      expect(mouseMoveInZoneFlags).toEqual([false]);
      expect(getNodePosSpy).not.toHaveBeenCalled();

      // Start drag on perf_step_10
      stepHeaderOf(draggedEl).dispatchEvent(
        new MouseEvent('mousedown', {
          bubbles: true,
          clientX: 200,
          clientY: 120,
        }),
      );

      updateEdgesSpy.calls.reset();
      getNodePosSpy.calls.reset();
      rectSpy.calls.reset();
      mouseMoveInZoneFlags.length = 0;
      flushInZoneFlags.length = 0;

      for (let frame = 1; frame <= 5; frame++) {
        window.dispatchEvent(
          new MouseEvent('mousemove', {
            clientX: 200 + frame * 20,
            clientY: 120 + frame * 10,
          }),
        );
      }

      // Five rapid mousemoves should coalesce into a single rAF scheduled outside NgZone
      expect(rafSpy).toHaveBeenCalledTimes(1);
      expect(rafScheduledInZoneFlags).toEqual([false]);
      ngZone.runOutsideAngular(() => {
        while (scheduledRafCallbacks.length > 0) {
          scheduledRafCallbacks.shift()!(16);
        }
      });

      expect(mouseMoveInZoneFlags).toEqual([false, false, false, false, false]);
      expect(flushInZoneFlags).toEqual([false]);
      expect(updateEdgesSpy).not.toHaveBeenCalled();
      expect(rectSpy.calls.count()).toBe(0);
      expect(getNodePosSpy).not.toHaveBeenCalled();
      expect(nodesContainer.classList.contains('is-dragging-node')).toBeTrue();
      expect(draggedEl.classList.contains('is-dragging')).toBeTrue();
      expect(draggedEl.style.transform).toContain('translate3d(');
      expect(incomingPath.getAttribute('d')).not.toBe(incomingPathDBefore);
      expect(outgoingPath.getAttribute('d')).not.toBe(outgoingPathDBefore);
      expect(stationaryPath.getAttribute('d')).toBe(stationaryPathDBefore);

      // End drag and verify committed state, connected wire persistence, and preserved stationary path
      window.dispatchEvent(new MouseEvent('mouseup'));
      fixture.detectChanges();

      expect(nodesContainer.classList.contains('is-dragging-node')).toBeFalse();
      expect(draggedEl.classList.contains('is-dragging')).toBeFalse();
      expect(draggedEl.style.transform).toBe('');
      expect(component.nodePositions['perf_step_10'].x).toBeGreaterThan(1300);
      expect(component.nodePositions['perf_step_10'].y).toBeGreaterThan(100);

      const svgPathsAfter = Array.from(
        canvasEl.querySelectorAll('.transform-layer > svg > path'),
      ) as SVGPathElement[];
      expect(svgPathsAfter.length).toBe(24);
      expect(svgPathsAfter[0]).toBe(stationaryPath);
      expect(svgPathsAfter[0].getAttribute('d')).toBe(stationaryPathDBefore);
      expect(svgPathsAfter[9].getAttribute('d')).not.toBe(incomingPathDBefore);
      expect(svgPathsAfter[10].getAttribute('d')).not.toBe(outgoingPathDBefore);
    });

    it('keeps connected DOM-port wires at dropped coordinates on mouseup without snap-back', () => {
      component.addOutput('Prompt', 'text');
      component.nodePositions['user_input'] = {x: 80, y: 100};
      formService.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'target_step',
        type: NodeTypes.GENERATE_TEXT,
        status: StepStatusEnum.IDLE,
        position: {x: 600, y: 100},
        inputs: {prompt: {step: 'user_input', output: 'Prompt'}},
        outputs: {},
        settings: {mode: 'generate_text'},
      });
      component.nodePositions['target_step'] = {x: 600, y: 100};
      fixture.detectChanges();
      (component as any).updateEdges();
      fixture.detectChanges();

      const canvasEl = (component as any).canvasContent
        .nativeElement as HTMLElement;
      const userInputEl = canvasEl.querySelector(
        '.user-input-node',
      ) as HTMLElement;
      const portEl = canvasEl.querySelector(
        '[data-node-id="user_input"][data-port-name="Prompt"][data-port-type="output"]',
      ) as HTMLElement;
      expect(userInputEl).toBeTruthy();
      expect(portEl).toBeTruthy();

      const pathBefore = canvasEl.querySelector(
        '.transform-layer > svg > path',
      ) as SVGPathElement;
      const dBefore = pathBefore.getAttribute('d');

      stepHeaderOf(userInputEl).dispatchEvent(
        new MouseEvent('mousedown', {
          bubbles: true,
          clientX: 120,
          clientY: 120,
        }),
      );
      window.dispatchEvent(
        new MouseEvent('mousemove', {clientX: 260, clientY: 220}),
      );
      window.dispatchEvent(new MouseEvent('mouseup'));
      fixture.detectChanges();

      const pathAfter = canvasEl.querySelector(
        '.transform-layer > svg > path',
      ) as SVGPathElement;
      expect(pathAfter.getAttribute('d')).not.toBe(dBefore);
      expect(component.edges[0].sourcePos.x).toBeGreaterThan(0);
    });

    it('ignores non-primary mouse buttons and re-enters NgZone during wire dragging', () => {
      buildLargeChain(2);
      const canvasEl = (component as any).canvasContent
        .nativeElement as HTMLElement;
      const nodesContainer = canvasEl.querySelector(
        '.nodes-container',
      ) as HTMLElement;
      const stepEl = canvasEl.querySelector(
        'app-generic-step[data-node-id="perf_step_0"]',
      ) as HTMLElement;

      stepEl.dispatchEvent(
        new MouseEvent('mousedown', {
          bubbles: true,
          button: 2,
          clientX: 150,
          clientY: 120,
        }),
      );
      expect((component as any).draggingNodeId).toBeNull();
      expect(nodesContainer.classList.contains('is-dragging-node')).toBeFalse();

      // Wire drag via outside-NgZone mousemove re-enters NgZone cleanly
      component.dragSourcePort = {
        stepId: 'perf_step_0',
        outputName: 'generated_text',
        type: 'text',
      };
      const ngZone = TestBed.inject(NgZone);
      let zoneEntered = false;
      const sub = ngZone.onUnstable.subscribe(() => {
        zoneEntered = true;
      });
      window.dispatchEvent(
        new MouseEvent('mousemove', {clientX: 300, clientY: 160}),
      );
      sub.unsubscribe();
      expect(zoneEntered).toBeTrue();
      expect(component.activeDragWire).not.toBeNull();
      window.dispatchEvent(new MouseEvent('mouseup'));
    });

    it('scales node drag deltas accurately under zoom and cleans up rAF and window listeners on destroy', () => {
      buildLargeChain(3);
      const containerEl = (component as any).canvasContainer
        .nativeElement as HTMLElement;
      spyOn(containerEl, 'getBoundingClientRect').and.returnValue({
        left: 0,
        top: 0,
        width: 1200,
        height: 800,
        right: 1200,
        bottom: 800,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      } as DOMRect);
      (component as any).currentTransform = {x: 50, y: -20, k: 0.5};

      const canvasEl = (component as any).canvasContent
        .nativeElement as HTMLElement;
      const nodesContainer = canvasEl.querySelector(
        '.nodes-container',
      ) as HTMLElement;
      const draggedEl = canvasEl.querySelector(
        'app-generic-step[data-node-id="perf_step_1"]',
      ) as HTMLElement;
      spyOn(draggedEl, 'getBoundingClientRect').and.returnValue({
        left: 160,
        top: 30,
        width: 200,
        height: 150,
        right: 360,
        bottom: 180,
        x: 160,
        y: 30,
        toJSON: () => ({}),
      } as DOMRect);

      stepHeaderOf(draggedEl).dispatchEvent(
        new MouseEvent('mousedown', {
          bubbles: true,
          clientX: 180,
          clientY: 50,
        }),
      );
      window.dispatchEvent(
        new MouseEvent('mousemove', {clientX: 230, clientY: 90}),
      );
      window.dispatchEvent(new MouseEvent('mouseup'));

      // Screen delta (+50, +40) at k=0.5 => canvas delta (+100, +80) from initial (220, 100)
      expect(component.nodePositions['perf_step_1']).toEqual({x: 320, y: 180});
      expect(draggedEl.style.transform).toBe('');

      // Start another drag with pending rAF and destroy before mouseup
      stepHeaderOf(draggedEl).dispatchEvent(
        new MouseEvent('mousedown', {
          bubbles: true,
          clientX: 180,
          clientY: 50,
        }),
      );
      window.dispatchEvent(
        new MouseEvent('mousemove', {clientX: 200, clientY: 70}),
      );
      component.ngOnDestroy();
      expect((component as any).dragRafId).toBeNull();
      expect(draggedEl.classList.contains('is-dragging')).toBeFalse();
      expect(nodesContainer.classList.contains('is-dragging-node')).toBeFalse();

      const onMouseMoveSpy = spyOn(component, 'onMouseMove');
      const onMouseUpSpy = spyOn(component, 'onMouseUp');
      window.dispatchEvent(
        new MouseEvent('mousemove', {clientX: 240, clientY: 90}),
      );
      window.dispatchEvent(new MouseEvent('mouseup'));
      expect(onMouseMoveSpy).not.toHaveBeenCalled();
      expect(onMouseUpSpy).not.toHaveBeenCalled();
    });
  });

  describe('prepareSteps brand guideline normalization', () => {
    it('clears brand_guideline_id when brand_guidelines is false or image mode is upscale', () => {
      const prepared = (component as any).prepareSteps({
        userInput: {inputs: {}, outputs: {}, settings: {definitions: []}},
        steps: [
          {
            stepId: 'img_pinned',
            type: NodeTypes.IMAGE,
            inputs: {prompt: 'Hero'},
            settings: {
              mode: 'generate_image',
              brand_guidelines: true,
              brand_guideline_id: 42,
              apply_brand_style_on_edit: true,
            },
            outputs: {},
          },
          {
            stepId: 'img_edit_optin',
            type: NodeTypes.IMAGE,
            inputs: {prompt: 'Restyle backdrop'},
            settings: {
              mode: 'edit_image',
              brand_guidelines: true,
              brand_guideline_id: 42,
              apply_brand_style_on_edit: true,
            },
            outputs: {},
          },
          {
            stepId: 'img_disabled',
            type: NodeTypes.IMAGE,
            inputs: {prompt: 'Hero'},
            settings: {
              mode: 'edit_image',
              brand_guidelines: false,
              brand_guideline_id: 42,
              apply_brand_style_on_edit: true,
            },
            outputs: {},
          },
          {
            stepId: 'img_upscale',
            type: NodeTypes.IMAGE,
            inputs: {input_image: 1},
            settings: {
              mode: 'upscale_image',
              brand_guidelines: true,
              brand_guideline_id: 42,
              apply_brand_style_on_edit: true,
            },
            outputs: {},
          },
          {
            stepId: 'vid_disabled',
            type: NodeTypes.GENERATE_VIDEO,
            inputs: {prompt: 'Clip'},
            settings: {
              model: 'veo-3.1-generate-001',
              brand_guidelines: false,
              brand_guideline_id: 77,
            },
            outputs: {},
          },
          {
            stepId: 'txt_disabled',
            type: NodeTypes.GENERATE_TEXT,
            inputs: {prompt: 'Headline'},
            settings: {
              model: 'gemini-3.8-flash',
              temperature: 0.7,
              brand_guidelines: false,
              brand_guideline_id: 88,
            },
            outputs: {},
          },
          {
            stepId: 'aud_disabled',
            type: NodeTypes.GENERATE_AUDIO,
            inputs: {prompt: 'Jingle'},
            settings: {
              model: 'lyria-3-clip-preview',
              brand_guidelines: false,
              brand_guideline_id: 99,
            },
            outputs: {},
          },
        ],
      });

      const byId = new Map<string, any>(
        prepared.map((s: any) => [s.stepId, s]),
      );
      expect(byId.get('img_pinned').settings.brand_guidelines).toBe(true);
      expect(byId.get('img_pinned').settings.brand_guideline_id).toBe(42);
      expect(byId.get('img_pinned').settings.apply_brand_style_on_edit).toBe(
        false,
      );
      expect(byId.get('img_edit_optin').settings.brand_guidelines).toBe(true);
      expect(byId.get('img_edit_optin').settings.brand_guideline_id).toBe(42);
      expect(
        byId.get('img_edit_optin').settings.apply_brand_style_on_edit,
      ).toBe(true);
      expect(byId.get('img_disabled').settings.brand_guidelines).toBe(false);
      expect(byId.get('img_disabled').settings.brand_guideline_id).toBeNull();
      expect(byId.get('img_disabled').settings.apply_brand_style_on_edit).toBe(
        false,
      );
      expect(byId.get('img_upscale').settings.brand_guidelines).toBe(false);
      expect(byId.get('img_upscale').settings.brand_guideline_id).toBeNull();
      expect(byId.get('img_upscale').settings.apply_brand_style_on_edit).toBe(
        false,
      );
      expect(byId.get('vid_disabled').settings.brand_guidelines).toBe(false);
      expect(byId.get('vid_disabled').settings.brand_guideline_id).toBeNull();
      expect(byId.get('txt_disabled').settings.brand_guidelines).toBe(false);
      expect(byId.get('txt_disabled').settings.brand_guideline_id).toBeNull();
      expect(byId.get('aud_disabled').settings.brand_guidelines).toBe(false);
      expect(byId.get('aud_disabled').settings.brand_guideline_id).toBeNull();
    });
  });
});
