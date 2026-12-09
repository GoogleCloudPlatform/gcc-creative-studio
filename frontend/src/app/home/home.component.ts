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

import {HttpClient} from '@angular/common/http';
import {
  AfterViewInit,
  Component,
  ElementRef,
  HostListener,
  Inject,
  OnDestroy,
  OnInit,
  PLATFORM_ID,
  ViewChild,
} from '@angular/core';
import {MatDialog} from '@angular/material/dialog';
import {MatIconRegistry} from '@angular/material/icon';
import {MatSnackBar} from '@angular/material/snack-bar';
import {DomSanitizer, SafeResourceUrl} from '@angular/platform-browser';
import {NavigationExtras, Router} from '@angular/router';
import {isPlatformBrowser} from '@angular/common';
import {finalize, Observable, Subscription} from 'rxjs';
import {AssetTypeEnum} from '../admin/source-assets-management/source-asset.model';
import {ImageCropperDialogComponent} from '../common/components/image-cropper-dialog/image-cropper-dialog.component';
import {
  ImageSelectorComponent,
  MediaItemSelection,
} from '../common/components/image-selector/image-selector.component';
import {
  DEFAULT_IMAGE_MODEL_ID,
  GenerationModelConfig,
  isNanoBanana3Model,
  MODEL_CONFIGS,
  normalizeImageModelId,
  ResolutionTier,
} from '../common/config/model-config';
import {JobStatus, MediaItem} from '../common/models/media-item.model';
import {
  AssetReferenceDto,
  ImagenBackgroundMode,
  ImagenOutputFormat,
  ImagenRequest,
  ImagenThinkingLevel,
  ReferenceImage,
  ReferenceVideo,
  SourceMediaItemLink,
} from '../common/models/search.model';
import {
  SourceAssetResponseDto,
  SourceAssetService,
} from '../common/services/source-asset.service';
import {BrandGuidelineModel} from '../common/models/brand-guideline.model';
import {BrandGuidelineService} from '../common/services/brand-guideline/brand-guideline.service';
import {
  EnrichedSourceAsset,
  GenerationParameters,
} from '../fun-templates/media-template.model';
import {
  clampResolutionForModel,
  ImageStateService,
} from '../services/image-state.service';
import {SearchService} from '../services/search/search.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {GalleryService} from '../gallery/gallery.service';
import {
  handleErrorSnackbar,
  handleInfoSnackbar,
  handleSuccessSnackbar,
} from '../utils/handleMessageSnackbar';
import {YouTubeInputComponent} from '../common/components/youtube-input-dialog/youtube-input-dialog.component';
import {extractYouTubeVideoId} from '../utils/youtube.utils';

@Component({
  selector: 'app-home',
  templateUrl: './home.component.html',
  styleUrl: './home.component.scss',
})
export class HomeComponent implements OnInit, AfterViewInit, OnDestroy {
  // --- Component State ---
  imagenDocuments: MediaItem | null = null;
  isLoading = false;
  isImageGenerating = false;
  templateParams: GenerationParameters | undefined;
  showDefaultDocuments = false;
  referenceImages: ReferenceImage[] = [];
  sourceMediaItems: (SourceMediaItemLink | null)[] = [];
  activeWorkspaceId$: Observable<number | null>;
  referenceVideo: ReferenceVideo | null = null;
  externalUrl: string | null = null;
  parentMediaItemId: number | null = null;
  brandColors: string[] = [];
  isLoadingBrandColors = false;
  private brandColorsFetchSub?: Subscription;
  private activeBrandColorsWorkspaceId: number | null = null;
  private subscriptions = new Subscription();

  @HostListener('window:keydown.control.enter', ['$event'])
  handleCtrlEnter(event: Event) {
    const keyboardEvent = event as KeyboardEvent;
    if (!this.isLoading) {
      keyboardEvent.preventDefault();
      this.searchTerm();
    }
  }

  // --- Search Request Object ---
  // This object holds the current state of all user selections.
  searchRequest: ImagenRequest = {
    prompt: '',
    generationModel: DEFAULT_IMAGE_MODEL_ID,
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
    resolution: '1K',
    imageSearch: false,
    urlContext: false,
    background: 'AUTO',
    outputFormat: 'AUTO',
    thinkingLevel: null,
    ultraHighReferenceDetail: false,
  };

  modes = [
    {value: 'Text to Image', icon: 'description', label: 'Text to Image'},
    {
      value: 'Ingredients to Image',
      icon: 'layers',
      label: 'Ingredients to Image',
    },
    {
      value: 'Video to Image',
      icon: 'movie',
      label: 'Video to Image',
    },
  ];
  currentMode = 'Text to Image';

  // --- Dropdown Options ---
  generationModels: GenerationModelConfig[] = MODEL_CONFIGS.filter(
    m => m.type === 'IMAGE',
  );
  selectedGenerationModelObject =
    this.generationModels.find(m => m.value === DEFAULT_IMAGE_MODEL_ID) ||
    this.generationModels[0];
  selectedGenerationModel = this.selectedGenerationModelObject.viewValue;
  aspectRatioOptions: {
    value: string;
    viewValue: string;
    disabled: boolean;
    icon: string;
  }[] = [
    {
      value: 'auto',
      viewValue: 'Auto \n Dynamic',
      disabled: false,
      icon: 'hdr_auto',
    },
    {
      value: '1:1',
      viewValue: '1:1 \n Square',
      disabled: false,
      icon: 'crop_square',
    },
    {
      value: '16:9',
      viewValue: '16:9 \n Horizontal',
      disabled: false,
      icon: 'crop_16_9',
    },
    {
      value: '9:16',
      viewValue: '9:16 \n Vertical',
      disabled: false,
      icon: 'crop_portrait',
    },
    {
      value: '3:4',
      viewValue: '3:4 \n Portrait',
      disabled: false,
      icon: 'crop_portrait',
    },
    {
      value: '4:3',
      viewValue: '4:3 \n Pin',
      disabled: false,
      icon: 'crop_landscape',
    },
    {
      value: '2:3',
      viewValue: '2:3 \n Portrait',
      disabled: false,
      icon: 'crop_portrait',
    },
    {
      value: '3:2',
      viewValue: '3:2 \n Landscape',
      disabled: false,
      icon: 'crop_landscape',
    },
    {
      value: '4:5',
      viewValue: '4:5 \n Portrait',
      disabled: false,
      icon: 'crop_portrait',
    },
    {
      value: '5:4',
      viewValue: '5:4 \n Landscape',
      disabled: false,
      icon: 'crop_landscape',
    },
    {
      value: '21:9',
      viewValue: '21:9 \n Wide',
      disabled: false,
      icon: 'crop_16_9',
    },
    {
      value: '1:4',
      viewValue: '1:4 \n Skyscraper',
      disabled: false,
      icon: 'crop_portrait',
    },
    {
      value: '4:1',
      viewValue: '4:1 \n Banner',
      disabled: false,
      icon: 'crop_16_9',
    },
    {
      value: '1:8',
      viewValue: '1:8 \n Tall Ribbon',
      disabled: false,
      icon: 'crop_portrait',
    },
    {
      value: '8:1',
      viewValue: '8:1 \n Wide Ribbon',
      disabled: false,
      icon: 'crop_16_9',
    },
  ];
  visibleAspectRatioOptions: {
    value: string;
    viewValue: string;
    disabled: boolean;
    icon: string;
  }[] = [...this.aspectRatioOptions];
  selectedAspectRatio =
    this.aspectRatioOptions.find(r => r.value === '1:1')?.viewValue ||
    this.aspectRatioOptions[0].viewValue;
  outputFormatOptions: {value: ImagenOutputFormat; viewValue: string}[] = [
    {value: 'AUTO', viewValue: 'Auto'},
    {value: 'PNG', viewValue: 'PNG'},
    {value: 'JPEG', viewValue: 'JPEG'},
  ];
  thinkingLevelOptions: {
    value: ImagenThinkingLevel | null;
    viewValue: string;
  }[] = [
    {value: null, viewValue: 'Default'},
    {value: 'MINIMAL', viewValue: 'Minimal'},
    {value: 'LOW', viewValue: 'Low'},
    {value: 'MEDIUM', viewValue: 'Medium'},
    {value: 'HIGH', viewValue: 'High'},
  ];

