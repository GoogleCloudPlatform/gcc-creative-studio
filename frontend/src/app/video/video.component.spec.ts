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

import {
  ComponentFixture,
  fakeAsync,
  TestBed,
  tick,
} from '@angular/core/testing';
import {ReactiveFormsModule, FormsModule} from '@angular/forms';
import {MatDialogModule} from '@angular/material/dialog';
import {MatSnackBarModule} from '@angular/material/snack-bar';
import {MatMenuModule} from '@angular/material/menu';
import {MatButtonModule} from '@angular/material/button';
import {MatIconModule} from '@angular/material/icon';
import {MatTooltipModule} from '@angular/material/tooltip';
import {MatSelectModule} from '@angular/material/select';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatInputModule} from '@angular/material/input';
import {MatChipsModule} from '@angular/material/chips';
import {MatButtonToggleModule} from '@angular/material/button-toggle';
import {MatSlideToggleModule} from '@angular/material/slide-toggle';
import {MatSliderModule} from '@angular/material/slider';
import {MatRadioModule} from '@angular/material/radio';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {provideHttpClient} from '@angular/common/http';
import {provideHttpClientTesting} from '@angular/common/http/testing';
import {provideRouter} from '@angular/router';
import {CUSTOM_ELEMENTS_SCHEMA} from '@angular/core';
import {By} from '@angular/platform-browser';
import {BehaviorSubject, of, Subject} from 'rxjs';

import {VideoComponent} from './video.component';
import {useTestBedAppInjector} from '../testing/app-injector.testing';
import {NotificationService} from '../common/services/notification.service';
import {SearchService} from '../services/search/search.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {BrandGuidelineService} from '../common/services/brand-guideline/brand-guideline.service';
import {BrandGuidelineModel} from '../common/models/brand-guideline.model';
import {JobStatus} from '../common/models/media-item.model';
import {VideoStateService} from '../services/video-state.service';
import {GalleryService} from '../gallery/gallery.service';
import {
  SourceAssetResponseDto,
  SourceAssetService,
} from '../common/services/source-asset.service';

