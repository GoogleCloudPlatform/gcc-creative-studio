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

import {NO_ERRORS_SCHEMA, SimpleChange} from '@angular/core';
import {
  ComponentFixture,
  TestBed,
  fakeAsync,
  flush,
} from '@angular/core/testing';
import {NotificationService} from '../../../../common/services/notification.service';
import {
  AbstractControl,
  FormBuilder,
  FormControl,
  FormGroup,
  FormsModule,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import {By} from '@angular/platform-browser';
import {OverlayContainer} from '@angular/cdk/overlay';
import {MatCheckboxModule} from '@angular/material/checkbox';
import {MatDialog} from '@angular/material/dialog';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatIconModule} from '@angular/material/icon';
import {MatInputModule} from '@angular/material/input';
import {MatMenuModule, MatMenuTrigger} from '@angular/material/menu';
import {MatRadioModule} from '@angular/material/radio';
import {MatSelectModule} from '@angular/material/select';
import {MatSliderModule} from '@angular/material/slider';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {GENERATE_TEXT_STEP_CONFIG} from '../step-configs/generate-text-step.config';
import {GENERATE_AUDIO_STEP_CONFIG} from '../step-configs/generate-audio-step.config';
import {GENERATE_VIDEO_STEP_CONFIG} from '../step-configs/generate-video-step.config';
import {
  IMAGE_MODE_OPTIONS,
  IMAGE_STEP_CONFIG,
} from '../step-configs/image-step.config';
import {
  LoopItemType,
  NodeTypes,
  StepInputUnlinkEvent,
  StepOutputReference,
  StepStatusEnum,
} from '../../../workflow.models';
import {StepConfig, StepInput} from './step.model';
import {StudioSliderComponent} from '../../../../common/components/studio-slider/studio-slider.component';
import {WorkflowStatusPipe} from '../../../workflow-status.pipe';
import {GenericStepComponent} from './generic-step.component';
import {of} from 'rxjs';
import {FolderService} from '../../../../common/services/folder.service';
import {WorkspaceStateService} from '../../../../services/workspace/workspace-state.service';
import {WorkflowFolderTreeStore} from '../../workflow-folder-tree.store';
import {folderInputValidator} from '../step-configs/folder-setting.util';
import {OUTPUT_FOLDER_INPUT_NAME} from '../step-configs/output-folder-setting';
import {
  LOOP_FOLDER_CHOOSE_VALUE,
  LOOP_FOLDER_INPUT,
  LOOP_ITEM_TYPE_MIME_MAP,
  LOOP_STEP_CONFIG,
  MAX_LOOP_ITEMS,
  loopFolderIdValidator,
  loopItemsTextValidator,
  loopLinkedItemsRequiredValidator,
  toLoopFolderId,
} from '../step-configs/loop-step.config';