  private sanitizeHomeThinkingLevel(
    level: ImagenThinkingLevel | string | null | undefined,
  ): ImagenThinkingLevel | null {
    if (!level) {
      return null;
    }
    const normalized = String(level).trim().toUpperCase();
    if (
      normalized === 'MINIMAL' ||
      normalized === 'LOW' ||
      normalized === 'MEDIUM' ||
      normalized === 'HIGH'
    ) {
      return normalized;
    }
    return null;
  }

  get isNanoBanana3Selected(): boolean {
    return isNanoBanana3Model(
      this.selectedGenerationModelObject?.value ??
        this.searchRequest.generationModel,
    );
  }

  get isTransparentBackground(): boolean {
    return this.searchRequest.background === 'TRANSPARENT';
  }

  get selectedOutputFormatLabel(): string {
    const format = this.isTransparentBackground
      ? 'PNG'
      : (this.searchRequest.outputFormat ?? 'AUTO');
    return (
      this.outputFormatOptions.find(o => o.value === format)?.viewValue ??
      'Auto'
    );
  }

  get selectedThinkingLevelLabel(): string {
    const level = this.searchRequest.thinkingLevel ?? null;
    return (
      this.thinkingLevelOptions.find(o => o.value === level)?.viewValue ??
      'Default'
    );
  }

  get hasAnyGroundingCapability(): boolean {
    const caps = this.selectedGenerationModelObject?.capabilities;
    return Boolean(
      caps?.supportsGoogleSearch ||
        caps?.supportsImageSearch ||
        caps?.supportsUrlContext,
    );
  }

  get activeGroundingCount(): number {
    const caps = this.selectedGenerationModelObject?.capabilities;
    let count = 0;
    if (caps?.supportsGoogleSearch && this.searchRequest.googleSearch) {
      count++;
    }
    if (caps?.supportsImageSearch && this.searchRequest.imageSearch) {
      count++;
    }
    if (caps?.supportsUrlContext && this.searchRequest.urlContext) {
      count++;
    }
    return count;
  }

  get groundingTooltip(): string {
    const caps = this.selectedGenerationModelObject?.capabilities;
    const active: string[] = [];
    if (caps?.supportsGoogleSearch && this.searchRequest.googleSearch) {
      active.push('Google Search');
    }
    if (caps?.supportsImageSearch && this.searchRequest.imageSearch) {
      active.push('Image Search');
    }
    if (caps?.supportsUrlContext && this.searchRequest.urlContext) {
      active.push('URL Context');
    }
    const supported: string[] = [];
    if (caps?.supportsGoogleSearch) {
      supported.push('Google Search');
    }
    if (caps?.supportsImageSearch) {
      supported.push('Image Search');
    }
    if (caps?.supportsUrlContext) {
      supported.push('URL Context');
    }
    return active.length > 0
      ? `Grounding active: ${active.join(', ')}`
      : `Configure Grounding (${supported.join(', ')})`;
  }

  get hasActiveReferenceImages(): boolean {
    return (
      this.currentMode === 'Ingredients to Image' &&
      this.referenceImages.length > 0
    );
  }

  get showUltraHighRefControl(): boolean {
    return (
      this.isNanoBanana3Selected &&
      Boolean(
        this.selectedGenerationModelObject?.capabilities?.supportsUltraHighRef,
      ) &&
      this.hasActiveReferenceImages
    );
  }

  private clearLegacyPromptModifiers(): void {
    this.searchRequest.style = null;
    this.searchRequest.lighting = null;
    this.searchRequest.colorAndTone = null;
    this.searchRequest.composition = null;
    this.searchRequest.negativePrompt = '';
    this.searchRequest.addWatermark = false;
  }

  toggleGroundingOption(
    option: 'googleSearch' | 'imageSearch' | 'urlContext',
    event?: Event,
  ): void {
    event?.stopPropagation();
    const caps = this.selectedGenerationModelObject?.capabilities;
    if (option === 'urlContext' && !caps?.supportsUrlContext) {
      this.searchRequest.urlContext = false;
      this.saveState();
      return;
    }
    this.searchRequest[option] = !this.searchRequest[option];
    this.saveState();
  }

  numberOfImagesOptions = [1, 2, 3, 4];

  // --- Private properties for animation and gallery ---
  private curX = 0;
  private curY = 0;
  private tgX = 0;
  private tgY = 0;
  private animationFrameId: number | undefined;

  @ViewChild('interactiveBubble') interBubble!: ElementRef<HTMLDivElement>;
  @ViewChild('promptBoxTarget') promptBoxTarget!: ElementRef<HTMLDivElement>;

  constructor(
    public router: Router,
    private sanitizer: DomSanitizer,
    public matIconRegistry: MatIconRegistry,
    public service: SearchService,
    private _snackBar: MatSnackBar,
    public dialog: MatDialog,
    private http: HttpClient,
    @Inject(WorkspaceStateService)
    private workspaceStateService: WorkspaceStateService,
    private imageStateService: ImageStateService,
    @Inject(GalleryService)
    private galleryService: GalleryService,
    private sourceAssetService: SourceAssetService,
    private brandGuidelineService: BrandGuidelineService,
    @Inject(PLATFORM_ID) private platformId: Object,
  ) {
    const navigation = this.router.getCurrentNavigation();
    const remixState = navigation?.extras.state?.['remixState'];
    const sourceAssets = navigation?.extras.state?.[
      'sourceAssets'
    ] as EnrichedSourceAsset[];

    if (remixState) {
      this.applyRemixState(remixState);
    } else {
      // Only apply template params if there's no remix state.
      this.templateParams = navigation?.extras.state?.['templateParams'];
      this.applyTemplateParameters();
    }

    if (sourceAssets) {
      this.applySourceAssets(sourceAssets);
    }

    this.activeWorkspaceId$ = this.workspaceStateService.activeWorkspaceId$;

    // Subscribe to the active image job to update the UI
    this.subscriptions.add(
      this.service.activeImageJob$.subscribe(job => {
        if (job) {
          this.processSearchResults(job);
          if (
            job.status === JobStatus.COMPLETED ||
            job.status === JobStatus.FAILED ||
            job.status === JobStatus.STOPPED
          ) {
            this.isImageGenerating = false;
          } else {
            this.isImageGenerating = true;
          }
        } else {
          this.isImageGenerating = false;
        }
      }),
    );
  }

  ngAfterViewInit(): void {
    if (isPlatformBrowser(this.platformId)) {
      if (this.interBubble && this.interBubble.nativeElement) {
        this.move();
      } else {
        console.warn(
          'Interactive bubble element not found. Animation may not start.',
        );
      }
    }
  }

