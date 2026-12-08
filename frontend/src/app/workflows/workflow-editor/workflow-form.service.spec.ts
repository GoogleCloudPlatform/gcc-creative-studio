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

import {PLATFORM_ID} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {FormBuilder, FormGroup, ReactiveFormsModule} from '@angular/forms';
import {
  DynamicStepRecord,
  NodeTypes,
  StepOutputReference,
  StepStatusEnum,
  WorkflowStep,
  WorkflowTemplate,
} from '../workflow.models';
import {PREDEFINED_WORKFLOW_TEMPLATES} from '../templates/predefined-templates.constant';
import {EXPECTED_TEMPLATE_GOOGLE_SEARCH} from '../templates/predefined-templates.constant.spec';
import {WorkflowFormService} from './workflow-form.service';

describe('WorkflowFormService', () => {
  let service: WorkflowFormService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [ReactiveFormsModule],
      providers: [
        FormBuilder,
        WorkflowFormService,
        {provide: PLATFORM_ID, useValue: 'browser'},
      ],
    });
    service = TestBed.inject(WorkflowFormService);
    service.initForm();
  });

  it('should initialize form with default user input definitions', () => {
    expect(service.workflowForm).toBeTruthy();
    expect(service.outputDefinitionsArray.length).toBe(2);
    expect(service.stepsArray.length).toBe(0);
  });

  describe('getUniqueParamName', () => {
    it('should return original name when no collision exists', () => {
      service.outputDefinitionsArray.clear();
      service.addOutputDefinition('Prompt', 'text', 'id-1');

      expect(service.getUniqueParamName('City')).toBe('City');
    });

    it('should return user_param_2 when user_param exists (case-insensitive and labelToName normalized)', () => {
      service.outputDefinitionsArray.clear();
      service.addOutputDefinition('user_param', 'text', 'id-1');

      expect(service.getUniqueParamName('user_param')).toBe('user_param_2');
      expect(service.getUniqueParamName('USER_PARAM')).toBe('USER_PARAM_2');
      expect(service.getUniqueParamName('User Param')).toBe('User Param_2');
    });

    it('should return user_param_3 when both user_param and user_param_2 exist', () => {
      service.outputDefinitionsArray.clear();
      service.addOutputDefinition('user_param', 'text', 'id-1');
      service.addOutputDefinition('user_param_2', 'text', 'id-2');

      expect(service.getUniqueParamName('user_param')).toBe('user_param_3');
    });
  });

  describe('getUniqueStepId', () => {
    it('should return original stepId when no collision exists', () => {
      const existingIds = new Set<string>(['user_input', 'step_a']);
      expect(service.getUniqueStepId('step_b', existingIds)).toBe('step_b');
    });

    it('should append _2 when stepId collides and _3 when both collide', () => {
      const existingIds = new Set<string>(['user_input', 'weather_step']);
      expect(service.getUniqueStepId('weather_step', existingIds)).toBe(
        'weather_step_2',
      );

      existingIds.add('weather_step_2');
      expect(service.getUniqueStepId('weather_step', existingIds)).toBe(
        'weather_step_3',
      );
    });
  });

  describe('insertTemplateData', () => {
    const sampleTemplate: WorkflowTemplate = {
      id: 'tmpl-fashion',
      name: 'Fashion Stylist',
      description: 'Sample fashion template',
      steps: [
        {
          stepId: 'user_input',
          type: NodeTypes.USER_INPUT,
          status: StepStatusEnum.IDLE,
          position: {x: 0, y: 0},
          collapsed: false,
          inputs: {},
          outputs: {
            City: {type: 'text'},
            Occasion: {type: 'text'},
          },
          settings: {
            definitions: [
              {id: 'def_city', name: 'City', type: 'text'},
              {id: 'def_occasion', name: 'Occasion', type: 'text'},
            ],
          },
        },
        {
          stepId: 'weather_step',
          type: NodeTypes.GENERATE_TEXT,
          status: StepStatusEnum.IDLE,
          position: {x: 250, y: 100},
          collapsed: false,
          inputs: {
            prompt: 'Forecast for <city>',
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
          stepId: 'outfit_step',
          type: NodeTypes.IMAGE,
          status: StepStatusEnum.IDLE,
          position: {x: 600, y: 150},
          collapsed: false,
          inputs: {
            prompt: {
              step: 'weather_step',
              output: 'generated_text',
            },
            occasion: {
              step: 'user_input',
              output: 'Occasion',
              _definitionId: 'def_occasion',
            },
          },
          outputs: {generated_image: {type: 'image'}},
          settings: {mode: 'generate_image'},
        },
      ],
    };

    it('should preserve existing steps and parameters while appending deduplicated template data', () => {
      service.outputDefinitionsArray.clear();
      service.addOutputDefinition('Prompt', 'text', 'existing-def-1');
      service.addOutputDefinition('City', 'text', 'existing-def-city');

      service.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'existing_step_1',
        type: NodeTypes.GENERATE_TEXT,
        status: StepStatusEnum.IDLE,
        position: {x: 100, y: 100},
        inputs: {},
        outputs: {},
        settings: {},
      });

      const existingIds = new Set<string>(['user_input', 'existing_step_1']);
      const result = service.insertTemplateData(sampleTemplate, existingIds);

      // Existing + 2 new parameters = 4 definitions
      expect(service.outputDefinitionsArray.length).toBe(4);
      const paramNames = service.outputDefinitionsArray.controls.map(
        c => c.get('name')?.value,
      );
      expect(paramNames).toEqual(['Prompt', 'City', 'City_2', 'Occasion']);

      // Existing 1 step + 2 template steps = 3 steps
      expect(service.stepsArray.length).toBe(3);
      expect(result.insertedStepIds).toEqual(['weather_step', 'outfit_step']);

      // Verify weather_step was rewired to City_2
      const weatherStep = service.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'weather_step',
      );
      const cityInput = weatherStep?.get('inputs.city')
        ?.value as StepOutputReference;
      expect(cityInput.step).toBe('user_input');
      expect(cityInput.output).toBe('City_2');
      expect(cityInput._definitionId).toBe(result.addedDefinitionIds[0]);
    });

    it('should deduplicate colliding stepIds and remap internal step-to-step wires when inserted twice', () => {
      service.outputDefinitionsArray.clear();

      // First insertion
      const existingIds1 = new Set<string>(['user_input']);
      const res1 = service.insertTemplateData(sampleTemplate, existingIds1);
      expect(res1.insertedStepIds).toEqual(['weather_step', 'outfit_step']);

      // Second insertion with colliding stepIds
      const existingIds2 = new Set<string>([
        'user_input',
        'weather_step',
        'outfit_step',
      ]);
      const res2 = service.insertTemplateData(sampleTemplate, existingIds2);

      expect(res2.insertedStepIds).toEqual(['weather_step_2', 'outfit_step_2']);
      expect(service.stepsArray.length).toBe(4);

      // Check internal wire on outfit_step_2 points to weather_step_2
      const outfitStep2 = service.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'outfit_step_2',
      );
      const promptRef = outfitStep2?.get('inputs.prompt')
        ?.value as StepOutputReference;
      expect(promptRef.step).toBe('weather_step_2');
      expect(promptRef.output).toBe('generated_text');

      // Check user_input wire on outfit_step_2 points to Occasion_2
      const occasionRef = outfitStep2?.get('inputs.occasion')
        ?.value as StepOutputReference;
      expect(occasionRef.step).toBe('user_input');
      expect(occasionRef.output).toBe('Occasion_2');
    });

    it('should preserve collapsed state on steps when inserting template data', () => {
      const templateWithCollapsed: WorkflowTemplate = {
        id: 'tmpl-collapsed',
        name: 'Collapsed Template',
        description: 'Template with collapsed steps',
        steps: [
          {
            stepId: 'step_collapsed',
            type: NodeTypes.GENERATE_TEXT,
            status: StepStatusEnum.IDLE,
            position: {x: 100, y: 100},
            collapsed: true,
            inputs: {},
            outputs: {},
            settings: {},
          },
          {
            stepId: 'step_expanded',
            type: NodeTypes.IMAGE,
            status: StepStatusEnum.IDLE,
            position: {x: 300, y: 100},
            collapsed: false,
            inputs: {},
            outputs: {},
            settings: {},
          },
        ],
      };

      const existingIds = new Set<string>(['user_input']);
      service.insertTemplateData(templateWithCollapsed, existingIds);

      const collapsedControl = service.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'step_collapsed',
      );
      const expandedControl = service.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'step_expanded',
      );

      expect(collapsedControl?.get('collapsed')?.value).toBeTrue();
      expect(expandedControl?.get('collapsed')?.value).toBeFalse();
    });
  });

  describe('collapsed state handling', () => {
    it('should initialize userInput collapsed to false by default', () => {
      expect(
        service.workflowForm.get('userInput.collapsed')?.value,
      ).toBeFalse();
    });

    it('should default step collapsed to false when adding step without collapsed property', () => {
      service.addStep(NodeTypes.GENERATE_TEXT);
      expect(service.stepsArray.at(0).get('collapsed')?.value).toBeFalse();
    });

    it('should default a new Image step to the root output folder', () => {
      service.addStep(NodeTypes.IMAGE);
      const imageStep = service.stepsArray.at(0);
      const outputFolderControl = imageStep.get('inputs.output_folder');
      expect(outputFolderControl).not.toBeNull();
      expect(outputFolderControl?.value).toBeNull();
    });

    it('should default a new Loop step to no folder', () => {
      service.addStep(NodeTypes.LOOP);
      const loopStep = service.stepsArray.at(0);
      const folderControl = loopStep.get('inputs.folder');
      expect(folderControl).not.toBeNull();
      expect(folderControl?.value).toBeNull();
    });

    it('should preserve collapsed true when adding step with existingData', () => {
      service.addStep(NodeTypes.GENERATE_TEXT, {
        stepId: 'text_1',
        type: NodeTypes.GENERATE_TEXT,
        collapsed: true,
        inputs: {},
        outputs: {},
        settings: {},
      });
      expect(service.stepsArray.at(0).get('collapsed')?.value).toBeTrue();
    });

    it('should patch collapsed state for userInput and steps in patchData', () => {
      service.patchData({
        id: 'wf-1',
        name: 'Test Workflow',
        description: '',
        steps: [
          {
            stepId: 'user_input',
            type: NodeTypes.USER_INPUT,
            status: StepStatusEnum.IDLE,
            position: {x: 0, y: 0},
            collapsed: true,
            inputs: {},
            outputs: {},
            settings: {definitions: []},
          },
          {
            stepId: 'step_1',
            type: NodeTypes.GENERATE_TEXT,
            status: StepStatusEnum.IDLE,
            position: {x: 100, y: 100},
            collapsed: true,
            inputs: {},
            outputs: {},
            settings: {},
          },
          {
            stepId: 'step_2',
            type: NodeTypes.IMAGE,
            status: StepStatusEnum.IDLE,
            position: {x: 200, y: 100},
            collapsed: false,
            inputs: {},
            outputs: {},
            settings: {},
          },
        ],
      });

      expect(service.workflowForm.get('userInput.collapsed')?.value).toBeTrue();
      expect(service.stepsArray.at(0).get('collapsed')?.value).toBeTrue();
      expect(service.stepsArray.at(1).get('collapsed')?.value).toBeFalse();
    });

    it('does not mutate the workflow data passed to patchData', () => {
      const data = {
        id: 'wf-1',
        name: 'Test Workflow',
        description: '',
        steps: [
          {
            stepId: 'user_input',
            type: NodeTypes.USER_INPUT,
            status: StepStatusEnum.IDLE,
            inputs: {},
            outputs: {},
            settings: {
              definitions: [
                {id: 'def-1', name: 'User_Text_Input', type: 'text'},
              ],
            },
          },
          {
            stepId: 'step_1',
            type: NodeTypes.GENERATE_TEXT,
            status: StepStatusEnum.IDLE,
            inputs: {
              prompt: {step: 'user_input', output: 'User_Text_Input'},
              extra: [{step: 'user_input', output: 'User_Text_Input'}],
            },
            outputs: {},
            settings: {},
          },
        ],
      };
      const before = structuredClone(data);

      service.patchData(data);

      expect(data).toEqual(before);
      const promptRef = service.stepsArray.at(0).get('inputs.prompt')?.value;
      expect(promptRef.output).toBe('User Text Input');
      expect(promptRef._definitionId).toBe('def-1');
    });
  });

  describe('Loop source cleanup', () => {
    const imgA: StepOutputReference = {
      step: 'img_a',
      output: 'generated_image',
    };
    const imgB: StepOutputReference = {
      step: 'img_b',
      output: 'generated_image',
    };
    const vidA: StepOutputReference = {
      step: 'vid_a',
      output: 'generated_video',
    };
    const textRef: StepOutputReference = {
      step: 'txt_1',
      output: 'generated_text',
    };
    const loopItemRef: StepOutputReference = {
      step: 'loop_1',
      output: 'current_item',
    };

    const buildStep = (
      stepId: string,
      type: NodeTypes,
      inputs: DynamicStepRecord = {},
      settings: DynamicStepRecord = {},
    ) => ({
      stepId,
      type,
      status: StepStatusEnum.IDLE,
      position: {x: 0, y: 0},
      collapsed: false,
      inputs,
      outputs: {},
      settings,
    });

    const buildLoop = (mode: string, inputs: DynamicStepRecord) =>
      buildStep(
        'loop_1',
        NodeTypes.LOOP,
        {
          folder: null,
          items_text: null,
          linked_items: null,
          loop_ending: null,
          ...inputs,
        },
        {mode, item_type: 'image'},
      );

    function addSources(): void {
      service.addStep(NodeTypes.IMAGE, buildStep('img_a', NodeTypes.IMAGE));
      service.addStep(NodeTypes.IMAGE, buildStep('img_b', NodeTypes.IMAGE));
      service.addStep(
        NodeTypes.GENERATE_VIDEO,
        buildStep('vid_a', NodeTypes.GENERATE_VIDEO),
      );
      service.addStep(
        NodeTypes.GENERATE_TEXT,
        buildStep('txt_1', NodeTypes.GENERATE_TEXT),
      );
    }

    function addLoop(mode: string, inputs: DynamicStepRecord): FormGroup {
      addSources();
      service.addStep(NodeTypes.LOOP, buildLoop(mode, inputs));
      return loopGroup();
    }

    const loopGroup = (): FormGroup =>
      service.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'loop_1',
      ) as FormGroup;

    let removedCount: number;
    let availableOutputsEmissions: number;

    beforeEach(() => {
      removedCount = 0;
      availableOutputsEmissions = 0;
      service.loopLinksRemoved$.subscribe(() => removedCount++);
    });

    function countAvailableOutputs(): void {
      service.availableOutputsPerStep$.subscribe(
        () => availableOutputsEmissions++,
      );
      availableOutputsEmissions = 0;
    }

    it('clears linked_items and marks it dirty when leaving Linked Items mode', () => {
      const loop = addLoop('linked_items', {linked_items: [imgA, imgB]});
      countAvailableOutputs();

      loop.get('settings.mode')?.setValue('folder');

      const linkedItems = loop.get('inputs.linked_items');
      expect(linkedItems?.value).toBeNull();
      expect(linkedItems?.dirty).toBeTrue();
      expect(removedCount).toBe(1);
      expect(availableOutputsEmissions).toBeGreaterThan(0);
    });

    it('prunes only the incoming refs of the wrong type on item_type change', () => {
      const loop = addLoop('linked_items', {linked_items: [imgA, vidA, imgB]});

      loop.get('settings.item_type')?.setValue('video');

      expect(loop.get('inputs.linked_items')?.value).toEqual([vidA]);
      expect(loop.get('inputs.linked_items')?.dirty).toBeTrue();
      expect(removedCount).toBe(1);
    });

    it('prunes gallery picks on item_type change and keeps matching wires in order', () => {
      const assetPick = {sourceAssetId: 7, previewUrl: ''};
      const mediaPick = {
        previewUrl: '',
        sourceMediaItem: {mediaItemId: 103, mediaIndex: 0, role: 'input'},
      };
      const loop = addLoop('linked_items', {
        linked_items: [assetPick, vidA, mediaPick, imgA],
      });

      loop.get('settings.item_type')?.setValue('video');

      expect(loop.get('inputs.linked_items')?.value).toEqual([vidA]);
      expect(removedCount).toBe(1);
    });

    it('clears wires and gallery picks when leaving Linked Items mode', () => {
      const loop = addLoop('linked_items', {
        linked_items: [{sourceAssetId: 7, previewUrl: ''}, imgA],
      });

      loop.get('settings.mode')?.setValue('text_input');

      expect(loop.get('inputs.linked_items')?.value).toBeNull();
      expect(removedCount).toBe(1);
    });

    it('sets linked_items to null when every ref has the wrong type', () => {
      const loop = addLoop('linked_items', {linked_items: [imgA]});

      loop.get('settings.item_type')?.setValue('audio');

      expect(loop.get('inputs.linked_items')?.value).toBeNull();
    });

    it('still prunes outgoing current_item links on item_type change', () => {
      const loop = addLoop('linked_items', {linked_items: [imgA]});
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('edit_1', NodeTypes.IMAGE, {input_images: [loopItemRef]}),
      );
      const editStep = service.stepsArray.controls.find(
        c => c.get('stepId')?.value === 'edit_1',
      );

      loop.get('settings.item_type')?.setValue('video');

      expect(editStep?.get('inputs.input_images')?.value).toEqual([]);
    });

    ['folder', 'linked_items'].forEach(nextMode => {
      it(`clears a linked items_text when switching text_input -> ${nextMode}`, () => {
        const loop = addLoop('text_input', {items_text: textRef});

        loop.get('settings.mode')?.setValue(nextMode);

        const itemsText = loop.get('inputs.items_text');
        expect(itemsText?.value).toBeNull();
        expect(itemsText?.dirty).toBeTrue();
        expect(removedCount).toBe(1);
      });

      it(`keeps a fixed items_text when switching text_input -> ${nextMode}`, () => {
        const loop = addLoop('text_input', {items_text: 'cat, dog'});

        loop.get('settings.mode')?.setValue(nextMode);

        expect(loop.get('inputs.items_text')?.value).toBe('cat, dog');
        expect(removedCount).toBe(0);
      });
    });

    it('leaves items_text untouched when switching folder -> linked_items', () => {
      const loop = addLoop('folder', {items_text: textRef});

      loop.get('settings.mode')?.setValue('linked_items');

      expect(loop.get('inputs.items_text')?.value).toEqual(textRef);
      expect(removedCount).toBe(0);
    });

    it('clears nothing on a read-only form', () => {
      const loop = addLoop('linked_items', {linked_items: [imgA]});
      service.workflowForm.disable();

      loop.get('settings.mode')?.setValue('folder');
      loop.get('settings.item_type')?.setValue('video');

      expect(loop.getRawValue().inputs.linked_items).toEqual([imgA]);
      expect(removedCount).toBe(0);
    });

    it('clears nothing and stays pristine when a saved workflow is loaded', () => {
      addSources();
      const savedSteps = service.stepsArray.getRawValue();

      service.patchData({
        id: 'wf-1',
        name: 'Saved',
        description: '',
        userInput: service.workflowForm.getRawValue().userInput,
        steps: [
          ...savedSteps,
          buildLoop('linked_items', {linked_items: [imgA, imgB]}),
        ],
      });

      expect(loopGroup().get('inputs.linked_items')?.value).toEqual([
        imgA,
        imgB,
      ]);
      expect(service.workflowForm.pristine).toBeTrue();
      expect(removedCount).toBe(0);
    });

    it('restores the removed links from an undo snapshot', () => {
      addLoop('text_input', {items_text: textRef});
      const snapshot = service.workflowForm.getRawValue();

      loopGroup().get('settings.mode')?.setValue('folder');
      expect(loopGroup().get('inputs.items_text')?.value).toBeNull();

      service.patchData(snapshot);

      const restoredLoop = loopGroup();
      expect(restoredLoop.get('settings.mode')?.value).toBe('text_input');
      expect(restoredLoop.get('inputs.items_text')?.value).toEqual(textRef);
    });

    const folderParamRef: StepOutputReference = {
      step: NodeTypes.USER_INPUT,
      output: 'Target',
      _definitionId: 'def_target',
    };

    ['text_input', 'linked_items'].forEach(nextMode => {
      it(`clears a linked folder when switching folder -> ${nextMode}`, () => {
        const loop = addLoop('folder', {folder: folderParamRef});

        loop.get('settings.mode')?.setValue(nextMode);

        const folder = loop.get('inputs.folder');
        expect(folder?.value).toBeNull();
        expect(folder?.dirty).toBeTrue();
        expect(removedCount).toBe(1);
      });

      it(`keeps a fixed folder id when switching folder -> ${nextMode}`, () => {
        const loop = addLoop('folder', {folder: 42});

        loop.get('settings.mode')?.setValue(nextMode);

        expect(loop.get('inputs.folder')?.value).toBe(42);
        expect(removedCount).toBe(0);
      });
    });

    it('leaves a linked folder untouched when switching text_input -> folder', () => {
      const loop = addLoop('text_input', {folder: folderParamRef});

      loop.get('settings.mode')?.setValue('folder');

      expect(loop.get('inputs.folder')?.value).toEqual(folderParamRef);
      expect(removedCount).toBe(0);
    });

    it('resolves output types for user inputs, Loop items and static outputs', () => {
      addLoop('linked_items', {linked_items: [imgA]});

      expect(service.getOutputType('img_a', 'generated_image')).toBe('image');
      expect(service.getOutputType('vid_a', 'generated_video')).toBe('video');
      expect(service.getOutputType('loop_1', 'current_item')).toBe('image');
      expect(service.getOutputType('user_input', 'User Image Input')).toBe(
        'image',
      );
      expect(service.getOutputType('missing', 'x')).toBe('');
    });
  });

  describe('Parameter type change cleanup', () => {
    const imgA: StepOutputReference = {
      step: 'img_a',
      output: 'generated_image',
    };

    const paramRef = (name: string, id: string): StepOutputReference => ({
      step: NodeTypes.USER_INPUT,
      output: name,
      _definitionId: id,
    });

    const briefRef = paramRef('Brief', 'def_brief');
    const targetRef = paramRef('Target', 'def_target');
    const shotRef = paramRef('Shot', 'def_shot');

    const buildStep = (
      stepId: string,
      type: NodeTypes,
      inputs: DynamicStepRecord = {},
    ): WorkflowStep => ({
      stepId,
      type,
      status: StepStatusEnum.IDLE,
      position: {x: 0, y: 0},
      collapsed: false,
      inputs,
      outputs: {},
      settings: {},
    });

    const findStep = (stepId: string): FormGroup =>
      service.stepsArray.controls.find(
        c => c.get('stepId')?.value === stepId,
      ) as FormGroup;

    const definitionTypeControl = (id: string) =>
      service.outputDefinitionsArray.controls
        .find(c => c.get('id')?.value === id)
        ?.get('type');

    let removedCount: number;

    beforeEach(() => {
      service.outputDefinitionsArray.clear();
      service.addOutputDefinition('Brief', 'text', 'def_brief');
      service.addOutputDefinition('Target', 'folder', 'def_target');
      service.addOutputDefinition('Shot', 'image', 'def_shot');
      removedCount = 0;
      service.loopLinksRemoved$.subscribe(() => removedCount++);
    });

    it('removes a text link when the parameter becomes a folder', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {prompt: briefRef}),
      );

      definitionTypeControl('def_brief')?.setValue('folder');

      const prompt = findStep('img_1').get('inputs.prompt');
      expect(prompt?.value).toBeNull();
      expect(prompt?.dirty).toBeTrue();
      expect(removedCount).toBe(1);
    });

    it('removes a folder link when the parameter becomes text', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {output_folder: targetRef}),
      );

      definitionTypeControl('def_target')?.setValue('text');

      expect(findStep('img_1').get('inputs.output_folder')?.value).toBeNull();
      expect(removedCount).toBe(1);
    });

    it('keeps the links that still fit when an image parameter becomes video', () => {
      service.addStep(
        NodeTypes.GENERATE_VIDEO,
        buildStep('vid_1', NodeTypes.GENERATE_VIDEO, {
          start_frame: shotRef,
          input_video: shotRef,
        }),
      );

      definitionTypeControl('def_shot')?.setValue('video');

      const videoStep = findStep('vid_1');
      expect(videoStep.get('inputs.start_frame')?.value).toBeNull();
      expect(videoStep.get('inputs.input_video')?.value).toEqual(shotRef);
      expect(removedCount).toBe(1);
    });

    it('drops only the parameter entries from a mixed array', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {input_images: [shotRef, imgA]}),
      );

      definitionTypeControl('def_shot')?.setValue('text');

      expect(findStep('img_1').get('inputs.input_images')?.value).toEqual([
        imgA,
      ]);
    });

    it('turns an array holding only parameter links into null', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {input_images: [shotRef]}),
      );

      definitionTypeControl('def_shot')?.setValue('folder');

      expect(findStep('img_1').get('inputs.input_images')?.value).toBeNull();
    });

    it('keeps the link on a rename without a type change', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {output_folder: targetRef}),
      );

      service.outputDefinitionsArray.controls
        .find(c => c.get('id')?.value === 'def_target')
        ?.get('name')
        ?.setValue('Destination');

      const link = findStep('img_1').get('inputs.output_folder')
        ?.value as StepOutputReference;
      expect(link.output).toBe('Destination');
      expect(link._definitionId).toBe('def_target');
      expect(removedCount).toBe(0);
    });

    it('removes nothing on a read-only form', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {output_folder: targetRef}),
      );
      expect(findStep('img_1').get('inputs.output_folder')?.value).toEqual(
        targetRef,
      );
      service.workflowForm.disable();

      definitionTypeControl('def_target')?.setValue('text');

      expect(findStep('img_1').getRawValue().inputs.output_folder).toEqual(
        targetRef,
      );
      expect(removedCount).toBe(0);
    });

    it('removes nothing while a workflow is patched', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {prompt: briefRef}),
      );
      const snapshot = service.workflowForm.getRawValue();
      const [briefDefinition, ...otherDefinitions] =
        snapshot.userInput.settings.definitions;

      service.patchData({
        ...snapshot,
        userInput: {
          ...snapshot.userInput,
          settings: {
            ...snapshot.userInput.settings,
            definitions: [
              {...briefDefinition, type: 'folder'},
              ...otherDefinitions,
            ],
          },
        },
      });

      expect(findStep('img_1').get('inputs.prompt')?.value).toEqual(briefRef);
      expect(removedCount).toBe(0);
    });

    it('restores the removed links on undo', () => {
      service.addStep(
        NodeTypes.IMAGE,
        buildStep('img_1', NodeTypes.IMAGE, {prompt: briefRef}),
      );
      const snapshot = service.workflowForm.getRawValue();

      definitionTypeControl('def_brief')?.setValue('folder');
      expect(findStep('img_1').get('inputs.prompt')?.value).toBeNull();

      service.patchData(snapshot);

      expect(findStep('img_1').get('inputs.prompt')?.value).toEqual(briefRef);
      expect(definitionTypeControl('def_brief')?.value).toBe('text');
    });
  });

  describe('Generate Text google_search serialisation', () => {
    const buildTextStep = (settings: DynamicStepRecord): WorkflowStep => ({
      stepId: 'search_step',
      type: NodeTypes.GENERATE_TEXT,
      status: StepStatusEnum.IDLE,
      position: {x: 0, y: 0},
      collapsed: false,
      inputs: {prompt: 'Weather today?'},
      outputs: {generated_text: {type: 'text'}},
      settings,
    });

    const firstStepSettings = (): DynamicStepRecord =>
      service.workflowForm.getRawValue().steps[0].settings;

    it('includes a persisted google_search value in the save payload', () => {
      service.patchData({
        name: 'Search workflow',
        description: '',
        steps: [
          buildTextStep({
            model: 'gemini-3.8-flash',
            temperature: 0.7,
            google_search: true,
          }),
        ],
      });

      expect(firstStepSettings()['google_search']).toBeTrue();
    });

    it('reflects an edited google_search value in the save payload', () => {
      service.addStep(
        NodeTypes.GENERATE_TEXT,
        buildTextStep({
          model: 'gemini-3.8-flash',
          temperature: 0.7,
          google_search: false,
        }),
      );

      service.stepsArray.at(0).get('settings.google_search')?.setValue(true);

      expect(firstStepSettings()['google_search']).toBeTrue();
    });

    it('preserves the predefined google_search value of every inserted Generate Text step', () => {
      const existingIds = new Set<string>(['user_input']);
      PREDEFINED_WORKFLOW_TEMPLATES.forEach(template =>
        service.insertTemplateData(template, existingIds),
      );

      const textSteps = (
        service.workflowForm.getRawValue().steps as WorkflowStep[]
      ).filter(step => step.type === NodeTypes.GENERATE_TEXT);

      expect(textSteps.length).toBe(
        Object.keys(EXPECTED_TEMPLATE_GOOGLE_SEARCH).length,
      );
      textSteps.forEach(step => {
        expect(step.settings['google_search'])
          .withContext(step.stepId)
          .toBe(EXPECTED_TEMPLATE_GOOGLE_SEARCH[step.stepId]);
      });
    });
  });

  describe('Retired Gemini 2.5 text model normalization', () => {
    const buildTextStep = (settings: DynamicStepRecord): WorkflowStep => ({
      stepId: 'text_step_1',
      type: NodeTypes.GENERATE_TEXT,
      status: StepStatusEnum.IDLE,
      position: {x: 0, y: 0},
      collapsed: false,
      inputs: {prompt: 'Hello'},
      outputs: {generated_text: {type: 'text'}},
      settings,
    });

    it('normalizes legacy text models in addStep without mutating caller objects', () => {
      const proInput = buildTextStep({
        model: 'gemini-2.5-pro',
        temperature: 0.7,
      });
      const flashInput = buildTextStep({
        model: 'gemini-2.5-flash',
        temperature: 0.5,
      });

      service.addStep(NodeTypes.GENERATE_TEXT, proInput);
      service.addStep(NodeTypes.GENERATE_TEXT, flashInput);

      expect(service.stepsArray.at(0).get('settings.model')?.value).toBe(
        'gemini-4-argon',
      );
      expect(service.stepsArray.at(1).get('settings.model')?.value).toBe(
        'gemini-4-hydrogen',
      );
      expect(proInput.settings['model']).toBe('gemini-2.5-pro');
      expect(flashInput.settings['model']).toBe('gemini-2.5-flash');
    });

    it('normalizes legacy text models in patchData without mutating caller objects', () => {
      const stepInput = buildTextStep({
        model: 'gemini-2.5-pro',
        temperature: 0.7,
      });
      const flashStepInput = {
        ...buildTextStep({model: 'gemini-2.5-flash', temperature: 0.4}),
        stepId: 'text_step_2',
      };

      service.patchData({
        name: 'Legacy workflow',
        description: '',
        steps: [stepInput, flashStepInput],
      });

      expect(service.stepsArray.at(0).get('settings.model')?.value).toBe(
        'gemini-4-argon',
      );
      expect(service.stepsArray.at(1).get('settings.model')?.value).toBe(
        'gemini-4-hydrogen',
      );
      expect(stepInput.settings['model']).toBe('gemini-2.5-pro');
      expect(flashStepInput.settings['model']).toBe('gemini-2.5-flash');
    });

    it('normalizes legacy text models in insertTemplateData without mutating caller objects', () => {
      const legacyTemplate: WorkflowTemplate = {
        id: 'tmpl-legacy-text',
        name: 'Legacy Text Template',
        description: 'Legacy models',
        steps: [
          buildTextStep({model: 'gemini-2.5-pro', temperature: 0.7}),
          {
            ...buildTextStep({model: 'gemini-2.5-flash', temperature: 0.3}),
            stepId: 'text_step_2',
          },
        ],
      };

      service.insertTemplateData(legacyTemplate, new Set(['user_input']));

      expect(service.stepsArray.at(0).get('settings.model')?.value).toBe(
        'gemini-4-argon',
      );
      expect(service.stepsArray.at(1).get('settings.model')?.value).toBe(
        'gemini-4-hydrogen',
      );
      expect(legacyTemplate.steps[0].settings['model']).toBe('gemini-2.5-pro');
      expect(legacyTemplate.steps[1].settings['model']).toBe(
        'gemini-2.5-flash',
      );
    });

    it('defaults new Image steps to DEFAULT_IMAGE_MODEL_ID + 1K and normalizes mixed-case/padded gemini-nano-banana-3 on patchData', () => {
      service.addStep(NodeTypes.IMAGE);
      const created = service.stepsArray.at(0);
      expect(created.get('settings.model')?.value).toBe(
        'gemini-3.1-flash-lite-image',
      );
      expect(created.get('settings.resolution')?.value).toBe('1K');
      expect(created.get('settings.upscale_resolution')?.value).toBe('2K');

      service.initForm();
      service.patchData({
        name: 'Legacy Image & Upscale',
        description: '',
        steps: [
          {
            stepId: 'legacy_gen',
            type: NodeTypes.IMAGE,
            status: StepStatusEnum.IDLE,
            position: {x: 0, y: 0},
            collapsed: false,
            inputs: {},
            outputs: {},
            settings: {
              mode: 'generate_image',
              model: 'gemini-3.1-flash-image',
              aspect_ratio: '1:1',
              resolution: '1K',
            },
          },
          {
            stepId: 'legacy_up',
            type: NodeTypes.IMAGE,
            status: StepStatusEnum.IDLE,
            position: {x: 100, y: 0},
            collapsed: false,
            inputs: {},
            outputs: {},
            settings: {
              mode: 'upscale_image',
              upscale_factor: 'x4',
            },
          },
          {
            stepId: 'nb3_alias',
            type: NodeTypes.IMAGE,
            status: StepStatusEnum.IDLE,
            position: {x: 200, y: 0},
            collapsed: false,
            inputs: {},
            outputs: {},
            settings: {
              mode: 'generate_image',
              model: '  GEMINI-NANO-BANANA-3  ',
              aspect_ratio: '1:1',
              resolution: '2K',
            },
          },
        ],
      });

      expect(service.stepsArray.at(0).get('settings.model')?.value).toBe(
        'gemini-3.1-flash-image',
      );
      expect(service.stepsArray.at(0).get('settings.resolution')?.value).toBe(
        '1K',
      );
      expect(
        service.stepsArray.at(1).get('settings.upscale_factor')?.value,
      ).toBe('x4');
      expect(
        service.stepsArray.at(1).get('settings.upscale_resolution'),
      ).toBeNull();
      expect(service.stepsArray.at(2).get('settings.model')?.value).toBe(
        'gemini-nano-banana-3',
      );
    });
  });
});
