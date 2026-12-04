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

import {Clipboard} from '@angular/cdk/clipboard';
import {NO_ERRORS_SCHEMA} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {MatSnackBar} from '@angular/material/snack-bar';
import {Router} from '@angular/router';
import {MarkdownModule} from 'ngx-markdown';
import {NotificationService} from '../../../common/services/notification.service';
import {useTestBedAppInjector} from '../../../testing/app-injector.testing';
import {FolderPathMap} from '../../utils/folder-path.util';
import {LoopMediaItem, NodeTypes} from '../../workflow.models';
import {StepExecutionDetailsComponent} from './step-execution-details.component';

describe('StepExecutionDetailsComponent', () => {
  let component: StepExecutionDetailsComponent;
  let fixture: ComponentFixture<StepExecutionDetailsComponent>;
  let routerSpy: jasmine.SpyObj<Router>;
  let clipboardSpy: jasmine.SpyObj<Clipboard>;
  let notificationSpy: jasmine.SpyObj<NotificationService>;

  beforeEach(async () => {
    routerSpy = jasmine.createSpyObj('Router', [
      'createUrlTree',
      'serializeUrl',
    ]);

    clipboardSpy = jasmine.createSpyObj('Clipboard', ['copy']);
    notificationSpy = jasmine.createSpyObj('NotificationService', ['show']);

    await TestBed.configureTestingModule({
      declarations: [StepExecutionDetailsComponent],
      imports: [MarkdownModule.forRoot()],
      providers: [
        {provide: Router, useValue: routerSpy},
        {provide: Clipboard, useValue: clipboardSpy},
        {
          provide: MatSnackBar,
          useValue: jasmine.createSpyObj('MatSnackBar', ['open']),
        },
        {provide: NotificationService, useValue: notificationSpy},
      ],
      schemas: [NO_ERRORS_SCHEMA],
    }).compileComponents();

    fixture = TestBed.createComponent(StepExecutionDetailsComponent);
    component = fixture.componentInstance;
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  describe('Image Step - Generate Image Mode', () => {
    beforeEach(() => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'generate_image';
      component.inputs = {
        prompt: 'A futuristic city',
        input_images: null,
        input_image: null,
        model_image: null,
        top_image: null,
        bottom_image: null,
        dress_image: null,
        shoes_image: null,
      };
      component.outputs = {
        generated_image: 101,
        image_output: 101,
      };
      fixture.detectChanges();
    });

    it('should only include prompt in filteredInputs', () => {
      expect(component.filteredInputs).toEqual({
        prompt: 'A futuristic city',
      });
      expect(component.inputCount).toBe(1);
    });

    it('should only include generated_image in filteredOutputs and ignore redundant aliases', () => {
      expect(component.filteredOutputs).toEqual({
        generated_image: 101,
      });
      expect(component.outputCount).toBe(1);
    });

    it('should identify prompt as non-image input and other ports as image input', () => {
      expect(component.isImageInput('prompt')).toBeFalse();
      expect(component.isImageInput('input_images')).toBeTrue();
      expect(component.isImageOutput('generated_image')).toBeTrue();
      expect(component.isImageOutput('image_output')).toBeTrue();
    });
  });

  describe('Image Step - Edit Image Mode', () => {
    beforeEach(() => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'edit_image';
      component.inputs = {
        prompt: 'Add fireworks',
        input_images: [101],
        input_image: null,
        model_image: null,
      };
      component.outputs = {
        generated_image: 202,
        edited_image: 202,
        image_output: 202,
      };
      fixture.detectChanges();
    });

    it('should only include prompt and input_images in filteredInputs', () => {
      expect(component.filteredInputs).toEqual({
        prompt: 'Add fireworks',
        input_images: [101],
      });
      expect(component.inputCount).toBe(2);
    });

    it('should only include single generated_image output', () => {
      expect(component.filteredOutputs).toEqual({
        generated_image: 202,
      });
      expect(component.outputCount).toBe(1);
    });
  });

  describe('Image Step - Upscale Image Mode', () => {
    beforeEach(() => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'upscale_image';
      component.inputs = {
        prompt: null,
        input_images: null,
        input_image: 303,
        model_image: null,
      };
      component.outputs = {
        generated_image: 304,
        upscaled_image: 304,
        image_output: 304,
      };
      fixture.detectChanges();
    });

    it('should only include input_image in filteredInputs and omit null prompt', () => {
      expect(component.filteredInputs).toEqual({
        input_image: 303,
      });
      expect(component.inputCount).toBe(1);
    });

    it('should only include single generated_image output', () => {
      expect(component.filteredOutputs).toEqual({
        generated_image: 304,
      });
      expect(component.outputCount).toBe(1);
    });
  });

  describe('Image Step - Virtual Try-On Mode', () => {
    beforeEach(() => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'virtual_try_on';
      component.inputs = {
        prompt: null,
        model_image: 401,
        top_image: 402,
        bottom_image: null,
        dress_image: null,
        shoes_image: null,
      };
      component.outputs = {
        generated_image: 405,
        image_output: 405,
      };
      fixture.detectChanges();
    });

    it('should only include provided VTO image inputs in filteredInputs', () => {
      expect(component.filteredInputs).toEqual({
        model_image: 401,
        top_image: 402,
      });
      expect(component.inputCount).toBe(2);
    });

    it('should only include single generated_image output', () => {
      expect(component.filteredOutputs).toEqual({
        generated_image: 405,
      });
      expect(component.outputCount).toBe(1);
    });
  });

  describe('Image Step Modes', () => {
    it('should filter inputs and outputs for edit_image mode', () => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'edit_image';
      component.inputs = {
        prompt: 'Edit prompt',
        input_images: [501],
        input_image: null,
      };
      component.outputs = {
        edited_image: 502,
      };
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        prompt: 'Edit prompt',
        input_images: [501],
      });
      expect(component.filteredOutputs).toEqual({
        generated_image: 502,
      });
    });

    it('should filter inputs and outputs for upscale_image mode', () => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'upscale_image';
      component.inputs = {
        prompt: null,
        input_image: 601,
      };
      component.outputs = {
        upscaled_image: 602,
      };
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        input_image: 601,
      });
      expect(component.filteredOutputs).toEqual({
        generated_image: 602,
      });
    });
  });

  describe('Non-Image Step Types', () => {
    it('should filter inputs and outputs for generate_text based on step config', () => {
      component.stepType = NodeTypes.GENERATE_TEXT;
      component.inputs = {
        prompt: 'Generate an article',
        input_images: null,
        extra_unknown_field: 'ignored',
      };
      component.outputs = {
        generated_text: 'Generated text article',
        extra_output: 'ignored',
      };
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        prompt: 'Generate an article',
      });
      expect(component.filteredOutputs).toEqual({
        generated_text: 'Generated text article',
      });
    });

    it('keeps mousedown and pointerdown on text view/copy buttons from reaching the canvas', () => {
      component.stepType = NodeTypes.GENERATE_TEXT;
      component.inputs = {prompt: 'Generate an article'};
      component.outputs = {generated_text: 'Generated text article'};
      fixture.detectChanges();

      const host = fixture.nativeElement as HTMLElement;
      const reachedHost: string[] = [];
      host.addEventListener('mousedown', () => reachedHost.push('mousedown'));
      host.addEventListener('pointerdown', () =>
        reachedHost.push('pointerdown'),
      );
      const buttons = Array.from(
        host.querySelectorAll<HTMLButtonElement>(
          '.text-view-toggle, .text-copy-button',
        ),
      );
      for (const button of buttons) {
        button.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
        button.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
      }

      expect(buttons.length).toBeGreaterThanOrEqual(2);
      expect(reachedHost).toEqual([]);
    });

    it('should filter inputs and outputs for generate_video and ignore legacy input_audio', () => {
      component.stepType = NodeTypes.GENERATE_VIDEO;
      component.inputs = {
        prompt: 'add an elephant here',
        input_video: [{sourceAssetId: 10}],
        source_video: {sourceAssetId: 20},
        input_audio: [{step: 'step_1', output: 'generated_audio'}],
        extra_unknown_field: 'ignored',
      };
      component.outputs = {
        generated_video: 102,
      };
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        prompt: 'add an elephant here',
        input_video: [{sourceAssetId: 10}],
        source_video: {sourceAssetId: 20},
      });
      expect(component.filteredOutputs).toEqual({
        generated_video: 102,
      });

      expect(component.isVideoInput('input_video')).toBeTrue();
      expect(component.isVideoInput('source_video')).toBeTrue();
      expect(component.isAudioInput('input_audio')).toBeFalse();
      expect(component.isImageInput('input_images')).toBeTrue();
      expect(component.isVideoOutput('generated_video')).toBeTrue();
    });

    it('should filter inputs and outputs for generate_audio', () => {
      component.stepType = NodeTypes.GENERATE_AUDIO;
      component.inputs = {
        prompt: 'ambient forest sounds',
      };
      component.outputs = {
        generated_audio: 103,
      };
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        prompt: 'ambient forest sounds',
      });
      expect(component.filteredOutputs).toEqual({
        generated_audio: 103,
      });

      expect(component.isAudioOutput('generated_audio')).toBeTrue();
    });
  });

  describe('Media URL resolution and helpers', () => {
    it('should resolve media URL from mediaUrlMap for numbers, string numbers, and references', () => {
      component.mediaUrlMap.set('media:101', 'https://example.com/image.png');
      component.mediaUrlMap.set('asset:202', 'https://example.com/asset.mp4');
      expect(component.getMediaUrl(101)).toBe('https://example.com/image.png');
      expect(component.getMediaUrl('101')).toBe(
        'https://example.com/image.png',
      );
      expect(component.getMediaUrl({sourceAssetId: 202})).toBe(
        'https://example.com/asset.mp4',
      );
      expect(
        component.getMediaUrl({previewUrl: 'https://example.com/preview.png'}),
      ).toBe('https://example.com/preview.png');
      expect(component.getMediaUrl('https://example.com/direct.png')).toBe(
        'https://example.com/direct.png',
      );
    });

    it('should track loaded media state for numbers and string numbers', () => {
      component.onMediaLoaded(101);
      expect(component.isLoaded(101)).toBeTrue();
      expect(component.isLoaded('101')).toBeTrue();
      expect(component.isLoaded(999)).toBeFalse();
    });

    it('should flatten nested resolved values', () => {
      expect(component.getResolvedValues([1, [2, 3]])).toEqual([1, 2, 3]);
      expect(component.getResolvedValues({_resolvedValue: [4, 5]})).toEqual([
        4, 5,
      ]);
      expect(
        component.getResolvedValues([{step: 'step_1', _resolvedValue: 42}]),
      ).toEqual([42]);
    });

    it('should provide stable tracking keys in trackByKey and trackByMedia', () => {
      expect(component.trackByKey(0, {key: 'prompt', value: 'hello'})).toBe(
        'prompt',
      );
      expect(component.trackByMedia(0, 101)).toBe('media:101');
      expect(component.trackByMedia(0, '101')).toBe('media:101');
      expect(component.trackByMedia(0, {sourceAssetId: 202})).toBe('asset:202');
      expect(
        component.trackByMedia(0, {previewUrl: 'https://example.com/test.mp4'}),
      ).toBe('https://example.com/test.mp4');
      expect(component.trackByMedia(3, null)).toBe(3);
    });

    it('should format display values correctly', () => {
      expect(component.formatDisplayValue('A prompt text')).toBe(
        'A prompt text',
      );
      expect(component.formatDisplayValue(123)).toBe('123');
      expect(component.formatDisplayValue(true)).toBe('true');
      expect(component.formatDisplayValue(null)).toBe('');
      expect(component.formatDisplayValue(undefined)).toBe('');
      expect(component.formatDisplayValue({key: 'val'})).toBe(
        '{\n  "key": "val"\n}',
      );
    });
  });

  describe('Step attempts and last_error rendering', () => {
    it('should expose resolvedAttempts when attempts > 0 and null otherwise', () => {
      component.attempts = 0;
      expect(component.resolvedAttempts).toBeNull();

      component.attempts = 3;
      fixture.detectChanges();
      expect(component.resolvedAttempts).toBe(3);

      const badge = fixture.nativeElement.querySelector('.step-attempts-badge');
      expect(badge?.textContent).toContain('Attempts: 3');
    });

    it('should expose resolvedError from lastError or string error and render category/detail', () => {
      component.lastError = {
        category: 'SAFETY_BLOCK',
        detail: 'Prompt blocked by safety filter',
      };
      fixture.detectChanges();

      expect(component.resolvedError).toEqual({
        category: 'SAFETY_BLOCK',
        detail: 'Prompt blocked by safety filter',
      });

      const categoryEl = fixture.nativeElement.querySelector(
        '.step-error-category',
      );
      const detailEl =
        fixture.nativeElement.querySelector('.step-error-detail');
      expect(categoryEl?.textContent).toContain('SAFETY_BLOCK');
      expect(detailEl?.textContent).toContain(
        'Prompt blocked by safety filter',
      );

      component.lastError = null;
      component.error = 'Plain error string';
      expect(component.resolvedError).toEqual({
        category: 'ERROR',
        detail: 'Plain error string',
      });
    });
  });

  describe('Folder inputs', () => {
    const PATHS: FolderPathMap = new Map([[7, 'Campaign / Shoes']]);
    const query = (selector: string): HTMLElement | null =>
      fixture.nativeElement.querySelector(selector);

    function renderImageStep(outputFolder: number | null): void {
      component.stepId = 'img_1';
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'generate_image';
      component.inputs = {prompt: 'Shoes', output_folder: outputFolder};
      component.outputs = {generated_image: 101};
    }

    it('shows the output folder path instead of an image', () => {
      renderImageStep(7);
      component.folderPaths = PATHS;
      fixture.detectChanges();

      const folderRow = query('#step-folder-input-img_1-output_folder');
      expect(component.filteredInputs).toEqual({
        prompt: 'Shoes',
        output_folder: 7,
      });
      expect(component.isImageInput('output_folder')).toBeFalse();
      expect(component.folderInputLabels()).toEqual({
        output_folder: 'Campaign / Shoes',
      });
      expect(folderRow?.textContent).toContain('Campaign / Shoes');
      expect(folderRow?.querySelector('img')).toBeNull();
    });

    it('falls back to the folder id when the path is unknown', () => {
      renderImageStep(7);
      component.folderPaths = null;
      fixture.detectChanges();

      expect(component.folderInputLabels()).toEqual({
        output_folder: 'Folder #7',
      });
      expect(
        query('#step-folder-input-img_1-output_folder')?.textContent,
      ).toContain('Folder #7');
    });

    it('shows nothing for the root folder', () => {
      renderImageStep(null);
      fixture.detectChanges();

      expect(component.folderInputLabels()).toEqual({});
      expect(component.filteredInputs).toEqual({prompt: 'Shoes'});
      expect(query('.step-folder-input')).toBeNull();
    });

    it('labels the Loop folder with its path, else its recorded name', () => {
      component.stepId = 'loop_1';
      component.stepType = NodeTypes.LOOP;
      component.inputs = {
        mode: 'folder',
        folder: 7,
        folder_name: 'Shoes',
        item_type: 'image',
      };
      fixture.detectChanges();
      expect(component.folderInputLabels()['folder']).toBe('Shoes');

      component.folderPaths = PATHS;
      fixture.detectChanges();
      expect(component.folderInputLabels()['folder']).toBe('Campaign / Shoes');
      expect(query('#step-folder-input-loop_1-folder')?.textContent).toContain(
        'Campaign / Shoes',
      );
    });

    it('reads the Loop folder recorded under the folder key', () => {
      component.stepType = NodeTypes.LOOP;
      component.inputs = {mode: 'folder', folder: 9, item_type: 'image'};
      fixture.detectChanges();
      expect(component.folderInputLabels()).toEqual({folder: 'Folder #9'});
    });
  });

  describe('Loop Step', () => {
    const query = (selector: string): HTMLElement | null =>
      fixture.nativeElement.querySelector(selector);

    beforeEach(() => {
      component.stepId = 'loop_1';
      component.stepType = NodeTypes.LOOP;
    });

    it('surfaces folder metadata and renders items as media in folder mode', () => {
      component.inputs = {
        mode: 'folder',
        folder: 42,
        folder_name: 'Product Photos',
        item_type: 'video',
      };
      component.outputs = {
        items: [101, 102],
        total_iterations: 2,
        total_found: 2,
        truncated: false,
      };
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        mode: 'Media Gallery Folder',
        folder: 42,
        item_type: 'video',
      });
      expect(component.folderInputLabels()['folder']).toBe('Product Photos');
      expect(component.filteredOutputs).toEqual({items: [101, 102]});
      expect(component.isVideoOutput('items')).toBeTrue();
      expect(component.isImageOutput('items')).toBeFalse();
      expect(component.isAudioOutput('items')).toBeFalse();
      expect(component.getResolvedValues(component.outputs['items'])).toEqual([
        101, 102,
      ]);
      expect(query('.loop-text-list')).toBeNull();
      expect(query('#loop-truncation-banner-loop_1')).toBeNull();
    });

    it('surfaces linked items metadata and renders items as media in linked items mode', () => {
      component.inputs = {
        mode: 'linked_items',
        item_type: 'image',
        source_count: 3,
        skipped_count: 1,
        folder_name: 'Stale folder',
        items_text: 'stale, text',
      };
      component.outputs = {
        items: [201, 202],
        total_iterations: 2,
        total_found: 2,
        truncated: false,
      };
      component.mediaUrlMap = new Map([
        ['media:201', 'https://media/201.png'],
        ['media:202', 'https://media/202.png'],
      ]);
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        mode: 'Linked Items',
        item_type: 'image',
        source_count: 3,
        skipped_count: 1,
      });
      expect(component.loopMediaType()).toBe('image');
      expect(component.isImageOutput('items')).toBeTrue();
      expect(component.isVideoOutput('items')).toBeFalse();
      expect(component.isLoopTextMode()).toBeFalse();
      const srcs = Array.from(
        fixture.nativeElement.querySelectorAll('img[alt="Generated Image"]'),
      ).map(img => (img as HTMLImageElement).getAttribute('src'));
      expect(srcs).toEqual(['https://media/201.png', 'https://media/202.png']);
      expect(query('.loop-text-list')).toBeNull();
    });

    it('does not treat a Loop without a recorded mode as media', () => {
      component.inputs = {item_type: 'image'};
      component.outputs = {items: [1]};

      expect(component.loopMediaType()).toBeNull();
      expect(component.isImageOutput('items')).toBeFalse();
    });

    it('renders text items as a numbered list in text_input mode', () => {
      component.inputs = {mode: 'text_input', items_text: 'cat, dog, rabbit'};
      component.outputs = {
        items: ['cat', 'dog', 'rabbit'],
        total_iterations: 3,
        total_found: 3,
        truncated: false,
      };
      fixture.detectChanges();

      expect(component.filteredInputs).toEqual({
        mode: 'Text Input',
        items_text: 'cat, dog, rabbit',
      });
      expect(component.isImageOutput('items')).toBeFalse();
      expect(component.loopMediaType()).toBeNull();
      expect(component.loopTextItems()).toEqual(['cat', 'dog', 'rabbit']);
      const listItems =
        fixture.nativeElement.querySelectorAll('.loop-text-item');
      expect(listItems.length).toBe(3);
      expect(listItems[0].textContent).toContain('1.');
      expect(listItems[0].textContent).toContain('cat');
    });

    it('builds the truncation banner from total_found and MAX_LOOP_ITEMS', () => {
      component.inputs = {mode: 'folder', item_type: 'image'};
      component.outputs = {
        items: [1],
        total_iterations: 100,
        total_found: 250,
        truncated: true,
      };
      fixture.detectChanges();

      expect(component.loopTruncationMessage()).toBe(
        'Found 250 items, only the first 100 will be processed',
      );
      expect(query('#loop-truncation-banner-loop_1')?.textContent).toContain(
        'Found 250 items',
      );
    });

    it('hides the inputs block when showInputs is false', () => {
      component.inputs = {mode: 'text_input', items_text: 'a, b'};
      component.outputs = {items: ['a', 'b']};
      component.showInputs = false;
      fixture.detectChanges();

      const labels = Array.from(
        fixture.nativeElement.querySelectorAll('label'),
      ).map(l => (l as HTMLElement).textContent?.trim());
      expect(labels).toEqual(['outputs']);
    });

    it('hides the outputs block and banner when showOutputs is false', () => {
      component.inputs = {mode: 'folder', item_type: 'image'};
      component.outputs = {items: [1], total_found: 250, truncated: true};
      component.showOutputs = false;
      fixture.detectChanges();

      expect(query('#loop-truncation-banner-loop_1')).toBeNull();
      const labels = Array.from(
        fixture.nativeElement.querySelectorAll('label'),
      ).map(l => (l as HTMLElement).textContent?.trim());
      expect(labels).toEqual(['inputs']);
    });

    describe('mixed generated media and uploaded source assets', () => {
      const mixedItems: LoopMediaItem[] = [
        101,
        {sourceAssetId: 7, previewUrl: ''},
        103,
      ];

      beforeEach(() => {
        component.inputs = {mode: 'folder', item_type: 'image'};
        component.outputs = {items: mixedItems, total_iterations: 3};
        component.mediaUrlMap = new Map([
          ['media:101', 'https://media/101.png'],
          ['asset:7', 'https://asset/7.png'],
          ['media:103', 'https://media/103.png'],
        ]);
      });

      it('renders a resolved thumbnail for every item kind', () => {
        fixture.detectChanges();

        const srcs = Array.from(
          fixture.nativeElement.querySelectorAll('img'),
        ).map(img => (img as HTMLImageElement).getAttribute('src'));
        expect(srcs).toEqual([
          'https://media/101.png',
          'https://asset/7.png',
          'https://media/103.png',
        ]);
      });

      it('uses the asset key (not the empty previewUrl) for source assets', () => {
        const asset = {sourceAssetId: 7, previewUrl: ''};
        expect(component.getMediaUrl(asset)).toBe('https://asset/7.png');
        expect(component.trackByMedia(0, asset)).toBe('asset:7');
        component.mediaUrlMap = new Map();
        expect(component.getMediaUrl(asset)).toBe('');
      });

      it('opens the gallery only for generated media items', () => {
        routerSpy.createUrlTree.and.returnValue(
          {} as ReturnType<Router['createUrlTree']>,
        );
        routerSpy.serializeUrl.and.returnValue('/gallery/101');
        const openSpy = spyOn(window, 'open');

        component.navigateToGallery({sourceAssetId: 7, previewUrl: ''});
        expect(routerSpy.createUrlTree).not.toHaveBeenCalled();
        expect(openSpy).not.toHaveBeenCalled();

        component.navigateToGallery(101);
        expect(routerSpy.createUrlTree).toHaveBeenCalledWith([
          '/gallery',
          '101',
        ]);
        expect(openSpy).toHaveBeenCalledWith(
          '/gallery/101',
          '_blank',
          'noopener,noreferrer',
        );
      });
    });
  });

  describe('Loop body step fed by current_item', () => {
    const sourceAssetItem: LoopMediaItem = {sourceAssetId: 7, previewUrl: ''};

    const renderInputThumbnails = (
      inputImages: LoopMediaItem | LoopMediaItem[],
    ): Array<string | null> => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'edit_image';
      component.inputs = {prompt: 'Add fireworks', input_images: inputImages};
      component.mediaUrlMap = new Map([
        ['media:101', 'https://media/101.png'],
        ['asset:7', 'https://asset/7.png'],
      ]);
      fixture.detectChanges();
      return Array.from(
        fixture.nativeElement.querySelectorAll('img[alt="Input Image"]'),
      ).map(img => (img as HTMLImageElement).getAttribute('src'));
    };

    it('renders a directly wired generated media item', () => {
      expect(renderInputThumbnails(101)).toEqual(['https://media/101.png']);
    });

    it('renders a directly wired uploaded source asset', () => {
      expect(renderInputThumbnails(sourceAssetItem)).toEqual([
        'https://asset/7.png',
      ]);
    });

    it('renders an item wired as one entry of an input list', () => {
      expect(renderInputThumbnails([sourceAssetItem])).toEqual([
        'https://asset/7.png',
      ]);
    });
  });

  describe('Section labels', () => {
    const labelTexts = (): string[] =>
      Array.from(
        (fixture.nativeElement as HTMLElement).querySelectorAll('label'),
      ).map(label => (label.textContent ?? '').trim());
    const contentBlockCount = (): number =>
      (fixture.nativeElement as HTMLElement).querySelectorAll(
        '.bg-neutral-700.p-3.rounded-lg',
      ).length;

    beforeEach(() => {
      component.stepType = NodeTypes.IMAGE;
      component.mode = 'generate_image';
      component.inputs = {prompt: 'A futuristic city'};
      component.outputs = {generated_image: 101};
    });

    it('shows the inputs and outputs labels by default', () => {
      fixture.detectChanges();

      expect(component.showLabels).toBeTrue();
      const labels = labelTexts();
      expect(labels).toContain('inputs');
      expect(labels).toContain('outputs');
    });

    it('hides both labels but keeps the content when showLabels is false', () => {
      component.showLabels = false;
      fixture.detectChanges();

      expect(labelTexts()).toEqual([]);
      expect(contentBlockCount()).toBe(2);
    });
  });

  describe('Markdown / Text view toggle', () => {
    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const query = (selector: string): HTMLElement | null =>
      host().querySelector(selector);
    const blockOf = (buttonId: string): HTMLElement | null =>
      query(`#${buttonId}`)?.closest('.col-span-2') ?? null;

    const render = async (
      inputs: Record<string, unknown>,
      outputs: Record<string, unknown>,
      stepType = 'custom_step',
    ): Promise<void> => {
      component.stepId = 's1';
      component.stepType = stepType;
      component.inputs = inputs;
      component.outputs = outputs;
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();
    };

    const click = async (id: string): Promise<void> => {
      query(`#${id}`)?.click();
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();
    };

    it('names the toggle by its visible view label without aria overrides', async () => {
      await render({prompt: '**in**'}, {});
      const toggleId = 'step-text-view-toggle-s1-input-prompt';

      const toggle = query(`#${toggleId}`);
      expect(toggle?.querySelector('span')?.textContent?.trim()).toBe(
        'Text view',
      );

      await click(toggleId);

      const toggledButton = query(`#${toggleId}`);
      expect(toggledButton?.querySelector('span')?.textContent?.trim()).toBe(
        'Markdown view',
      );
    });

    it('applies the active class to the toggle button only in raw text view', async () => {
      await render({prompt: '**in**'}, {});
      const toggleId = 'step-text-view-toggle-s1-input-prompt';

      expect(query(`#${toggleId}`)?.classList.contains('active')).toBeFalse();

      await click(toggleId);
      expect(query(`#${toggleId}`)?.classList.contains('active')).toBeTrue();

      await click(toggleId);
      expect(query(`#${toggleId}`)?.classList.contains('active')).toBeFalse();
    });

    it('appends the id suffix to the toggle and copy button ids', async () => {
      component.idSuffix = '-it1';
      await render({prompt: 'in'}, {});

      expect(query('#step-text-view-toggle-s1-input-prompt-it1')).toBeTruthy();
      expect(query('#step-text-copy-s1-input-prompt-it1')).toBeTruthy();
    });

    it('renders text input and output blocks as markdown by default', async () => {
      await render({prompt: '**in**'}, {text: '**out**'});

      const inputBlock = blockOf('step-text-view-toggle-s1-input-prompt');
      const outputBlock = blockOf('step-text-view-toggle-s1-output-text');
      expect(inputBlock?.querySelector('markdown strong')?.textContent).toBe(
        'in',
      );
      expect(outputBlock?.querySelector('markdown strong')?.textContent).toBe(
        'out',
      );
      expect(inputBlock?.querySelector('p.whitespace-pre-wrap')).toBeNull();
    });

    it('switches only the toggled block to raw text view', async () => {
      await render({}, {first: '**a**', second: '**b**'});

      await click('step-text-view-toggle-s1-output-first');

      const firstBlock = blockOf('step-text-view-toggle-s1-output-first');
      const secondBlock = blockOf('step-text-view-toggle-s1-output-second');
      const rawText = firstBlock?.querySelector('p.whitespace-pre-wrap');
      expect(rawText?.textContent?.trim()).toBe('**a**');
      expect(firstBlock?.querySelector('markdown')).toBeNull();
      expect(secondBlock?.querySelector('markdown')).not.toBeNull();
      expect(secondBlock?.querySelector('p.whitespace-pre-wrap')).toBeNull();
    });

    it('returns to markdown view when toggled twice', async () => {
      await render({}, {text: '**a**'});
      const toggleId = 'step-text-view-toggle-s1-output-text';

      await click(toggleId);
      await click(toggleId);

      const block = blockOf(toggleId);
      expect(block?.querySelector('markdown strong')?.textContent).toBe('a');
      expect(block?.querySelector('p.whitespace-pre-wrap')).toBeNull();
    });

    it('strips script tags while rendering markdown', async () => {
      const alertSpy = spyOn(window, 'alert');
      await render({}, {text: '<script>alert(1)</script>\n\n**b**'});

      const markdown = query('markdown');
      expect(markdown?.querySelector('script')).toBeNull();
      expect(markdown?.querySelector('strong')?.textContent).toBe('b');
      expect(alertSpy).not.toHaveBeenCalled();
    });

    it('strips event handler attributes while rendering markdown', async () => {
      const handlerSpy = jasmine.createSpy('handler');
      (window as unknown as Record<string, unknown>)['stepXssHandler'] =
        handlerSpy;
      await render({}, {text: '<img src=x onerror="stepXssHandler()">'});
      await new Promise(resolve => setTimeout(resolve, 50));

      const image = query('markdown img');
      expect(image?.getAttribute('onerror') ?? null).toBeNull();
      expect(handlerSpy).not.toHaveBeenCalled();
      delete (window as unknown as Record<string, unknown>)['stepXssHandler'];
    });

    it('renders safe inline html tags', async () => {
      await render({}, {text: 'a <b>c</b>'});

      expect(query('markdown b')?.textContent).toBe('c');
    });

    it('renders object outputs as a code block in markdown view', async () => {
      await render({}, {data: {snake_case_key: [1, 2]}});

      const block = blockOf('step-text-view-toggle-s1-output-data');
      const code = block?.querySelector('.step-markdown pre code');
      expect(code?.textContent).toContain('snake_case_key');
    });

    it('hides the toggle and copy button for empty values', async () => {
      await render({}, {text: ''});

      expect(query('#step-text-view-toggle-s1-output-text')).toBeNull();
      expect(query('#step-text-copy-s1-output-text')).toBeNull();
    });

    it('does not add a toggle to image outputs', async () => {
      component.mode = 'generate_image';
      await render({prompt: 'p'}, {generated_image: 101}, NodeTypes.IMAGE);

      expect(
        query('#step-text-view-toggle-s1-output-generated_image'),
      ).toBeNull();
    });

    describe('copy', () => {
      beforeEach(() => useTestBedAppInjector());

      it('copies the raw value and shows a success snackbar', async () => {
        clipboardSpy.copy.and.returnValue(true);
        await render({}, {text: '**b**'});

        await click('step-text-copy-s1-output-text');

        expect(clipboardSpy.copy).toHaveBeenCalledOnceWith('**b**');
        expect(
          notificationSpy.show.calls.mostRecent().args.slice(0, 2),
        ).toEqual(['Copied to clipboard!', 'success']);
      });

      it('shows an error snackbar when copying fails', async () => {
        clipboardSpy.copy.and.returnValue(false);
        spyOn(console, 'error');
        await render({}, {text: 'value'});

        await click('step-text-copy-s1-output-text');

        expect(notificationSpy.show.calls.mostRecent().args[1]).toBe('error');
      });

      it('copies the same raw value in both views', async () => {
        clipboardSpy.copy.and.returnValue(true);
        const value = {id: 'a_b', url: 'https://x.y/_z_'};
        await render({payload: value}, {});

        await click('step-text-copy-s1-input-payload');
        await click('step-text-view-toggle-s1-input-payload');
        await click('step-text-copy-s1-input-payload');

        const expected = JSON.stringify(value, null, 2);
        expect(clipboardSpy.copy.calls.allArgs()).toEqual([
          [expected],
          [expected],
        ]);
      });
    });
  });
});