  ngOnDestroy(): void {
    this.brandColorsFetchSub?.unsubscribe();
    this.subscriptions.unsubscribe();
    if (isPlatformBrowser(this.platformId)) {
      window.removeEventListener('mousemove', this.onMouseMove);
    }
    if (this.animationFrameId) {
      cancelAnimationFrame(this.animationFrameId);
    }
  }

  ngOnInit(): void {
    // Set up event listener here, but don't start animation yet
    // As this should be browser code we check first if window exists
    if (typeof window !== 'undefined')
      window.addEventListener('mousemove', this.onMouseMove);

    this.subscriptions.add(
      this.workspaceStateService.activeWorkspaceId$.subscribe(workspaceId => {
        if (workspaceId === this.activeBrandColorsWorkspaceId) {
          return;
        }
        this.activeBrandColorsWorkspaceId = workspaceId;
        this.brandColorsFetchSub?.unsubscribe();
        this.brandColorsFetchSub = undefined;
        this.isLoadingBrandColors = false;
        if (
          workspaceId !== null &&
          !this.workspaceStateService.isPersonalWorkspaceActive() &&
          this.brandGuidelineService.hasCachedWorkspaceGuideline(workspaceId)
        ) {
          this.brandColors = this.extractBrandPalette(
            this.brandGuidelineService.getCachedWorkspaceGuideline(workspaceId),
          );
        } else {
          this.brandColors = [];
        }
      }),
    );

    this.subscriptions.add(
      this.brandGuidelineService.cacheCleared$.subscribe(() => {
        this.brandColorsFetchSub?.unsubscribe();
        this.brandColorsFetchSub = undefined;
        this.isLoadingBrandColors = false;
        const workspaceId = this.workspaceStateService.getActiveWorkspaceId();
        if (
          workspaceId !== null &&
          !this.workspaceStateService.isPersonalWorkspaceActive() &&
          this.brandGuidelineService.hasCachedWorkspaceGuideline(workspaceId)
        ) {
          this.brandColors = this.extractBrandPalette(
            this.brandGuidelineService.getCachedWorkspaceGuideline(workspaceId),
          );
        } else {
          this.brandColors = [];
        }
      }),
    );

    // Restore state from service
    this.subscriptions.add(
      this.imageStateService.state$.subscribe(state => {
        const normalizedModel =
          normalizeImageModelId(state.model) || DEFAULT_IMAGE_MODEL_ID;
        const defaultModelObj =
          this.generationModels.find(m => m.value === DEFAULT_IMAGE_MODEL_ID) ||
          this.generationModels[0];
        const resolvedModelObj =
          this.generationModels.find(m => m.value === normalizedModel) ||
          defaultModelObj;

        this.searchRequest.prompt = state.prompt;
        this.searchRequest.aspectRatio = state.aspectRatio;
        this.searchRequest.generationModel = resolvedModelObj.value;
        this.clearLegacyPromptModifiers();
        this.searchRequest.googleSearch = state.googleSearch;
        this.searchRequest.numberOfMedia = state.numberOfMedia;
        this.searchRequest.useBrandGuidelines = state.useBrandGuidelines;
        this.searchRequest.enhancePrompt = state.enhancePrompt;
        this.searchRequest.imageSearch = Boolean(state.imageSearch);
        this.searchRequest.urlContext = Boolean(
          resolvedModelObj.capabilities?.supportsUrlContext && state.urlContext,
        );
        this.searchRequest.background = state.background ?? 'AUTO';
        this.searchRequest.outputFormat =
          this.searchRequest.background === 'TRANSPARENT'
            ? 'PNG'
            : (state.outputFormat ?? 'AUTO');
        this.searchRequest.thinkingLevel = this.sanitizeHomeThinkingLevel(
          state.thinkingLevel,
        );
        this.currentMode = state.mode;

        // Update local variables to reflect state
        this.selectedGenerationModel = resolvedModelObj.viewValue;
        this.selectedGenerationModelObject = resolvedModelObj;
        this.searchRequest.ultraHighReferenceDetail =
          this.showUltraHighRefControl &&
          Boolean(state.ultraHighReferenceDetail);
        this.searchRequest.resolution = clampResolutionForModel(
          resolvedModelObj.value,
          state.resolution,
        );
        if (
          this.searchRequest.resolution === '8K' &&
          (this.searchRequest.numberOfMedia ?? 1) > 1
        ) {
          this.searchRequest.numberOfMedia = 1;
        }

        this.selectedAspectRatio =
          this.aspectRatioOptions.find(r => r.value === state.aspectRatio)
            ?.viewValue || '1:1 \n Square';

        this.service.imagePrompt = state.prompt;
        this.referenceVideo = state.referenceVideo ?? null;
        this.externalUrl = isNanoBanana3Model(resolvedModelObj.value)
          ? null
          : (state.externalUrl ?? null);

        this.applyModelSettings(resolvedModelObj, false);
      }),
    );
  }

  public saveState() {
    const effectiveBackground: ImagenBackgroundMode =
      this.searchRequest.background ?? 'AUTO';
    const effectiveOutputFormat: ImagenOutputFormat =
      effectiveBackground === 'TRANSPARENT'
        ? 'PNG'
        : (this.searchRequest.outputFormat ?? 'AUTO');
    const effectiveNumberOfMedia =
      this.searchRequest.resolution === '8K' &&
      (this.searchRequest.numberOfMedia ?? 1) > 1
        ? 1
        : this.searchRequest.numberOfMedia;
    const effectiveUltraHighRef =
      this.showUltraHighRefControl &&
      Boolean(this.searchRequest.ultraHighReferenceDetail);

    this.imageStateService.updateState({
      prompt: this.searchRequest.prompt,
      negativePrompt: '',
      aspectRatio: this.searchRequest.aspectRatio,
      model: this.searchRequest.generationModel,
      lighting: null,
      watermark: false,
      googleSearch: this.searchRequest.googleSearch,
      resolution: this.searchRequest.resolution,
      style: null,
      colorAndTone: null,
      numberOfMedia: effectiveNumberOfMedia,
      composition: null,
      useBrandGuidelines: this.searchRequest.useBrandGuidelines,
      enhancePrompt: this.searchRequest.enhancePrompt || false,
      mode: this.currentMode,
      referenceVideo: this.referenceVideo,
      externalUrl: this.isNanoBanana3Selected ? null : this.externalUrl,
      imageSearch: Boolean(this.searchRequest.imageSearch),
      urlContext: Boolean(
        this.selectedGenerationModelObject?.capabilities?.supportsUrlContext &&
          this.searchRequest.urlContext,
      ),
      background: effectiveBackground,
      outputFormat: effectiveOutputFormat,
      thinkingLevel: this.searchRequest.thinkingLevel ?? null,
      ultraHighReferenceDetail: effectiveUltraHighRef,
    });
  }

