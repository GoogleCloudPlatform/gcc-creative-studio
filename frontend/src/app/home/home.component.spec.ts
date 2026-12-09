/**
 * Copyright 2025 Google LLC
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
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {HttpClientTestingModule} from '@angular/common/http/testing';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {Router} from '@angular/router';
import {of} from 'rxjs';
import {CUSTOM_ELEMENTS_SCHEMA} from '@angular/core';

import {HomeComponent} from './home.component';
import {SearchService} from '../services/search/search.service';
import {ImageStateService} from '../services/image-state.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {NotificationService} from '../common/services/notification.service';
import {useTestBedAppInjector} from '../testing/app-injector.testing';
import {MatTooltipModule} from '@angular/material/tooltip';
import {MatSlideToggleModule} from '@angular/material/slide-toggle';
import {MatChipsModule} from '@angular/material/chips';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatMenuModule} from '@angular/material/menu';
import {MatButtonModule} from '@angular/material/button';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {MatIconModule} from '@angular/material/icon';
import {MatIconTestingModule} from '@angular/material/icon/testing';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {
  GenerationModelConfig,
  MODEL_CONFIGS,
} from '../common/config/model-config';

describe('HomeComponent', () => {
  let component: HomeComponent;
  let fixture: ComponentFixture<HomeComponent>;
  let mockSearchService: jasmine.SpyObj<SearchService>;
  let mockImageStateService: jasmine.SpyObj<ImageStateService>;
  let mockWorkspaceStateService: jasmine.SpyObj<WorkspaceStateService>;
  let mockRouter: jasmine.SpyObj<Router>;
  let mockMatDialog: jasmine.SpyObj<MatDialog>;
  let mockMatSnackBar: jasmine.SpyObj<MatSnackBar>;
  let mockNotificationService: jasmine.SpyObj<NotificationService>;

  const initialState = {
    prompt: '',
    negativePrompt: '',
    aspectRatio: '1:1',
    model: 'gemini-3.1-flash-lite-image',
    lighting: null,
    watermark: false,
    googleSearch: false,
    resolution: '1K',
    style: null,
    colorAndTone: null,
    numberOfMedia: 1,
    composition: null,
    useBrandGuidelines: false,
    applyBrandStyleOnEdit: false,
    enhancePrompt: false,
    mode: 'Text to Image',
  };

  beforeEach(async () => {
    mockSearchService = jasmine.createSpyObj(
      'SearchService',
      ['startImagenGeneration', 'rewritePrompt', 'getRandomPrompt'],
      {
        activeImageJob$: of(null),
        imagePrompt: '',
      },
    );
    mockImageStateService = jasmine.createSpyObj(
      'ImageStateService',
      ['updateState', 'getState', 'resetState'],
      {
        state$: of(initialState),
      },
    );
    mockWorkspaceStateService = jasmine.createSpyObj('WorkspaceStateService', [
      'getActiveWorkspaceId',
      'personalWorkspaceId',
      'isPersonalWorkspaceActive',
      'getReferencedGenerationWorkspaceParams',
    ]);
    mockWorkspaceStateService.getActiveWorkspaceId.and.returnValue(1);
    mockWorkspaceStateService.personalWorkspaceId.and.returnValue(1);
    mockWorkspaceStateService.isPersonalWorkspaceActive.and.returnValue(false);
    mockWorkspaceStateService.getReferencedGenerationWorkspaceParams.and.returnValue(
      {workspaceId: 1},
    );
    mockRouter = jasmine.createSpyObj('Router', [
      'navigate',
      'getCurrentNavigation',
    ]);
    mockMatDialog = jasmine.createSpyObj('MatDialog', ['open']);
    mockMatSnackBar = jasmine.createSpyObj('MatSnackBar', ['open']);
    mockNotificationService = jasmine.createSpyObj('NotificationService', [
      'show',
    ]);

    mockRouter.getCurrentNavigation.and.returnValue({
      extras: {state: {}},
    } as any);

    await TestBed.configureTestingModule({
      declarations: [HomeComponent],
      imports: [
        HttpClientTestingModule,
        NoopAnimationsModule,
        MatIconModule,
        MatIconTestingModule,
        MatProgressSpinnerModule,
        MatButtonModule,
        MatMenuModule,
        MatFormFieldModule,
        MatChipsModule,
        MatSlideToggleModule,
        MatTooltipModule,
      ],
      providers: [
        {provide: SearchService, useValue: mockSearchService},
        {provide: ImageStateService, useValue: mockImageStateService},
        {provide: WorkspaceStateService, useValue: mockWorkspaceStateService},
        {provide: Router, useValue: mockRouter},
        {provide: MatDialog, useValue: mockMatDialog},
        {provide: MatSnackBar, useValue: mockMatSnackBar},
        {provide: NotificationService, useValue: mockNotificationService},
      ],
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
    }).compileComponents();

    useTestBedAppInjector();

    fixture = TestBed.createComponent(HomeComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    fixture?.destroy();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should initialize with default search request values', () => {
    const defaultSearchRequest = {
      prompt: '',
      generationModel: 'gemini-3.1-flash-lite-image',
      aspectRatio: '1:1',
      numberOfMedia: 1,
      style: null,
      lighting: null,
      colorAndTone: null,
      composition: null,
      addWatermark: false,
      negativePrompt: '',
      useBrandGuidelines: false,
      brandGuidelineId: null,
      applyBrandStyleOnEdit: false,
      includeBrandReferenceAssets: false,
      brandAssetIds: null,
      enhancePrompt: false,
      googleSearch: false,
      resolution: '1K' as const,
    };
    expect(component.searchRequest).toEqual(defaultSearchRequest);
  });

  it('should initialize with default UI state', () => {
    expect(component.isLoading).toBeFalse();
    expect(component.isImageGenerating).toBeFalse();
    expect(component.currentMode).toBe('Text to Image');
    expect(component.negativePhrases.length).toBe(0);
  });

  it('should load and apply state from ImageStateService on init', () => {
    const testState = {
      ...initialState,
      prompt: 'a cat',
      model: 'gemini-3.1-flash-image',
    };
    (
      Object.getOwnPropertyDescriptor(mockImageStateService, 'state$')
        ?.get as jasmine.Spy
    ).and.returnValue(of(testState));
    component.ngOnInit();
    fixture.detectChanges();

    expect(component.searchRequest.prompt).toBe('a cat');
    expect(component.searchRequest.generationModel).toBe(
      'gemini-3.1-flash-image',
    );
  });

  describe('with router navigation extras', () => {
    it('should apply remixState', () => {
      const remixState = {
        prompt: 'remix prompt',
        generationModel: 'gemini-3.1-flash-image',
        aspectRatio: '16:9',
        negativePrompt: 'blurry',
        sourceAssetIds: [123],
        previewUrls: ['http://example.com/image.png'],
      };
      mockRouter.getCurrentNavigation.and.returnValue({
        extras: {state: {remixState}},
      } as any);
      component.applyRemixState(remixState);
      fixture.detectChanges();

      expect(component.searchRequest.prompt).toBe('remix prompt');
      expect(component.searchRequest.generationModel).toBe(
        'gemini-3.1-flash-image',
      );
      expect(component.currentMode).toBe('Ingredients to Image');
      expect(component.referenceImages.length).toBe(1);
      expect(component.referenceImages[0].sourceAssetId).toBe(123);
    });

    it('should apply templateParams', () => {
      const templateParams = {
        prompt: 'template prompt',
        model: 'gemini-3.1-flash-image',
        aspectRatio: '9:16' as const,
      };
      mockRouter.getCurrentNavigation.and.returnValue({
        extras: {state: {templateParams}},
      } as any);
      component.templateParams = templateParams as any;
      component['applyTemplateParameters']();
      fixture.detectChanges();

      expect(component.searchRequest.prompt).toBe('template prompt');
      expect(component.searchRequest.generationModel).toBe(
        'gemini-3.1-flash-image',
      );
      expect(component.searchRequest.aspectRatio).toBe('9:16');
    });
  });

  it('should update searchRequest and save state when selecting a model', () => {
    const model = MODEL_CONFIGS.find(
      m => m.value === 'gemini-3.1-flash-image',
    )!;
    component.selectModel(model);
    expect(component.searchRequest.generationModel).toBe(
      'gemini-3.1-flash-image',
    );
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should update searchRequest and save state when selecting an aspect ratio', () => {
    const ratio = {value: '16:9', viewValue: '16:9 \n Horizontal'};
    component.selectAspectRatio(ratio);
    expect(component.searchRequest.aspectRatio).toBe('16:9');
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should update searchRequest and save state when selecting a resolution', () => {
    const nanoBananaPro = component.generationModels.find(
      m => m.value === 'gemini-3-pro-image',
    )!;
    component.selectModel(nanoBananaPro);

    component.onResolutionChanged('2K');
    expect(component.searchRequest.resolution).toBe('2K');
    expect(mockImageStateService.updateState).toHaveBeenCalled();

    component.onResolutionChanged('4K');
    expect(component.searchRequest.resolution).toBe('4K');
    expect(mockImageStateService.updateState).toHaveBeenCalled();

    const nanoBanana2Lite = component.generationModels.find(
      m => m.value === 'gemini-3.1-flash-lite-image',
    )!;
    component.selectModel(nanoBanana2Lite);
    component.onResolutionChanged('4K');
    expect(component.searchRequest.resolution).toBe('1K');
  });

  describe('auto aspect ratio for Ingredients to Image mode', () => {
    it('should disable auto aspect ratio in Text to Image mode', () => {
      component.onModeChanged('Text to Image');
      const autoOption = component.aspectRatioOptions.find(
        r => r.value === 'auto',
      );
      expect(autoOption?.disabled).toBeTrue();
    });

    it('should enable auto aspect ratio and set it as default when switching to Ingredients to Image mode', () => {
      component.onModeChanged('Text to Image');
      expect(component.searchRequest.aspectRatio).not.toBe('auto');

      component.onModeChanged('Ingredients to Image');
      const autoOption = component.aspectRatioOptions.find(
        r => r.value === 'auto',
      );
      expect(autoOption?.disabled).toBeFalse();
      expect(component.searchRequest.aspectRatio).toBe('auto');
      expect(component.selectedAspectRatio).toBe('Auto \n Dynamic');
    });

    it('should fallback away from auto aspect ratio when switching from Ingredients to Image to Text to Image mode', () => {
      component.onModeChanged('Ingredients to Image');
      expect(component.searchRequest.aspectRatio).toBe('auto');

      component.onModeChanged('Text to Image');
      expect(component.searchRequest.aspectRatio).not.toBe('auto');
      expect(component.searchRequest.aspectRatio).toBe('1:1');
    });

    it('should keep Nano Banana 2 Lite selected when switching to Video to Image mode', () => {
      const nanoBanana2Lite = component.generationModels.find(
        m => m.value === 'gemini-3.1-flash-lite-image',
      )!;
      component.selectModel(nanoBanana2Lite);
      expect(component.selectedGenerationModel).toBe('Nano Banana 2 Lite');

      component.onModeChanged('Video to Image');
      expect(component.selectedGenerationModel).toBe('Nano Banana 2 Lite');
      expect(component.selectedGenerationModelObject?.value).toBe(
        'gemini-3.1-flash-lite-image',
      );
    });

    it('should fallback to a video-capable model when switching to Video to Image mode from a model without video reference support', () => {
      const firstVideoCapableModel = component.generationModels.find(
        m => m.capabilities.supportsVideoReference,
      )!;
      const nanoBanana2Lite = component.generationModels.find(
        m => m.value === 'gemini-3.1-flash-lite-image',
      )!;
      component.selectedGenerationModelObject = {
        ...nanoBanana2Lite,
        capabilities: {
          ...nanoBanana2Lite.capabilities,
          supportsVideoReference: false,
        },
      };

      component.onModeChanged('Video to Image');
      expect(component.selectedGenerationModelObject?.value).toBe(
        firstVideoCapableModel.value,
      );
    });

    it('should clamp 2K/4K resolution to 1K when selecting Nano Banana 2 Lite', () => {
      const nanoBananaPro = component.generationModels.find(
        m => m.value === 'gemini-3-pro-image',
      )!;
      const nanoBanana2Lite = component.generationModels.find(
        m => m.value === 'gemini-3.1-flash-lite-image',
      )!;
      component.selectModel(nanoBananaPro);
      component.onResolutionChanged('4K');
      expect(component.searchRequest.resolution).toBe('4K');

      component.selectModel(nanoBanana2Lite);
      expect(component.searchRequest.resolution).toBe('1K');
    });
  });

  it('should toggle style and save state when selecting an image style', () => {
    component.selectImageStyle('Cinematic');
    expect(component.searchRequest.style).toBe('Cinematic');
    expect(mockImageStateService.updateState).toHaveBeenCalled();
    component.selectImageStyle('Cinematic');
    expect(component.searchRequest.style).toBeNull();
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should add a negative phrase and save state', () => {
    const event = {value: 'blurry', chipInput: {clear: () => {}}} as any;
    component.addNegativePhrase(event);
    expect(component.negativePhrases).toEqual(['blurry']);
    expect(component.searchRequest.negativePrompt).toBe('blurry');
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should remove a negative phrase and save state', () => {
    component.negativePhrases = ['blurry', 'dark'];
    component.searchRequest.negativePrompt = 'blurry, dark';
    component.removeNegativePhrase('blurry');
    expect(component.negativePhrases).toEqual(['dark']);
    expect(component.searchRequest.negativePrompt).toBe('dark');
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should call searchTerm and start image generation on generate click', () => {
    component.searchRequest.prompt = 'a test prompt';
    mockSearchService.startImagenGeneration.and.returnValue(
      of({id: 'job1'} as any),
    );
    component.searchTerm();
    expect(mockSearchService.startImagenGeneration).toHaveBeenCalled();
    expect(component.isImageGenerating).toBeTrue();
  });

  it('should show snackbar if prompt is empty on searchTerm', () => {
    component.searchRequest.prompt = '';
    component.searchTerm();
    expect(mockNotificationService.show).toHaveBeenCalledWith(
      'Please enter a prompt to generate an image.',
      'info',
      undefined,
      'info',
      5000,
    );
    expect(mockSearchService.startImagenGeneration).not.toHaveBeenCalled();
  });

  it('should call rewritePrompt and update the prompt', () => {
    component.searchRequest.prompt = 'old prompt';
    mockSearchService.rewritePrompt.and.returnValue(of({prompt: 'new prompt'}));
    component.rewritePrompt();
    expect(mockSearchService.rewritePrompt).toHaveBeenCalled();
    expect(component.searchRequest.prompt).toBe('new prompt');
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should call getRandomPrompt and update the prompt', () => {
    mockSearchService.getRandomPrompt.and.returnValue(
      of({prompt: 'random prompt'}),
    );
    component.getRandomPrompt();
    expect(mockSearchService.getRandomPrompt).toHaveBeenCalled();
    expect(component.searchRequest.prompt).toBe('random prompt');
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should open ImageSelectorComponent when openImageSelector is called', () => {
    mockMatDialog.open.and.returnValue({afterClosed: () => of(null)} as any);
    component.openImageSelector();
    expect(mockMatDialog.open).toHaveBeenCalled();
  });

  it('should navigate to /video with correct state for generateVideoWithImage', () => {
    component.imagenDocuments = {
      id: 123,
      originalPrompt: 'test',
      presignedUrls: ['url1'],
    } as any;
    component.generateVideoWithImage({role: 'start', index: 0});
    expect(mockRouter.navigate).toHaveBeenCalledWith(
      ['/video'],
      jasmine.any(Object),
    );
    const navArgs = mockRouter.navigate.calls.mostRecent().args;
    expect(
      navArgs[1]?.state?.['remixState'].sourceMediaItems[0].mediaItemId,
    ).toBe(123);
  });

  it('should reset all filters and state on resetAllFilters', () => {
    component.searchRequest.prompt = 'a test';
    component.resetAllFilters();
    expect(component.searchRequest.prompt).toBe('');
    expect(component.negativePhrases.length).toBe(0);
    expect(component.referenceImages.length).toBe(0);
    expect(mockImageStateService.resetState).toHaveBeenCalled();
  });

  it('should add a result image to referenceImages on editResultImage', () => {
    component.imagenDocuments = {id: 123, presignedUrls: ['url1']} as any;
    component.editResultImage(0);
    expect(component.referenceImages.length).toBe(1);
    expect(component.referenceImages[0].sourceMediaItem?.mediaItemId).toBe(123);
    expect(component.currentMode).toBe('Ingredients to Image');
    expect(mockImageStateService.updateState).toHaveBeenCalled();
  });

  it('should clear an image from referenceImages', () => {
    component.referenceImages = [{previewUrl: 'url1'} as any];
    const event = new MouseEvent('click');
    spyOn(event, 'stopPropagation');
    component.clearImage(0, event);
    expect(component.referenceImages.length).toBe(0);
    expect(event.stopPropagation).toHaveBeenCalled();
  });

  it('should send personal workspaceId and shared contextWorkspaceId on searchTerm', () => {
    mockSearchService.startImagenGeneration.and.returnValue(of({} as any));
    mockWorkspaceStateService.getReferencedGenerationWorkspaceParams.and.returnValue(
      {
        workspaceId: 11,
        contextWorkspaceId: 22,
      },
    );
    component.searchRequest.prompt = 'studio chair';

    component.searchTerm();

    expect(mockSearchService.startImagenGeneration).toHaveBeenCalled();
    const payload =
      mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
    expect(payload.workspaceId).toBe(11);
    expect(payload.contextWorkspaceId).toBe(22);
  });

  it('tracks and forwards parentMediaItemId on result edit and clears it when removing the parent reference', () => {
    mockWorkspaceStateService.getReferencedGenerationWorkspaceParams.and.returnValue(
      {
        workspaceId: 10,
        contextWorkspaceId: 30,
      },
    );
    mockSearchService.startImagenGeneration.and.returnValue(of({} as any));

    component.imagenDocuments = {id: 123, presignedUrls: ['url1']} as any;
    component.editResultImage(0);
    expect(component.parentMediaItemId).toBe(123);

    component.searchRequest.prompt = 'Refine edited output';
    component.searchTerm();
    const editedPayload =
      mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
    expect(editedPayload.parentMediaItemId).toBe(123);

    component.clearImage(0, new MouseEvent('click'));
    expect(component.parentMediaItemId).toBeNull();

    component.searchTerm();
    const unlinkedPayload =
      mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
    expect(unlinkedPayload.parentMediaItemId).toBeUndefined();
  });

  it('shows applyBrandStyleOnEdit only for Gemini image edits with brand guidelines enabled and resets when context changes', () => {
    mockSearchService.startImagenGeneration.and.returnValue(of({} as any));

    // Hidden by default (no brand guidelines, no references)
    expect(component.showApplyBrandStyleOnEdit).toBeFalse();

    // Enable brand guidelines without references -> still hidden
    component.onBrandGuidelineSelectionChange({
      useBrandGuidelines: true,
      brandGuidelineId: 42,
    });
    expect(component.showApplyBrandStyleOnEdit).toBeFalse();

    // Attach reference image on Gemini model in Ingredients to Image mode -> visible
    component.currentMode = 'Ingredients to Image';
    component.referenceImages = [{previewUrl: 'url1', sourceAssetId: 9}];
    expect(component.showApplyBrandStyleOnEdit).toBeTrue();

    // Toggle on and submit -> payload includes applyBrandStyleOnEdit: true
    component.searchRequest.applyBrandStyleOnEdit = true;
    component.searchRequest.prompt = 'Place mug on warm oak table';
    component.searchTerm();
    const editPayload =
      mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
    expect(editPayload.applyBrandStyleOnEdit).toBeTrue();

    // Turning off brand guidelines resets applyBrandStyleOnEdit to false
    component.onBrandGuidelineSelectionChange({
      useBrandGuidelines: false,
      brandGuidelineId: null,
    });
    expect(component.searchRequest.applyBrandStyleOnEdit).toBeFalse();
    expect(component.showApplyBrandStyleOnEdit).toBeFalse();

    // Re-enable, toggle on, then clear last reference image -> resets to false
    component.onBrandGuidelineSelectionChange({
      useBrandGuidelines: true,
      brandGuidelineId: 42,
    });
    component.searchRequest.applyBrandStyleOnEdit = true;
    component.clearImage(0, new MouseEvent('click'));
    expect(component.searchRequest.applyBrandStyleOnEdit).toBeFalse();
    expect(component.showApplyBrandStyleOnEdit).toBeFalse();
  });
});
