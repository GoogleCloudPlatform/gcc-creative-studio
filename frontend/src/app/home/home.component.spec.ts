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
import {BehaviorSubject, of, Subject} from 'rxjs';
import {CUSTOM_ELEMENTS_SCHEMA} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {By} from '@angular/platform-browser';

import {HomeComponent} from './home.component';
import {SearchService} from '../services/search/search.service';
import {ImageStateService} from '../services/image-state.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {BrandGuidelineService} from '../common/services/brand-guideline/brand-guideline.service';
import {BrandGuidelineModel} from '../common/models/brand-guideline.model';
import {NotificationService} from '../common/services/notification.service';
import {useTestBedAppInjector} from '../testing/app-injector.testing';
import {MatTooltipModule} from '@angular/material/tooltip';
import {MatSlideToggleModule} from '@angular/material/slide-toggle';
import {MatChipsModule} from '@angular/material/chips';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatMenuModule, MatMenuTrigger} from '@angular/material/menu';
import {OverlayContainer} from '@angular/cdk/overlay';
import {MatButtonModule} from '@angular/material/button';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {MatIconModule} from '@angular/material/icon';
import {MatIconTestingModule} from '@angular/material/icon/testing';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {
  MODEL_CONFIGS,
  NANO_BANANA_3_MODEL_ID,
} from '../common/config/model-config';
import {JobStatus, MediaItem} from '../common/models/media-item.model';