  private applyModelSettings(
    model: GenerationModelConfig,
    persistFallback = true,
  ) {
    const capabilities = model.capabilities;

    this.searchRequest.resolution = clampResolutionForModel(
      model.value,
      this.searchRequest.resolution,
    );
    if (
      this.searchRequest.resolution === '8K' &&
      (this.searchRequest.numberOfMedia ?? 1) > 1
    ) {
      this.searchRequest.numberOfMedia = 1;
    }

    const supportedRatios = capabilities.supportedAspectRatios ?? [];
    // Enable/Disable aspect ratios based on capabilities and mode
    this.aspectRatioOptions.forEach(r => {
      if (r.value === 'auto') {
        r.disabled =
          this.currentMode !== 'Ingredients to Image' ||
          !supportedRatios.includes('auto');
      } else {
        r.disabled = !supportedRatios.includes(r.value);
      }
    });
    this.visibleAspectRatioOptions = supportedRatios.length
      ? this.aspectRatioOptions.filter(r => supportedRatios.includes(r.value))
      : [...this.aspectRatioOptions];

    // If current aspect ratio is not supported or disabled, switch to the first supported one
    const currentOption = this.aspectRatioOptions.find(
      r => r.value === this.searchRequest.aspectRatio,
    );
    if (!currentOption || currentOption.disabled) {
      const defaultOption =
        this.currentMode === 'Ingredients to Image'
          ? this.aspectRatioOptions.find(r => r.value === 'auto' && !r.disabled)
          : undefined;
      const firstSupported =
        defaultOption || this.aspectRatioOptions.find(r => !r.disabled);
      if (firstSupported) {
        this.searchRequest.aspectRatio = firstSupported.value;
        this.selectedAspectRatio = firstSupported.viewValue;
        if (persistFallback) {
          this.saveState();
        }
      }
    }
  }

  private updateAspectRatioForMode(previousMode: string, newMode: string) {
    if (this.selectedGenerationModelObject) {
      this.applyModelSettings(this.selectedGenerationModelObject);
    }

    if (newMode === 'Ingredients to Image') {
      if (
        previousMode !== 'Ingredients to Image' ||
        this.searchRequest.aspectRatio === 'auto'
      ) {
        const autoOption = this.aspectRatioOptions.find(
          r => r.value === 'auto' && !r.disabled,
        );
        if (autoOption) {
          this.selectAspectRatio(autoOption);
        }
      }
    } else {
      if (this.searchRequest.aspectRatio === 'auto') {
        const firstSupported = this.aspectRatioOptions.find(
          r => !r.disabled && r.value !== 'auto',
        );
        if (firstSupported) {
          this.selectAspectRatio(firstSupported);
        }
      }
    }
  }

  private applyTemplateParameters(): void {
    if (!this.templateParams) {
      return;
    }

    if (this.templateParams.prompt) {
      this.searchRequest.prompt = this.templateParams.prompt;
    }

    if (this.templateParams.numMedia) {
      this.searchRequest.numberOfMedia = this.templateParams.numMedia;
    }

    if (this.templateParams.model) {
      const templateModel = normalizeImageModelId(this.templateParams.model);
      const modelOption =
        this.generationModels.find(m => m.value === templateModel) ||
        this.generationModels.find(m =>
          m.value.toLowerCase().includes(templateModel.toLowerCase()),
        );
      if (modelOption) {
        this.selectModel(modelOption);
      }
    }

    if (this.templateParams.aspectRatio) {
      const templateAspectRatio = this.templateParams.aspectRatio;
      const aspectRatioOption = this.aspectRatioOptions.find(
        r => r.value === templateAspectRatio,
      );
      if (aspectRatioOption) {
        this.selectAspectRatio(aspectRatioOption);
      }
    }

    // Legacy Imagen prompt-modifier fields are ignored on Home Studio.
    this.clearLegacyPromptModifiers();

    // Save the state so it persists and isn't overwritten by ngOnInit subscription
    this.saveState();
  }

  openLink(url: string | undefined) {
    if (!url) return;
    window.open(url, '_blank');
  }

  private processSearchResults(searchResponse: MediaItem) {
    const batchItems = searchResponse.batchItems ?? [];
    const completedBatchItems = batchItems.filter(
      item => item.status === JobStatus.COMPLETED,
    );

    let presignedUrls = searchResponse.presignedUrls ?? [];
    let gcsUris = searchResponse.gcsUris ?? [];
    if (presignedUrls.length === 0 && completedBatchItems.length > 0) {
      presignedUrls = completedBatchItems.flatMap(
        item => item.presignedUrls ?? [],
      );
    }
    if (gcsUris.length === 0 && completedBatchItems.length > 0) {
      gcsUris = completedBatchItems.flatMap(item => item.gcsUris ?? []);
    }

    let presignedThumbnailUrls = searchResponse.presignedThumbnailUrls;
    if (
      presignedThumbnailUrls?.length &&
      presignedUrls.length > 0 &&
      presignedThumbnailUrls.length !== presignedUrls.length
    ) {
      presignedThumbnailUrls = presignedUrls.map(
        (url, idx) => presignedThumbnailUrls?.[idx] || url,
      );
    }

    this.imagenDocuments = {
      ...searchResponse,
      presignedUrls,
      gcsUris,
      ...(presignedThumbnailUrls ? {presignedThumbnailUrls} : {}),
    };

    const hasImagenResults = presignedUrls.length > 0;
    this.showDefaultDocuments = !hasImagenResults;
  }

  private resolveResultItemAtIndex(index: number): {
    mediaItemId: number;
    mediaIndex: number;
  } | null {
    if (!this.imagenDocuments) {
      return null;
    }
    const parentHasPresigned = Boolean(
      this.imagenDocuments.presignedUrls?.length,
    );
    const completedBatchItems = (this.imagenDocuments.batchItems ?? []).filter(
      item =>
        item.status === JobStatus.COMPLETED &&
        (parentHasPresigned
          ? Boolean(item.presignedUrls?.length)
          : Boolean(item.presignedUrls?.length || item.gcsUris?.length)),
    );
    if (completedBatchItems.length > 0) {
      let offset = 0;
      for (const child of completedBatchItems) {
        const count = parentHasPresigned
          ? (child.presignedUrls?.length ?? 0)
          : child.presignedUrls?.length || child.gcsUris?.length || 0;
        if (index >= offset && index < offset + count) {
          return {
            mediaItemId: child.id,
            mediaIndex: index - offset,
          };
        }
        offset += count;
      }
    }
    return {
      mediaItemId: this.imagenDocuments.id,
      mediaIndex: index,
    };
  }

  selectModel(model: GenerationModelConfig): void {
    this.searchRequest.generationModel = model.value;
    this.selectedGenerationModel = model.viewValue;
    this.selectedGenerationModelObject = model;
    this.applyModelSettings(model, false);

    const capabilities = model.capabilities;

    // Enforce reference image limits
    if (this.referenceImages.length > capabilities.maxReferenceImages) {
      this.referenceImages = this.referenceImages.slice(
        0,
        capabilities.maxReferenceImages,
      );
    }

    // Reset capability-gated params when switching to models that do not support them
    if (!capabilities.supportsGoogleSearch) {
      this.searchRequest.googleSearch = false;
    }
    if (!capabilities.supportsImageSearch) {
      this.searchRequest.imageSearch = false;
    }
    if (!capabilities.supportsUrlContext) {
      this.searchRequest.urlContext = false;
    }
    if (!capabilities.supportsTransparency) {
      this.searchRequest.background = 'AUTO';
      this.searchRequest.outputFormat = 'AUTO';
    }
    if (!capabilities.supportsThinkingLevel) {
      this.searchRequest.thinkingLevel = null;
    }
    if (!capabilities.supportsUltraHighRef || !this.hasActiveReferenceImages) {
      this.searchRequest.ultraHighReferenceDetail = false;
    }
    if (isNanoBanana3Model(model.value)) {
      this.externalUrl = null;
    }

    this.saveState();
  }

  selectAspectRatio(ratio: {value: string; viewValue: string}): void {
    this.searchRequest.aspectRatio = ratio.value;
    this.selectedAspectRatio = ratio.viewValue;
    this.saveState();
  }