describe('VideoComponent', () => {
  let component: VideoComponent;
  let fixture: ComponentFixture<VideoComponent>;
  let activeWorkspaceIdSubject: BehaviorSubject<number | null>;
  let brandCacheClearedSubject: Subject<void>;
  let mockWorkspaceStateService: jasmine.SpyObj<WorkspaceStateService>;
  let mockBrandGuidelineService: jasmine.SpyObj<BrandGuidelineService>;
  let mockVideoState: Record<string, any>;

  beforeEach(async () => {
    activeWorkspaceIdSubject = new BehaviorSubject<number | null>(1);
    brandCacheClearedSubject = new Subject<void>();
    mockVideoState = {
      prompt: '',
      aspectRatio: '16:9',
      resolution: '1K',
      model: 'gemini-omni-1.2-flash',
      style: null,
      colorAndTone: null,
      lighting: null,
      numberOfMedia: 1,
      durationSeconds: 8,
      composition: null,
      generateAudio: true,
      negativePrompt: '',
      useBrandGuidelines: false,
      enhancePrompt: false,
      mode: 'Text to Video',
      referenceImages: [],
      referenceImagesType: 'ASSET',
      referenceVideos: [],
    };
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
    mockBrandGuidelineService.hasCachedWorkspaceGuideline.and.returnValue(
      false,
    );
    mockBrandGuidelineService.getCachedWorkspaceGuideline.and.returnValue(
      undefined,
    );
    mockBrandGuidelineService.getBrandGuidelineForWorkspace.and.returnValue(
      of(null),
    );

    await TestBed.configureTestingModule({
      declarations: [VideoComponent],
      imports: [
        ReactiveFormsModule,
        FormsModule,
        MatDialogModule,
        MatSnackBarModule,
        MatMenuModule,
        MatButtonModule,
        MatIconModule,
        MatTooltipModule,
        MatSelectModule,
        MatFormFieldModule,
        MatInputModule,
        MatChipsModule,
        MatButtonToggleModule,
        MatSlideToggleModule,
        MatSliderModule,
        MatRadioModule,
        MatProgressSpinnerModule,
        NoopAnimationsModule,
      ],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SearchService,
          useValue: {
            activeVideoJob$: of(null),
            videoPrompt: '',
            clearActiveVideoJob: jasmine.createSpy('clearActiveVideoJob'),
            startVeoGeneration: jasmine
              .createSpy('startVeoGeneration')
              .and.returnValue(of({})),
            concatenateVideos: jasmine
              .createSpy('concatenateVideos')
              .and.returnValue(of({})),
          },
        },
        {
          provide: WorkspaceStateService,
          useValue: mockWorkspaceStateService,
        },
        {
          provide: BrandGuidelineService,
          useValue: mockBrandGuidelineService,
        },
        {
          provide: VideoStateService,
          useValue: {
            getState: () => ({...mockVideoState}),
            updateState: jasmine
              .createSpy('updateState')
              .and.callFake((partial: Record<string, any>) => {
                mockVideoState = {...mockVideoState, ...partial};
              }),
            resetState: jasmine.createSpy('resetState'),
          },
        },
        {
          provide: GalleryService,
          useValue: {
            mapUnifiedItem: (item: any) => item,
          },
        },
      ],
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
    }).compileComponents();

    useTestBedAppInjector();
    fixture = TestBed.createComponent(VideoComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should trim excess referenceImages and clear referenceVideos when switching to models with lower limits', () => {
    component.referenceImages = Array.from({length: 8}, (_, i) => ({
      sourceAssetId: i + 1,
      previewUrl: `http://example.com/${i}.png`,
    }));
    component.referenceVideos = [
      {id: 10, type: 'source_asset', previewUrl: 'http://example.com/a.mp4'},
      {id: 11, type: 'media_item', previewUrl: 'http://example.com/b.mp4'},
    ];

    // Omni 1.2 -> Omni 1.1 trims images from 8 to 5 and keeps 2 reference videos
    component.selectModel({
      value: 'gemini-omni-1.1-flash-preview',
      viewValue: 'Gemini Omni 1.1 Flash',
    });
    expect(component.referenceImages.length).toBe(5);
    expect(component.referenceVideos.length).toBe(2);

    // Omni 1.1 -> Veo 3.1 trims images from 5 to 3 and clears all reference videos
    component.selectModel({
      value: 'veo-3.1-generate-001',
      viewValue: 'Veo 3.1',
    });
    expect(component.referenceImages.length).toBe(3);
    expect(component.referenceVideos).toEqual([]);
  });

  it('should preserve Omni 1.1 and Omni 1.2 in handleExtendWithAi and clear parentMediaItemId', () => {
    component.parentMediaItemId = 999;

    component.handleExtendWithAi({
      mediaItem: {
        id: 42,
        model: 'gemini-omni-1.1-flash-preview',
        presignedThumbnailUrls: ['http://example.com/thumb.png'],
      } as any,
      selectedIndex: 0,
    });

    expect(component.currentMode).toBe('Extend Video');
    expect(component.selectedMode()).toBe('Extend Video');
    expect(component.isExtensionMode).toBeTrue();
    expect(component.parentMediaItemId).toBeNull();
    expect(component.searchRequest.generationModel).toBe(
      'gemini-omni-1.1-flash-preview',
    );
  });

  it('should send parentMediaItemId only for sole parent clip, clear it on removal, and omit referenceVideos in Text to Video', () => {
    const searchService = TestBed.inject(SearchService) as any;
    component.searchRequest.prompt = 'A hero running';
    component.referenceVideos = [
      {
        id: 77,
        type: 'media_item',
        previewUrl: 'http://example.com/parent.png',
        index: 0,
      },
    ];
    component.parentMediaItemId = 77;
    component.currentMode = 'Ingredients to Video';

    // Sole parent clip -> sends parentMediaItemId: 77
    component.searchTerm();
    const soleParentPayload =
      searchService.startVeoGeneration.calls.mostRecent().args[0];
    expect(soleParentPayload.parentMediaItemId).toBe(77);

    // Adding an extra reference clip -> omits parentMediaItemId so Turn 1 R2V runs
    component.referenceVideos = [
      {
        id: 77,
        type: 'media_item',
        previewUrl: 'http://example.com/parent.png',
        index: 0,
      },
      {
        id: 5,
        type: 'source_asset',
        previewUrl: 'http://example.com/v1.mp4',
        index: 0,
      },
    ];
    component.searchTerm();
    const multiVideoPayload =
      searchService.startVeoGeneration.calls.mostRecent().args[0];
    expect(multiVideoPayload.referenceVideos).toEqual([
      {id: 77, type: 'media_item', index: 0},
      {id: 5, type: 'source_asset', index: 0},
    ]);
    expect(multiVideoPayload.parentMediaItemId).toBeUndefined();

    // Removing the parent clip via onClearReferenceVideo clears parentMediaItemId
    component.onClearReferenceVideo({
      index: 0,
      event: new Event('click'),
    });
    expect(component.parentMediaItemId).toBeNull();
    expect(component.referenceVideos.length).toBe(1);

    // Switch to Text to Video -> omits referenceVideos
    component.onModeChanged('Text to Video');
    component.searchTerm();
    const textPayload =
      searchService.startVeoGeneration.calls.mostRecent().args[0];
    expect(textPayload.referenceVideos).toBeUndefined();
    expect(textPayload.parentMediaItemId).toBeUndefined();
  });

  it('should require a source video in Extend Video mode and a non-whitespace prompt otherwise', () => {
    const searchService = TestBed.inject(SearchService) as any;
    const notificationService = TestBed.inject(NotificationService);
    const showSpy = spyOn(notificationService, 'show');
    searchService.startVeoGeneration.calls.reset();

    component.onModeChanged('Extend Video');
    component.startImageAssetId = null;
    component.sourceMediaItems = [null, null];

    component.searchTerm();
    expect(searchService.startVeoGeneration).not.toHaveBeenCalled();
    expect(showSpy).toHaveBeenCalledWith(
      'Please select a video to extend.',
      'info',
      undefined,
      'info',
      5000,
    );

    // Whitespace-only prompt in Text to Video is also blocked
    showSpy.calls.reset();
    component.onModeChanged('Text to Video');
    component.searchRequest.prompt = '   ';
    component.searchTerm();
    expect(searchService.startVeoGeneration).not.toHaveBeenCalled();
    expect(showSpy).toHaveBeenCalledWith(
      'Please enter a prompt to generate a video.',
      'info',
      undefined,
      'info',
      5000,
    );
  });

  it('should skip in-flight dropped reference videos with a single notice if user switches to Veo mid-upload', () => {
    const sourceAssetService = TestBed.inject(SourceAssetService);
    const notificationService = TestBed.inject(NotificationService);
    const showSpy = spyOn(notificationService, 'show');

    const upload1$ = new Subject<SourceAssetResponseDto>();
    const upload2$ = new Subject<SourceAssetResponseDto>();
    let callIdx = 0;
    spyOn(sourceAssetService, 'uploadAsset').and.callFake(() => {
      callIdx += 1;
      return (callIdx === 1 ? upload1$ : upload2$).asObservable();
    });

    const f1 = new File(['v1'], 'clip1.mp4', {type: 'video/mp4'});
    const f2 = new File(['v2'], 'clip2.mp4', {type: 'video/mp4'});
    const dropEvent = {
      preventDefault: jasmine.createSpy('preventDefault'),
      dataTransfer: {files: [f1, f2]},
    } as unknown as DragEvent;

    component.onReferenceVideoDrop(dropEvent);
    expect(sourceAssetService.uploadAsset).toHaveBeenCalledTimes(2);

    // User switches to Veo 3.1 and sets a start frame while uploads are still in flight
    component.selectModel({
      value: 'veo-3.1-generate-001',
      viewValue: 'Veo 3.1',
    });
    component.startImageAssetId = 321;
    component.image1Preview = 'https://example.com/frame.png';
    showSpy.calls.reset();

    upload1$.next({id: 801, presignedUrl: 'https://example.com/1.mp4'} as any);
    upload1$.complete();
    upload2$.next({id: 802, presignedUrl: 'https://example.com/2.mp4'} as any);
    upload2$.complete();

    expect(component.searchRequest.generationModel).toBe(
      'veo-3.1-generate-001',
    );
    expect(component.referenceVideos).toEqual([]);
    expect(component.startImageAssetId).toBe(321);
    expect(component.image1Preview).toBe('https://example.com/frame.png');
    expect(showSpy).toHaveBeenCalledTimes(1);
  });

  it('should send personal workspaceId and shared contextWorkspaceId on searchTerm', () => {
    const searchService = TestBed.inject(SearchService) as any;
    const workspaceStateService = TestBed.inject(WorkspaceStateService) as any;
    workspaceStateService.getReferencedGenerationWorkspaceParams = () => ({
      workspaceId: 11,
      contextWorkspaceId: 22,
    });
    component.searchRequest.prompt = 'sunrise timelapse';
    component.currentMode = 'Text to Video';

    component.searchTerm();

    const payload = searchService.startVeoGeneration.calls.mostRecent().args[0];
    expect(payload.workspaceId).toBe(11);
    expect(payload.contextWorkspaceId).toBe(22);
  });

  it('should send concatenateVideos payload without contextWorkspaceId in concatenate mode', () => {
    const searchService = TestBed.inject(SearchService) as any;
    const workspaceStateService = TestBed.inject(WorkspaceStateService) as any;
    workspaceStateService.getReferencedGenerationWorkspaceParams = () => ({
      workspaceId: 11,
      contextWorkspaceId: 22,
    });
    component.onModeChanged('Concatenate Video');
    component.startImageAssetId = 101;
    component.endImageAssetId = 102;
    component.searchRequest.aspectRatio = '16:9';

    component.searchTerm();

    const payload = searchService.concatenateVideos.calls.mostRecent().args[0];
    expect(payload).toEqual({
      workspaceId: 11,
      name: 'Concatenated Video',
      inputs: [
        {id: 101, type: 'source_asset'},
        {id: 102, type: 'source_asset'},
      ],
      aspectRatio: '16:9',
    });
    expect('contextWorkspaceId' in payload).toBeFalse();
  });

  it('forwards parentMediaItemId when concatenating generated media items', () => {
    const searchService = TestBed.inject(SearchService) as any;
    const workspaceStateService = TestBed.inject(WorkspaceStateService) as any;
    workspaceStateService.getReferencedGenerationWorkspaceParams = () => ({
      workspaceId: 10,
      contextWorkspaceId: 30,
    });

    component.isConcatenateMode = true;
    component.parentMediaItemId = 41;
    component.sourceMediaItems = [
      {mediaItemId: 41, mediaIndex: 0, role: 'input'},
      {mediaItemId: 42, mediaIndex: 0, role: 'input'},
    ];
    component.searchTerm();

    expect(searchService.concatenateVideos).toHaveBeenCalledTimes(1);
    const payload = searchService.concatenateVideos.calls.mostRecent().args[0];
    expect(payload.workspaceId).toBe(10);
    expect(payload.parentMediaItemId).toBe(41);
    expect(payload.inputs).toEqual([
      {id: 41, type: 'media_item'},
      {id: 42, type: 'media_item'},
    ]);
  });

  it('cancels pending ngAfterViewInit concatenation selector timer on destroy', fakeAsync(() => {
    const openSpy = spyOn(component, 'openImageSelector');
    history.replaceState({remixState: {startConcatenation: true}}, '');
    try {
      component.ngAfterViewInit();
      component.ngOnDestroy();
      tick(2000);
      expect(openSpy).not.toHaveBeenCalled();
    } finally {
      history.replaceState({}, '');
    }
  }));

  it('renders only Audio, Brand Guidelines, and Enhance Prompt in single-line parity layout and omits legacy prompt filters', () => {
    const stripDebug = fixture.debugElement.query(
      By.css('[data-testid="video-control-options"]'),
    );
    expect(stripDebug).toBeTruthy();
    const stripEl = stripDebug.nativeElement as HTMLElement;
    const controls = Array.from(stripEl.children) as HTMLElement[];
    expect(controls.map(el => el.getAttribute('data-testid'))).toEqual([
      'video-audio-control',
      'brand-guidelines-control',
      'enhance-prompt-control',
    ]);

    const text = stripEl.textContent || '';
    expect(text).not.toContain('Style');
    expect(text).not.toContain('Color & Tone');
    expect(text).not.toContain('Lighting');
    expect(text).not.toContain('Composition');
    expect(text).not.toContain('Negative Phrases');

    for (const control of controls) {
      expect(control.classList.contains('min-w-28')).toBeTrue();
      expect(control.classList.contains('xl:min-w-32')).toBeTrue();
      const label = control.querySelector(
        '[data-testid="control-option-label"]',
      ) as HTMLElement | null;
      expect(label).toBeTruthy();
      expect(label!.classList.contains('whitespace-nowrap')).toBeTrue();
    }
  });

  it('clears legacy prompt filter fields from Fun Template parameters and outbound generation payloads', () => {
    const videoStateService = TestBed.inject(VideoStateService) as any;
    const searchService = TestBed.inject(SearchService) as any;
    history.replaceState(
      {
        templateParams: {
          prompt: 'aerial shot of redwood canopy',
          durationSeconds: 6,
          style: 'Cinematic',
          lighting: 'Golden Hour',
          colorAndTone: 'Warm',
          composition: 'Wide angle',
          negativePrompt: 'blurry, watermark',
        },
      },
      '',
    );
    try {
      const templateFixture = TestBed.createComponent(VideoComponent);
      const templateComp = templateFixture.componentInstance;
      templateFixture.detectChanges();

      expect(templateComp.searchRequest.prompt).toBe(
        'aerial shot of redwood canopy',
      );
      expect(templateComp.searchRequest.durationSeconds).toBe(6);
      expect(templateComp.searchRequest.style).toBeNull();
      expect(templateComp.searchRequest.lighting).toBeNull();
      expect(templateComp.searchRequest.colorAndTone).toBeNull();
      expect(templateComp.searchRequest.composition).toBeNull();
      expect(templateComp.searchRequest.negativePrompt).toBe('');
      expect(videoStateService.updateState).toHaveBeenCalledWith(
        jasmine.objectContaining({
          style: null,
          lighting: null,
          colorAndTone: null,
          composition: null,
          negativePrompt: '',
        }),
      );

      // Even if mutated directly, searchTerm strips all 5 legacy fields before sending
      templateComp.searchRequest.style = 'Vintage';
      templateComp.searchRequest.lighting = 'Studio';
      templateComp.searchRequest.colorAndTone = 'Cool';
      templateComp.searchRequest.composition = 'Closeup';
      templateComp.searchRequest.negativePrompt = 'grainy';
      templateComp.searchTerm();

      const payload =
        searchService.startVeoGeneration.calls.mostRecent().args[0];
      expect(payload.style).toBeNull();
      expect(payload.lighting).toBeNull();
      expect(payload.colorAndTone).toBeNull();
      expect(payload.composition).toBeNull();
      expect(payload.negativePrompt).toBe('');
      templateFixture.destroy();
    } finally {
      history.replaceState({}, '');
    }
  });

  it('clears polluted legacy prompt filter fields during restoreState even without templateParams', () => {
    mockVideoState = {
      ...mockVideoState,
      prompt: 'restored prompt',
      style: 'Cinematic',
      lighting: 'Golden Hour',
      colorAndTone: 'Warm',
      composition: 'Wide angle',
      negativePrompt: 'blurry, text',
    };
    const restoredFixture = TestBed.createComponent(VideoComponent);
    const restoredComp = restoredFixture.componentInstance;
    restoredFixture.detectChanges();

    expect(restoredComp.searchRequest.prompt).toBe('restored prompt');
    expect(restoredComp.searchRequest.style).toBeNull();
    expect(restoredComp.searchRequest.lighting).toBeNull();
    expect(restoredComp.searchRequest.colorAndTone).toBeNull();
    expect(restoredComp.searchRequest.composition).toBeNull();
    expect(restoredComp.searchRequest.negativePrompt).toBe('');
    restoredFixture.destroy();
  });

  describe('Video Brand Color Swatches lazy loading & caching', () => {
    it('wires showColorPicker, brandColors, isLoadingBrandColors, and colorPickerOpened onto app-flow-prompt-box with zero fetches on cold init, and hides in Concatenate Video mode', () => {
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).not.toHaveBeenCalled();

      const promptBoxEl = fixture.debugElement.query(
        By.css('app-flow-prompt-box'),
      );
      expect(promptBoxEl).toBeTruthy();
      expect(promptBoxEl.properties['showColorPicker']).toBeTrue();
      expect(promptBoxEl.properties['brandColors']).toEqual([]);
      expect(promptBoxEl.properties['isLoadingBrandColors']).toBeFalse();

      const openSpy = spyOn(component, 'onColorPickerOpened');
      promptBoxEl.triggerEventHandler('colorPickerOpened', undefined);
      expect(openSpy).toHaveBeenCalledTimes(1);

      component.onModeChanged('Concatenate Video');
      fixture.detectChanges();
      expect(promptBoxEl.properties['showColorPicker']).toBeFalse();

      component.onModeChanged('Text to Video');
      fixture.detectChanges();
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
            serviceCache.set(2, null);
            return of(null);
          }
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

      // Opening popover in workspace 1 fetches once and binds palette
      component.onColorPickerOpened();
      fixture.detectChanges();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(1);
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledWith(1);
      expect(component.brandColors).toEqual(['#1A73E8', '#34A853']);
      expect(component.isLoadingBrandColors).toBeFalse();
      const promptBoxEl = fixture.debugElement.query(
        By.css('app-flow-prompt-box'),
      );
      expect(promptBoxEl.properties['brandColors']).toEqual([
        '#1A73E8',
        '#34A853',
      ]);

      // Re-opening in workspace 1 uses BrandGuidelineService cache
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
      expect(component.brandColors).toEqual([]);

      // Re-opening in workspace 2 hits cached null
      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(2);

      // Switching back to workspace 1 restores cached palette immediately
      activeWorkspaceIdSubject.next(1);
      expect(component.brandColors).toEqual(['#1A73E8', '#34A853']);

      // Uncached transient error on workspace 3 recovers on retry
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

      // Cache invalidation clears displayed palette and forces re-fetch on next open
      serviceCache.clear();
      brandCacheClearedSubject.next();
      expect(component.brandColors).toEqual([]);
      component.onColorPickerOpened();
      expect(
        mockBrandGuidelineService.getBrandGuidelineForWorkspace,
      ).toHaveBeenCalledTimes(5);
    });

    it('cancels an in-flight brand guideline fetch on workspace switch, cacheCleared$, and destroy', () => {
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

      // cacheCleared$ firing while a fetch is in flight cancels it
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

      // ngOnDestroy cancels an in-flight fetch so late emissions cannot write state
      const pendingDestroy$ = new Subject<BrandGuidelineModel | null>();
      mockBrandGuidelineService.getBrandGuidelineForWorkspace.and.returnValue(
        pendingDestroy$.asObservable(),
      );
      component.onColorPickerOpened();
      expect(component.isLoadingBrandColors).toBeTrue();
      component.ngOnDestroy();
      pendingDestroy$.next({
        id: 3,
        name: 'Late Destroyed Brand',
        workspaceId: 2,
        sourcePdfGcsUris: [],
        colorPalette: ['#0000FF'],
        status: JobStatus.COMPLETED,
      });
      pendingDestroy$.complete();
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

    it('ignores 8K ResolutionTier in onResolutionChanged while persisting supported video resolutions', () => {
      const videoStateService = TestBed.inject(VideoStateService);
      const updateSpy = videoStateService.updateState as jasmine.Spy;
      component.searchRequest.resolution = '2K';
      updateSpy.calls.reset();

      component.onResolutionChanged('8K');
      expect(component.searchRequest.resolution).toBe('2K');
      expect(updateSpy).not.toHaveBeenCalled();

      component.onResolutionChanged('4K');
      expect(component.searchRequest.resolution).toBe('4K');
      expect(updateSpy).toHaveBeenCalled();
    });
  });
});