describe('HomeComponent', () => {
  let component: HomeComponent;
  let fixture: ComponentFixture<HomeComponent>;
  let mockSearchService: jasmine.SpyObj<SearchService>;
  let mockImageStateService: jasmine.SpyObj<ImageStateService>;
  let mockWorkspaceStateService: jasmine.SpyObj<WorkspaceStateService>;
  let mockBrandGuidelineService: jasmine.SpyObj<BrandGuidelineService>;
  let mockRouter: jasmine.SpyObj<Router>;
  let mockMatDialog: jasmine.SpyObj<MatDialog>;
  let mockMatSnackBar: jasmine.SpyObj<MatSnackBar>;
  let mockNotificationService: jasmine.SpyObj<NotificationService>;
  let activeImageJobSubject: BehaviorSubject<MediaItem | null>;
  let activeWorkspaceIdSubject: BehaviorSubject<number | null>;
  let brandCacheClearedSubject: Subject<void>;

  const initialState = {
    prompt: '',
    negativePrompt: '',
    aspectRatio: '1:1',
    model: 'gemini-nano-banana-3',
    lighting: null,
    watermark: false,
    googleSearch: false,
    resolution: '1K' as const,
    style: null,
    colorAndTone: null,
    numberOfMedia: 1,
    composition: null,
    useBrandGuidelines: false,
    enhancePrompt: false,
    mode: 'Text to Image',
    referenceVideo: null,
    externalUrl: null,
    imageSearch: false,
    urlContext: false,
    background: 'AUTO' as const,
    outputFormat: 'AUTO' as const,
    thinkingLevel: null,
    ultraHighReferenceDetail: false,
  };

  beforeEach(async () => {
    activeImageJobSubject = new BehaviorSubject<MediaItem | null>(null);
    activeWorkspaceIdSubject = new BehaviorSubject<number | null>(1);
    brandCacheClearedSubject = new Subject<void>();
    mockSearchService = jasmine.createSpyObj(
      'SearchService',
      ['startImagenGeneration', 'getRandomPrompt'],
      {
        activeImageJob$: activeImageJobSubject.asObservable(),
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
    mockWorkspaceStateService = jasmine.createSpyObj(
      'WorkspaceStateService',
      [
        'getActiveWorkspaceId',
        'personalWorkspaceId',
        'isPersonalWorkspaceActive',
        'getReferencedGenerationWorkspaceParams',
      ],
      {
        activeWorkspaceId$: activeWorkspaceIdSubject.asObservable(),
      },
    );
    mockWorkspaceStateService.getActiveWorkspaceId.and.callFake(() =>
      activeWorkspaceIdSubject.getValue(),
    );
    mockWorkspaceStateService.personalWorkspaceId.and.returnValue(1);
    mockWorkspaceStateService.isPersonalWorkspaceActive.and.returnValue(false);
    mockWorkspaceStateService.getReferencedGenerationWorkspaceParams.and.returnValue(
      {workspaceId: 1},
    );
    const mockBrandCache = new Map<number, BrandGuidelineModel | null>();
    mockBrandGuidelineService = jasmine.createSpyObj(
      'BrandGuidelineService',
      [
        'getBrandGuidelineForWorkspace',
        'hasCachedWorkspaceGuideline',
        'getCachedWorkspaceGuideline',
      ],
      {
        cacheCleared$: brandCacheClearedSubject.asObservable(),
      },
    );
    mockBrandGuidelineService.hasCachedWorkspaceGuideline.and.callFake(
      (wsId: number) => mockBrandCache.has(wsId),
    );
    mockBrandGuidelineService.getCachedWorkspaceGuideline.and.callFake(
      (wsId: number) => mockBrandCache.get(wsId),
    );
    mockBrandGuidelineService.getBrandGuidelineForWorkspace.and.callFake(
      (wsId: number) => {
        mockBrandCache.set(wsId, null);
        return of(null);
      },
    );
    brandCacheClearedSubject.subscribe(() => mockBrandCache.clear());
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
        FormsModule,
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
        {provide: BrandGuidelineService, useValue: mockBrandGuidelineService},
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
      generationModel: 'gemini-nano-banana-3',
      aspectRatio: '1:1',
      numberOfMedia: 1,
      style: null,
      lighting: null,
      colorAndTone: null,
      composition: null,
      addWatermark: false,
      negativePrompt: '',
      useBrandGuidelines: false,
      enhancePrompt: false,
      googleSearch: false,
      resolution: '1K' as const,
      imageSearch: false,
      urlContext: false,
      background: 'AUTO' as const,
      outputFormat: 'AUTO' as const,
      thinkingLevel: null,
      ultraHighReferenceDetail: false,
    };
    expect(component.searchRequest).toEqual(defaultSearchRequest);
  });

  it('should initialize with default UI state', () => {
    expect(component.isLoading).toBeFalse();
    expect(component.isImageGenerating).toBeFalse();
    expect(component.currentMode).toBe('Text to Image');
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

    it('should fall back to gemini-nano-banana-3 on applyRemixState when generationModel is omitted or unknown', () => {
      component.selectModel(
        MODEL_CONFIGS.find(m => m.value === 'gemini-3-pro-image')!,
      );
      component.applyRemixState({
        prompt: 'omitted model remix',
        generationModel: undefined,
        aspectRatio: '1:1',
      });
      expect(component.searchRequest.generationModel).toBe(
        'gemini-nano-banana-3',
      );

      component.selectModel(
        MODEL_CONFIGS.find(m => m.value === 'gemini-3-pro-image')!,
      );
      component.applyRemixState({
        prompt: 'unknown model remix',
        generationModel: 'unknown-legacy-model',
        aspectRatio: '1:1',
      });
      expect(component.searchRequest.generationModel).toBe(
        'gemini-nano-banana-3',
      );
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

  it('clears stale legacy Imagen modifier fields across state restore, templates, remix, and submit', () => {
    const staleState = {
      ...initialState,
      prompt: 'product photo',
      style: 'Cinematic',
      colorAndTone: 'Warm',
      lighting: 'Golden Hour',
      composition: 'Closeup',
      negativePrompt: 'blurry, text',
      watermark: true,
    };
    (
      Object.getOwnPropertyDescriptor(mockImageStateService, 'state$')
        ?.get as jasmine.Spy
    ).and.returnValue(of(staleState));
    component.ngOnInit();
    fixture.detectChanges();

    expect(component.searchRequest.style).toBeNull();
    expect(component.searchRequest.colorAndTone).toBeNull();
    expect(component.searchRequest.lighting).toBeNull();
    expect(component.searchRequest.composition).toBeNull();
    expect(component.searchRequest.negativePrompt).toBe('');
    expect(component.searchRequest.addWatermark).toBeFalse();

    // Template parameters carrying legacy fields are ignored
    component.templateParams = {
      prompt: 'template hero',
      style: 'Vintage',
      lighting: 'Studio',
      colorAndTone: 'Muted',
      composition: 'Wide angle',
      negativePrompt: 'lowres',
    } as any;
    component['applyTemplateParameters']();
    expect(component.searchRequest.style).toBeNull();
    expect(component.searchRequest.lighting).toBeNull();
    expect(component.searchRequest.colorAndTone).toBeNull();
    expect(component.searchRequest.composition).toBeNull();
    expect(component.searchRequest.negativePrompt).toBe('');

    // Remix state carrying legacy fields is ignored
    component.applyRemixState({
      prompt: 'remixed hero',
      generationModel: NANO_BANANA_3_MODEL_ID,
      aspectRatio: '16:9',
      style: 'Sketch',
      lighting: 'Dramatic',
      colorAndTone: 'Cool',
      composition: 'Knolling',
      negativePrompt: 'artifacts',
      addWatermark: true,
    });
    expect(component.searchRequest.style).toBeNull();
    expect(component.searchRequest.lighting).toBeNull();
    expect(component.searchRequest.colorAndTone).toBeNull();
    expect(component.searchRequest.composition).toBeNull();
    expect(component.searchRequest.negativePrompt).toBe('');
    expect(component.searchRequest.addWatermark).toBeFalse();

    // Even if mutated directly in memory, searchTerm strips all 6 fields before submitting
    component.searchRequest.style = 'Modern';
    component.searchRequest.lighting = 'Natural';
    component.searchRequest.colorAndTone = 'Vibrant';
    component.searchRequest.composition = 'Wide angle';
    component.searchRequest.negativePrompt = 'extra fingers';
    component.searchRequest.addWatermark = true;
    mockSearchService.startImagenGeneration.and.returnValue(
      of({id: 601, status: JobStatus.PROCESSING, gcsUris: []} as MediaItem),
    );
    component.searchTerm();
    const submitted =
      mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
    expect(submitted.style).toBeNull();
    expect(submitted.lighting).toBeNull();
    expect(submitted.colorAndTone).toBeNull();
    expect(submitted.composition).toBeNull();
    expect(submitted.negativePrompt).toBe('');
    expect(submitted.addWatermark).toBeFalse();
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
    const nanoBananaPro = component.generationModels.find(
      m => m.value === 'gemini-3-pro-image',
    )!;
    component.selectModel(nanoBananaPro);
    component.onResolutionChanged('2K');
    component.searchRequest.prompt = 'a test';
    component.resetAllFilters();
    expect(component.searchRequest.prompt).toBe('');
    expect(component.searchRequest.generationModel).toBe(
      'gemini-nano-banana-3',
    );
    expect(component.searchRequest.resolution).toBe('1K');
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

  describe('Nano Banana 3 Studio integration', () => {
    const nb3 = MODEL_CONFIGS.find(m => m.value === NANO_BANANA_3_MODEL_ID)!;
    const nb2Lite = MODEL_CONFIGS.find(
      m => m.value === 'gemini-3.1-flash-lite-image',
    )!;
    const nbPro = MODEL_CONFIGS.find(m => m.value === 'gemini-3-pro-image')!;
    const legacyNb = MODEL_CONFIGS.find(
      m => m.value === 'gemini-2.5-flash-image',
    )!;

    it('renders standalone Google Search on non-NB3 models, grouped Grounding on NB3, and hides both on legacy Nano Banana', () => {
      const stripEl = () =>
        fixture.debugElement.query(
          By.css('[data-testid="home-control-options"]'),
        ).nativeElement as HTMLElement;

      // Default model (NB3) groups Google Search, Image Search, and URL Context into Grounding
      expect(stripEl().children.length).toBe(6);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="google-search-control"]'),
        ),
      ).toBeNull();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-grounding-control"]'),
        ),
      ).toBeTruthy();

      // Non-NB3 model (Nano Banana 2 Lite): 3 items in 1 clean row (Google Search, Brand Guidelines, Enhance Prompt)
      component.selectModel(nb2Lite);
      fixture.detectChanges();
      expect(stripEl().children.length).toBe(3);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="google-search-control"]'),
        ),
      ).toBeTruthy();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-grounding-control"]'),
        ),
      ).toBeNull();
      const text = stripEl().textContent || '';
      expect(text).not.toContain('Style');
      expect(text).not.toContain('Color & Tone');
      expect(text).not.toContain('Lighting');
      expect(text).not.toContain('Composition');
      expect(text).not.toContain('Negative Phrases');
      expect(text).not.toContain('Watermark');

      // Legacy Nano Banana (2.5): 2 items (Brand Guidelines, Enhance Prompt)
      component.selectModel(legacyNb);
      fixture.detectChanges();
      expect(stripEl().children.length).toBe(2);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="google-search-control"]'),
        ),
      ).toBeNull();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-grounding-control"]'),
        ),
      ).toBeNull();
    });

    it('exposes all 15 aspect ratios including auto on NB3 and filters unsupported ratios on legacy models', () => {
      component.selectModel(nb3);
      component.onModeChanged('Ingredients to Image');
      fixture.detectChanges();

      expect(component.visibleAspectRatioOptions.length).toBe(15);
      const nb3Ratios = component.visibleAspectRatioOptions.map(r => r.value);
      expect(nb3Ratios).toContain('auto');
      expect(nb3Ratios).toContain('1:4');
      expect(nb3Ratios).toContain('4:1');
      expect(nb3Ratios).toContain('1:8');
      expect(nb3Ratios).toContain('8:1');
      expect(
        component.aspectRatioOptions.every(r => r.disabled === false),
      ).toBeTrue();

      component.onAspectRatioChanged('8:1');
      expect(component.searchRequest.aspectRatio).toBe('8:1');

      // Switch to legacy Nano Banana Pro (does not support 1:4, 4:1, 1:8, 8:1)
      component.onModeChanged('Text to Image');
      component.onAspectRatioChanged('8:1');
      component.selectModel(nbPro);
      fixture.detectChanges();

      const proRatios = component.visibleAspectRatioOptions.map(r => r.value);
      expect(proRatios).not.toContain('1:4');
      expect(proRatios).not.toContain('4:1');
      expect(proRatios).not.toContain('1:8');
      expect(proRatios).not.toContain('8:1');
      expect(component.searchRequest.aspectRatio).toBe('1:1');

      // Attempting to select disabled ratio is ignored
      component.onAspectRatioChanged('8:1');
      expect(component.searchRequest.aspectRatio).toBe('1:1');
    });

    it('supports up to 14 reference images for NB3 and enforces lower limits on legacy models', () => {
      component.selectModel(nb3);
      component.referenceImages = Array.from({length: 13}, (_, i) => ({
        previewUrl: `https://example.com/${i}.png`,
        sourceAssetId: i + 1,
      }));
      mockMatDialog.open.and.returnValue({afterClosed: () => of(null)} as any);

      component.openImageSelector();
      expect(mockMatDialog.open).toHaveBeenCalled();
      const dialogConfig = mockMatDialog.open.calls.mostRecent().args[1] as any;
      expect(dialogConfig.data.maxSelection).toBe(1);

      // 14th image fills capacity; 15th is blocked
      component.referenceImages.push({
        previewUrl: 'https://example.com/13.png',
        sourceAssetId: 14,
      });
      mockMatDialog.open.calls.reset();
      component.openImageSelector();
      expect(mockMatDialog.open).not.toHaveBeenCalled();

      // Switching to legacy Nano Banana trims to max 2
      component.selectModel(legacyNb);
      expect(component.referenceImages.length).toBe(2);
    });

    it('clamps numberOfMedia to 1 when 8K is selected on NB3 and prevents >1 outputs while in 8K', () => {
      component.selectModel(nb3);
      component.selectNumberOfImages(4);
      expect(component.searchRequest.numberOfMedia).toBe(4);

      component.onResolutionChanged('8K');
      expect(component.searchRequest.resolution).toBe('8K');
      expect(component.searchRequest.numberOfMedia).toBe(1);
      expect(mockImageStateService.updateState).toHaveBeenCalledWith(
        jasmine.objectContaining({
          model: NANO_BANANA_3_MODEL_ID,
          resolution: '8K',
          numberOfMedia: 1,
        }),
      );

      component.selectNumberOfImages(3);
      expect(component.searchRequest.numberOfMedia).toBe(1);
    });

    it('renders single-row NB3 controls, gates Ultra-High Ref to attached reference images, updates Grounding count, enforces PNG on Transparent Background, and resets on switch back to Nano Banana 2 Lite', () => {
      const stripEl = () =>
        fixture.debugElement.query(
          By.css('[data-testid="home-control-options"]'),
        ).nativeElement as HTMLElement;

      // NB3-specific controls hidden on Nano Banana 2 Lite
      component.selectModel(nb2Lite);
      fixture.detectChanges();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-grounding-control"]'),
        ),
      ).toBeNull();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-output-format-control"]'),
        ),
      ).toBeNull();

      // Select NB3 with no reference images: 6 default items in 1 row (Ultra-High Ref hidden)
      component.selectModel(nb3);
      fixture.detectChanges();

      expect(stripEl().children.length).toBe(6);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-grounding-control"]'),
        ),
      ).toBeTruthy();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="brand-guidelines-control"]'),
        ),
      ).toBeTruthy();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="enhance-prompt-control"]'),
        ),
      ).toBeTruthy();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-output-format-control"]'),
        ),
      ).toBeTruthy();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-transparent-bg-control"]'),
        ),
      ).toBeTruthy();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-thinking-level-control"]'),
        ),
      ).toBeTruthy();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-ultra-high-ref-control"]'),
        ),
      ).toBeNull();

      // Toggling Grounding options updates active count & label (URL Context remains hidden & disabled)
      expect(component.activeGroundingCount).toBe(0);
      component.toggleGroundingOption('googleSearch');
      component.toggleGroundingOption('imageSearch');
      component.toggleGroundingOption('urlContext');
      fixture.detectChanges();
      expect(component.searchRequest.urlContext).toBeFalse();
      expect(component.activeGroundingCount).toBe(2);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-grounding-control"]'),
        ).nativeElement.textContent,
      ).toContain('Grounding (2)');

      // Attaching a reference image in Ingredients to Image reveals Ultra-High Ref as 7th item
      component.onModeChanged('Ingredients to Image');
      component.referenceImages = [
        {previewUrl: 'https://example.com/ref.png', sourceAssetId: 42},
      ];
      fixture.detectChanges();
      expect(stripEl().children.length).toBe(7);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-ultra-high-ref-control"]'),
        ),
      ).toBeTruthy();

      // Configure NB3 controls
      component.searchRequest.prompt = 'ceramic mug on marble table';
      component.searchRequest.ultraHighReferenceDetail = true;
      component.selectOutputFormat('JPEG');
      expect(component.searchRequest.outputFormat).toBe('JPEG');

      // Enabling Transparent Background forces PNG and disables output format button
      component.onTransparentBackgroundChange(true);
      fixture.detectChanges();
      expect(component.searchRequest.background).toBe('TRANSPARENT');
      expect(component.searchRequest.outputFormat).toBe('PNG');
      expect(component.selectedOutputFormatLabel).toBe('PNG');
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="output-format-forced-hint"]'),
        ),
      ).toBeTruthy();
      const formatBtn = fixture.debugElement.query(
        By.css('button[aria-label="Select Output Format"]'),
      ).nativeElement as HTMLButtonElement;
      expect(formatBtn.disabled).toBeTrue();

      // Selecting JPEG while transparent stays forced to PNG
      component.selectOutputFormat('JPEG');
      expect(component.searchRequest.outputFormat).toBe('PNG');

      // Select Thinking Level & 8K
      component.selectThinkingLevel('HIGH');
      expect(component.searchRequest.thinkingLevel).toBe('HIGH');
      component.onResolutionChanged('8K');
      component.saveState();

      expect(mockImageStateService.updateState).toHaveBeenCalledWith(
        jasmine.objectContaining({
          model: NANO_BANANA_3_MODEL_ID,
          resolution: '8K',
          googleSearch: true,
          imageSearch: true,
          urlContext: false,
          background: 'TRANSPARENT',
          outputFormat: 'PNG',
          thinkingLevel: 'HIGH',
          ultraHighReferenceDetail: true,
        }),
      );

      // Submit NB3 request with reference image: ultraHighReferenceDetail is forwarded
      mockSearchService.startImagenGeneration.and.returnValue(
        of({id: 500, status: JobStatus.PROCESSING, gcsUris: []} as MediaItem),
      );
      component.searchTerm();
      const nb3Payload =
        mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
      expect(nb3Payload.generationModel).toBe(NANO_BANANA_3_MODEL_ID);
      expect(nb3Payload.resolution).toBe('8K');
      expect(nb3Payload.numberOfMedia).toBe(1);
      expect(nb3Payload.googleSearch).toBeTrue();
      expect(nb3Payload.imageSearch).toBeTrue();
      expect(nb3Payload.urlContext).toBeFalse();
      expect(nb3Payload.background).toBe('TRANSPARENT');
      expect(nb3Payload.outputFormat).toBe('PNG');
      expect(nb3Payload.thinkingLevel).toBe('HIGH');
      expect(nb3Payload.ultraHighReferenceDetail).toBeTrue();
      expect('externalUrl' in nb3Payload).toBeFalse();

      // Removing the last reference image resets & hides Ultra-High Ref so it cannot leak to Text-to-Image
      component.clearImage(0, new MouseEvent('click'));
      fixture.detectChanges();
      expect(component.searchRequest.ultraHighReferenceDetail).toBeFalse();
      expect(stripEl().children.length).toBe(6);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-ultra-high-ref-control"]'),
        ),
      ).toBeNull();

      // Even if mutated back on without references, Text-to-Image submit forces false
      component.searchRequest.ultraHighReferenceDetail = true;
      component.onModeChanged('Text to Image');
      expect(component.searchRequest.ultraHighReferenceDetail).toBeFalse();
      component.searchRequest.ultraHighReferenceDetail = true;
      component.searchTerm();
      const t2iPayload =
        mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
      expect(t2iPayload.ultraHighReferenceDetail).toBeFalse();

      // Switch back to Nano Banana 2 Lite: clamps 8K -> 1K, hides NB3 controls, strips NB3 params
      component.selectModel(nb2Lite);
      fixture.detectChanges();

      expect(component.searchRequest.resolution).toBe('1K');
      expect(component.searchRequest.imageSearch).toBeFalse();
      expect(component.searchRequest.urlContext).toBeFalse();
      expect(component.searchRequest.background).toBe('AUTO');
      expect(component.searchRequest.outputFormat).toBe('AUTO');
      expect(component.searchRequest.thinkingLevel).toBeNull();
      expect(component.searchRequest.ultraHighReferenceDetail).toBeFalse();
      expect(stripEl().children.length).toBe(3);
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-grounding-control"]'),
        ),
      ).toBeNull();
      expect(
        fixture.debugElement.query(
          By.css('[data-testid="nb3-output-format-control"]'),
        ),
      ).toBeNull();

      component.searchTerm();
      const litePayload =
        mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
      expect(litePayload.generationModel).toBe('gemini-3.1-flash-lite-image');
      expect(litePayload.resolution).toBe('1K');
      expect('imageSearch' in litePayload).toBeFalse();
      expect('urlContext' in litePayload).toBeFalse();
      expect('background' in litePayload).toBeFalse();
      expect('outputFormat' in litePayload).toBeFalse();
      expect('thinkingLevel' in litePayload).toBeFalse();
      expect('ultraHighReferenceDetail' in litePayload).toBeFalse();
    });

    it('gates externalUrl away from NB3 in UI dialog, request payload, and remix handling', () => {
      component.externalUrl = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ';
      component.selectModel(nb3);
      expect(component.externalUrl).toBeNull();

      // Opening YouTube URL input is blocked on NB3
      mockMatDialog.open.calls.reset();
      component.openVideoUrlInputForReference();
      expect(mockMatDialog.open).not.toHaveBeenCalled();

      // Remixing mixed-case/padded NB3 ID ('  GEMINI-NANO-BANANA-3  ') normalizes to NB3 and drops externalUrl
      component.applyRemixState({
        prompt: 'remixed scene',
        generationModel: '  GEMINI-NANO-BANANA-3  ',
        aspectRatio: '16:9',
        externalUrl: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
      });
      expect(component.searchRequest.generationModel).toBe(
        NANO_BANANA_3_MODEL_ID,
      );
      expect(component.externalUrl).toBeNull();

      // Even if set manually, searchTerm omits externalUrl for NB3
      component.externalUrl = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ';
      mockSearchService.startImagenGeneration.and.returnValue(
        of({id: 501, status: JobStatus.PROCESSING, gcsUris: []} as MediaItem),
      );
      component.searchTerm();
      const payload =
        mockSearchService.startImagenGeneration.calls.mostRecent().args[0];
      expect('externalUrl' in payload).toBeFalse();
    });

    it('renders all N aggregated batchItems results from activeImageJob$ and maps per-item actions cleanly', () => {
      const batchJob: MediaItem = {
        id: 101,
        status: JobStatus.COMPLETED,
        model: NANO_BANANA_3_MODEL_ID,
        mimeType: 'image/png',
        originalPrompt: 'three studio renders',
        presignedUrls: [
          'https://cdn.example.com/1.png',
          'https://cdn.example.com/2.png',
          'https://cdn.example.com/3.png',
        ],
        gcsUris: [
          'gs://bucket/1.png',
          'gs://bucket/2.png',
          'gs://bucket/3.png',
        ],
        batchId: 'batch-1',
        batchItems: [
          {
            id: 101,
            status: JobStatus.COMPLETED,
            presignedUrls: ['https://cdn.example.com/1.png'],
            gcsUris: ['gs://bucket/1.png'],
          },
          {
            id: 102,
            status: JobStatus.COMPLETED,
            presignedUrls: ['https://cdn.example.com/2.png'],
            gcsUris: ['gs://bucket/2.png'],
          },
          {
            id: 103,
            status: JobStatus.COMPLETED,
            presignedUrls: ['https://cdn.example.com/3.png'],
            gcsUris: ['gs://bucket/3.png'],
          },
        ],
      };

      activeImageJobSubject.next(batchJob);
      fixture.detectChanges();

      expect(component.isImageGenerating).toBeFalse();
      expect(component.imagenDocuments?.presignedUrls?.length).toBe(3);
      expect(component.imagenDocuments?.gcsUris?.length).toBe(3);

      const lightboxEl = fixture.debugElement.query(
        By.css('app-media-lightbox'),
      );
      expect(lightboxEl).toBeTruthy();
      expect(lightboxEl.properties['mediaItem'].presignedUrls).toEqual(
        batchJob.presignedUrls,
      );

      // Actions on index 1 and 2 resolve to their respective child media items
      component.editResultImage(1);
      expect(component.parentMediaItemId).toBe(102);
      expect(component.referenceImages[0].sourceMediaItem).toEqual({
        mediaItemId: 102,
        mediaIndex: 0,
        role: 'input',
      });

      component.generateVideoWithImage({role: 'start', index: 2});
      const navArgs = mockRouter.navigate.calls.mostRecent().args;
      expect(navArgs[1]?.state?.['remixState'].sourceMediaItems[0]).toEqual({
        mediaItemId: 103,
        mediaIndex: 0,
        role: 'start_frame',
      });
    });

    it('displays completed batch results and stops loading on STOPPED/FAILED', () => {
      const partialBatchJob: MediaItem = {
        id: 201,
        status: JobStatus.COMPLETED,
        model: NANO_BANANA_3_MODEL_ID,
        mimeType: 'image/png',
        presignedUrls: [
          'https://cdn.example.com/a.png',
          'https://cdn.example.com/b.png',
        ],
        gcsUris: ['gs://bucket/a.png', 'gs://bucket/b.png'],
        errorMessage: 'Safety policy filter triggered',
        batchId: 'batch-2',
        batchItems: [
          {
            id: 201,
            status: JobStatus.COMPLETED,
            presignedUrls: ['https://cdn.example.com/a.png'],
            gcsUris: ['gs://bucket/a.png'],
          },
          {
            id: 202,
            status: JobStatus.COMPLETED,
            presignedUrls: ['https://cdn.example.com/b.png'],
            gcsUris: ['gs://bucket/b.png'],
          },
          {
            id: 203,
            status: JobStatus.FAILED,
            presignedUrls: [],
            gcsUris: [],
            errorMessage: 'Safety policy filter triggered',
          },
        ],
      };

      activeImageJobSubject.next(partialBatchJob);
      fixture.detectChanges();

      expect(component.isImageGenerating).toBeFalse();
      expect(component.imagenDocuments?.presignedUrls?.length).toBe(2);

      // STOPPED batch terminates loading cleanly (no hang)
      activeImageJobSubject.next({
        id: 301,
        status: JobStatus.PROCESSING,
        gcsUris: [],
        presignedUrls: [],
      });
      expect(component.isImageGenerating).toBeTrue();

      activeImageJobSubject.next({
        id: 301,
        status: JobStatus.STOPPED,
        gcsUris: [],
        presignedUrls: [],
      });
      fixture.detectChanges();
      expect(component.isImageGenerating).toBeFalse();

      // Total failure stops loading cleanly without rendering an overlapping top banner
      activeImageJobSubject.next({
        id: 302,
        status: JobStatus.FAILED,
        gcsUris: [],
        presignedUrls: [],
        errorMessage: 'Backend quota exceeded',
      });
      fixture.detectChanges();
      expect(component.isImageGenerating).toBeFalse();
      expect(component.showDefaultDocuments).toBeTrue();
    });

    it('exposes valid thinkingLevelOptions and sanitizes unknown thinkingLevel values to null', () => {
      expect(component.thinkingLevelOptions.map(o => o.value)).toEqual([
        null,
        'MINIMAL',
        'LOW',
        'MEDIUM',
        'HIGH',
      ]);

      (component as any).applyRemixState({
        prompt: 'Studio remix',
        generationModel: 'gemini-nano-banana-3',
        thinkingLevel: 'UNKNOWN',
      });
      expect(component.searchRequest.thinkingLevel).toBeNull();

      component.selectThinkingLevel('HIGH');
      expect(component.searchRequest.thinkingLevel).toBe('HIGH');
    });

    it('preserves ultraHighReferenceDetail on NB3 remix only when reference images are attached', () => {
      component.applyRemixState({
        prompt: 't2i remix',
        generationModel: NANO_BANANA_3_MODEL_ID,
        aspectRatio: '1:1',
        ultraHighReferenceDetail: true,
      });
      expect(component.referenceImages.length).toBe(0);
      expect(component.searchRequest.ultraHighReferenceDetail).toBeFalse();

      component.applyRemixState({
        prompt: 'i2i remix',
        generationModel: NANO_BANANA_3_MODEL_ID,
        aspectRatio: '16:9',
        ultraHighReferenceDetail: true,
        sourceAssetIds: [77],
        previewUrls: ['https://example.com/ref77.png'],
      });
      expect(component.referenceImages.length).toBe(1);
      expect(component.currentMode).toBe('Ingredients to Image');
      expect(component.searchRequest.ultraHighReferenceDetail).toBeTrue();
    });

    it('renders Grounding menu checkboxes in overlay with aria-checked, !text-blue-400 tint, dynamic aria-label, and stays open while toggling', () => {
      const overlayContainer = TestBed.inject(OverlayContainer);
      component.selectModel(nb3);
      fixture.detectChanges();

      const triggerEl = fixture.debugElement.query(
        By.css('[data-testid="nb3-grounding-control"] button[mat-fab]'),
      );
      expect(triggerEl.nativeElement.getAttribute('aria-label')).toBe(
        'Configure Grounding',
      );
      const menuTrigger = triggerEl.injector.get(MatMenuTrigger);
      menuTrigger.openMenu();
      fixture.detectChanges();

      const overlayEl = overlayContainer.getContainerElement();
      const googleBtn = overlayEl.querySelector(
        '[data-testid="nb3-grounding-google-search"]',
      ) as HTMLButtonElement;
      const imageBtn = overlayEl.querySelector(
        '[data-testid="nb3-grounding-image-search"]',
      ) as HTMLButtonElement;
      const urlContextBtn = overlayEl.querySelector(
        '[data-testid="nb3-grounding-url-context"]',
      );
      expect(googleBtn).toBeTruthy();
      expect(urlContextBtn).toBeNull();
      expect(googleBtn.getAttribute('aria-checked')).toBe('false');

      googleBtn.click();
      fixture.detectChanges();
      expect(component.searchRequest.googleSearch).toBeTrue();
      expect(googleBtn.getAttribute('aria-checked')).toBe('true');
      expect(menuTrigger.menuOpen).toBeTrue();
      expect(googleBtn.innerHTML).toContain('!text-blue-400');

      imageBtn.click();
      fixture.detectChanges();
      expect(component.activeGroundingCount).toBe(2);
      expect(triggerEl.nativeElement.getAttribute('aria-label')).toBe(
        'Configure Grounding (2 active)',
      );

      menuTrigger.closeMenu();
      fixture.detectChanges();
    });

    it('orders NB3 icon pickers left and slide toggles right, keeps toolbar labels single-line, and offsets dropdown menus below captions', () => {
      const overlayContainer = TestBed.inject(OverlayContainer);
      const getControlOrder = () =>
        Array.from(
          (
            fixture.debugElement.query(
              By.css('[data-testid="home-control-options"]'),
            ).nativeElement as HTMLElement
          ).children,
        ).map(el => el.getAttribute('data-testid'));

      // Non-NB3 default order preserved and non-NB3 Google Search control uses single-line layout
      component.selectModel(nb2Lite);
      fixture.detectChanges();
      expect(getControlOrder()).toEqual([
        'google-search-control',
        'brand-guidelines-control',
        'enhance-prompt-control',
      ]);
      const googleSearchControl = fixture.debugElement.query(
        By.css('[data-testid="google-search-control"]'),
      ).nativeElement as HTMLElement;
      expect(googleSearchControl.classList.contains('w-28')).toBeFalse();
      expect(googleSearchControl.classList.contains('xl:w-32')).toBeFalse();
      expect(googleSearchControl.classList.contains('min-w-28')).toBeTrue();
      expect(googleSearchControl.classList.contains('xl:min-w-32')).toBeTrue();
      expect(
        googleSearchControl
          .querySelector('[data-testid="control-option-label"]')
          ?.classList.contains('whitespace-nowrap'),
      ).toBeTrue();

      // NB3 without reference images: icon pickers left -> slide toggles right
      component.selectModel(nb3);
      fixture.detectChanges();
      expect(getControlOrder()).toEqual([
        'nb3-grounding-control',
        'nb3-thinking-level-control',
        'nb3-output-format-control',
        'nb3-transparent-bg-control',
        'brand-guidelines-control',
        'enhance-prompt-control',
      ]);

      // NB3 with reference image: Ultra-High Ref appends at end of slide toggles
      component.onModeChanged('Ingredients to Image');
      component.referenceImages = [
        {previewUrl: 'https://example.com/ref.png', sourceAssetId: 77},
      ];
      fixture.detectChanges();
      expect(getControlOrder()).toEqual([
        'nb3-grounding-control',
        'nb3-thinking-level-control',
        'nb3-output-format-control',
        'nb3-transparent-bg-control',
        'brand-guidelines-control',
        'enhance-prompt-control',
        'nb3-ultra-high-ref-control',
      ]);

      // Every toolbar control avoids fixed w-28/xl:w-32 truncation and keeps captions single-line
      const stripEl = fixture.debugElement.query(
        By.css('[data-testid="home-control-options"]'),
      ).nativeElement as HTMLElement;
      const controls = Array.from(stripEl.children) as HTMLElement[];
      expect(controls.length).toBe(7);
      for (const control of controls) {
        expect(control.classList.contains('w-28')).toBeFalse();
        expect(control.classList.contains('xl:w-32')).toBeFalse();
        expect(control.classList.contains('min-w-28')).toBeTrue();
        expect(control.classList.contains('xl:min-w-32')).toBeTrue();
        const label = control.querySelector(
          '[data-testid="control-option-label"]',
        ) as HTMLElement | null;
        expect(label).toBeTruthy();
        expect(label!.classList.contains('whitespace-nowrap')).toBeTrue();
      }
      const brandLabel = fixture.debugElement.query(
        By.css(
          '[data-testid="brand-guidelines-control"] [data-testid="control-option-label"]',
        ),
      ).nativeElement as HTMLElement;
      expect(brandLabel.textContent?.trim()).toBe('Brand Guidelines');
      expect(getComputedStyle(brandLabel).whiteSpace).toBe('nowrap');

      // All three icon menu panels apply the caption-clearing offset class and margin
      const menuControlIds = [
        'nb3-grounding-control',
        'nb3-thinking-level-control',
        'nb3-output-format-control',
      ];
      for (const testId of menuControlIds) {
        const triggerEl = fixture.debugElement.query(
          By.css(`[data-testid="${testId}"] button[mat-fab]`),
        );
        const menuTrigger = triggerEl.injector.get(MatMenuTrigger);
        menuTrigger.openMenu();
        fixture.detectChanges();

        const panel = overlayContainer
          .getContainerElement()
          .querySelector('.mat-mdc-menu-panel') as HTMLElement | null;
        expect(panel).toBeTruthy();
        expect(panel!.classList.contains('home-toolbar-menu')).toBeTrue();
        expect(panel!.classList.contains('mat-menu-below')).toBeTrue();
        expect(
          parseFloat(getComputedStyle(panel!).marginTop),
        ).toBeGreaterThanOrEqual(32);

        menuTrigger.closeMenu();
        fixture.detectChanges();
      }
    });
  });

  describe('Home Brand Color Swatches lazy loading & caching', () => {
    it('enables showColorPicker on app-flow-prompt-box and makes zero BrandGuideline fetches on cold init', () => {
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).not.toHaveBeenCalled();

      const promptBoxEl = fixture.debugElement.query(
        By.css('app-flow-prompt-box'),
      );
      expect(promptBoxEl).toBeTruthy();
      expect(promptBoxEl.properties['showColorPicker']).toBeTrue();
    });

    it('lazily fetches via BrandGuidelineService cache, retries uncached transient errors, and re-keys on workspace switch', () => {
      const serviceCache = new Map<number, BrandGuidelineModel | null>();
      let ws3Attempts = 0;
      mockBrandGuidelineService.hasCachedWorkspaceGuideline.and.callFake(
        (wsId: number) => serviceCache.has(wsId),
      );
      mockBrandGuidelineService.getCachedWorkspaceGuideline.and.callFake(
        (wsId: number) => serviceCache.get(wsId),
      );
      mockBrandGuidelineService.getBrandGuidelineForWorkspace.and.callFake(
        (wsId: number) => {
          if (wsId === 1) {
            const g: BrandGuidelineModel = {
              id: 10,
              name: 'WS 1 Brand',
              workspaceId: 1,
              sourcePdfGcsUris: [],
              colorPalette: ['#1A73E8', '#34A853'],
              status: JobStatus.COMPLETED,
            };
            serviceCache.set(1, g);
            return of(g);
          }
          if (wsId === 2) {
            // Simulated 404 cached as null by BrandGuidelineService
            serviceCache.set(2, null);
            return of(null);
          }
          // Simulated transient 500 on first attempt (not cached), succeeding on retry
          ws3Attempts++;
          if (ws3Attempts === 1) {
            return of(null);
          }
          const recovered: BrandGuidelineModel = {
            id: 30,
            name: 'WS 3 Recovered',
            workspaceId: 3,
            sourcePdfGcsUris: [],
            colorPalette: ['#EA4335'],
            status: JobStatus.COMPLETED,
          };
          serviceCache.set(3, recovered);
          return of(recovered);
        },
      );

      // Opening popover in workspace 1 fetches once and caches palette
      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(1);
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledWith(1);
      expect(component.brandColors).toEqual(['#1A73E8', '#34A853']);
      expect(component.isLoadingBrandColors).toBeFalse();

      // Re-opening in workspace 1 uses BrandGuidelineService cache (zero repeat calls)
      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(1);

      // Switching to workspace 2 clears displayed palette without eager fetch
      activeWorkspaceIdSubject.next(2);
      expect(component.brandColors).toEqual([]);
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(1);

      // Opening popover in workspace 2 fetches once and caches 404 null result
      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(2);
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledWith(2);
      expect(component.brandColors).toEqual([]);

      // Re-opening in workspace 2 hits cached null (zero repeat calls)
      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(2);

      // Switching back to workspace 1 restores cached palette immediately
      activeWorkspaceIdSubject.next(1);
      expect(component.brandColors).toEqual(['#1A73E8', '#34A853']);

      // Transient uncached null (500) on workspace 3 is NOT poison-cached and recovers on retry
      activeWorkspaceIdSubject.next(3);
      component.onColorPickerOpened();
      expect(component.brandColors).toEqual([]);
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(3);

      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(4);
      expect(component.brandColors).toEqual(['#EA4335']);

      // Cache invalidation clears cached entries so next open re-fetches
      serviceCache.clear();
      brandCacheClearedSubject.next();
      expect(component.brandColors).toEqual([]);
      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(5);
    });

    it('cancels an in-flight brand guideline fetch when switching workspaces or when cacheCleared$ fires', () => {
      const pendingWs1$ = new Subject<BrandGuidelineModel | null>();
      mockBrandGuidelineService.hasCachedWorkspaceGuideline.and.returnValue(
        false,
      );
      mockBrandGuidelineService.getBrandGuidelineForWorkspace.and.returnValue(
        pendingWs1$.asObservable(),
      );

      component.onColorPickerOpened();
      expect(component.isLoadingBrandColors).toBeTrue();

      // Switch to workspace 2 before workspace 1 resolves
      activeWorkspaceIdSubject.next(2);
      expect(component.isLoadingBrandColors).toBeFalse();

      // Late emission from workspace 1 must not pollute workspace 2
      pendingWs1$.next({
        id: 1,
        name: 'Late WS 1',
        workspaceId: 1,
        sourcePdfGcsUris: [],
        colorPalette: ['#FF0000'],
        status: JobStatus.COMPLETED,
      });
      pendingWs1$.complete();
      expect(component.brandColors).toEqual([]);

      // cacheCleared$ firing while a fetch is in flight cancels it and resets loading state
      const pendingWs2$ = new Subject<BrandGuidelineModel | null>();
      mockBrandGuidelineService.getBrandGuidelineForWorkspace.and.returnValue(
        pendingWs2$.asObservable(),
      );
      component.onColorPickerOpened();
      expect(component.isLoadingBrandColors).toBeTrue();

      brandCacheClearedSubject.next();
      expect(component.isLoadingBrandColors).toBeFalse();
      expect(component.brandColors).toEqual([]);

      pendingWs2$.next({
        id: 2,
        name: 'Stale Deleted Brand',
        workspaceId: 2,
        sourcePdfGcsUris: [],
        colorPalette: ['#00FF00'],
        status: JobStatus.COMPLETED,
      });
      pendingWs2$.complete();
      expect(component.brandColors).toEqual([]);
    });

    it('skips brand guideline HTTP requests completely when a personal workspace is active', () => {
      mockWorkspaceStateService.isPersonalWorkspaceActive.and.returnValue(true);
      activeWorkspaceIdSubject.next(2);
      component.brandColors = ['#1A73E8'];
      component.isLoadingBrandColors = true;

      component.onColorPickerOpened();

      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).not.toHaveBeenCalled();
      expect(component.brandColors).toEqual([]);
      expect(component.isLoadingBrandColors).toBeFalse();
    });
  });
});