  onAspectRatioChanged(ratio: string) {
    const option = this.aspectRatioOptions.find(r => r.value === ratio);
    if (option && !option.disabled) {
      this.selectAspectRatio(option);
    }
  }

  onResolutionChanged(resolution: ResolutionTier) {
    const modelValue =
      this.selectedGenerationModelObject?.value ||
      this.searchRequest.generationModel;
    const clampedResolution = clampResolutionForModel(modelValue, resolution);
    this.searchRequest.resolution = clampedResolution;
    if (
      clampedResolution === '8K' &&
      (this.searchRequest.numberOfMedia ?? 1) > 1
    ) {
      this.searchRequest.numberOfMedia = 1;
    }
    this.saveState();
  }

  selectOutputFormat(format: ImagenOutputFormat): void {
    this.searchRequest.outputFormat = this.isTransparentBackground
      ? 'PNG'
      : format;
    this.saveState();
  }

  onTransparentBackgroundChange(enabled: boolean): void {
    this.searchRequest.background = enabled ? 'TRANSPARENT' : 'AUTO';
    if (enabled) {
      this.searchRequest.outputFormat = 'PNG';
    }
    this.saveState();
  }

  selectThinkingLevel(level: ImagenThinkingLevel | null): void {
    this.searchRequest.thinkingLevel = this.sanitizeHomeThinkingLevel(level);
    this.saveState();
  }

  onOutputsChanged(count: number) {
    this.selectNumberOfImages(count);
  }

  onClearReferenceImage(data: {index: number; event: Event}) {
    this.clearImage(data.index, data.event as MouseEvent);
  }

  onReferenceImageDrop(event: DragEvent) {
    this.onDrop(event);
  }

  onPromptChanged(prompt: string) {
    this.searchRequest.prompt = prompt;
    this.service.imagePrompt = prompt;
    this.saveState();
  }

  private extractBrandPalette(
    guideline: BrandGuidelineModel | null | undefined,
  ): string[] {
    if (!guideline || !Array.isArray(guideline.colorPalette)) {
      return [];
    }
    return guideline.colorPalette.filter(
      (c): c is string => typeof c === 'string' && c.trim().length > 0,
    );
  }

  onColorPickerOpened(): void {
    const workspaceId = this.workspaceStateService.getActiveWorkspaceId();
    if (
      !workspaceId ||
      this.workspaceStateService.isPersonalWorkspaceActive()
    ) {
      this.brandColorsFetchSub?.unsubscribe();
      this.brandColorsFetchSub = undefined;
      this.brandColors = [];
      this.isLoadingBrandColors = false;
      return;
    }

    if (this.brandGuidelineService.hasCachedWorkspaceGuideline(workspaceId)) {
      this.brandColors = this.extractBrandPalette(
        this.brandGuidelineService.getCachedWorkspaceGuideline(workspaceId),
      );
      this.isLoadingBrandColors = false;
      return;
    }

    this.brandColorsFetchSub?.unsubscribe();
    this.isLoadingBrandColors = true;
    this.brandColors = [];
    this.brandColorsFetchSub = this.brandGuidelineService
      .getBrandGuidelineForWorkspace(workspaceId)
      .pipe(
        finalize(() => {
          if (
            this.workspaceStateService.getActiveWorkspaceId() === workspaceId
          ) {
            this.isLoadingBrandColors = false;
          }
        }),
      )
      .subscribe({
        next: guideline => {
          if (
            this.workspaceStateService.getActiveWorkspaceId() === workspaceId
          ) {
            this.brandColors = this.extractBrandPalette(guideline);
          }
        },
        error: () => {
          if (
            this.workspaceStateService.getActiveWorkspaceId() === workspaceId
          ) {
            this.brandColors = [];
          }
        },
      });
  }

  onModeChanged(mode: string) {
    const previousMode = this.currentMode;
    this.currentMode = mode;
    if (mode === 'Text to Image') {
      this.parentMediaItemId = null;
    }
    if (mode !== 'Ingredients to Image') {
      this.searchRequest.ultraHighReferenceDetail = false;
    }
    if (
      mode === 'Video to Image' &&
      !this.selectedGenerationModelObject?.capabilities?.supportsVideoReference
    ) {
      const compatibleModel = this.generationModels.find(
        m => m.capabilities?.supportsVideoReference,
      );
      if (compatibleModel) {
        this.selectModel(compatibleModel);
      }
    }
    this.updateAspectRatioForMode(previousMode, mode);
    this.saveState();
  }

  onModelSelected(model: any) {
    this.selectModel(model);
  }

  onGenerateClicked() {
    this.searchTerm();
  }

  onOpenImageSelectorForReference() {
    this.openImageSelector();
  }

  selectNumberOfImages(num: number): void {
    this.searchRequest.numberOfMedia =
      this.searchRequest.resolution === '8K' ? 1 : num;
    this.saveState();
  }

  searchTerm() {
    if (!this.searchRequest.prompt) {
      handleInfoSnackbar(
        this._snackBar,
        'Please enter a prompt to generate an image.',
      );
      return;
    }

    const validSourceMediaItems: SourceMediaItemLink[] = [];
    const sourceAssetIds: number[] = [];

    this.referenceImages.forEach(img => {
      if (img.sourceMediaItem) {
        validSourceMediaItems.push(img.sourceMediaItem);
      } else if (img.sourceAssetId) {
        sourceAssetIds.push(img.sourceAssetId);
      }
    });

    const {workspaceId, contextWorkspaceId} =
      this.workspaceStateService.getReferencedGenerationWorkspaceParams();
    if (!workspaceId) {
      handleErrorSnackbar(
        this._snackBar,
        {message: 'Please select a workspace first.'},
        'Workspace',
      );
      return;
    }

    let referenceVideo: AssetReferenceDto | undefined;
    if (this.currentMode === 'Video to Image' && this.referenceVideo) {
      referenceVideo = {
        id: this.referenceVideo.id,
        type: this.referenceVideo.type,
        index: this.referenceVideo.index,
      };
    }

    const parentId =
      this.currentMode === 'Ingredients to Image' &&
      validSourceMediaItems.length > 0
        ? validSourceMediaItems.some(
            item => item.mediaItemId === this.parentMediaItemId,
          )
          ? this.parentMediaItemId
          : (validSourceMediaItems[0]?.mediaItemId ?? null)
        : null;

    const isNb3 = this.isNanoBanana3Selected;
    const effectiveNumberOfMedia =
      this.searchRequest.resolution === '8K' &&
      (this.searchRequest.numberOfMedia ?? 1) > 1
        ? 1
        : this.searchRequest.numberOfMedia;
    const effectiveBackground: ImagenBackgroundMode =
      this.searchRequest.background ?? 'AUTO';
    const effectiveOutputFormat: ImagenOutputFormat =
      effectiveBackground === 'TRANSPARENT'
        ? 'PNG'
        : (this.searchRequest.outputFormat ?? 'AUTO');

    this.clearLegacyPromptModifiers();

    const hasSubmittedReferenceImages =
      this.currentMode === 'Ingredients to Image' &&
      (validSourceMediaItems.length > 0 || sourceAssetIds.length > 0);

    const payload: ImagenRequest = {
      ...this.searchRequest,
      style: null,
      lighting: null,
      colorAndTone: null,
      composition: null,
      addWatermark: false,
      negativePrompt: '',
      numberOfMedia: effectiveNumberOfMedia,
      sourceMediaItems:
        this.currentMode === 'Ingredients to Image' &&
        validSourceMediaItems.length
          ? validSourceMediaItems
          : undefined,
      sourceAssetIds:
        this.currentMode === 'Ingredients to Image' && sourceAssetIds.length
          ? sourceAssetIds
          : undefined,
      workspaceId,
      contextWorkspaceId,
      ...(parentId !== null && parentId !== undefined
        ? {parentMediaItemId: parentId}
        : {}),
      referenceVideo,
    };

    if (isNb3) {
      payload.background = effectiveBackground;
      payload.outputFormat = effectiveOutputFormat;
      payload.imageSearch = Boolean(this.searchRequest.imageSearch);
      payload.urlContext = Boolean(
        this.selectedGenerationModelObject?.capabilities?.supportsUrlContext &&
          this.searchRequest.urlContext,
      );
      payload.thinkingLevel = this.searchRequest.thinkingLevel ?? null;
      payload.ultraHighReferenceDetail =
        hasSubmittedReferenceImages &&
        Boolean(this.searchRequest.ultraHighReferenceDetail);
      delete payload.externalUrl;
    } else {
      payload.externalUrl = this.externalUrl;
      delete payload.imageSearch;
      delete payload.urlContext;
      delete payload.background;
      delete payload.outputFormat;
      delete payload.thinkingLevel;
      delete payload.ultraHighReferenceDetail;
    }

    this.isImageGenerating = true;
    this.imagenDocuments = null;

    this.service
      .startImagenGeneration(payload)
      .pipe(finalize(() => (this.isLoading = false)))
      .subscribe({
        error: error => {
          this.isImageGenerating = false;
          handleErrorSnackbar(this._snackBar, error, 'Search');
        },
      });
  }