describe('GenericStepComponent - Image Node Dynamic Mode Selection', () => {
  let component: GenericStepComponent;
  let fixture: ComponentFixture<GenericStepComponent>;
  let fb: FormBuilder;
  let dialogSpy: jasmine.SpyObj<MatDialog>;

  beforeEach(async () => {
    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
    await TestBed.configureTestingModule({
      declarations: [GenericStepComponent, StudioSliderComponent],
      imports: [
        FormsModule,
        ReactiveFormsModule,
        MatFormFieldModule,
        MatInputModule,
        MatSelectModule,
        MatCheckboxModule,
        MatRadioModule,
        MatSliderModule,
        MatIconModule,
        MatMenuModule,
        NoopAnimationsModule,
        WorkflowStatusPipe,
      ],
      providers: [
        FormBuilder,
        WorkflowFolderTreeStore,
        {provide: MatDialog, useValue: dialogSpy},
        {
          provide: FolderService,
          useValue: jasmine.createSpyObj<FolderService>('FolderService', {
            getFolderTree: of([
              {
                id: 7,
                name: 'Campaign',
                children: [{id: 8, name: 'Shots', children: []}],
              },
            ]),
          }),
        },
        {
          provide: WorkspaceStateService,
          useValue: jasmine.createSpyObj<WorkspaceStateService>(
            'WorkspaceStateService',
            {getActiveWorkspaceId: 1},
            {activeWorkspaceId$: of(1)},
          ),
        },
      ],
      schemas: [NO_ERRORS_SCHEMA],
    }).compileComponents();

    fb = TestBed.inject(FormBuilder);
    fixture = TestBed.createComponent(GenericStepComponent);
    component = fixture.componentInstance;

    // Create a step form corresponding to an Image node
    component.stepForm = fb.group({
      stepId: ['image_step_1'],
      type: ['image'],
      status: ['idle'],
      collapsed: [false],
      inputs: fb.group({
        prompt: [''],
        input_images: [null],
        input_image: [null],
        model_image: [null],
        top_image: [null],
        bottom_image: [null],
        dress_image: [null],
        shoes_image: [null],
      }),
      settings: fb.group({
        mode: ['generate_image'],
        model: ['gemini-3.1-flash-image'],
        aspect_ratio: ['1:1'],
        resolution: ['1K'],
        brand_guidelines: [false],
        upscale_factor: ['x2'],
        enhance_input_image: [false],
        image_preservation_factor: [null],
      }),
      outputs: fb.group({
        generated_image: [{type: 'image'}],
      }),
    });

    component.config = IMAGE_STEP_CONFIG;
    component.stepIndex = 0;
    fixture.detectChanges();
  });

  it('toggles collapse in read-only mode without dirtying the step form', () => {
    component.readonly = true;
    component.stepForm.markAsPristine();
    const emitSpy = spyOn(component.collapseChange, 'emit');
    const initialCollapsed = component.isCollapsed;

    component.toggleCollapse(new MouseEvent('click'));

    expect(component.isCollapsed).toBe(!initialCollapsed);
    expect(component.stepForm.get('collapsed')?.value).toBe(!initialCollapsed);
    expect(component.stepForm.pristine).toBeTrue();
    expect(emitSpy).toHaveBeenCalledWith(!initialCollapsed);
  });

  it('should initialize with default generate_image mode', () => {
    expect(component).toBeTruthy();
    expect(component.localConfig.type).toBe('image');

    const promptInput = component.localConfig.inputs.find(
      i => i.name === 'prompt',
    );
    const inputImages = component.localConfig.inputs.find(
      i => i.name === 'input_images',
    );
    const inputImage = component.localConfig.inputs.find(
      i => i.name === 'input_image',
    );

    expect(promptInput?.hidden).toBeFalse();
    expect(promptInput?.required).toBeTrue();
    expect(inputImages?.hidden).toBeTrue();
    expect(inputImage?.hidden).toBeTrue();

    const modelSetting = component.localConfig.settings.find(
      s => s.name === 'model',
    );
    const upscaleFactorSetting = component.localConfig.settings.find(
      s => s.name === 'upscale_factor',
    );
    expect(modelSetting?.hidden).toBeFalse();
    expect(upscaleFactorSetting?.hidden).toBeTrue();
  });

  it('should dynamically switch to edit_image mode', () => {
    component.stepForm.get('settings.mode')?.setValue('edit_image');
    fixture.detectChanges();

    const promptInput = component.localConfig.inputs.find(
      i => i.name === 'prompt',
    );
    const inputImages = component.localConfig.inputs.find(
      i => i.name === 'input_images',
    );
    const inputImage = component.localConfig.inputs.find(
      i => i.name === 'input_image',
    );

    expect(promptInput?.hidden).toBeFalse();
    expect(inputImages?.hidden).toBeFalse();
    expect(inputImages?.required).toBeTrue();
    expect(inputImage?.hidden).toBeTrue();

    const baseInputImages = component
      .getBaseInputs()
      .find(i => i.name === 'input_images');
    expect(baseInputImages?.hidden).toBeFalse();
    const portEl = fixture.nativeElement.querySelector(
      '[data-port-name="input_images"]',
    );
    expect(portEl).not.toBeNull();
  });

  it('should dynamically switch to upscale_image mode and hide prompt', () => {
    component.stepForm.get('settings.mode')?.setValue('upscale_image');
    fixture.detectChanges();

    const promptInput = component.localConfig.inputs.find(
      i => i.name === 'prompt',
    );
    const inputImage = component.localConfig.inputs.find(
      i => i.name === 'input_image',
    );
    const upscaleFactorSetting = component.localConfig.settings.find(
      s => s.name === 'upscale_factor',
    );
    const modelSetting = component.localConfig.settings.find(
      s => s.name === 'model',
    );

    expect(promptInput?.hidden).toBeTrue();
    expect(inputImage?.hidden).toBeFalse();
    expect(inputImage?.required).toBeTrue();
    expect(upscaleFactorSetting?.hidden).toBeFalse();
    expect(modelSetting?.hidden).toBeTrue();

    const baseInputImage = component
      .getBaseInputs()
      .find(i => i.name === 'input_image');
    expect(baseInputImage?.hidden).toBeFalse();
    const portEl = fixture.nativeElement.querySelector(
      '[data-port-name="input_image"]',
    );
    expect(portEl).not.toBeNull();
  });

  it('should dynamically switch to virtual_try_on mode', () => {
    component.stepForm.get('settings.mode')?.setValue('virtual_try_on');
    fixture.detectChanges();

    const modelImage = component.localConfig.inputs.find(
      i => i.name === 'model_image',
    );
    const topImage = component.localConfig.inputs.find(
      i => i.name === 'top_image',
    );
    const promptInput = component.localConfig.inputs.find(
      i => i.name === 'prompt',
    );

    expect(modelImage?.hidden).toBeFalse();
    expect(modelImage?.required).toBeTrue();
    expect(topImage?.hidden).toBeFalse();
    expect(topImage?.required).toBeFalse();
    expect(promptInput?.hidden).toBeTrue();

    const baseModelImage = component
      .getBaseInputs()
      .find(i => i.name === 'model_image');
    expect(baseModelImage?.hidden).toBeFalse();
    const portEl = fixture.nativeElement.querySelector(
      '[data-port-name="model_image"]',
    );
    expect(portEl).not.toBeNull();
  });

  it('should return mode setting from getModeSetting', () => {
    const modeSetting = component.getModeSetting();
    expect(modeSetting).toBeDefined();
    expect(modeSetting?.name).toBe('mode');
    expect(modeSetting?.options?.length).toBe(4);
  });

  it('should preset mode to edit_image for legacy edit_image step without explicit mode', () => {
    const editStepForm = fb.group({
      stepId: ['legacy_edit_1'],
      type: ['edit_image'],
      status: ['idle'],
      inputs: fb.group({
        prompt: ['Modify picture'],
        input_images: [[1]],
      }),
      settings: fb.group({
        model: ['gemini-3.1-flash-image'],
      }),
      outputs: fb.group({}),
    });

    component.stepForm = editStepForm;
    component.config = IMAGE_STEP_CONFIG;
    component.ngOnChanges({
      stepForm: {
        currentValue: editStepForm,
        previousValue: null,
        firstChange: false,
        isFirstChange: () => false,
      },
    });

    expect((editStepForm.get('settings') as FormGroup).get('mode')?.value).toBe(
      'edit_image',
    );
  });

  it('should preset mode to upscale_image for legacy upscale_image step', () => {
    const upscaleStepForm = fb.group({
      stepId: ['legacy_upscale_1'],
      type: ['upscale_image'],
      status: ['idle'],
      inputs: fb.group({
        input_image: [1],
      }),
      settings: fb.group({
        upscale_factor: ['x2'],
      }),
      outputs: fb.group({}),
    });

    component.stepForm = upscaleStepForm;
    component.config = IMAGE_STEP_CONFIG;
    component.ngOnChanges({
      stepForm: {
        currentValue: upscaleStepForm,
        previousValue: null,
        firstChange: false,
        isFirstChange: () => false,
      },
    });

    expect(
      (upscaleStepForm.get('settings') as FormGroup).get('mode')?.value,
    ).toBe('upscale_image');
  });

  describe('Magnetic Snapping & Compatibility Methods', () => {
    it('should correctly identify magnetic target input', () => {
      component.activeMagneticPort = {
        stepId: 'image_step_1',
        inputName: 'prompt',
      };
      expect(component.isMagneticTarget('prompt')).toBeTrue();
      expect(component.isMagneticTarget('input_image')).toBeFalse();

      component.activeMagneticPort = {
        stepId: 'other_step',
        inputName: 'prompt',
      };
      expect(component.isMagneticTarget('prompt')).toBeFalse();
    });

    it('should evaluate compatibility with active drag source and block self-links and duplicates', () => {
      const textInput: StepInput = {
        name: 'prompt',
        label: 'Prompt',
        type: 'text',
        required: true,
      };
      const imageInput: StepInput = {
        name: 'input_image',
        label: 'Input Image',
        type: 'image',
        required: false,
      };

      component.dragSourcePort = {
        type: 'text',
        stepId: 'other_step',
        outputName: 'out_text',
      };

      expect(component.isCompatibleWithActiveDrag(textInput)).toBeTrue();
      expect(component.isIncompatibleWithActiveDrag(textInput)).toBeFalse();
      expect(component.isCompatibleWithActiveDrag(imageInput)).toBeFalse();
      expect(component.isIncompatibleWithActiveDrag(imageInput)).toBeTrue();

      // Block same-step (self) connection
      component.dragSourcePort = {
        type: 'text',
        stepId: 'image_step_1',
        outputName: 'out_text',
      };
      expect(component.isCompatibleWithActiveDrag(textInput)).toBeFalse();
      expect(component.isIncompatibleWithActiveDrag(textInput)).toBeTrue();

      // Block duplicate connection if already linked
      component.dragSourcePort = {
        type: 'text',
        stepId: 'other_step',
        outputName: 'out_text',
      };
      component.stepForm.get('inputs')?.get('prompt')?.setValue({
        step: 'other_step',
        output: 'out_text',
      });
      expect(component.isCompatibleWithActiveDrag(textInput)).toBeFalse();
      expect(component.isIncompatibleWithActiveDrag(textInput)).toBeTrue();

      // Null drag source should be incompatible
      component.dragSourcePort = null;
      expect(component.isCompatibleWithActiveDrag(textInput)).toBeFalse();
      expect(component.isIncompatibleWithActiveDrag(textInput)).toBeFalse();
    });

    it('should block connection to input port when port is full', () => {
      const inputImages: StepInput = {
        name: 'input_images',
        label: 'Input Images',
        type: 'image',
        required: false,
      };

      component.stepForm.get('settings.mode')?.setValue('edit_image');
      component.stepForm
        .get('settings.model')
        ?.setValue('gemini-2.5-flash-image'); // maxReferenceImages: 2
      component.dragSourcePort = {
        type: 'image',
        stepId: 'other_step',
        outputName: 'out_image_3',
      };

      // Initially empty: compatible
      component.stepForm.get('inputs.input_images')?.setValue(null);
      expect(component.isCompatibleWithActiveDrag(inputImages)).toBeTrue();
      expect(component.isIncompatibleWithActiveDrag(inputImages)).toBeFalse();

      // 1 image connected: still compatible (1 < 2)
      component.stepForm
        .get('inputs.input_images')
        ?.setValue([{step: 'other_step_1', output: 'out_image_1'}]);
      expect(component.isCompatibleWithActiveDrag(inputImages)).toBeTrue();

      // 2 images connected: FULL (2 >= 2) -> should be incompatible
      component.stepForm.get('inputs.input_images')?.setValue([
        {step: 'other_step_1', output: 'out_image_1'},
        {step: 'other_step_2', output: 'out_image_2'},
      ]);
      expect(component.isInputFull('input_images', 'image')).toBeTrue();
      expect(component.isCompatibleWithActiveDrag(inputImages)).toBeFalse();
      expect(component.isIncompatibleWithActiveDrag(inputImages)).toBeTrue();
    });

    it('should calculate getMaxMediaItems correctly for inputs', () => {
      component.stepForm
        .get('settings.model')
        ?.setValue('gemini-2.5-flash-image');
      expect(
        component.getMaxMediaItems({
          name: 'input_images',
          label: 'Images',
          type: 'image',
          required: false,
        }),
      ).toBe(2);
      expect(
        component.getMaxMediaItems({
          name: 'input_image',
          label: 'Image',
          type: 'image',
          required: false,
        }),
      ).toBe(1);
    });
  });

  describe('Video Node Duration Settings', () => {
    it('should initialize video node with duration_seconds setting and default value 8', () => {
      const videoStepForm = fb.group({
        stepId: ['video_step_1'],
        type: ['generate_video'],
        status: ['idle'],
        inputs: fb.group({
          prompt: ['A running horse'],
          input_images: [null],
          start_frame: [null],
          end_frame: [null],
        }),
        settings: fb.group({
          model: ['veo-3.1-generate-001'],
          input_mode: ['Text to Video'],
          aspect_ratio: ['16:9'],
          duration_seconds: [8],
          brand_guidelines: [false],
        }),
        outputs: fb.group({
          generated_video: [{type: 'video'}],
        }),
      });

      component.stepForm = videoStepForm;
      component.config = GENERATE_VIDEO_STEP_CONFIG;
      component.ngOnChanges({
        stepForm: {
          currentValue: videoStepForm,
          previousValue: null,
          firstChange: false,
          isFirstChange: () => false,
        },
      });

      const durationSetting = component.localConfig.settings.find(
        s => s.name === 'duration_seconds',
      );
      expect(durationSetting).toBeDefined();
      expect(durationSetting?.hidden).toBeFalse();
      expect(durationSetting?.options).toEqual([
        {value: 4, label: '4s'},
        {value: 6, label: '6s'},
        {value: 8, label: '8s'},
      ]);
      expect(videoStepForm.get('settings.duration_seconds')?.value).toBe(8);
    });

    it('should populate duration options dynamically when model changes', () => {
      const videoStepForm = fb.group({
        stepId: ['video_step_2'],
        type: ['generate_video'],
        status: ['idle'],
        inputs: fb.group({
          prompt: ['A spaceship landing'],
          input_images: [null],
          start_frame: [null],
          end_frame: [null],
        }),
        settings: fb.group({
          model: ['veo-3.1-fast-generate-001'],
          input_mode: ['Text to Video'],
          aspect_ratio: ['16:9'],
          duration_seconds: [6],
          brand_guidelines: [false],
        }),
        outputs: fb.group({
          generated_video: [{type: 'video'}],
        }),
      });

      component.stepForm = videoStepForm;
      component.config = GENERATE_VIDEO_STEP_CONFIG;
      component.ngOnInit();

      const durationSetting = component.localConfig.settings.find(
        s => s.name === 'duration_seconds',
      );
      expect(durationSetting?.options?.length).toBe(3);
      expect(videoStepForm.get('settings.duration_seconds')?.value).toBe(6);

      // Switch to another model
      videoStepForm
        .get('settings.model')
        ?.setValue('gemini-omni-1.1-flash-preview');
      expect(durationSetting?.options).toEqual([
        {value: 4, label: '4s'},
        {value: 6, label: '6s'},
        {value: 8, label: '8s'},
        {value: 10, label: '10s'},
      ]);
    });
  });

  describe('Video Node Ingredients & Extend Mode Ports', () => {
    let videoStepForm: FormGroup;

    beforeEach(() => {
      videoStepForm = fb.group({
        stepId: ['video_step_ingredients'],
        type: [NodeTypes.GENERATE_VIDEO],
        status: ['idle'],
        inputs: fb.group({
          prompt: ['A dramatic movie scene'],
          input_images: [null],
          input_video: [null],
          source_video: [null],
          start_frame: [null],
          end_frame: [null],
        }),
        settings: fb.group({
          model: ['veo-3.1-generate-001'],
          input_mode: ['Text to Video'],
          aspect_ratio: ['16:9'],
          duration_seconds: [8],
          brand_guidelines: [false],
        }),
        outputs: fb.group({
          generated_video: [{type: 'video'}],
        }),
      });

      component.stepForm = videoStepForm;
      component.config = GENERATE_VIDEO_STEP_CONFIG;
      component.ngOnInit();
    });

    describe('reference trimming notices on model change', () => {
      let showSpy: jasmine.Spy;

      beforeEach(() => {
        videoStepForm.get('settings.model')?.setValue('gemini-omni-1.2-flash');
        showSpy = spyOn(TestBed.inject(NotificationService), 'show');
      });

      it('should notify once when switching to a model without video reference support', () => {
        videoStepForm
          .get('inputs.input_video')
          ?.setValue({step: 'v1', output: 'generated_video'});

        videoStepForm.get('settings.model')?.setValue('veo-3.1-generate-001');

        expect(videoStepForm.get('inputs.input_video')?.value).toBeNull();
        expect(showSpy).toHaveBeenCalledTimes(1);
        expect(showSpy.calls.mostRecent().args[0]).toBe(
          'Removed the reference video(s) because Veo 3.1 does not support video references.',
        );
      });

      it('should notify about excess reference images trimmed to the new model limit', () => {
        videoStepForm.get('inputs.input_images')?.setValue(
          Array.from({length: 6}, (_, i) => ({
            step: `img_${i}`,
            output: 'generated_image',
          })),
        );

        videoStepForm
          .get('settings.model')
          ?.setValue('gemini-omni-1.1-flash-preview');

        expect(videoStepForm.get('inputs.input_images')?.value.length).toBe(5);
        expect(showSpy).toHaveBeenCalledTimes(1);
        expect(showSpy.calls.mostRecent().args[0]).toBe(
          'Removed 1 excess reference image(s) because Gemini Omni 1.1 Flash supports up to 5.',
        );
      });

      it('should not notify when nothing is trimmed on model change', () => {
        videoStepForm.get('inputs.input_images')?.setValue([
          {step: 'img_0', output: 'generated_image'},
          {step: 'img_1', output: 'generated_image'},
        ]);

        videoStepForm
          .get('settings.model')
          ?.setValue('gemini-omni-1.1-flash-preview');

        expect(showSpy).not.toHaveBeenCalled();
      });

      it('should not notify when trimming a saved step during initial load', () => {
        const savedStepForm = fb.group({
          stepId: ['video_step_saved'],
          type: [NodeTypes.GENERATE_VIDEO],
          status: ['idle'],
          inputs: fb.group({
            prompt: ['A saved scene'],
            input_images: [
              Array.from({length: 6}, (_, i) => ({
                step: `img_${i}`,
                output: 'generated_image',
              })),
            ],
            input_video: [{step: 'v1', output: 'generated_video'}],
          }),
          settings: fb.group({
            model: ['veo-3.1-generate-001'],
            input_mode: ['Ingredients to Video'],
            duration_seconds: [8],
          }),
          outputs: fb.group({
            generated_video: [{type: 'video'}],
          }),
        });

        component.stepForm = savedStepForm;
        component.ngOnInit();

        expect(savedStepForm.get('inputs.input_images')?.value?.length).toBe(3);
        expect(showSpy).not.toHaveBeenCalled();
      });
    });

    it('should hide and disable input_video, input_images, and source_video in Text to Video and never expose input_audio', () => {
      fixture.detectChanges();
      const inputVideo = component.localConfig.inputs.find(
        i => i.name === 'input_video',
      );
      const sourceVideo = component.localConfig.inputs.find(
        i => i.name === 'source_video',
      );
      const inputAudio = component.localConfig.inputs.find(
        i => i.name === 'input_audio',
      );
      const inputImages = component.localConfig.inputs.find(
        i => i.name === 'input_images',
      );

      expect(inputAudio).toBeUndefined();
      expect(inputVideo?.hidden).toBeTrue();
      expect(sourceVideo?.hidden).toBeTrue();
      expect(inputImages?.hidden).toBeTrue();
      expect(videoStepForm.get('inputs.input_video')?.disabled).toBeTrue();
      expect(videoStepForm.get('inputs.source_video')?.disabled).toBeTrue();
      expect(videoStepForm.get('inputs.input_images')?.disabled).toBeTrue();

      expect(
        component.getBaseInputs().find(i => i.name === 'input_video')?.hidden,
      ).toBeTrue();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_video"]'),
      ).toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_audio"]'),
      ).toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="source_video"]'),
      ).toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_images"]'),
      ).toBeNull();
    });

    describe('read-only mode', () => {
      it('should keep the whole form disabled when re-initialized while read-only', () => {
        videoStepForm.get('settings.input_mode')?.setValue('Frames to Video');
        component.readonly = true;
        component.ngOnChanges({
          stepForm: new SimpleChange(null, videoStepForm, false),
        });

        expect(videoStepForm.disabled).toBeTrue();
        expect(videoStepForm.get('inputs.prompt')?.disabled).toBeTrue();
        expect(videoStepForm.get('inputs.start_frame')?.disabled).toBeTrue();
      });

      it('should disable the form when switching to read-only', () => {
        component.readonly = true;
        component.ngOnChanges({readonly: new SimpleChange(false, true, false)});

        expect(videoStepForm.disabled).toBeTrue();
      });

      it('should re-enable visible inputs but keep hidden ones disabled when leaving read-only', () => {
        component.readonly = true;
        component.ngOnChanges({readonly: new SimpleChange(false, true, false)});
        videoStepForm.enable({emitEvent: false});
        component.readonly = false;
        component.ngOnChanges({readonly: new SimpleChange(true, false, false)});

        expect(videoStepForm.get('inputs.prompt')?.enabled).toBeTrue();
        expect(videoStepForm.get('settings.model')?.enabled).toBeTrue();
        expect(videoStepForm.get('inputs.input_video')?.disabled).toBeTrue();
        expect(videoStepForm.get('inputs.source_video')?.disabled).toBeTrue();
        expect(videoStepForm.get('inputs.start_frame')?.disabled).toBeTrue();
      });

      it('should leave the editable form enabled on re-initialization', () => {
        component.ngOnChanges({
          stepForm: new SimpleChange(null, videoStepForm, false),
        });

        expect(videoStepForm.get('inputs.prompt')?.enabled).toBeTrue();
        expect(videoStepForm.get('inputs.input_video')?.disabled).toBeTrue();
      });
    });

    it('should show input_video as disabled with message when video model does not support video references in Ingredients to Video mode', () => {
      // Model is 'veo-3.1-generate-001'
      videoStepForm
        .get('settings.input_mode')
        ?.setValue('Ingredients to Video');
      fixture.detectChanges();

      const inputVideo = component.localConfig.inputs.find(
        i => i.name === 'input_video',
      );
      const inputImages = component.localConfig.inputs.find(
        i => i.name === 'input_images',
      );

      expect(inputVideo?.hidden).toBeFalse();
      expect(inputImages?.hidden).toBeFalse();
      expect(videoStepForm.get('inputs.input_images')?.enabled).toBeTrue();

      expect(
        component.getBaseInputs().find(i => i.name === 'input_video')?.hidden,
      ).toBeFalse();
      expect(
        component.getBaseInputs().find(i => i.name === 'input_images')?.hidden,
      ).toBeFalse();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_video"]'),
      ).not.toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_audio"]'),
      ).toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_images"]'),
      ).not.toBeNull();

      // input_video should be disabled and show message
      expect(videoStepForm.get('inputs.input_video')?.disabled).toBeTrue();
      expect(component.getInputDisabledMessage('input_video')).toBe(
        'This model does not support Video as reference',
      );

      // Dragging to disabled input_video should not be compatible
      component.dragSourcePort = {
        stepId: 'other_step',
        outputName: 'generated_video',
        type: 'video',
      };
      expect(component.isCompatibleWithActiveDrag(inputVideo!)).toBeFalse();
      expect(component.isIncompatibleWithActiveDrag(inputVideo!)).toBeTrue();
    });

    it('should show and enable input_video when model is Gemini Omni 1.1 or 1.2 in Ingredients to Video mode', () => {
      videoStepForm.get('settings.model')?.setValue('gemini-omni-1.2-flash');
      videoStepForm
        .get('settings.input_mode')
        ?.setValue('Ingredients to Video');
      fixture.detectChanges();

      const inputVideo = component.localConfig.inputs.find(
        i => i.name === 'input_video',
      );

      expect(inputVideo?.hidden).toBeFalse();
      expect(videoStepForm.get('inputs.input_video')?.enabled).toBeTrue();
      expect(component.getInputDisabledMessage('input_video')).toBe('');
      expect(component.inputModes['input_video']).toBe('mixed');
      expect(component.getMaxMediaItems(inputVideo!)).toBe(3);

      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_video"]'),
      ).not.toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_audio"]'),
      ).toBeNull();

      // Dragging to enabled input_video should be compatible
      component.dragSourcePort = {
        stepId: 'other_step',
        outputName: 'generated_video',
        type: 'video',
      };
      expect(component.isCompatibleWithActiveDrag(inputVideo!)).toBeTrue();
      expect(component.isIncompatibleWithActiveDrag(inputVideo!)).toBeFalse();
    });

    it('should enable source_video in Extend Video mode across Omni 1.1, Omni 1.2, and Veo 3.1', () => {
      videoStepForm.get('settings.model')?.setValue('gemini-omni-1.2-flash');
      videoStepForm.get('settings.input_mode')?.setValue('Extend Video');
      fixture.detectChanges();

      const sourceVideo = component.localConfig.inputs.find(
        i => i.name === 'source_video',
      );
      const inputVideo = component.localConfig.inputs.find(
        i => i.name === 'input_video',
      );

      expect(sourceVideo?.hidden).toBeFalse();
      expect(videoStepForm.get('inputs.source_video')?.enabled).toBeTrue();
      expect(component.inputModes['source_video']).toBe('mixed');
      expect(inputVideo?.hidden).toBeTrue();
      expect(videoStepForm.get('inputs.input_video')?.disabled).toBeTrue();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="source_video"]'),
      ).not.toBeNull();
    });

    it('should clamp duration_seconds on Omni 1.2 mode/frame changes and trim inputs when switching models', () => {
      videoStepForm.get('settings.model')?.setValue('gemini-omni-1.2-flash');
      videoStepForm.get('settings.input_mode')?.setValue('Text to Video');
      videoStepForm.get('settings.duration_seconds')?.setValue(15);
      expect(videoStepForm.get('settings.duration_seconds')?.value).toBe(15);

      // Switching to Ingredients to Video clamps 15s -> 10s
      videoStepForm
        .get('settings.input_mode')
        ?.setValue('Ingredients to Video');
      expect(videoStepForm.get('settings.duration_seconds')?.value).toBe(10);

      // Frames to Video with only start_frame allows 15s; adding end_frame (even alone) clamps 15s -> 10s
      videoStepForm.get('settings.input_mode')?.setValue('Frames to Video');
      videoStepForm
        .get('inputs.start_frame')
        ?.setValue({step: 'f1', output: 'generated_image'});
      videoStepForm.get('inputs.end_frame')?.setValue(null);
      videoStepForm.get('settings.duration_seconds')?.setValue(15);
      expect(videoStepForm.get('settings.duration_seconds')?.value).toBe(15);
      videoStepForm.get('inputs.start_frame')?.setValue(null);
      videoStepForm
        .get('inputs.end_frame')
        ?.setValue({step: 'f2', output: 'generated_image'});
      expect(videoStepForm.get('settings.duration_seconds')?.value).toBe(10);

      // Return to Ingredients to Video to test model-switch input trimming
      videoStepForm
        .get('settings.input_mode')
        ?.setValue('Ingredients to Video');

      // Populate 8 images and 2 videos on Omni 1.2, then switch to Omni 1.1 (5 images, 3 videos) -> Veo 3.1 (3 images, 0 videos)
      videoStepForm.get('inputs.input_images')?.setValue(
        Array.from({length: 8}, (_, i) => ({
          step: `img_${i}`,
          output: 'generated_image',
        })),
      );
      videoStepForm.get('inputs.input_video')?.setValue([
        {step: 'v1', output: 'generated_video'},
        {step: 'v2', output: 'generated_video'},
      ]);

      videoStepForm
        .get('settings.model')
        ?.setValue('gemini-omni-1.1-flash-preview');
      expect(videoStepForm.get('inputs.input_images')?.value.length).toBe(5);
      expect(videoStepForm.get('inputs.input_video')?.value.length).toBe(2);

      videoStepForm.get('settings.model')?.setValue('veo-3.1-generate-001');
      expect(videoStepForm.get('inputs.input_images')?.value.length).toBe(3);
      expect(videoStepForm.get('inputs.input_video')?.value).toBeNull();
      expect(videoStepForm.get('settings.duration_seconds')?.value).toBe(8);

      // Also verify single-object input_video is cleared when switching to Veo 3.1
      videoStepForm.get('settings.model')?.setValue('gemini-omni-1.2-flash');
      videoStepForm
        .get('inputs.input_video')
        ?.setValue({step: 'v_single', output: 'generated_video'});
      videoStepForm.get('settings.model')?.setValue('veo-3.1-generate-001');
      expect(videoStepForm.get('inputs.input_video')?.value).toBeNull();
    });

    it('should hide and disable ingredient ports when switching to Frames to Video', () => {
      // First switch to Ingredients to Video
      videoStepForm
        .get('settings.input_mode')
        ?.setValue('Ingredients to Video');
      expect(
        component.localConfig.inputs.find(i => i.name === 'input_video')
          ?.hidden,
      ).toBeFalse();

      // Switch to Frames to Video
      videoStepForm.get('settings.input_mode')?.setValue('Frames to Video');
      fixture.detectChanges();

      const inputVideo = component.localConfig.inputs.find(
        i => i.name === 'input_video',
      );
      const inputImages = component.localConfig.inputs.find(
        i => i.name === 'input_images',
      );
      const startFrame = component.localConfig.inputs.find(
        i => i.name === 'start_frame',
      );
      const endFrame = component.localConfig.inputs.find(
        i => i.name === 'end_frame',
      );

      expect(inputVideo?.hidden).toBeTrue();
      expect(inputImages?.hidden).toBeTrue();
      expect(videoStepForm.get('inputs.input_video')?.disabled).toBeTrue();

      expect(startFrame?.hidden).toBeFalse();
      expect(endFrame?.hidden).toBeFalse();
      expect(videoStepForm.get('inputs.start_frame')?.enabled).toBeTrue();
      expect(videoStepForm.get('inputs.end_frame')?.enabled).toBeTrue();

      expect(
        component.getBaseInputs().find(i => i.name === 'start_frame')?.hidden,
      ).toBeFalse();
      expect(
        component.getBaseInputs().find(i => i.name === 'end_frame')?.hidden,
      ).toBeFalse();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="start_frame"]'),
      ).not.toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="end_frame"]'),
      ).not.toBeNull();
      expect(
        fixture.nativeElement.querySelector('[data-port-name="input_video"]'),
      ).toBeNull();
    });

    it('should emit portDrop when onInputPortMouseUp is called on an enabled input', () => {
      spyOn(component.portDrop, 'emit');
      const mockEvent = jasmine.createSpyObj('MouseEvent', ['stopPropagation']);

      component.onInputPortMouseUp(mockEvent, 'prompt');

      expect(mockEvent.stopPropagation).toHaveBeenCalled();
      expect(component.portDrop.emit).toHaveBeenCalledWith({
        stepId: 'video_step_ingredients',
        inputName: 'prompt',
      });
    });

    it('should not emit portDrop when onInputPortMouseUp is called on a disabled input', () => {
      spyOn(component.portDrop, 'emit');
      const mockEvent = jasmine.createSpyObj('MouseEvent', ['stopPropagation']);

      videoStepForm
        .get('settings.input_mode')
        ?.setValue('Ingredients to Video');
      // input_video is disabled on non-Omni model
      expect(videoStepForm.get('inputs.input_video')?.disabled).toBeTrue();

      component.onInputPortMouseUp(mockEvent, 'input_video');

      expect(mockEvent.stopPropagation).toHaveBeenCalled();
      expect(component.portDrop.emit).not.toHaveBeenCalled();
    });

    it('should correctly report isInputDisabled status', () => {
      expect(component.isInputDisabled('prompt')).toBeFalse();

      videoStepForm
        .get('settings.input_mode')
        ?.setValue('Ingredients to Video');
      // input_video is disabled on non-Omni model
      expect(component.isInputDisabled('input_video')).toBeTrue();
      expect(component.isInputDisabled('input_images')).toBeFalse();
    });
  });

  describe('GenericStepComponent - Generate Text Node Dynamic Variables', () => {
    let component: GenericStepComponent;
    let fixture: ComponentFixture<GenericStepComponent>;
    let fb: FormBuilder;
    let textStepForm: FormGroup;

    beforeEach(async () => {
      fb = TestBed.inject(FormBuilder);
      fixture = TestBed.createComponent(GenericStepComponent);
      component = fixture.componentInstance;

      textStepForm = fb.group({
        stepId: ['text_step_1'],
        type: [NodeTypes.GENERATE_TEXT],
        status: ['idle'],
        inputs: fb.group({
          prompt: [''],
          input_images: [null],
          input_videos: [null],
        }),
        settings: fb.group({
          model: ['gemini-3-flash-preview'],
          temperature: [0.7],
        }),
        outputs: fb.group({
          generated_text: [{type: 'text'}],
        }),
      });

      component.stepForm = textStepForm;
      component.config = GENERATE_TEXT_STEP_CONFIG;
      component.stepIndex = 0;
      fixture.detectChanges();
    });

    it('should initialize without dynamic inputs when prompt is empty', () => {
      expect(component.localConfig.type).toBe(NodeTypes.GENERATE_TEXT);
      expect(component.getBaseInputs().length).toBe(3);
      expect(component.getBaseInputs().map(i => i.name)).toEqual([
        'prompt',
        'input_images',
        'input_videos',
      ]);
      expect(component.getVariableInputs().length).toBe(0);
    });

    it('should return empty array from getBaseInputs and getVariableInputs when localConfig is undefined', () => {
      component.localConfig = undefined as any;
      expect(component.getBaseInputs()).toEqual([]);
      expect(component.getVariableInputs()).toEqual([]);
    });

    it('should extract variables from prompt and create dynamic text ports in Prompt variables section', () => {
      textStepForm
        .get('inputs.prompt')
        ?.setValue(
          'Create an image for a <animal> using a <article_of_clothing>',
        );
      component.onInputFieldBlur('prompt');

      expect(component.getVariableInputs().length).toBe(2);
      const inputNames = component.getVariableInputs().map(i => i.name);
      expect(inputNames).toContain('animal');
      expect(inputNames).toContain('article_of_clothing');

      const inputsGroup = textStepForm.get('inputs') as FormGroup;
      expect(inputsGroup.contains('animal')).toBeTrue();
      expect(inputsGroup.contains('article_of_clothing')).toBeTrue();
      expect(component.inputModes['animal']).toBe('fixed');
      expect(component.inputModes['article_of_clothing']).toBe('fixed');
      expect(component.isVariableUsedInPrompt('animal')).toBeTrue();
      expect(
        component.isVariableUsedInPrompt('article_of_clothing'),
      ).toBeTrue();
    });

    it('should deduplicate repeated variable names in prompt', () => {
      textStepForm
        .get('inputs.prompt')
        ?.setValue('The <animal> looked at another <animal>');
      component.onInputFieldBlur('prompt');

      const dynamicInputs = component
        .getVariableInputs()
        .filter(i => i.name === 'animal');
      expect(dynamicInputs.length).toBe(1);
    });

    it('should ignore variable creation when name is empty or undefined', () => {
      component.addVariable();
      expect(component.getVariableInputs().length).toBe(0);

      component.addVariable('   ');
      expect(component.getVariableInputs().length).toBe(0);
    });

    it('should add variable with custom valid name', () => {
      component.addVariable('custom_var');

      expect(component.getVariableInputs().length).toBe(1);
      expect(component.getVariableInputs()[0].name).toBe('custom_var');

      const inputsGroup = textStepForm.get('inputs') as FormGroup;
      expect(inputsGroup.contains('custom_var')).toBeTrue();
    });

    it('should refresh unlink states directly when adding a variable without form events', () => {
      const inputsGroup = textStepForm.get('inputs') as FormGroup;
      inputsGroup.addControl('silent_var', fb.control(null), {
        emitEvent: false,
      });
      const refreshSpy = spyOn(
        component as unknown as {refreshUnlinkStates: () => void},
        'refreshUnlinkStates',
      );

      component.addVariable('silent_var');

      expect(refreshSpy).toHaveBeenCalledTimes(1);
    });

    it('should refresh unlink states directly when removing a variable without form events', () => {
      component.addVariable('silent_var');
      const inputsGroup = textStepForm.get('inputs') as FormGroup;
      inputsGroup.removeControl('silent_var', {emitEvent: false});
      const refreshSpy = spyOn(
        component as unknown as {refreshUnlinkStates: () => void},
        'refreshUnlinkStates',
      );

      component.removeVariable('silent_var');

      expect(refreshSpy).toHaveBeenCalledTimes(1);
    });

    it('should prevent variable creation when variable name matches a real base port', () => {
      // Trying to add base port names as dynamic variables must be blocked (case-insensitively)
      component.addVariable('prompt');
      component.addVariable('PROMPT');
      component.addVariable('input_images');
      component.addVariable('Input_Images');
      component.addVariable('input_videos');
      component.addVariable('INPUT_VIDEOS');

      expect(component.getVariableInputs().length).toBe(0);
      expect(component.isBasePortCollision('prompt')).toBeTrue();
      expect(component.isBasePortCollision('PROMPT')).toBeTrue();
      expect(component.isBasePortCollision('Prompt')).toBeTrue();
      expect(component.isBasePortCollision('input_images')).toBeTrue();
      expect(component.isBasePortCollision('Input_Images')).toBeTrue();
      expect(component.isBasePortCollision('input_videos')).toBeTrue();
      expect(component.isBasePortCollision('INPUT_VIDEOS')).toBeTrue();
      expect(component.isBasePortCollision('my_custom_var')).toBeFalse();

      // Also when typing in prompt with base port name (any casing), it should not create dynamic port
      textStepForm
        .get('inputs.prompt')
        ?.setValue('Test <prompt> and <PROMPT> collision');
      component.onInputFieldBlur('prompt');
      expect(component.getVariableInputs().length).toBe(0);
    });

    it('should prevent variable creation with invalid syntax', () => {
      component.addVariable('123invalid');
      component.addVariable('bad-var-name!');
      expect(component.getVariableInputs().length).toBe(0);
    });

    it('should add custom variable when setting newVariableName and calling addCustomVariable()', () => {
      component.newVariableName = 'custom_theme';
      expect(component.isValidNewVariableName()).toBeTrue();

      component.addCustomVariable();
      expect(component.newVariableName).toBe('');
      expect(component.getVariableInputs().length).toBe(1);
      expect(component.getVariableInputs()[0].name).toBe('custom_theme');

      const inputsGroup = textStepForm.get('inputs') as FormGroup;
      expect(inputsGroup.contains('custom_theme')).toBeTrue();
    });

    it('should reject invalid custom variable names via isValidNewVariableName', () => {
      component.newVariableName = '   ';
      expect(component.isValidNewVariableName()).toBeFalse();

      component.newVariableName = '123_invalid';
      expect(component.isValidNewVariableName()).toBeFalse();

      component.newVariableName = 'prompt'; // Collision with base input
      expect(component.isValidNewVariableName()).toBeFalse();

      component.newVariableName = 'PROMPT'; // Case-insensitive collision with base input
      expect(component.isValidNewVariableName()).toBeFalse();

      component.newVariableName = 'input_images'; // Collision with base input
      expect(component.isValidNewVariableName()).toBeFalse();

      component.newVariableName = 'Input_Images'; // Case-insensitive collision with base input
      expect(component.isValidNewVariableName()).toBeFalse();

      component.newVariableName = 'valid_var';
      expect(component.isValidNewVariableName()).toBeTrue();
      component.addCustomVariable();

      // Trying to add duplicate (exact or different casing)
      component.newVariableName = 'valid_var';
      expect(component.isValidNewVariableName()).toBeFalse();
      component.newVariableName = 'VALID_VAR';
      expect(component.isValidNewVariableName()).toBeFalse();
      component.newVariableName = 'Valid_Var';
      expect(component.isValidNewVariableName()).toBeFalse();
    });

    it('should handle prompt variables case-insensitively and avoid duplicates', () => {
      // Prompt with multiple casing variations of the same variable
      textStepForm
        .get('inputs.prompt')
        ?.setValue('The <Animal> saw another <animal> and <ANIMAL>');
      component.onInputFieldBlur('prompt');

      expect(component.getVariableInputs().length).toBe(1);
      expect(component.isVariableUsedInPrompt('animal')).toBeTrue();
      expect(component.isVariableUsedInPrompt('Animal')).toBeTrue();
      expect(component.isVariableUsedInPrompt('ANIMAL')).toBeTrue();

      // Trying to add duplicate with different case
      component.addVariable('ANIMAL');
      expect(component.getVariableInputs().length).toBe(1);
    });

    it('should show Prompt variables section as disabled when prompt is in linked mode', () => {
      component.addVariable('custom_var');
      expect(component.inputModes['prompt']).toBe('fixed');
      fixture.detectChanges();

      let promptVarsElement =
        fixture.nativeElement.querySelector('.prompt-variables');
      expect(promptVarsElement).not.toBeNull();
      expect(
        promptVarsElement.classList.contains('disabled-section'),
      ).toBeFalse();
      expect(component.isInputDisabled('custom_var')).toBeFalse();

      // Switch prompt mode to 'linked'
      component.toggleInputMode('prompt', 'linked');
      fixture.detectChanges();
      promptVarsElement =
        fixture.nativeElement.querySelector('.prompt-variables');
      // Section is STILL visible, but marked as disabled-section
      expect(promptVarsElement).not.toBeNull();
      expect(
        promptVarsElement.classList.contains('disabled-section'),
      ).toBeTrue();
      expect(component.isInputDisabled('custom_var')).toBeTrue();
      expect(component.getInputDisabledMessage('custom_var')).toBe(
        'Prompt is linked - variables inactive',
      );

      // Switch back to 'fixed'
      component.toggleInputMode('prompt', 'fixed');
      fixture.detectChanges();
      promptVarsElement =
        fixture.nativeElement.querySelector('.prompt-variables');
      expect(
        promptVarsElement.classList.contains('disabled-section'),
      ).toBeFalse();
      expect(component.isInputDisabled('custom_var')).toBeFalse();
    });

    describe('unlinking a wired prompt', () => {
      const promptRef = {step: 'upstream_step', output: 'generated_text'};
      const varRef = {step: 'upstream_step', output: 'other_text'};

      it('disables variables while wired and re-enables them once the wire is removed', () => {
        component.addVariable('custom_var');
        const promptControl = textStepForm.get('inputs.prompt');
        const varControl = textStepForm.get('inputs.custom_var');

        promptControl?.setValue(promptRef);
        varControl?.setValue(varRef);
        expect(component.inputModes['prompt']).toBe('linked');
        expect(component.isInputDisabled('custom_var')).toBeTrue();
        expect(component.getInputDisabledMessage('custom_var')).toBe(
          'Prompt is linked - variables inactive',
        );
        expect(component.canUnlink('custom_var')).toBeFalse();

        // The editor clears the control when the last link is removed.
        promptControl?.setValue(null);
        expect(component.inputModes['prompt']).toBe('fixed');
        expect(component.isInputDisabled('custom_var')).toBeFalse();
        expect(component.getInputDisabledMessage('custom_var')).toBe('');
        expect(component.canUnlink('custom_var')).toBeTrue();
        expect(component.canUnlink('prompt')).toBeFalse();
      });

      it('keeps an explicitly chosen link mode when no wire was connected', () => {
        component.addVariable('custom_var');
        component.toggleInputMode('prompt', 'linked');
        textStepForm.get('inputs.custom_var')?.setValue('value');
        expect(component.inputModes['prompt']).toBe('linked');
        expect(component.isInputDisabled('custom_var')).toBeTrue();
      });
    });

    it('should append variable placeholder to prompt when appendToPrompt() is called', () => {
      textStepForm.get('inputs.prompt')?.setValue('Generate a landscape with');
      component.addVariable('weather');
      expect(component.isVariableUsedInPrompt('weather')).toBeFalse();

      component.appendToPrompt('weather');
      expect(textStepForm.get('inputs.prompt')?.value).toBe(
        'Generate a landscape with <weather>',
      );
      expect(component.isVariableUsedInPrompt('weather')).toBeTrue();
    });

    it('should show warning message and allow variable removal via removeVariable', () => {
      component.addVariable('hero_name');
      expect(component.isVariableUsedInPrompt('hero_name')).toBeFalse();

      // When user adds <hero_name> to prompt
      textStepForm
        .get('inputs.prompt')
        ?.setValue('The brave <hero_name> saved the day');
      expect(component.isVariableUsedInPrompt('hero_name')).toBeTrue();

      // When user removes from prompt
      textStepForm
        .get('inputs.prompt')
        ?.setValue('The brave hero saved the day');
      expect(component.isVariableUsedInPrompt('hero_name')).toBeFalse();

      // User removes variable
      component.removeVariable('hero_name');
      expect(component.getVariableInputs().length).toBe(0);
      const inputsGroup = textStepForm.get('inputs') as FormGroup;
      expect(inputsGroup.contains('hero_name')).toBeFalse();
    });

    it('should not allow removing base input ports via removeVariable', () => {
      component.removeVariable('prompt');
      expect(component.getBaseInputs().map(i => i.name)).toContain('prompt');
      const inputsGroup = textStepForm.get('inputs') as FormGroup;
      expect(inputsGroup.contains('prompt')).toBeTrue();
    });

    it('should restore dynamic variables on initialization when loading existing form state', () => {
      const existingForm = fb.group({
        stepId: ['text_step_existing'],
        type: [NodeTypes.GENERATE_TEXT],
        status: ['idle'],
        inputs: fb.group({
          prompt: ['Write a story about <protagonist> in <setting>'],
          input_images: [null],
          input_videos: [null],
          protagonist: ['Arthur'],
          setting: [{step: 'step_setting', output: 'generated_text'}],
          orphan_var: ['value'],
        }),
        settings: fb.group({
          model: ['gemini-3-flash-preview'],
          temperature: [0.7],
        }),
        outputs: fb.group({
          generated_text: [{type: 'text'}],
        }),
      });

      const newFixture = TestBed.createComponent(GenericStepComponent);
      const newComponent = newFixture.componentInstance;
      newComponent.stepForm = existingForm;
      newComponent.config = GENERATE_TEXT_STEP_CONFIG;
      newComponent.stepIndex = 0;
      newFixture.detectChanges();

      expect(newComponent.getBaseInputs().length).toBe(3);
      expect(newComponent.getVariableInputs().length).toBe(3);
      const varNames = newComponent.getVariableInputs().map(i => i.name);
      expect(varNames).toContain('protagonist');
      expect(varNames).toContain('setting');
      expect(varNames).toContain('orphan_var');
      expect(newComponent.inputModes['protagonist']).toBe('fixed');
      expect(newComponent.inputModes['setting']).toBe('linked');
      expect(newComponent.isVariableUsedInPrompt('protagonist')).toBeTrue();
      expect(newComponent.isVariableUsedInPrompt('setting')).toBeTrue();
      expect(newComponent.isVariableUsedInPrompt('orphan_var')).toBeFalse();
    });

    describe('initializeInputMode', () => {
      it('should set inputModes to linked or fixed via initializeInputMode', () => {
        const inputs = component.stepForm.get('inputs') as FormGroup;
        inputs.addControl('var_fixed', fb.control('hello'));
        inputs.addControl(
          'var_linked',
          fb.control({step: 'step_1', output: 'text'}),
        );

        (
          component as unknown as {
            initializeInputMode: (name: string, inputs: FormGroup) => void;
          }
        ).initializeInputMode('var_fixed', inputs);
        (
          component as unknown as {
            initializeInputMode: (name: string, inputs: FormGroup) => void;
          }
        ).initializeInputMode('var_linked', inputs);

        expect(component.inputModes['var_fixed']).toBe('fixed');
        expect(component.inputModes['var_linked']).toBe('linked');
      });
    });
  });

  describe('Generate Text Google search setting', () => {
    const GOOGLE_SEARCH_LABEL = 'Google search';

    let fb: FormBuilder;

    const buildTextStepForm = (googleSearch: boolean | null): FormGroup => {
      const settings: FormGroup = fb.group({
        model: ['gemini-3.8-flash'],
        temperature: [0.7],
      });
      if (googleSearch !== null) {
        settings.addControl('google_search', fb.control(googleSearch));
      }
      return fb.group({
        stepId: ['text_step_search'],
        type: [NodeTypes.GENERATE_TEXT],
        status: ['idle'],
        inputs: fb.group({
          prompt: ['What is the weather today?'],
          input_images: [null],
          input_videos: [null],
        }),
        settings,
        outputs: fb.group({
          generated_text: [{type: 'text'}],
        }),
      });
    };

    const mountStep = (
      stepForm: FormGroup,
    ): ComponentFixture<GenericStepComponent> => {
      const stepFixture = TestBed.createComponent(GenericStepComponent);
      const stepComponent = stepFixture.componentInstance;
      stepComponent.stepForm = stepForm;
      stepComponent.config = GENERATE_TEXT_STEP_CONFIG;
      stepComponent.stepIndex = 0;
      stepFixture.detectChanges();
      return stepFixture;
    };

    const findGoogleSearchCheckbox = (
      stepFixture: ComponentFixture<GenericStepComponent>,
    ): HTMLElement | null => {
      const checkbox = stepFixture.debugElement
        .queryAll(By.css('mat-checkbox'))
        .find(
          el =>
            (el.nativeElement as HTMLElement).textContent?.trim() ===
            GOOGLE_SEARCH_LABEL,
        );
      return checkbox ? (checkbox.nativeElement as HTMLElement) : null;
    };

    const findNativeInput = (checkbox: HTMLElement | null): HTMLInputElement =>
      checkbox?.querySelector('input[type="checkbox"]') as HTMLInputElement;

    beforeEach(() => {
      fb = TestBed.inject(FormBuilder);
    });

    it('declares google_search as an unchecked checkbox after temperature', () => {
      const settingNames = GENERATE_TEXT_STEP_CONFIG.settings.map(s => s.name);
      const googleSearchSetting = GENERATE_TEXT_STEP_CONFIG.settings.find(
        s => s.name === 'google_search',
      );

      expect(settingNames).toEqual(['model', 'temperature', 'google_search']);
      expect(googleSearchSetting?.type).toBe('checkbox');
      expect(googleSearchSetting?.label).toBe(GOOGLE_SEARCH_LABEL);
      expect(googleSearchSetting?.defaultValue).toBeFalse();
    });

    it('renders an unchecked "Google search" checkbox for a new step', () => {
      const stepForm = buildTextStepForm(false);
      const stepFixture = mountStep(stepForm);
      const checkbox = findGoogleSearchCheckbox(stepFixture);

      expect(checkbox).not.toBeNull();
      expect(findNativeInput(checkbox).checked).toBeFalse();
      expect(stepForm.get('settings.google_search')?.value).toBeFalse();
    });

    it('adds google_search as false to a legacy step without the key', () => {
      const stepForm = buildTextStepForm(null);
      const settings = stepForm.get('settings') as FormGroup;
      expect(settings.contains('google_search')).toBeFalse();

      const stepFixture = mountStep(stepForm);

      expect(settings.contains('google_search')).toBeTrue();
      expect(settings.get('google_search')?.value).toBeFalse();
      expect(
        findNativeInput(findGoogleSearchCheckbox(stepFixture)).checked,
      ).toBeFalse();
    });

    it('does not mark a legacy step or its parent form dirty when backfilling google_search', () => {
      const stepForm = buildTextStepForm(null);
      const parentForm = fb.group({steps: fb.array([stepForm])});
      parentForm.markAsPristine();

      mountStep(stepForm);

      expect(stepForm.get('settings.google_search')?.value).toBeFalse();
      expect(stepForm.pristine).toBeTrue();
      expect(parentForm.pristine).toBeTrue();
    });

    it('renders a persisted true value as checked', () => {
      const stepFixture = mountStep(buildTextStepForm(true));

      expect(
        findNativeInput(findGoogleSearchCheckbox(stepFixture)).checked,
      ).toBeTrue();
    });

    it('updates settings.google_search when the checkbox is clicked', () => {
      const stepForm = buildTextStepForm(false);
      const stepFixture = mountStep(stepForm);
      const nativeInput = findNativeInput(
        findGoogleSearchCheckbox(stepFixture),
      );
      const googleSearchControl = stepForm.get('settings.google_search');

      nativeInput.click();
      stepFixture.detectChanges();
      expect(googleSearchControl?.value).toBeTrue();
      expect(stepForm.value.settings.google_search).toBeTrue();

      nativeInput.click();
      stepFixture.detectChanges();
      expect(googleSearchControl?.value).toBeFalse();
    });
  });

  describe('Retired Gemini 2.5 text model hydration', () => {
    let fb: FormBuilder;

    const buildLegacyTextStepForm = (model: string): FormGroup =>
      fb.group({
        stepId: ['text_step_legacy'],
        type: [NodeTypes.GENERATE_TEXT],
        status: ['idle'],
        inputs: fb.group({
          prompt: ['Summarize the notes'],
          input_images: [null],
          input_videos: [null],
        }),
        settings: fb.group({
          model: [model],
          temperature: [0.7],
          google_search: [false],
        }),
        outputs: fb.group({
          generated_text: [{type: 'text'}],
        }),
      });

    beforeEach(() => {
      fb = TestBed.inject(FormBuilder);
    });

    it('normalizes legacy Gemini 2.5 text models on standalone hydration without dirtying the form', () => {
      [
        ['gemini-2.5-pro', 'gemini-4-argon'],
        ['gemini-2.5-flash', 'gemini-4-hydrogen'],
      ].forEach(([legacyModel, expectedModel]) => {
        const stepForm = buildLegacyTextStepForm(legacyModel);
        const parentForm = fb.group({steps: fb.array([stepForm])});
        stepForm.markAsPristine();
        parentForm.markAsPristine();

        const stepFixture = TestBed.createComponent(GenericStepComponent);
        const stepComponent = stepFixture.componentInstance;
        stepComponent.stepForm = stepForm;
        stepComponent.config = GENERATE_TEXT_STEP_CONFIG;
        stepComponent.stepIndex = 0;
        stepFixture.detectChanges();

        expect(stepForm.get('settings.model')?.value).toBe(expectedModel);
        expect(stepForm.pristine).toBeTrue();
        expect(parentForm.pristine).toBeTrue();
      });
    });
  });

  describe('Image node resolution and aspect ratio features', () => {
    it('should include auto in aspect ratio options, disabled in generate_image and enabled in edit_image mode', () => {
      const aspectRatioSetting = component.localConfig.settings.find(
        s => s.name === 'aspect_ratio',
      );
      expect(aspectRatioSetting).toBeDefined();
      const autoOption = aspectRatioSetting?.options?.find(
        o => o.value === 'auto',
      );
      expect(autoOption).toBeDefined();
      expect(autoOption?.label).toBe('Auto (Dynamic)');

      // Default mode is generate_image -> auto must be disabled
      expect(autoOption?.disabled).toBeTrue();

      // Switch to edit_image ("Edit Image / Inpainting") -> auto must be enabled
      component.stepForm.get('settings.mode')?.setValue('edit_image');
      fixture.detectChanges();
      expect(autoOption?.disabled).toBeFalse();

      // Set aspect_ratio to auto in edit_image mode
      component.stepForm.get('settings.aspect_ratio')?.setValue('auto');
      expect(component.stepForm.get('settings.aspect_ratio')?.value).toBe(
        'auto',
      );

      // Switch back to generate_image -> auto must become disabled and reset to 1:1
      component.stepForm.get('settings.mode')?.setValue('generate_image');
      fixture.detectChanges();
      expect(autoOption?.disabled).toBeTrue();
      expect(component.stepForm.get('settings.aspect_ratio')?.value).toBe(
        '1:1',
      );
    });

    it('should have resolution setting visible in generate_image and edit_image modes, and hidden in upscale/vto', () => {
      const resolutionSetting = component.localConfig.settings.find(
        s => s.name === 'resolution',
      );
      expect(resolutionSetting).toBeDefined();

      // Default mode is generate_image
      expect(resolutionSetting?.hidden).toBeFalse();

      // Switch to edit_image
      component.stepForm.get('settings.mode')?.setValue('edit_image');
      expect(resolutionSetting?.hidden).toBeFalse();

      // Switch to upscale_image
      component.stepForm.get('settings.mode')?.setValue('upscale_image');
      expect(resolutionSetting?.hidden).toBeTrue();

      // Switch to virtual_try_on
      component.stepForm.get('settings.mode')?.setValue('virtual_try_on');
      expect(resolutionSetting?.hidden).toBeTrue();
    });

    it('should update resolution options based on model capabilities and reset if invalid', () => {
      // Default model is gemini-3.1-flash-image which supports 1K, 2K, 4K
      const resolutionSetting = component.localConfig.settings.find(
        s => s.name === 'resolution',
      );
      expect(resolutionSetting?.options?.map(o => o.value)).toEqual([
        '1K',
        '2K',
        '4K',
      ]);

      // Set resolution to 4K
      component.stepForm.get('settings.resolution')?.setValue('4K');
      expect(component.stepForm.get('settings.resolution')?.value).toBe('4K');

      // Change model to gemini-3.1-flash-lite-image which only supports 1K
      component.stepForm
        .get('settings.model')
        ?.setValue('gemini-3.1-flash-lite-image');

      expect(resolutionSetting?.options?.map(o => o.value)).toEqual(['1K']);
      // Should automatically reset to first option (1K) since 4K is not supported
      expect(component.stepForm.get('settings.resolution')?.value).toBe('1K');
    });
  });

  describe('Collapsed State', () => {
    it('should initialize collapsed control on stepForm and set isCollapsed to false', () => {
      expect(component.stepForm.contains('collapsed')).toBeTrue();
      expect(component.stepForm.get('collapsed')?.value).toBeFalse();
      expect(component.isCollapsed).toBeFalse();
    });

    it('should update isCollapsed when collapsed form control value changes', () => {
      component.stepForm.get('collapsed')?.setValue(true);
      expect(component.isCollapsed).toBeTrue();

      component.stepForm.get('collapsed')?.setValue(false);
      expect(component.isCollapsed).toBeFalse();
    });

    it('should toggle collapse, mark form dirty, stop event propagation, and emit collapseChange', () => {
      const event = new MouseEvent('click');
      spyOn(event, 'stopPropagation');
      spyOn(component.collapseChange, 'emit');

      component.toggleCollapse(event);

      expect(event.stopPropagation).toHaveBeenCalled();
      expect(component.isCollapsed).toBeTrue();
      expect(component.stepForm.get('collapsed')?.value).toBeTrue();
      expect(component.stepForm.get('collapsed')?.dirty).toBeTrue();
      expect(component.stepForm.dirty).toBeTrue();
      expect(component.collapseChange.emit).toHaveBeenCalledWith(true);

      component.toggleCollapse();
      expect(component.isCollapsed).toBeFalse();
      expect(component.stepForm.get('collapsed')?.value).toBeFalse();
      expect(component.collapseChange.emit).toHaveBeenCalledWith(false);
    });
  });

  describe('Loop Node', () => {
    const query = (selector: string): HTMLElement | null =>
      fixture.nativeElement.querySelector(selector);

    function initLoopStep(
      mode: string,
      itemType = 'image',
      folderId: number | null = null,
    ): FormGroup {
      const loopForm = fb.group({
        stepId: ['loop_1'],
        type: [NodeTypes.LOOP],
        status: ['idle'],
        collapsed: [false],
        inputs: fb.group({
          folder: [folderId],
          items_text: [''],
          loop_ending: [null],
        }),
        settings: fb.group({
          mode: [mode],
          item_type: [itemType],
        }),
        outputs: fb.group({
          current_item: [{type: itemType}],
        }),
      });
      component.stepForm = loopForm;
      component.config = LOOP_STEP_CONFIG;
      component.ngOnChanges({
        stepForm: {
          currentValue: loopForm,
          previousValue: null,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      fixture.detectChanges();
      return loopForm;
    }

    const findSetting = (name: string) =>
      component.localConfig.settings.find(s => s.name === name);
    const findInput = (name: string) =>
      component.localConfig.inputs.find(i => i.name === name);
    const currentItemType = () =>
      component.localConfig.outputs.find(o => o.name === 'current_item')?.type;

    it('shows the folder input and hides items_text in folder mode', () => {
      initLoopStep('folder', 'video');

      expect(findInput(LOOP_FOLDER_INPUT)?.hidden).toBeFalse();
      expect(findSetting('item_type')?.hidden).toBeFalsy();
      expect(findInput('items_text')?.hidden).toBeTrue();
      expect(component.stepForm.get('inputs.items_text')?.disabled).toBeTrue();
      expect(currentItemType()).toBe('video');
    });

    it('switches to text_input mode with a text current_item port', () => {
      const loopForm = initLoopStep('folder');
      loopForm.get('settings.mode')?.setValue('text_input');

      const itemsTextInput = findInput('items_text');
      expect(findInput(LOOP_FOLDER_INPUT)?.hidden).toBeTrue();
      expect(findSetting('item_type')?.hidden).toBeTrue();
      expect(itemsTextInput?.hidden).toBeFalse();
      expect(itemsTextInput?.required).toBeTrue();
      expect(component.stepForm.get('inputs.items_text')?.enabled).toBeTrue();
      expect(currentItemType()).toBe('text');
      expect(loopForm.get('outputs.current_item')?.value).toEqual({
        type: 'text',
      });
    });

    it('updates the current_item type when item_type changes', () => {
      const loopForm = initLoopStep('folder');
      loopForm.get('settings.item_type')?.setValue('audio');
      expect(currentItemType()).toBe('audio');
    });

    it('always shows the static max loops hint', () => {
      initLoopStep('folder');
      expect(query('#loop-capacity-hint-loop_1')?.textContent).toContain(
        `Max ${MAX_LOOP_ITEMS} loops`,
      );
    });

    it('marks loop_ending as a linked-only input', () => {
      initLoopStep('folder');
      expect(findInput('loop_ending')?.linkedOnly).toBeTrue();
      expect(component.inputModes['loop_ending']).toBe('linked');
    });

    describe('Linked Items mode', () => {
      const imageRef = {step: 'img_a', output: 'generated_image'};
      const linkedItemsControl = (): AbstractControl =>
        component.stepForm.get('inputs.linked_items') as AbstractControl;
      const itemsTextControl = (): AbstractControl =>
        component.stepForm.get('inputs.items_text') as AbstractControl;
      const folderIdControl = (): AbstractControl =>
        component.stepForm.get(
          `inputs.${LOOP_FOLDER_INPUT}`,
        ) as AbstractControl;

      it('shows item_type and the linked_items port, hides the folder', () => {
        initLoopStep('linked_items', 'video');

        const linkedItemsInput = findInput('linked_items');
        expect(findInput(LOOP_FOLDER_INPUT)?.hidden).toBeTrue();
        expect(findSetting('item_type')?.hidden).toBeFalse();
        expect(findInput('items_text')?.hidden).toBeTrue();
        expect(linkedItemsInput?.hidden).toBeFalse();
        expect(linkedItemsInput?.required).toBeTrue();
        expect(linkedItemsInput?.type).toBe('video');
        expect(currentItemType()).toBe('video');
        expect(linkedItemsInput?.linkedOnly).toBeFalsy();
        if (linkedItemsInput) {
          expect(component.getMaxMediaItems(linkedItemsInput)).toBe(100);
        }
      });

      it('applies only the linked_items validator', () => {
        initLoopStep('linked_items');

        const linkedItems = linkedItemsControl();
        const folderId = folderIdControl();
        expect(linkedItems.enabled).toBeTrue();
        expect(linkedItems.hasError('linkedItemsRequired')).toBeTrue();
        expect(itemsTextControl().disabled).toBeTrue();
        expect(folderId.hasValidator(Validators.required)).toBeFalse();
        expect(folderId.disabled).toBeTrue();

        linkedItems.setValue([imageRef]);
        expect(linkedItems.valid).toBeTrue();

        linkedItems.setValue([{sourceAssetId: 7, previewUrl: ''}]);
        expect(linkedItems.valid).toBeTrue();
      });

      it('renders the port with its E2E test id', () => {
        initLoopStep('linked_items');
        const port = query('[data-testid="loop-linked-items-port"]');
        expect(port?.getAttribute('data-port-name')).toBe('linked_items');
      });

      it('keeps the port type in sync with item_type', () => {
        const loopForm = initLoopStep('linked_items');
        loopForm.get('settings.item_type')?.setValue('audio');

        expect(findInput('linked_items')?.type).toBe('audio');
        expect(currentItemType()).toBe('audio');
      });

      it('uses the dynamic port type for drag compatibility', () => {
        const loopForm = initLoopStep('linked_items', 'image');
        component.dragSourcePort = {
          stepId: 'img_a',
          outputName: 'generated_image',
          type: 'image',
        };
        const linkedItemsInput = findInput('linked_items');
        expect(linkedItemsInput).toBeDefined();
        if (!linkedItemsInput) return;
        expect(
          component.isCompatibleWithActiveDrag(linkedItemsInput),
        ).toBeTrue();

        loopForm.get('settings.item_type')?.setValue('video');
        expect(
          component.isCompatibleWithActiveDrag(linkedItemsInput),
        ).toBeFalse();
      });

      it('applies the right validators when switching through every mode', () => {
        const loopForm = initLoopStep('linked_items');
        const modeControl = loopForm.get('settings.mode');

        modeControl?.setValue('text_input');
        const itemsText = itemsTextControl();
        expect(linkedItemsControl().disabled).toBeTrue();
        expect(findInput('linked_items')?.hidden).toBeTrue();
        expect(itemsText.enabled).toBeTrue();
        expect(itemsText.hasValidator(Validators.required)).toBeTrue();
        expect(itemsText.hasValidator(loopItemsTextValidator)).toBeTrue();
        itemsText.setValue(' , ');
        expect(itemsText.hasError('loopItemsTextEmpty')).toBeTrue();
        itemsText.setValue({step: 'txt_1', output: 'generated_text'});
        expect(itemsText.valid).toBeTrue();

        modeControl?.setValue('folder');
        const folderId = folderIdControl();
        expect(itemsTextControl().disabled).toBeTrue();
        expect(linkedItemsControl().disabled).toBeTrue();
        expect(folderId.hasValidator(Validators.required)).toBeTrue();
        expect(findInput(LOOP_FOLDER_INPUT)?.hidden).toBeFalse();

        modeControl?.setValue('linked_items');
        expect(linkedItemsControl().enabled).toBeTrue();
        expect(
          linkedItemsControl().hasValidator(loopLinkedItemsRequiredValidator),
        ).toBeTrue();
        expect(folderIdControl().hasValidator(Validators.required)).toBeFalse();
      });

      it('keeps every source input disabled on a read-only form', () => {
        const loopForm = fb.group({
          stepId: ['loop_1'],
          type: [NodeTypes.LOOP],
          status: ['idle'],
          collapsed: [false],
          inputs: fb.group({
            items_text: [''],
            linked_items: [[imageRef]],
            loop_ending: [null],
          }),
          settings: fb.group({
            mode: ['linked_items'],
            item_type: ['image'],
          }),
          outputs: fb.group({current_item: [{type: 'image'}]}),
        });
        loopForm.disable();
        component.stepForm = loopForm;
        component.config = LOOP_STEP_CONFIG;
        component.ngOnChanges({
          stepForm: {
            currentValue: loopForm,
            previousValue: null,
            firstChange: false,
            isFirstChange: () => false,
          },
        });

        expect(linkedItemsControl().disabled).toBeTrue();
        expect(itemsTextControl().disabled).toBeTrue();
        expect(linkedItemsControl().value).toEqual([imageRef]);
      });
    });

    describe('Media Gallery folder input', () => {
      const folderRef: StepOutputReference = {
        step: 'user_input',
        output: 'Target',
      };
      const folderControl = (): AbstractControl =>
        component.stepForm.get(
          `inputs.${LOOP_FOLDER_INPUT}`,
        ) as AbstractControl;

      it('declares the folder as a hidden, root-less folder input', () => {
        const folderInput = LOOP_STEP_CONFIG.inputs.find(
          i => i.name === LOOP_FOLDER_INPUT,
        );
        expect(folderInput).toEqual(
          jasmine.objectContaining({
            type: 'folder',
            allowRoot: false,
            required: false,
            hidden: true,
          }),
        );
        expect(
          LOOP_STEP_CONFIG.settings.some(s => s.name === 'folder_id'),
        ).toBeFalse();
      });

      it('shows, enables and requires the folder in folder mode', () => {
        initLoopStep('folder');
        const folderInput = findInput(LOOP_FOLDER_INPUT);
        const control = folderControl();

        expect(folderInput?.hidden).toBeFalse();
        expect(folderInput?.required).toBeTrue();
        expect(control.enabled).toBeTrue();
        expect(control.hasValidator(Validators.required)).toBeTrue();
        expect(control.hasValidator(folderInputValidator)).toBeTrue();
        expect(control.hasError('required')).toBeTrue();
        expect(component.stepForm.invalid).toBeTrue();
      });

      it('accepts a fixed folder id or a linked Folder parameter', () => {
        initLoopStep('folder', 'image', 8);
        const control = folderControl();
        expect(control.valid).toBeTrue();

        control.setValue(folderRef);
        expect(control.valid).toBeTrue();
      });

      it('rejects the choose value and non-positive ids', () => {
        initLoopStep('folder');
        const control = folderControl();

        control.setValue(LOOP_FOLDER_CHOOSE_VALUE);
        expect(control.hasError('invalidLoopFolder')).toBeTrue();
        control.setValue(0);
        expect(control.hasError('invalidLoopFolder')).toBeTrue();
      });

      it('hides, disables and keeps the folder value outside folder mode', () => {
        const loopForm = initLoopStep('folder', 'image', 8);
        const modeControl = loopForm.get('settings.mode');

        modeControl?.setValue('text_input');
        const folderInput = findInput(LOOP_FOLDER_INPUT);
        const textModeControl = folderControl();
        expect(folderInput?.hidden).toBeTrue();
        expect(folderInput?.required).toBeFalse();
        expect(textModeControl.disabled).toBeTrue();
        expect(textModeControl.hasValidator(Validators.required)).toBeFalse();
        expect(textModeControl.value).toBe(8);

        modeControl?.setValue('linked_items');
        expect(folderControl().disabled).toBeTrue();

        modeControl?.setValue('folder');
        const folderModeControl = folderControl();
        expect(folderModeControl.enabled).toBeTrue();
        expect(folderModeControl.value).toBe(8);
      });

      (['image', 'video', 'audio'] as LoopItemType[]).forEach(itemType => {
        it(`previews ${itemType} items in the folder picker`, () => {
          initLoopStep('folder', itemType);
          expect(component.folderPickerMimeType()).toBe(
            LOOP_ITEM_TYPE_MIME_MAP[itemType],
          );
        });
      });

      it('updates the picker preview when the item type changes', () => {
        const loopForm = initLoopStep('folder', 'image');
        loopForm.get('settings.item_type')?.setValue('video');
        expect(component.folderPickerMimeType()).toBe('video/*');
      });
    });
  });

  describe('Output folder input', () => {
    /** Binds a media node form to the component, as the editor does. */
    function mountMediaStep(config: StepConfig, stepId: string): FormGroup {
      const form = fb.group({
        stepId: [stepId],
        type: [config.type],
        status: ['idle'],
        collapsed: [false],
        inputs: fb.group({}),
        settings: fb.group({}),
        outputs: fb.group({}),
      });
      component.stepForm = form;
      component.config = config;
      component.ngOnChanges({
        stepForm: {
          currentValue: form,
          previousValue: null,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      fixture.detectChanges();
      return form;
    }

    const findOutputFolderInput = (): StepInput | undefined =>
      component.localConfig.inputs.find(
        i => i.name === OUTPUT_FOLDER_INPUT_NAME,
      );

    it('is visible on the Image node in every mode', () => {
      IMAGE_MODE_OPTIONS.forEach(({value}) => {
        component.stepForm.get('settings.mode')?.setValue(value);
        fixture.detectChanges();
        const outputFolderInput = findOutputFolderInput();
        expect(outputFolderInput).withContext(value).toBeDefined();
        expect(outputFolderInput?.hidden).withContext(value).toBeFalsy();
        expect(
          component.stepForm.get(`inputs.${OUTPUT_FOLDER_INPUT_NAME}`)?.enabled,
        )
          .withContext(value)
          .toBeTrue();
      });
    });

    const MEDIA_CASES: ReadonlyArray<{
      config: StepConfig;
      stepId: string;
      mimeType: string;
    }> = [
      {config: IMAGE_STEP_CONFIG, stepId: 'img_1', mimeType: 'image/*'},
      {
        config: GENERATE_VIDEO_STEP_CONFIG,
        stepId: 'video_1',
        mimeType: 'video/*',
      },
      {
        config: GENERATE_AUDIO_STEP_CONFIG,
        stepId: 'audio_1',
        mimeType: 'audio/*',
      },
    ];

    MEDIA_CASES.forEach(({config, stepId, mimeType}) => {
      it(`is an optional, root-allowing folder input on the ${config.type} node`, () => {
        const form = mountMediaStep(config, stepId);
        const outputFolderInput = findOutputFolderInput();
        const control = form.get(`inputs.${OUTPUT_FOLDER_INPUT_NAME}`);

        expect(outputFolderInput?.type).toBe('folder');
        expect(outputFolderInput?.allowRoot).toBeTrue();
        expect(outputFolderInput?.required).toBeFalse();
        expect(control?.value).toBeNull();
        expect(control?.valid).toBeTrue();
        expect(control?.hasValidator(Validators.required)).toBeFalse();
        expect(control?.hasValidator(folderInputValidator)).toBeTrue();
        expect(form.get('settings.output_folder_id')).toBeNull();
      });

      it(`previews ${mimeType} in the ${config.type} folder picker`, () => {
        mountMediaStep(config, stepId);
        expect(component.folderPickerMimeType()).toBe(mimeType);
      });
    });

    it('accepts a linked Folder parameter and rejects invalid ids', () => {
      const form = mountMediaStep(IMAGE_STEP_CONFIG, 'img_1');
      const control = form.get(`inputs.${OUTPUT_FOLDER_INPUT_NAME}`);

      control?.setValue({step: 'user_input', output: 'Target'});
      expect(control?.valid).toBeTrue();
      control?.setValue(42);
      expect(control?.valid).toBeTrue();
      control?.setValue(-1);
      expect(control?.hasError('invalidLoopFolder')).toBeTrue();
    });
  });

  describe('Loop folder helpers', () => {
    it('accepts only positive integer folder ids', () => {
      expect(toLoopFolderId(5)).toBe(5);
      expect(toLoopFolderId(0)).toBeNull();
      expect(toLoopFolderId(-3)).toBeNull();
      expect(toLoopFolderId(1.5)).toBeNull();
      expect(toLoopFolderId(LOOP_FOLDER_CHOOSE_VALUE)).toBeNull();
      expect(toLoopFolderId('5')).toBeNull();
      expect(toLoopFolderId(null)).toBeNull();
    });

    it('rejects any non-null value that is not a folder id', () => {
      expect(loopFolderIdValidator(new FormControl(null))).toBeNull();
      expect(loopFolderIdValidator(new FormControl(12))).toBeNull();
      expect(
        loopFolderIdValidator(new FormControl(LOOP_FOLDER_CHOOSE_VALUE)),
      ).toEqual({invalidLoopFolder: true});
      expect(loopFolderIdValidator(new FormControl(-1))).toEqual({
        invalidLoopFolder: true,
      });
    });

    it('maps each loop item type to a media preview type', () => {
      expect(LOOP_ITEM_TYPE_MIME_MAP).toEqual({
        image: 'image/*',
        video: 'video/*',
        audio: 'audio/*',
      });
    });
  });

  describe('Execution preview visibility', () => {
    const entry = {
      step_id: 'image_step_1',
      state: 'COMPLETED',
      attempts: 1,
      history: [
        {step_inputs: {prompt: 'a'}, step_outputs: {generated_image: [1]}},
        {step_inputs: {prompt: 'b'}, step_outputs: {generated_image: [2]}},
      ],
    };

    it('binds the latest history entry outputs', () => {
      component.stepExecution = entry;
      expect(component.latestStepOutputs()).toEqual({generated_image: [2]});
      expect(component.latestStepInputs()).toEqual({prompt: 'b'});
      expect(component.showExecutionResults()).toBeTrue();
    });

    it('hides the output preview when an output is linked', () => {
      component.stepExecution = entry;
      component.isOutputLinked = true;
      expect(component.showOutputPreview()).toBeFalse();
      expect(component.showExecutionResults()).toBeFalse();
    });

    it('still shows errors when an output is linked', () => {
      component.stepExecution = {
        ...entry,
        state: 'FAILED',
        last_error: {category: 'TRANSIENT', detail: 'boom'},
      };
      component.isOutputLinked = true;
      expect(component.showExecutionResults()).toBeTrue();
    });
  });

  describe('Results height cap toggle', () => {
    const entry = {
      step_id: 'image_step_1',
      state: 'COMPLETED',
      attempts: 1,
      history: [
        {step_inputs: {prompt: 'a'}, step_outputs: {generated_image: [1]}},
      ],
    };
    const toggleButton = (): HTMLButtonElement | null =>
      (fixture.nativeElement as HTMLElement).querySelector(
        '#step-results-toggle-image_step_1',
      );
    const resultsClip = (): HTMLElement | null =>
      (fixture.nativeElement as HTMLElement).querySelector('.results-clip');

    beforeEach(() => {
      component.stepExecution = entry;
    });

    it('labels the toggle from the expanded state', () => {
      expect(component.resultsToggleLabel()).toBe('Show more');
      component.resultsExpanded.set(true);
      expect(component.resultsToggleLabel()).toBe('Show less');
    });

    it('flips the expanded state and stops the click from propagating', () => {
      const event = new MouseEvent('click');
      const stopSpy = spyOn(event, 'stopPropagation');

      component.toggleResults(event);
      expect(component.resultsExpanded()).toBeTrue();
      expect(stopSpy).toHaveBeenCalled();

      component.toggleResults(event);
      expect(component.resultsExpanded()).toBeFalse();
    });

    it('hides the toggle while the results do not overflow', () => {
      fixture.detectChanges();
      component.resultsOverflowing.set(false);
      fixture.detectChanges();

      expect(resultsClip()).not.toBeNull();
      expect(toggleButton()).toBeNull();
    });

    it('shows the toggle when results overflow and expands on click', () => {
      fixture.detectChanges();
      component.resultsOverflowing.set(true);
      fixture.detectChanges();

      const button = toggleButton();
      expect(button?.textContent?.trim()).toBe('Show more');
      expect(button?.getAttribute('aria-expanded')).toBe('false');

      button?.click();
      fixture.detectChanges();

      const clip = resultsClip();
      const expandedButton = toggleButton();
      expect(clip?.classList).toContain('expanded');
      expect(expandedButton?.textContent?.trim()).toBe('Show less');
      expect(expandedButton?.getAttribute('aria-expanded')).toBe('true');
    });

    it('keeps mousedown and pointerdown on the toggle from reaching the canvas', () => {
      fixture.detectChanges();
      component.resultsOverflowing.set(true);
      fixture.detectChanges();

      const host = fixture.nativeElement as HTMLElement;
      const reachedHost: string[] = [];
      host.addEventListener('mousedown', () => reachedHost.push('mousedown'));
      host.addEventListener('pointerdown', () =>
        reachedHost.push('pointerdown'),
      );
      const button = toggleButton();
      button?.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
      button?.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));

      expect(button).not.toBeNull();
      expect(reachedHost).toEqual([]);
    });

    it('resets the expanded state when the Results section is hidden', () => {
      fixture.detectChanges();
      component.resultsExpanded.set(true);
      expect(resultsClip()).not.toBeNull();

      component.stepExecution = null;
      fixture.detectChanges();

      expect(resultsClip()).toBeNull();
      expect(component.resultsExpanded()).toBeFalse();
    });

    it('re-measures on collapse and clears overflow when content fits', () => {
      fixture.detectChanges();
      component.resultsOverflowing.set(true);
      component.resultsExpanded.set(true);
      fixture.detectChanges();
      spyOn(window, 'requestAnimationFrame').and.callFake(
        (callback: FrameRequestCallback): number => {
          callback(0);
          return 0;
        },
      );

      component.toggleResults(new MouseEvent('click'));

      expect(component.resultsExpanded()).toBeFalse();
      expect(component.resultsOverflowing()).toBeFalse();
    });

    it('disconnects the overflow observer on destroy', () => {
      const disconnectSpy = spyOn(
        ResizeObserver.prototype,
        'disconnect',
      ).and.callThrough();
      fixture.detectChanges();
      expect(resultsClip()).not.toBeNull();

      fixture.destroy();

      expect(disconnectSpy).toHaveBeenCalled();
    });
  });

  describe('Loop Ending output port', () => {
    const loopEndingPortSelector =
      '[data-port-type="output"][data-port-name="loop_ending"]';
    const generatedImagePortSelector =
      '[data-port-type="output"][data-port-name="generated_image"]';

    it('hides the loop_ending output port by default', () => {
      const outputNames = component.visibleOutputs().map(o => o.name);
      expect(outputNames).not.toContain('loop_ending');
      expect(outputNames).toContain('generated_image');

      const host: HTMLElement = fixture.nativeElement;
      expect(host.querySelector(loopEndingPortSelector)).toBeNull();
      expect(host.querySelector(generatedImagePortSelector)).not.toBeNull();
    });

    it('shows the loop_ending output port when enabled', () => {
      component.showLoopEndingOutput = true;
      fixture.detectChanges();

      expect(component.visibleOutputs().map(o => o.name)).toContain(
        'loop_ending',
      );
      const host: HTMLElement = fixture.nativeElement;
      expect(host.querySelector(loopEndingPortSelector)).not.toBeNull();
    });

    it('hides the port again when disabled', () => {
      component.showLoopEndingOutput = true;
      fixture.detectChanges();
      component.showLoopEndingOutput = false;
      fixture.detectChanges();

      const host: HTMLElement = fixture.nativeElement;
      expect(host.querySelector(loopEndingPortSelector)).toBeNull();
    });

    it('keeps the loop_ending control in the outputs form group', () => {
      expect(component.stepForm.get('outputs.loop_ending')).not.toBeNull();
    });
  });

  describe('Input unlink menu', () => {
    const linkedRef: StepOutputReference = {step: 'src_step', output: 'out'};
    const promptPortSelector =
      '[data-port-type="input"][data-port-name="prompt"]';
    let emitted: StepInputUnlinkEvent[];
    let portElement: HTMLElement;
    let trigger: MatMenuTrigger;
    let overlayElement: HTMLElement;

    /** Runs change detection and lets the menu animations settle. */
    function settle(): void {
      fixture.detectChanges();
      flush();
      fixture.detectChanges();
    }

    function openMenu(): void {
      trigger.openMenu();
      settle();
    }

    function findUnlinkOption(): HTMLButtonElement | null {
      return overlayElement.querySelector<HTMLButtonElement>(
        '.unlink-menu-item',
      );
    }

    beforeEach(() => {
      component.stepForm.get('inputs.prompt')?.setValue(linkedRef);
      fixture.detectChanges();

      emitted = [];
      component.unlink.subscribe(event => emitted.push(event));
      const port = fixture.debugElement.query(By.css(promptPortSelector));
      portElement = port.nativeElement;
      trigger = port.injector.get(MatMenuTrigger);
      overlayElement = TestBed.inject(OverlayContainer).getContainerElement();
    });

    it('emits unlink only after the menu has closed', fakeAsync(() => {
      openMenu();
      const option = findUnlinkOption();
      expect(option).not.toBeNull();

      option?.click();
      expect(emitted).toEqual([]);

      settle();
      expect(trigger.menuOpen).toBeFalse();
      expect(emitted).toEqual([
        {stepId: 'image_step_1', inputName: 'prompt', ref: linkedRef},
      ]);
    }));

    it('emits nothing when the menu closes without a selection', fakeAsync(() => {
      openMenu();
      trigger.closeMenu();
      settle();

      expect(trigger.menuOpen).toBeFalse();
      expect(emitted).toEqual([]);
    }));

    it('emits a selection only once', fakeAsync(() => {
      openMenu();
      findUnlinkOption()?.click();
      settle();
      openMenu();
      trigger.closeMenu();
      settle();

      expect(emitted.length).toBe(1);
    }));

    it('does not throw when the last link is removed on selection', fakeAsync(() => {
      component.unlink.subscribe(() =>
        component.stepForm.get('inputs.prompt')?.setValue(null),
      );
      openMenu();
      findUnlinkOption()?.click();

      expect(() => settle()).not.toThrow();
      expect(emitted.length).toBe(1);
      expect(trigger.menu).toBeNull();
    }));

    it('opens the menu from the keyboard', fakeAsync(() => {
      portElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'}));
      settle();

      expect(trigger.menuOpen).toBeTrue();
      trigger.closeMenu();
      settle();
    }));
  });

  describe('Input unlink state and port handlers', () => {
    const linkedRef: StepOutputReference = {step: 'src_step', output: 'out'};
    const unmatchedRef: StepOutputReference = {
      step: 'gone_step',
      output: 'gone_out',
    };
    const promptPortSelector =
      '[data-port-type="input"][data-port-name="prompt"]';
    const unlinkMenuItemSelector = '.unlink-menu-item';
    let promptControl: AbstractControl;
    let portElement: HTMLElement;
    let trigger: MatMenuTrigger;
    let overlayElement: HTMLElement;

    /** Runs change detection and lets the menu animations settle. */
    function settle(): void {
      fixture.detectChanges();
      flush();
      fixture.detectChanges();
    }

    function queryPromptPort(): HTMLElement {
      return fixture.nativeElement.querySelector(promptPortSelector);
    }

    function queryMenuItems(): NodeListOf<HTMLElement> {
      return overlayElement.querySelectorAll<HTMLElement>(
        unlinkMenuItemSelector,
      );
    }

    function unlinkPrompt(): void {
      promptControl.setValue(null);
      fixture.detectChanges();
    }

    function disablePrompt(): void {
      promptControl.disable();
      fixture.detectChanges();
    }

    function switchToReadOnlyMode(): void {
      const previousReadonly = component.readonly;
      component.readonly = true;
      component.ngOnChanges({
        readonly: new SimpleChange(previousReadonly, true, false),
      });
      fixture.detectChanges();
    }

    /** Dispatches a mouse event on the port and spies on stopPropagation. */
    function dispatchMouseEvent(port: HTMLElement, type: string): jasmine.Spy {
      const event = new MouseEvent(type, {bubbles: true, cancelable: true});
      const stopPropagationSpy = spyOn(
        event,
        'stopPropagation',
      ).and.callThrough();
      port.dispatchEvent(event);
      return stopPropagationSpy;
    }

    /** Dispatches a keydown on the port and spies on preventDefault. */
    function dispatchKeydown(port: HTMLElement, key: string): jasmine.Spy {
      const event = new KeyboardEvent('keydown', {
        key,
        bubbles: true,
        cancelable: true,
      });
      const preventDefaultSpy = spyOn(
        event,
        'preventDefault',
      ).and.callThrough();
      port.dispatchEvent(event);
      return preventDefaultSpy;
    }

    function expectNoUnlinkAttributes(port: HTMLElement): void {
      expect(port.classList.contains('has-links')).toBeFalse();
      expect(port.getAttribute('tabindex')).toBeNull();
      expect(port.getAttribute('role')).toBeNull();
      expect(port.getAttribute('aria-label')).toBeNull();
    }

    beforeEach(() => {
      const availableOutputs = [
        {value: linkedRef, label: ' my-step-input ', type: 'image'},
      ];
      component.availableOutputs = availableOutputs;
      component.ngOnChanges({
        availableOutputs: new SimpleChange([], availableOutputs, false),
      });
      promptControl = component.stepForm.get('inputs.prompt')!;
      promptControl.setValue(linkedRef);
      fixture.detectChanges();

      const port = fixture.debugElement.query(By.css(promptPortSelector));
      portElement = port.nativeElement;
      trigger = port.injector.get(MatMenuTrigger);
      overlayElement = TestBed.inject(OverlayContainer).getContainerElement();
    });

    describe('getUnlinkOptions', () => {
      it('uses the trimmed availableOutputs label', () => {
        expect(component.getUnlinkOptions('prompt')).toEqual([
          {ref: linkedRef, label: 'my-step-input'},
        ]);
      });

      it('falls back to step.output when no output matches', () => {
        promptControl.setValue(unmatchedRef);

        expect(component.getUnlinkOptions('prompt')).toEqual([
          {
            ref: unmatchedRef,
            label: `${unmatchedRef.step}.${unmatchedRef.output}`,
          },
        ]);
      });
    });

    describe('canUnlink', () => {
      it('returns true when the input has a link', () => {
        expect(component.canUnlink('prompt')).toBeTrue();
      });

      it('returns false when the input has no link', () => {
        promptControl.setValue(null);

        expect(component.canUnlink('prompt')).toBeFalse();
      });

      it('returns false when the input is disabled', () => {
        promptControl.disable();

        expect(component.isInputDisabled('prompt')).toBeTrue();
        expect(component.canUnlink('prompt')).toBeFalse();
      });
    });

    describe('port attributes', () => {
      it('sets has-links, tabindex, role and aria-label when linked', () => {
        expect(portElement.classList.contains('has-links')).toBeTrue();
        expect(portElement.getAttribute('tabindex')).toBe('0');
        expect(portElement.getAttribute('role')).toBe('button');
        expect(portElement.getAttribute('aria-label')).toBe(
          'Unlink options for Prompt',
        );
      });

      it('sets none of them when not linked', () => {
        unlinkPrompt();

        expectNoUnlinkAttributes(queryPromptPort());
      });

      it('sets none of them when disabled', () => {
        disablePrompt();

        expectNoUnlinkAttributes(queryPromptPort());
      });
    });

    describe('click', () => {
      it('opens the menu with one item per link', fakeAsync(() => {
        promptControl.setValue([linkedRef, unmatchedRef]);
        fixture.detectChanges();

        queryPromptPort().click();
        settle();

        expect(trigger.menuOpen).toBeTrue();
        expect(queryMenuItems().length).toBe(2);
        trigger.closeMenu();
        settle();
      }));

      it('opens no menu when the input has no link', fakeAsync(() => {
        unlinkPrompt();

        queryPromptPort().click();
        settle();

        expect(trigger.menuOpen).toBeFalse();
        expect(queryMenuItems().length).toBe(0);
      }));

      it('opens no menu when the input is disabled', fakeAsync(() => {
        disablePrompt();

        queryPromptPort().click();
        settle();

        expect(trigger.menuOpen).toBeFalse();
        expect(queryMenuItems().length).toBe(0);
      }));

      it('opens no menu in readonly mode', fakeAsync(() => {
        switchToReadOnlyMode();

        queryPromptPort().click();
        settle();

        expect(trigger.menuOpen).toBeFalse();
        expect(queryMenuItems().length).toBe(0);
      }));
    });

    describe('readonly mode', () => {
      it('canUnlink returns false for a linked input', () => {
        component.readonly = true;

        expect(component.canUnlink('prompt')).toBeFalse();
      });

      it('removes the unlink attributes when readonly is enabled', () => {
        switchToReadOnlyMode();

        expectNoUnlinkAttributes(queryPromptPort());
      });

      it('shows status chip only when readonly and status is non-IDLE', () => {
        const hostEl = fixture.nativeElement as HTMLElement;
        component.stepForm.get('status')?.setValue(StepStatusEnum.COMPLETED);
        component.readonly = false;
        fixture.detectChanges();
        expect(hostEl.querySelector('mat-chip')).toBeNull();

        component.readonly = true;
        fixture.detectChanges();
        const completedChip = hostEl.querySelector('mat-chip');
        expect(completedChip).not.toBeNull();

        component.stepForm.get('status')?.setValue(StepStatusEnum.IDLE);
        fixture.detectChanges();
        expect(hostEl.querySelector('mat-chip')).toBeNull();
      });

      it('hides clone and delete controls in readonly mode', () => {
        const hostEl = fixture.nativeElement as HTMLElement;
        component.readonly = false;
        fixture.detectChanges();

        const editIcons = Array.from(
          hostEl.querySelectorAll('.step-actions mat-icon'),
        ).map(el => el.textContent?.trim());
        expect(editIcons).toContain('content_copy');
        expect(editIcons).toContain('delete');

        component.readonly = true;
        fixture.detectChanges();

        const readonlyIcons = Array.from(
          hostEl.querySelectorAll('.step-actions mat-icon'),
        ).map(el => el.textContent?.trim());
        expect(readonlyIcons).not.toContain('content_copy');
        expect(readonlyIcons).not.toContain('delete');
      });

      it('hides the prompt variable form of a text step in readonly mode', () => {
        const fb = TestBed.inject(FormBuilder);
        const textFixture = TestBed.createComponent(GenericStepComponent);
        const textComponent = textFixture.componentInstance;
        textComponent.stepForm = fb.group({
          stepId: ['text_step_readonly'],
          type: [NodeTypes.GENERATE_TEXT],
          status: ['idle'],
          inputs: fb.group({
            prompt: [''],
            input_images: [null],
            input_videos: [null],
          }),
          settings: fb.group({
            model: ['gemini-3-flash-preview'],
            temperature: [0.7],
          }),
          outputs: fb.group({
            generated_text: [{type: 'text'}],
          }),
        });
        textComponent.config = GENERATE_TEXT_STEP_CONFIG;
        textComponent.stepIndex = 0;
        textComponent.readonly = false;
        textFixture.detectChanges();

        const textHostEl = textFixture.nativeElement as HTMLElement;
        expect(textHostEl.querySelector('.add-variable-form')).not.toBeNull();

        textComponent.readonly = true;
        textFixture.detectChanges();
        expect(textHostEl.querySelector('.add-variable-form')).toBeNull();
      });

      function createTextStepWithVariable(): {
        textFixture: ComponentFixture<GenericStepComponent>;
        textComponent: GenericStepComponent;
      } {
        const fb = TestBed.inject(FormBuilder);
        const textFixture = TestBed.createComponent(GenericStepComponent);
        const textComponent = textFixture.componentInstance;
        textComponent.stepForm = fb.group({
          stepId: ['text_step_vars_readonly'],
          type: [NodeTypes.GENERATE_TEXT],
          status: ['idle'],
          inputs: fb.group({
            prompt: ['A landscape'],
            input_images: [null],
            input_videos: [null],
          }),
          settings: fb.group({
            model: ['gemini-3-flash-preview'],
            temperature: [0.7],
          }),
          outputs: fb.group({
            generated_text: [{type: 'text'}],
          }),
        });
        textComponent.config = GENERATE_TEXT_STEP_CONFIG;
        textComponent.stepIndex = 0;
        textComponent.readonly = false;
        textFixture.detectChanges();
        textComponent.addVariable('weather');
        textComponent.inputModes['prompt'] = 'fixed';
        textFixture.detectChanges();
        return {textFixture, textComponent};
      }

      it('hides the unused prompt variable warning in readonly mode', () => {
        const {textFixture, textComponent} = createTextStepWithVariable();
        const textHostEl = textFixture.nativeElement as HTMLElement;
        expect(textHostEl.querySelector('.variable-warning')).not.toBeNull();

        textComponent.readonly = true;
        textFixture.detectChanges();
        expect(textHostEl.querySelector('.variable-warning')).toBeNull();
      });

      it('blocks prompt variable mutations in readonly mode', () => {
        const {textComponent} = createTextStepWithVariable();
        const promptControl = textComponent.stepForm.get('inputs.prompt');
        const inputsBefore = JSON.stringify(textComponent.localConfig?.inputs);
        textComponent.readonly = true;

        textComponent.appendToPrompt('weather');
        textComponent.removeVariable('weather');
        textComponent.addVariable('season');
        textComponent.newVariableName = 'mood';
        textComponent.addCustomVariable();

        expect(promptControl?.value).toBe('A landscape');
        expect(JSON.stringify(textComponent.localConfig?.inputs)).toBe(
          inputsBefore,
        );
      });

      it('blocks toggleInputMode, onInputPortMouseUp, and onOutputPortMouseDown in readonly mode', () => {
        component.readonly = true;
        const portDropSpy = spyOn(component.portDrop, 'emit');
        const portDragStartSpy = spyOn(component.portDragStart, 'emit');

        component.inputModes['prompt'] = 'fixed';
        component.stepForm.get('inputs.prompt')?.setValue('keep me');
        component.toggleInputMode('prompt', 'linked');
        expect(component.inputModes['prompt']).toBe('fixed');
        expect(component.stepForm.get('inputs.prompt')?.value).toBe('keep me');

        const mouseUpEvent = new MouseEvent('mouseup', {bubbles: true});
        const mouseUpStopSpy = spyOn(mouseUpEvent, 'stopPropagation');
        component.onInputPortMouseUp(mouseUpEvent, 'prompt');
        expect(mouseUpStopSpy).toHaveBeenCalled();
        expect(portDropSpy).not.toHaveBeenCalled();

        const mouseDownEvent = new MouseEvent('mousedown', {bubbles: true});
        const mouseDownStopSpy = spyOn(mouseDownEvent, 'stopPropagation');
        component.onOutputPortMouseDown(mouseDownEvent, 'generated_image');
        expect(mouseDownStopSpy).toHaveBeenCalled();
        expect(portDragStartSpy).not.toHaveBeenCalled();
      });
    });

    describe('stopPropagation', () => {
      it('is called on mousedown when linked', () => {
        const stopPropagationSpy = dispatchMouseEvent(portElement, 'mousedown');

        expect(stopPropagationSpy).toHaveBeenCalled();
      });

      it('is called on click when linked', () => {
        const stopPropagationSpy = dispatchMouseEvent(portElement, 'click');

        expect(stopPropagationSpy).toHaveBeenCalled();
        trigger.closeMenu();
      });

      it('is not called on mousedown without links', () => {
        unlinkPrompt();

        const stopPropagationSpy = dispatchMouseEvent(
          queryPromptPort(),
          'mousedown',
        );

        expect(stopPropagationSpy).not.toHaveBeenCalled();
      });

      it('is not called on click without links', () => {
        unlinkPrompt();

        const stopPropagationSpy = dispatchMouseEvent(
          queryPromptPort(),
          'click',
        );

        expect(stopPropagationSpy).not.toHaveBeenCalled();
      });
    });

    describe('keydown', () => {
      it('opens the menu on Space', fakeAsync(() => {
        dispatchKeydown(portElement, ' ');
        settle();

        expect(trigger.menuOpen).toBeTrue();
        expect(queryMenuItems().length).toBe(1);
        trigger.closeMenu();
        settle();
      }));

      it('calls preventDefault on Enter', () => {
        const preventDefaultSpy = dispatchKeydown(portElement, 'Enter');

        expect(preventDefaultSpy).toHaveBeenCalled();
        trigger.closeMenu();
      });

      it('calls preventDefault on Space', () => {
        const preventDefaultSpy = dispatchKeydown(portElement, ' ');

        expect(preventDefaultSpy).toHaveBeenCalled();
        trigger.closeMenu();
      });

      it('does nothing without links', fakeAsync(() => {
        unlinkPrompt();

        const unlinkedPort = queryPromptPort();
        const enterPreventDefaultSpy = dispatchKeydown(unlinkedPort, 'Enter');
        const spacePreventDefaultSpy = dispatchKeydown(unlinkedPort, ' ');
        settle();

        expect(enterPreventDefaultSpy).not.toHaveBeenCalled();
        expect(spacePreventDefaultSpy).not.toHaveBeenCalled();
        expect(trigger.menuOpen).toBeFalse();
        expect(queryMenuItems().length).toBe(0);
      }));
    });
  });

  describe('step header drag cursor', () => {
    const queryHeader = (): HTMLElement =>
      fixture.debugElement.query(By.css('.step-header')).nativeElement;

    it('should show the move cursor on the header when editable', () => {
      component.readonly = false;
      fixture.detectChanges();

      expect(getComputedStyle(queryHeader()).cursor).toBe('move');
    });

    it('should not show the move cursor on the header when read-only', () => {
      component.readonly = true;
      fixture.detectChanges();

      expect(getComputedStyle(queryHeader()).cursor).not.toBe('move');
    });
  });

  describe('NB3 workflow parity and legacy upscale migration', () => {
    it('gates 8K and NB3 settings properly', () => {
      component.stepForm = fb.group({
        stepId: ['nb3_step'],
        type: ['image'],
        status: ['idle'],
        collapsed: [false],
        inputs: fb.group({prompt: ['Hero scene']}),
        settings: fb.group({
          mode: ['generate_image'],
          model: ['gemini-nano-banana-3'],
          aspect_ratio: ['1:1'],
          resolution: ['8K'],
        }),
        outputs: fb.group({}),
      });
      component.config = IMAGE_STEP_CONFIG;
      component.ngOnChanges({
        stepForm: {
          currentValue: component.stepForm,
          previousValue: null,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      fixture.detectChanges();

      const resSetting = component.localConfig.settings.find(
        s => s.name === 'resolution',
      );
      expect(resSetting?.options?.map(o => o.value)).toEqual([
        '1K',
        '2K',
        '4K',
        '8K',
      ]);
      expect(component.stepForm.get('settings.resolution')?.value).toBe('8K');
      expect(
        component.localConfig.settings.find(s => s.name === 'thinking_level')
          ?.hidden,
      ).toBeFalse();
      expect(
        component.localConfig.settings
          .find(s => s.name === 'thinking_level')
          ?.options?.map(o => o.value),
      ).toEqual([null, 'MINIMAL', 'LOW', 'MEDIUM', 'HIGH']);
      expect(
        component.localConfig.settings.find(s => s.name === 'background')
          ?.hidden,
      ).toBeFalse();
      expect(
        component.localConfig.settings.find(s => s.name === 'output_format')
          ?.hidden,
      ).toBeFalse();
      expect(
        component.localConfig.settings.find(
          s => s.name === 'ultra_high_reference_detail',
        )?.hidden,
      ).toBeFalse();
      expect(
        component.localConfig.settings.find(s => s.name === 'image_search')
          ?.hidden,
      ).toBeFalse();
      expect(
        component.localConfig.settings.find(s => s.name === 'url_context')
          ?.hidden,
      ).toBeTrue();

      // Switching to a non-NB3 model hides NB3-only settings
      component.stepForm
        .get('settings.model')
        ?.setValue('gemini-3.1-flash-image');
      expect(
        component.localConfig.settings.find(s => s.name === 'thinking_level')
          ?.hidden,
      ).toBeTrue();
      expect(
        component.localConfig.settings.find(s => s.name === 'background')
          ?.hidden,
      ).toBeTrue();
    });

    it('shows non-blocking migration badge for legacy upscale_factor until upscale_resolution is chosen', () => {
      component.stepForm = fb.group({
        stepId: ['legacy_up'],
        type: ['image'],
        status: ['idle'],
        collapsed: [false],
        inputs: fb.group({input_image: [null]}),
        settings: fb.group({
          mode: ['upscale_image'],
          upscale_factor: ['x2'],
        }),
        outputs: fb.group({}),
      });
      component.config = IMAGE_STEP_CONFIG;
      component.ngOnChanges({
        stepForm: {
          currentValue: component.stepForm,
          previousValue: null,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      fixture.detectChanges();

      expect(component.isLegacyUpscaleStep).toBeTrue();
      expect(
        component.stepForm.get('settings.upscale_resolution')?.value,
      ).toBeNull();
      expect(component.stepForm.get('settings.upscale_factor')?.value).toBe(
        'x2',
      );
      expect(
        fixture.nativeElement.querySelector(
          '[data-testid="legacy-upscale-migration-badge"]',
        ),
      ).toBeTruthy();

      component.stepForm.get('settings.upscale_resolution')?.setValue('4K');
      fixture.detectChanges();
      expect(component.isLegacyUpscaleStep).toBeFalse();
      expect(
        fixture.nativeElement.querySelector(
          '[data-testid="legacy-upscale-migration-badge"]',
        ),
      ).toBeNull();
      expect(
        component.localConfig.settings.find(s => s.name === 'upscale_factor')
          ?.hidden,
      ).toBeTrue();
    });

    it('normalizes mixed-case/padded gemini-nano-banana-3 and enforces TRANSPARENT background PNG constraint on NB3 image steps', () => {
      component.stepForm = fb.group({
        stepId: ['nb3_constraints'],
        type: ['image'],
        status: ['idle'],
        collapsed: [false],
        inputs: fb.group({
          prompt: ['Product cutout'],
        }),
        settings: fb.group({
          mode: ['generate_image'],
          model: ['  GEMINI-NANO-BANANA-3  '],
          aspect_ratio: ['16:9'],
          resolution: ['2K'],
        }),
        outputs: fb.group({}),
      });
      component.config = IMAGE_STEP_CONFIG;
      component.ngOnChanges({
        stepForm: {
          currentValue: component.stepForm,
          previousValue: null,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      fixture.detectChanges();

      // Mixed-case/padded NB3 ID normalizes to canonical NB3 model ID on init.
      expect(component.stepForm.get('settings.model')?.value).toBe(
        'gemini-nano-banana-3',
      );

      // TRANSPARENT background disables JPEG and normalizes JPEG -> PNG.
      component.stepForm.get('settings.output_format')?.setValue('JPEG');
      component.stepForm.get('settings.background')?.setValue('TRANSPARENT');
      expect(component.stepForm.get('settings.output_format')?.value).toBe(
        'PNG',
      );
      const fmtOpts = component.localConfig.settings.find(
        s => s.name === 'output_format',
      )?.options;
      expect(fmtOpts?.find(o => o.value === 'JPEG')?.disabled).toBeTrue();

      // Switching back to OPAQUE re-enables JPEG.
      component.stepForm.get('settings.background')?.setValue('OPAQUE');
      expect(fmtOpts?.find(o => o.value === 'JPEG')?.disabled).toBeFalse();
    });
  });

  describe('Generate Video resolution and generate_audio settings', () => {
    let fb: FormBuilder;

    const buildVideoStepForm = (
      overrides: {
        model?: string;
        input_mode?: string;
        duration_seconds?: number;
        resolution?: string | null;
        generate_audio?: boolean | null;
      } = {},
    ): FormGroup => {
      const settings: FormGroup = fb.group({
        model: [overrides.model ?? 'veo-3.1-generate-001'],
        input_mode: [overrides.input_mode ?? 'Text to Video'],
        aspect_ratio: ['16:9'],
        duration_seconds: [overrides.duration_seconds ?? 4],
        brand_guidelines: [false],
      });
      if (overrides.resolution !== null) {
        settings.addControl(
          'resolution',
          fb.control(overrides.resolution ?? '1K'),
        );
      }
      if (overrides.generate_audio !== null) {
        settings.addControl(
          'generate_audio',
          fb.control(overrides.generate_audio ?? false),
        );
      }
      return fb.group({
        stepId: ['video_step_settings'],
        type: [NodeTypes.GENERATE_VIDEO],
        status: ['idle'],
        inputs: fb.group({
          prompt: ['A cinematic drone shot'],
          input_images: [null],
          input_video: [null],
          source_video: [null],
          start_frame: [null],
          end_frame: [null],
        }),
        settings,
        outputs: fb.group({
          generated_video: [{type: 'video'}],
        }),
      });
    };

    const mountVideoStep = (
      stepForm: FormGroup,
      readonly = false,
    ): ComponentFixture<GenericStepComponent> => {
      const stepFixture = TestBed.createComponent(GenericStepComponent);
      const stepComponent = stepFixture.componentInstance;
      stepComponent.stepForm = stepForm;
      stepComponent.config = GENERATE_VIDEO_STEP_CONFIG;
      stepComponent.stepIndex = 0;
      stepComponent.readonly = readonly;
      stepFixture.detectChanges();
      return stepFixture;
    };

    beforeEach(() => {
      fb = TestBed.inject(FormBuilder);
    });

    it('initializes resolution as 1K (visible) and generate_audio as false (enabled)', () => {
      const stepForm = buildVideoStepForm({
        resolution: null,
        generate_audio: null,
      });
      const stepFixture = mountVideoStep(stepForm);
      const stepComponent = stepFixture.componentInstance;

      const resolutionSetting = stepComponent.localConfig.settings.find(
        s => s.name === 'resolution',
      );
      const resolutionControl = stepForm.get('settings.resolution');
      const generateAudioControl = stepForm.get('settings.generate_audio');

      expect(resolutionSetting?.hidden).toBeFalsy();
      expect(resolutionSetting?.options?.map(o => o.value)).toEqual([
        '1K',
        '2K',
        '4K',
      ]);
      expect(resolutionControl?.value).toBe('1K');
      expect(resolutionControl?.disabled).toBeFalse();
      expect(generateAudioControl?.value).toBeFalse();
      expect(generateAudioControl?.disabled).toBeFalse();
    });

    it('updates resolution visibility/options and generate_audio disabled state across models', () => {
      const stepForm = buildVideoStepForm({
        model: 'veo-3.1-generate-001',
        resolution: '4K',
      });
      const stepFixture = mountVideoStep(stepForm);
      const stepComponent = stepFixture.componentInstance;
      const modelControl = stepForm.get('settings.model');
      const resolutionControl = stepForm.get('settings.resolution');
      const generateAudioControl = stepForm.get('settings.generate_audio');
      const resolutionSetting = stepComponent.localConfig.settings.find(
        s => s.name === 'resolution',
      );

      // Switch to Veo 3.1 Lite: narrows to 1K/2K and resets invalid 4K to 1K.
      modelControl?.setValue('veo-3.1-lite-generate-001');
      expect(resolutionSetting?.hidden).toBeFalsy();
      expect(resolutionSetting?.options?.map(o => o.value)).toEqual([
        '1K',
        '2K',
      ]);
      expect(resolutionControl?.value).toBe('1K');
      expect(resolutionControl?.disabled).toBeFalse();
      expect(generateAudioControl?.disabled).toBeFalse();

      // Switch to Gemini Omni: keeps resolution visible, resets resolution to 1K and generate_audio to true, and disables both.
      resolutionControl?.setValue('2K');
      generateAudioControl?.setValue(false);
      modelControl?.setValue('gemini-omni-1.2-flash');
      expect(resolutionSetting?.hidden).toBeFalsy();
      expect(resolutionSetting?.options?.map(o => o.value)).toEqual(['1K']);
      expect(resolutionControl?.value).toBe('1K');
      expect(resolutionControl?.disabled).toBeTrue();
      expect(generateAudioControl?.value).toBeTrue();
      expect(generateAudioControl?.disabled).toBeTrue();

      // Switch back to Veo 3.1: re-enables resolution and generate_audio.
      modelControl?.setValue('veo-3.1-generate-001');
      expect(resolutionSetting?.hidden).toBeFalsy();
      expect(resolutionSetting?.options?.map(o => o.value)).toEqual([
        '1K',
        '2K',
        '4K',
      ]);
      expect(resolutionControl?.disabled).toBeFalse();
      expect(generateAudioControl?.disabled).toBeFalse();
    });

    it('syncs duration options when resolution changes between 1K and 2K/4K', () => {
      const stepForm = buildVideoStepForm({
        model: 'veo-3.1-generate-001',
        input_mode: 'Text to Video',
        duration_seconds: 4,
        resolution: '1K',
      });
      const stepFixture = mountVideoStep(stepForm);
      const stepComponent = stepFixture.componentInstance;
      const resolutionControl = stepForm.get('settings.resolution');
      const durationControl = stepForm.get('settings.duration_seconds');
      const durationSetting = stepComponent.localConfig.settings.find(
        s => s.name === 'duration_seconds',
      );

      expect(durationSetting?.options?.map(o => o.value)).toEqual([4, 6, 8]);
      expect(durationControl?.value).toBe(4);

      resolutionControl?.setValue('2K');
      expect(durationSetting?.options?.map(o => o.value)).toEqual([8]);
      expect(durationControl?.value).toBe(8);

      resolutionControl?.setValue('4K');
      expect(durationSetting?.options?.map(o => o.value)).toEqual([8]);
      expect(durationControl?.value).toBe(8);

      resolutionControl?.setValue('1K');
      expect(durationSetting?.options?.map(o => o.value)).toEqual([4, 6, 8]);
    });

    it('keeps resolution and generate_audio disabled after leaving read-only on Gemini Omni and while read-only on Veo', () => {
      const stepForm = buildVideoStepForm({
        model: 'gemini-omni-1.2-flash',
      });
      const stepFixture = mountVideoStep(stepForm, true);
      const stepComponent = stepFixture.componentInstance;
      const resolutionControl = stepForm.get('settings.resolution');
      const generateAudioControl = stepForm.get('settings.generate_audio');

      expect(resolutionControl?.disabled).toBeTrue();
      expect(generateAudioControl?.disabled).toBeTrue();

      // Leave read-only mode on Gemini Omni: resolution and generate_audio must remain disabled.
      stepComponent.readonly = false;
      stepComponent.ngOnChanges({
        readonly: {
          currentValue: false,
          previousValue: true,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      expect(resolutionControl?.disabled).toBeTrue();
      expect(generateAudioControl?.disabled).toBeTrue();

      // Re-enter read-only mode and switch model to Veo: resolution and generate_audio stay disabled.
      stepComponent.readonly = true;
      stepComponent.ngOnChanges({
        readonly: {
          currentValue: true,
          previousValue: false,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      stepForm.get('settings.model')?.setValue('veo-3.1-generate-001');
      expect(resolutionControl?.disabled).toBeTrue();
      expect(generateAudioControl?.disabled).toBeTrue();
    });

    it('shows generate_audio as on in read-only view for a legacy Gemini Omni step saved with audio off', () => {
      const stepForm = buildVideoStepForm({
        model: 'gemini-omni-1.2-flash',
        generate_audio: false,
      });
      mountVideoStep(stepForm, true);
      const generateAudioControl = stepForm.get('settings.generate_audio');

      expect(generateAudioControl?.value).toBeTrue();
      expect(generateAudioControl?.disabled).toBeTrue();
      expect(stepForm.dirty).toBeFalse();
    });
  });
});