  getRandomPrompt() {
    this.isLoading = true;
    this.searchRequest.prompt = '';
    this.service
      .getRandomPrompt({target_type: 'image'})
      .pipe(finalize(() => (this.isLoading = false)))
      .subscribe({
        next: (response: {prompt: string}) => {
          this.searchRequest.prompt = response.prompt;
          this.saveState();
        },
        error: error => {
          handleErrorSnackbar(this._snackBar, error, 'Get random prompt');
        },
      });
  }

  resetAllFilters() {
    const defaultModel =
      this.generationModels.find(m => m.value === DEFAULT_IMAGE_MODEL_ID) ||
      this.generationModels[0];
    this.searchRequest = {
      prompt: '',
      generationModel: defaultModel.value,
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
      resolution: '1K',
      imageSearch: false,
      urlContext: false,
      background: 'AUTO',
      outputFormat: 'AUTO',
      thinkingLevel: null,
      ultraHighReferenceDetail: false,
    };
    this.referenceImages = [];
    this.sourceMediaItems = [];
    this.parentMediaItemId = null;
    this.referenceVideo = null;
    this.externalUrl = null;
    this.selectedGenerationModel = defaultModel.viewValue;
    this.selectedGenerationModelObject = defaultModel;
    this.selectedAspectRatio =
      this.aspectRatioOptions.find(r => r.value === '1:1')?.viewValue ||
      this.aspectRatioOptions[0].viewValue;
    this.applyModelSettings(defaultModel, false);
    this.imageStateService.resetState();
  }

  editResultImage(index: number) {
    if (!this.imagenDocuments || !this.imagenDocuments.presignedUrls) return;
    const imageUrl = this.imagenDocuments.presignedUrls[index];
    const resolvedItem = this.resolveResultItemAtIndex(index);
    if (!resolvedItem) return;
    const {mediaItemId, mediaIndex} = resolvedItem;

    // Select default editing model only if current model doesn't support it
    const currentModel = this.selectedGenerationModelObject;
    const supportsIngredients =
      currentModel?.capabilities?.supportedModes?.includes(
        'Ingredients to Image',
      );

    if (!supportsIngredients) {
      const nanoBanana2 = this.generationModels.find(
        m => m.value === 'gemini-3.1-flash-image',
      );
      if (nanoBanana2) {
        this.selectModel(nanoBanana2);
      }
    }

    // Check if we reached the limit
    if (
      this.referenceImages.length >=
      this.selectedGenerationModelObject.capabilities.maxReferenceImages
    ) {
      handleInfoSnackbar(
        this._snackBar,
        `You can only add up to ${this.selectedGenerationModelObject.capabilities.maxReferenceImages} reference images for this model.`,
      );
      return;
    }

    // Switch to Ingredients to Image mode
    const previousMode = this.currentMode;
    this.currentMode = 'Ingredients to Image';
    this.updateAspectRatioForMode(previousMode, 'Ingredients to Image');

    // Add to reference images
    this.parentMediaItemId = mediaItemId;
    const refImage: ReferenceImage = {
      previewUrl: imageUrl,
      sourceMediaItem: {
        mediaItemId: mediaItemId,
        mediaIndex: mediaIndex,
        role: 'input',
      },
      isNew: true,
    };
    this.referenceImages = [refImage];

    // Remove highlight after 2 seconds
    setTimeout(() => {
      refImage.isNew = false;
    }, 2000);

    this.saveState();
    this.scrollToBottom();
  }

  applyRemixState(state: any) {
    const normalizedModel =
      normalizeImageModelId(state.generationModel) || DEFAULT_IMAGE_MODEL_ID;
    const defaultModel =
      this.generationModels.find(m => m.value === DEFAULT_IMAGE_MODEL_ID) ||
      this.generationModels[0];
    const resolvedModel =
      this.generationModels.find(m => m.value === normalizedModel) ||
      defaultModel;

    this.searchRequest.prompt = state.prompt;
    this.searchRequest.aspectRatio = state.aspectRatio;
    this.searchRequest.generationModel = resolvedModel.value;
    this.clearLegacyPromptModifiers();
    if (state.resolution) {
      this.searchRequest.resolution = state.resolution;
    }
    if (state.googleSearch !== undefined) {
      this.searchRequest.googleSearch = Boolean(state.googleSearch);
    }
    if (state.useBrandGuidelines !== undefined) {
      this.searchRequest.useBrandGuidelines = Boolean(state.useBrandGuidelines);
    }
    if (state.enhancePrompt !== undefined) {
      this.searchRequest.enhancePrompt = Boolean(state.enhancePrompt);
    }
    if (state.imageSearch !== undefined) {
      this.searchRequest.imageSearch = Boolean(state.imageSearch);
    }
    if (state.urlContext !== undefined) {
      this.searchRequest.urlContext = Boolean(
        resolvedModel.capabilities?.supportsUrlContext && state.urlContext,
      );
    }
    const remixBackground = state.background ?? state.backgroundMode;
    if (remixBackground !== undefined) {
      this.searchRequest.background = remixBackground ?? 'AUTO';
    }
    if (this.searchRequest.background === 'TRANSPARENT') {
      this.searchRequest.outputFormat = 'PNG';
    } else if (state.outputFormat !== undefined) {
      this.searchRequest.outputFormat = state.outputFormat ?? 'AUTO';
    }
    if (state.thinkingLevel !== undefined) {
      this.searchRequest.thinkingLevel = this.sanitizeHomeThinkingLevel(
        state.thinkingLevel,
      );
    }
    const requestedUltraHigh = Boolean(state.ultraHighReferenceDetail);
    this.externalUrl = isNanoBanana3Model(resolvedModel.value)
      ? null
      : (state.externalUrl ?? this.externalUrl);

    if (state.parentMediaItemId !== undefined) {
      this.parentMediaItemId = state.parentMediaItemId ?? null;
    } else if (state.sourceMediaItems && state.sourceMediaItems.length > 0) {
      this.parentMediaItemId = state.sourceMediaItems[0].mediaItemId ?? null;
    }

    if (state.sourceAssetIds && state.sourceAssetIds.length > 0) {
      state.sourceAssetIds.forEach((assetId: number, index: number) => {
        const isDuplicate = this.referenceImages.some(
          img => img.sourceAssetId === assetId,
        );
        if (!isDuplicate) {
          this.referenceImages.push({
            previewUrl:
              (state.previewUrls && state.previewUrls[index]) ||
              state.previewUrl ||
              '',
            sourceAssetId: assetId,
          });
        } else {
          handleInfoSnackbar(this._snackBar, 'Image already added.');
        }
      });
    }

    if (state.sourceMediaItems && state.sourceMediaItems.length > 0) {
      state.sourceMediaItems.forEach(
        (item: SourceMediaItemLink, index: number) => {
          const isDuplicate = this.referenceImages.some(
            img =>
              img.sourceMediaItem &&
              img.sourceMediaItem.mediaItemId === item.mediaItemId &&
              img.sourceMediaItem.mediaIndex === item.mediaIndex,
          );
          if (!isDuplicate) {
            this.referenceImages.push({
              previewUrl:
                (state.previewUrls && state.previewUrls[index]) ||
                state.previewUrl ||
                '',
              sourceMediaItem: item,
            });
          } else {
            handleInfoSnackbar(this._snackBar, 'Image already added.');
          }
        },
      );
    }

    this.selectModel(resolvedModel);
    this.selectedAspectRatio =
      this.aspectRatioOptions.find(
        r => r.value === this.searchRequest.aspectRatio,
      )?.viewValue || this.aspectRatioOptions[0].viewValue;

    // Switch to Ingredients to Image mode if we have reference images
    if (this.referenceImages.length > 0) {
      const previousMode = this.currentMode;
      this.currentMode = 'Ingredients to Image';
      this.updateAspectRatioForMode(previousMode, 'Ingredients to Image');
    }
    this.searchRequest.ultraHighReferenceDetail =
      this.showUltraHighRefControl && requestedUltraHigh;
    this.saveState();
  }

  private onMouseMove = (event: MouseEvent) => {
    this.tgX = event.clientX;
    this.tgY = event.clientY;
  };

  private move = () => {
    this.curX += (this.tgX - this.curX) / 20;
    this.curY += (this.tgY - this.curY) / 20;

    if (this.interBubble && this.interBubble.nativeElement) {
      this.interBubble.nativeElement.style.transform = `translate(${Math.round(this.curX)}px, ${Math.round(this.curY)}px)`;
    }

    this.animationFrameId = requestAnimationFrame(this.move);
  };

  openImageSelector(index?: number) {
    const maxRefs =
      this.selectedGenerationModelObject?.capabilities.maxReferenceImages ?? 10;
    const remainingSlots = maxRefs - this.referenceImages.length;

    // If we are adding a new image (no index) and we are full, prevent opening
    if (index === undefined && remainingSlots <= 0) {
      handleInfoSnackbar(
        this._snackBar,
        `You can only add up to ${maxRefs} reference images for this model.`,
      );
      return;
    }

    const dialogRef = this.dialog.open(ImageSelectorComponent, {
      width: '90vw',
      height: '80vh',
      maxWidth: '90vw',
      data: {
        mimeType: 'image/*',
        multiSelect: true,
        maxSelection: index !== undefined ? 1 : remainingSlots,
      },
      panelClass: 'image-selector-dialog',
    });

    dialogRef.afterClosed().subscribe((result: any) => {
      if (!result) return;

      const results = Array.isArray(result) ? result : [result];
      results.forEach((res, i) => {
        this.processInput(res, index !== undefined ? index + i : undefined);
      });
    });
  }

  openCropperDialog(file: File, index?: number) {
    const targetWorkspaceId =
      this.workspaceStateService.personalWorkspaceId() ??
      this.workspaceStateService.getActiveWorkspaceId();
    ImageCropperDialogComponent.open(this.dialog, {
      imageFile: file,
      targetWorkspaceId,
    }).subscribe(result => {
      if (result && result.id) {
        this.processInput(result, index);
      }
    });
  }

  onEditPromptReferenceImage(data: {index: number; ref: ReferenceImage}) {
    const targetWorkspaceId =
      this.workspaceStateService.personalWorkspaceId() ??
      this.workspaceStateService.getActiveWorkspaceId();
    ImageCropperDialogComponent.openEditPromptReferenceImage(
      this.dialog,
      data,
      this.referenceImages,
      () => this.saveState(),
      targetWorkspaceId,
    );
  }

  private processInput(
    result: MediaItemSelection | SourceAssetResponseDto,
    index?: number,
  ) {
    const isGalleryImage = !('gcsUri' in result);
    let previewUrl: string | null = null;
    let sourceAssetId: number | undefined = undefined;
    let sourceMediaItem: SourceMediaItemLink | null = null;

    if (isGalleryImage) {
      const selection = result as MediaItemSelection;
      previewUrl =
        selection.mediaItem.presignedUrls?.[selection.selectedIndex || 0] ||
        null;
      sourceMediaItem = {
        mediaItemId: selection.mediaItem.id,
        mediaIndex: selection.selectedIndex,
        role: 'input',
      };
    } else {
      const asset = result as SourceAssetResponseDto;
      previewUrl = asset.presignedUrl || null;
      sourceAssetId = asset.id;
    }

    if (previewUrl) {
      const refImage: ReferenceImage = {
        previewUrl,
        sourceAssetId: sourceAssetId || undefined,
        sourceMediaItem: sourceMediaItem || undefined,
        isNew: true,
      };

      // Check for duplicates
      const isDuplicate = this.referenceImages.some(img => {
        if (sourceAssetId && img.sourceAssetId === sourceAssetId) return true;
        if (
          sourceMediaItem &&
          img.sourceMediaItem &&
          img.sourceMediaItem.mediaItemId === sourceMediaItem.mediaItemId &&
          img.sourceMediaItem.mediaIndex === sourceMediaItem.mediaIndex
        )
          return true;
        return false;
      });

      if (isDuplicate) {
        handleInfoSnackbar(this._snackBar, 'This image is already selected.');
        return;
      }

      if (index !== undefined && index < this.referenceImages.length) {
        this.referenceImages[index] = refImage;
      } else {
        const maxRefs =
          this.selectedGenerationModelObject?.capabilities.maxReferenceImages ??
          10;
        if (this.referenceImages.length >= maxRefs) {
          handleInfoSnackbar(
            this._snackBar,
            `You can only add up to ${maxRefs} reference images for this model.`,
          );
          return;
        }
        this.referenceImages.push(refImage);
      }

      setTimeout(() => {
        refImage.isNew = false;
      }, 2000);
    }
  }

  onDrop(event: DragEvent, index?: number) {
    event.preventDefault();
    const files = event.dataTransfer?.files;
    if (files && files.length > 0) {
      const maxRefs =
        this.selectedGenerationModelObject?.capabilities.maxReferenceImages ??
        10;
      let remainingSlots =
        index !== undefined
          ? files.length
          : maxRefs - this.referenceImages.length;
      if (index === undefined && remainingSlots <= 0) {
        handleInfoSnackbar(
          this._snackBar,
          `You can only add up to ${maxRefs} reference images for this model.`,
        );
        return;
      }
      const uploadWorkspaceId =
        this.workspaceStateService.personalWorkspaceId() ??
        this.workspaceStateService.getActiveWorkspaceId();
      // Handle multiple files if dropped
      for (let i = 0; i < files.length; i++) {
        const file = files[i];
        if (file.type.startsWith('image/')) {
          if (index === undefined && remainingSlots <= 0) {
            handleInfoSnackbar(
              this._snackBar,
              `You can only add up to ${maxRefs} reference images for this model.`,
            );
            break;
          }
          if (index === undefined) {
            remainingSlots--;
          }
          this.sourceAssetService
            .uploadAsset(
              file,
              {assetType: AssetTypeEnum.GENERIC_IMAGE},
              uploadWorkspaceId,
              null,
            )
            .subscribe((result: SourceAssetResponseDto) => {
              if (result && result.id) {
                this.processInput(
                  result,
                  index !== undefined ? index + i : undefined,
                );
              }
            });
        }
      }
    }
  }

  clearImage(index: number, event: MouseEvent) {
    event.stopPropagation();
    if (index >= 0 && index < this.referenceImages.length) {
      const [removed] = this.referenceImages.splice(index, 1);
      if (
        removed?.sourceMediaItem?.mediaItemId === this.parentMediaItemId ||
        this.referenceImages.length === 0
      ) {
        this.parentMediaItemId = null;
      }
      if (
        this.referenceImages.length === 0 &&
        this.searchRequest.ultraHighReferenceDetail
      ) {
        this.searchRequest.ultraHighReferenceDetail = false;
        this.saveState();
      }
    }
  }

  scrollToBottom() {
    setTimeout(() => {
      window.scrollTo({top: document.body.scrollHeight, behavior: 'smooth'});
    }, 100);
  }

  generateVideoWithImage(event: {role: 'start' | 'end'; index: number}) {
    if (!this.imagenDocuments) {
      return;
    }
    const resolvedItem = this.resolveResultItemAtIndex(event.index);
    if (!resolvedItem) {
      return;
    }

    const sourceMediaItem: SourceMediaItemLink = {
      mediaItemId: resolvedItem.mediaItemId,
      mediaIndex: resolvedItem.mediaIndex,
      role: event.role === 'start' ? 'start_frame' : 'end_frame',
    };

    const remixState = {
      prompt: this.imagenDocuments.originalPrompt,
      sourceMediaItems: [sourceMediaItem],
      startImagePreviewUrl:
        event.role === 'start'
          ? this.imagenDocuments.presignedUrls?.[event.index]
          : undefined,
      endImagePreviewUrl:
        event.role === 'end'
          ? this.imagenDocuments.presignedUrls?.[event.index]
          : undefined,
    };

    const navigationExtras: NavigationExtras = {
      state: {remixState},
    };
    void this.router.navigate(['/video'], navigationExtras);
  }

  sendToVto(index: number) {
    if (!this.imagenDocuments) {
      return;
    }
    const resolvedItem = this.resolveResultItemAtIndex(index);
    if (!resolvedItem) {
      return;
    }

    const navigationExtras: NavigationExtras = {
      state: {
        remixState: {
          modelImageAssetId: resolvedItem.mediaItemId,
          modelImagePreviewUrl: this.imagenDocuments.presignedUrls?.[index],
          modelImageMediaIndex: resolvedItem.mediaIndex,
          modelImageGcsUri: this.imagenDocuments.gcsUris?.[index],
        },
      },
    };
    void this.router.navigate(['/vto'], navigationExtras);
  }

  private applySourceAssets(sourceAssets: EnrichedSourceAsset[]) {
    this.referenceImages = sourceAssets.map(asset => ({
      previewUrl: asset.presignedUrl,
      sourceAssetId: asset.assetId,
      file: undefined,
      sourceMediaItem: undefined,
    }));

    if (this.referenceImages.length > 0) {
      const previousMode = this.currentMode;
      this.currentMode = 'Ingredients to Image';
      this.updateAspectRatioForMode(previousMode, 'Ingredients to Image');
    }
    this.saveState();
  }

  deleteGeneratedMedia() {
    if (!this.imagenDocuments?.id) return;

    const workspaceId =
      this.imagenDocuments.workspaceId ??
      this.workspaceStateService.getActiveWorkspaceId();
    if (workspaceId === null || workspaceId === undefined) return;

    const confirmDelete = confirm(
      'Are you sure you want to delete this generation result?',
    );
    if (!confirmDelete) return;

    const batchItemIds = Array.from(
      new Set(
        (this.imagenDocuments.batchItems ?? [])
          .map(item => item.id)
          .filter(
            (id): id is number => typeof id === 'number' && Number.isFinite(id),
          ),
      ),
    );
    const itemsToDelete =
      batchItemIds.length > 0
        ? batchItemIds.map(id => ({id, type: 'media_item' as const}))
        : [{id: this.imagenDocuments.id, type: 'media_item' as const}];

    this.galleryService.bulkDelete(itemsToDelete, workspaceId).subscribe({
      next: () => {
        handleSuccessSnackbar(
          this._snackBar,
          'Generation results deleted successfully',
        );
        this.imagenDocuments = null;
        this.showDefaultDocuments = true;
        this.service.clearActiveImageJob();
      },
      error: err => {
        handleErrorSnackbar(this._snackBar, err, 'Delete results');
      },
    });
  }

  openVideoSelectorForReference(): void {
    const dialogRef = this.dialog.open(ImageSelectorComponent, {
      width: '90vw',
      height: '80vh',
      maxWidth: '90vw',
      data: {
        mimeType: 'video/*',
        multiSelect: false,
        includeExternal: true,
      },
      panelClass: 'image-selector-dialog',
    });

    dialogRef.afterClosed().subscribe((result: any) => {
      if (!result) return;

      const res = Array.isArray(result) ? result[0] : result;
      if ('gcsUri' in res) {
        this.referenceVideo = {
          id: res.id,
          type: 'source_asset',
          previewUrl: res.presignedThumbnailUrl || res.presignedUrl || '',
          index: 0,
        };
      } else {
        const thumbnail =
          res.mediaItem.presignedThumbnailUrls?.[res.selectedIndex];
        const previewUrl =
          thumbnail || res.mediaItem.presignedUrls?.[res.selectedIndex];
        if (previewUrl) {
          this.referenceVideo = {
            id: res.mediaItem.id,
            type: 'media_item',
            previewUrl: previewUrl,
            index: res.selectedIndex,
          };
        }
      }

      this.externalUrl = null;
      this.saveState();
    });
  }

  clearReferenceVideo(event: Event): void {
    event.stopPropagation();
    this.referenceVideo = null;
    this.saveState();
  }

  openVideoUrlInputForReference(): void {
    if (this.isNanoBanana3Selected) {
      this.externalUrl = null;
      return;
    }
    const dialogRef = this.dialog.open(YouTubeInputComponent, {
      width: '50vw',
      panelClass: 'youtube-input-dialog',
    });

    dialogRef.afterClosed().subscribe((url: string | undefined) => {
      if (!url || this.isNanoBanana3Selected) return;

      const videoId = extractYouTubeVideoId(url);
      if (videoId) {
        this.externalUrl = `https://www.youtube.com/watch?v=${videoId}`;
        this.referenceVideo = null;
        handleInfoSnackbar(this._snackBar, 'YouTube URL added');
      } else {
        handleErrorSnackbar(
          this._snackBar,
          {message: 'Invalid YouTube URL'},
          'Validation Error',
        );
      }
      this.saveState();
    });
  }

  clearExternalUrl(): void {
    this.externalUrl = null;
    this.saveState();
  }
}
