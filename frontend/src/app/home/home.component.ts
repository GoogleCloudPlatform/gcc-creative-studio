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
  inject,
  Inject,
  OnDestroy,
  OnInit,
  PLATFORM_ID,
  ViewChild,
} from '@angular/core';
import {MatChipInputEvent} from '@angular/material/chips';
import {MatDialog} from '@angular/material/dialog';
import {MatIconRegistry} from '@angular/material/icon';
import {MatSnackBar} from '@angular/material/snack-bar';
import {DomSanitizer, SafeResourceUrl} from '@angular/platform-browser';
import {NavigationExtras, Router} from '@angular/router';
import {isPlatformBrowser} from '@angular/common';
import {finalize, Observable} from 'rxjs';
import {AssetTypeEnum} from '../admin/source-assets-management/source-asset.model';
import {ImageCropperDialogComponent} from '../common/components/image-cropper-dialog/image-cropper-dialog.component';
import {
  ImageSelectorComponent,
  MediaItemSelection,
} from '../common/components/image-selector/image-selector.component';
import {
  GenerationModelConfig,
  MODEL_CONFIGS,
} from '../common/config/model-config';
import {MediaItem} from '../common/models/media-item.model';
import {
  BrandGuidelineAssetModel,
  BrandGuidelineModel,
  getEffectiveBrandVisualAssetCount,
  getEffectiveBrandVisualAssets,
  resolveActiveBrandGuideline,
} from '../common/models/brand-guideline.model';
import {BrandAssetSelectionChange} from '../common/components/brand-asset-selector/brand-asset-selector.component';
import {BrandGuidelineService} from '../common/services/brand-guideline/brand-guideline.service';
import {WorkspaceScope} from '../common/models/workspace.model';
import {
  AssetReferenceDto,
  ImagenRequest,
  ReferenceImage,
  ReferenceVideo,
  SourceMediaItemLink,
} from '../common/models/search.model';
import {
  SourceAssetResponseDto,
  SourceAssetService,
} from '../common/services/source-asset.service';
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

  @HostListener('window:keydown.control.enter', ['$event'])
  handleCtrlEnter(event: Event) {
    const keyboardEvent = event as KeyboardEvent;
    if (!this.isLoading) {
      keyboardEvent.preventDefault();
      this.searchTerm();
    }
  }

  private readonly brandGuidelineService = inject(BrandGuidelineService, {
    optional: true,
  });

  // --- Search Request Object ---
  // This object holds the current state of all user selections.
  searchRequest: ImagenRequest = {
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
    resolution: '1K',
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

  // --- Negative Prompt Chips ---
  negativePhrases: string[] = [];

  // --- Dropdown Options ---
  generationModels: GenerationModelConfig[] = MODEL_CONFIGS.filter(
    m => m.type === 'IMAGE',
  );
  selectedGenerationModelObject =
    this.generationModels.find(
      m => m.value === 'gemini-3.1-flash-lite-image',
    ) || this.generationModels[0];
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
  selectedAspectRatio =
    this.aspectRatioOptions.find(r => r.value === '1:1')?.viewValue ||
    this.aspectRatioOptions[0].viewValue;
  imageStyles = [
    'Cinematic',
    'Fantasy',
    'Modern',
    'Monochrome',
    'Photorealistic',
    'Realistic',
    'Sketch',
    'Vintage',
  ];
  lightings = [
    'Ambient',
    'Backlighting',
    'Cinematic',
    'Dramatic',
    'Dramatic Light',
    'Exposure',
    'Golden Hour',
    'Low Lighting',
    'Multiexposure',
    'Natural',
    'Studio',
    'Studio Light',
  ];
  colorsAndTones = [
    'Black & White',
    'Cool',
    'Golden',
    'Monochrome',
    'Muted',
    'Pastel',
    'Toned',
    'Vibrant',
    'Warm',
  ];
  numberOfImagesOptions = [1, 2, 3, 4];
  compositions = [
    'Closeup',
    'Knolling',
    'Landscape photography',
    'Photographed through window',
    'Shallow depth of field',
    'Shot from above',
    'Shot from below',
    'Surface detail',
    'Wide angle',
  ];
  watermarkOptions = [
    {value: true, viewValue: 'Yes'},
    {value: false, viewValue: 'No'},
  ];
  selectedWatermark = this.watermarkOptions.find(
    o => o.value === this.searchRequest.addWatermark,
  )!.viewValue;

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
    this.service.activeImageJob$.subscribe(job => {
      if (job) {
        this.processSearchResults(job);
        if (job.status === 'completed' || job.status === 'failed') {
          this.isImageGenerating = false;
        } else {
          this.isImageGenerating = true;
        }
      }
    });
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

    // Restore state from service
    this.imageStateService.state$.subscribe(state => {
      this.searchRequest.prompt = state.prompt;
      this.searchRequest.negativePrompt = state.negativePrompt;
      this.searchRequest.aspectRatio = state.aspectRatio;
      this.searchRequest.generationModel = state.model;
      this.searchRequest.lighting = state.lighting;
      this.searchRequest.addWatermark = state.watermark;
      this.searchRequest.googleSearch = state.googleSearch;
      this.searchRequest.style = state.style;
      this.searchRequest.colorAndTone = state.colorAndTone;
      this.searchRequest.numberOfMedia = state.numberOfMedia;
      this.searchRequest.composition = state.composition;
      this.searchRequest.useBrandGuidelines = state.useBrandGuidelines;
      this.searchRequest.brandGuidelineId = state.brandGuidelineId ?? null;
      this.searchRequest.applyBrandStyleOnEdit =
        state.applyBrandStyleOnEdit ?? false;
      this.searchRequest.includeBrandReferenceAssets =
        state.includeBrandReferenceAssets ?? false;
      this.searchRequest.brandAssetIds = state.brandAssetIds ?? null;
      this.searchRequest.enhancePrompt = state.enhancePrompt;
      this.currentMode = state.mode;

      // Update local variables to reflect state
      this.selectedGenerationModel =
        this.generationModels.find(m => m.value === state.model)?.viewValue ||
        this.generationModels[0].viewValue;
      this.selectedGenerationModelObject =
        this.generationModels.find(m => m.value === state.model) ||
        this.generationModels[0];
      this.searchRequest.resolution = clampResolutionForModel(
        this.selectedGenerationModelObject.value,
        state.resolution,
      );

      this.selectedAspectRatio =
        this.aspectRatioOptions.find(r => r.value === state.aspectRatio)
          ?.viewValue || '1:1 \n Square';

      this.selectedWatermark =
        this.watermarkOptions.find(o => o.value === state.watermark)
          ?.viewValue || 'No';
      this.service.imagePrompt = state.prompt;
      this.referenceVideo = state.referenceVideo;
      this.externalUrl = state.externalUrl;
    });
  }

  public saveState() {
    this.imageStateService.updateState({
      prompt: this.searchRequest.prompt,
      negativePrompt: this.searchRequest.negativePrompt || '',
      aspectRatio: this.searchRequest.aspectRatio,
      model: this.searchRequest.generationModel,
      lighting: this.searchRequest.lighting || null,
      watermark: this.searchRequest.addWatermark,
      googleSearch: this.searchRequest.googleSearch,
      resolution: this.searchRequest.resolution,
      style: this.searchRequest.style || null,
      colorAndTone: this.searchRequest.colorAndTone || null,
      numberOfMedia: this.searchRequest.numberOfMedia,
      composition: this.searchRequest.composition || null,
      useBrandGuidelines: this.searchRequest.useBrandGuidelines,
      brandGuidelineId: this.searchRequest.brandGuidelineId ?? null,
      applyBrandStyleOnEdit: !!this.searchRequest.applyBrandStyleOnEdit,
      includeBrandReferenceAssets:
        !!this.searchRequest.includeBrandReferenceAssets,
      brandAssetIds: this.searchRequest.brandAssetIds ?? null,
      enhancePrompt: this.searchRequest.enhancePrompt || false,
      mode: this.currentMode,
      referenceVideo: this.referenceVideo,
      externalUrl: this.externalUrl,
    });
  }

  private restoreState() {
    const state = this.imageStateService.getState();
    this.searchRequest.prompt = state.prompt;
    this.searchRequest.negativePrompt = state.negativePrompt;
    this.searchRequest.aspectRatio = state.aspectRatio;
    this.searchRequest.generationModel = state.model;
    this.searchRequest.lighting =
      state.lighting === 'none' ? null : state.lighting;
    this.searchRequest.addWatermark = state.watermark;
    this.searchRequest.googleSearch = state.googleSearch;
    this.searchRequest.resolution = state.resolution as
      | '1K'
      | '2K'
      | '4K'
      | undefined;
    this.searchRequest.style = state.style;
    this.searchRequest.colorAndTone = state.colorAndTone;
    this.searchRequest.numberOfMedia = state.numberOfMedia;
    this.searchRequest.composition = state.composition;
    this.searchRequest.useBrandGuidelines = state.useBrandGuidelines;
    this.searchRequest.brandGuidelineId = state.brandGuidelineId ?? null;
    this.searchRequest.applyBrandStyleOnEdit =
      state.applyBrandStyleOnEdit ?? false;
    this.searchRequest.includeBrandReferenceAssets =
      state.includeBrandReferenceAssets ?? false;
    this.searchRequest.brandAssetIds = state.brandAssetIds ?? null;
    this.searchRequest.enhancePrompt = state.enhancePrompt;

    this.negativePhrases = state.negativePrompt
      ? state.negativePrompt.split(', ').filter(Boolean)
      : [];
    // Update selected options for UI
    const modelOption = this.generationModels.find(
      m => m.value === state.model,
    );
    if (modelOption) {
      this.selectedGenerationModel = modelOption.viewValue;
      this.selectedGenerationModelObject = modelOption;
    }
    const ratioOption = this.aspectRatioOptions.find(
      r => r.value === state.aspectRatio,
    );
    if (ratioOption) {
      this.selectedAspectRatio = ratioOption.viewValue;
    }
    const watermarkOption = this.watermarkOptions.find(
      o => o.value === state.watermark,
    );
    if (watermarkOption) {
      this.selectedWatermark = watermarkOption.viewValue;
    }

    // Run selectModel logic to set up aspect ratios and other model-specific settings
    // but don't save state again to avoid infinite loop, and don't overwrite restored state
    if (modelOption) {
      this.applyModelSettings(modelOption);
    }
  }

  private applyModelSettings(model: GenerationModelConfig) {
    const capabilities = model.capabilities;

    this.searchRequest.resolution = clampResolutionForModel(
      model.value,
      this.searchRequest.resolution,
    );

    // Enable/Disable aspect ratios based on capabilities and mode
    this.aspectRatioOptions.forEach(r => {
      if (r.value === 'auto') {
        r.disabled =
          this.currentMode !== 'Ingredients to Image' ||
          !model.value.startsWith('gemini-');
      } else {
        r.disabled = !capabilities.supportedAspectRatios.includes(r.value);
      }
    });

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
        this.selectAspectRatio(firstSupported);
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
      const templateModel = this.templateParams.model;
      const modelOption = this.generationModels.find(m =>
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

    if (this.templateParams.style) {
      this.searchRequest.style = this.templateParams.style;
    }

    if (this.templateParams.lighting) {
      this.searchRequest.lighting = this.templateParams.lighting;
    }

    if (this.templateParams.colorAndTone) {
      this.searchRequest.colorAndTone = this.templateParams.colorAndTone;
    }

    if (this.templateParams.composition) {
      this.searchRequest.composition = this.templateParams.composition;
    }

    if (this.templateParams.negativePrompt) {
      this.negativePhrases = this.templateParams.negativePrompt
        .split(',')
        .map((p: string) => p.trim())
        .filter(Boolean);
      this.searchRequest.negativePrompt = this.negativePhrases.join(', ');
    }

    // Save the state so it persists and isn't overwritten by ngOnInit subscription
    this.saveState();
  }

  openLink(url: string | undefined) {
    if (!url) return;
    window.open(url, '_blank');
  }

  private processSearchResults(searchResponse: MediaItem) {
    this.imagenDocuments = searchResponse;

    const hasImagenResults =
      (this.imagenDocuments?.presignedUrls?.length || 0) > 0;

    if (hasImagenResults) {
      this.showDefaultDocuments = false;
    } else {
      this.showDefaultDocuments = true;
    }
  }

  selectModel(model: GenerationModelConfig): void {
    this.searchRequest.generationModel = model.value;
    this.selectedGenerationModel = model.viewValue;
    this.selectedGenerationModelObject = model;
    this.applyModelSettings(model);

    const capabilities = model.capabilities;

    // Enforce reference image limits
    if (this.referenceImages.length > capabilities.maxReferenceImages) {
      this.referenceImages = this.referenceImages.slice(
        0,
        capabilities.maxReferenceImages,
      );
    }

    // Reset Google Search if not supported
    if (!capabilities.supportsGoogleSearch) {
      this.searchRequest.googleSearch = false;
    }

    if (
      !model.value.startsWith('gemini-') ||
      this.referenceImages.length === 0
    ) {
      this.searchRequest.applyBrandStyleOnEdit = false;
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
    if (option) {
      this.selectAspectRatio(option);
    }
  }

  onResolutionChanged(resolution: '1K' | '2K' | '4K') {
    const modelValue =
      this.selectedGenerationModelObject?.value ||
      this.searchRequest.generationModel;
    this.searchRequest.resolution = clampResolutionForModel(
      modelValue,
      resolution,
    );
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

  onModeChanged(mode: string) {
    const previousMode = this.currentMode;
    this.currentMode = mode;
    if (mode === 'Text to Image') {
      this.parentMediaItemId = null;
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
    if (mode !== 'Ingredients to Image') {
      this.searchRequest.applyBrandStyleOnEdit = false;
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

  onRewriteClicked() {
    this.rewritePrompt();
  }

  onOpenImageSelectorForReference() {
    this.openImageSelector();
  }

  selectImageStyle(style: string): void {
    this.searchRequest.style === style
      ? (this.searchRequest.style = null)
      : (this.searchRequest.style = style);
    this.saveState();
  }

  selectLighting(lighting: string): void {
    this.searchRequest.lighting === lighting
      ? (this.searchRequest.lighting = null)
      : (this.searchRequest.lighting = lighting);
    this.saveState();
  }

  selectColor(color: string): void {
    this.searchRequest.colorAndTone === color
      ? (this.searchRequest.colorAndTone = null)
      : (this.searchRequest.colorAndTone = color);
    this.saveState();
  }

  selectNumberOfImages(num: number): void {
    this.searchRequest.numberOfMedia = num;
    this.saveState();
  }

  get showApplyBrandStyleOnEdit(): boolean {
    return (
      !this.workspaceStateService.isPersonalWorkspaceActive() &&
      !!this.searchRequest.useBrandGuidelines &&
      this.currentMode === 'Ingredients to Image' &&
      this.referenceImages.length > 0 &&
      (this.searchRequest.generationModel ?? '').startsWith('gemini-')
    );
  }

  get activeBrandGuideline(): BrandGuidelineModel | null {
    if (
      this.workspaceStateService.isPersonalWorkspaceActive() ||
      !this.searchRequest.useBrandGuidelines
    ) {
      return null;
    }
    const ws = this.workspaceStateService.activeWorkspace?.();
    if (!ws || ws.scope === WorkspaceScope.PERSONAL) {
      return null;
    }
    const list =
      this.brandGuidelineService?.catalogueByWorkspace?.()?.[ws.id] ?? [];
    return resolveActiveBrandGuideline(
      list,
      this.searchRequest.useBrandGuidelines,
      this.searchRequest.brandGuidelineId,
    );
  }

  get activeBrandVisualAssets(): BrandGuidelineAssetModel[] {
    const kit = this.activeBrandGuideline;
    return kit ? getEffectiveBrandVisualAssets(kit) : [];
  }

  get activeBrandVisualAssetCount(): number {
    return getEffectiveBrandVisualAssetCount(this.activeBrandGuideline);
  }

  get showBrandVisualAssetsSelector(): boolean {
    return this.activeBrandVisualAssetCount > 0;
  }

  get brandAssetModelCap(): number {
    return (
      this.selectedGenerationModelObject?.capabilities?.maxReferenceImages ?? 0
    );
  }

  get brandAssetUserRefCount(): number {
    return this.currentMode === 'Ingredients to Image'
      ? this.referenceImages.length
      : 0;
  }

  get isBrandVisualAssetsDisabled(): boolean {
    return (
      this.brandAssetModelCap <= 0 ||
      this.brandAssetUserRefCount >= this.brandAssetModelCap
    );
  }

  get brandVisualAssetsDisabledReason(): string | null {
    if (this.brandAssetModelCap <= 0) {
      return 'The selected image model does not support visual reference images.';
    }
    if (this.brandAssetUserRefCount >= this.brandAssetModelCap) {
      return `All ${this.brandAssetModelCap} reference image slots are used by your inputs.`;
    }
    return null;
  }

  onBrandAssetSelectionChange(change: BrandAssetSelectionChange): void {
    this.searchRequest.includeBrandReferenceAssets =
      change.includeBrandReferenceAssets;
    this.searchRequest.brandAssetIds = change.brandAssetIds;
    this.saveState();
  }

  onBrandGuidelineSelectionChange(selection: {
    useBrandGuidelines: boolean;
    brandGuidelineId: number | null;
  }): void {
    const kitChanged =
      this.searchRequest.brandGuidelineId !== selection.brandGuidelineId;
    this.searchRequest.useBrandGuidelines = selection.useBrandGuidelines;
    this.searchRequest.brandGuidelineId = selection.brandGuidelineId;
    if (!selection.useBrandGuidelines) {
      this.searchRequest.applyBrandStyleOnEdit = false;
      this.searchRequest.includeBrandReferenceAssets = false;
      this.searchRequest.brandAssetIds = null;
    } else if (kitChanged) {
      this.searchRequest.brandAssetIds = null;
    }
    this.saveState();
  }

  selectComposition(composition: string): void {
    this.searchRequest.composition === composition
      ? (this.searchRequest.composition = null)
      : (this.searchRequest.composition = composition);
    this.saveState();
  }

  selectWatermark(option: {value: boolean; viewValue: string}): void {
    this.searchRequest.addWatermark = option.value;
    this.selectedWatermark = option.viewValue;
    this.saveState();
  }

  addNegativePhrase(event: MatChipInputEvent): void {
    const value = (event.value || '').trim();
    if (value) this.negativePhrases.push(value);
    this.searchRequest.negativePrompt = this.negativePhrases.join(', ');

    // Clear the input value
    event.chipInput!.clear();
    this.saveState();
  }

  removeNegativePhrase(phrase: string): void {
    const index = this.negativePhrases.indexOf(phrase);
    if (index >= 0) this.negativePhrases.splice(index, 1);
    this.searchRequest.negativePrompt = this.negativePhrases.join(', ');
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

    const isSharedContext =
      !this.workspaceStateService.isPersonalWorkspaceActive();
    const effectiveUseBrandGuidelines =
      isSharedContext && !!this.searchRequest.useBrandGuidelines;
    const effectiveBrandGuidelineId =
      effectiveUseBrandGuidelines && this.searchRequest.brandGuidelineId
        ? this.searchRequest.brandGuidelineId
        : undefined;
    const effectiveApplyBrandStyleOnEdit =
      effectiveUseBrandGuidelines &&
      this.showApplyBrandStyleOnEdit &&
      !!this.searchRequest.applyBrandStyleOnEdit;
    const effectiveIncludeBrandReferenceAssets =
      effectiveUseBrandGuidelines &&
      !this.isBrandVisualAssetsDisabled &&
      !!this.searchRequest.includeBrandReferenceAssets;
    const effectiveBrandAssetIds =
      effectiveIncludeBrandReferenceAssets &&
      Array.isArray(this.searchRequest.brandAssetIds)
        ? this.searchRequest.brandAssetIds
        : undefined;

    const payload: ImagenRequest = {
      ...this.searchRequest,
      useBrandGuidelines: effectiveUseBrandGuidelines,
      brandGuidelineId: effectiveBrandGuidelineId,
      applyBrandStyleOnEdit: effectiveApplyBrandStyleOnEdit,
      includeBrandReferenceAssets: effectiveIncludeBrandReferenceAssets,
      brandAssetIds: effectiveBrandAssetIds,
      negativePrompt: this.negativePhrases.join(', '),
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
      externalUrl: this.externalUrl,
    };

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

  rewritePrompt() {
    if (!this.searchRequest.prompt) return;

    this.isLoading = true;
    const promptToSend = this.searchRequest.prompt;
    this.searchRequest.prompt = '';
    this.service
      .rewritePrompt({
        targetType: 'image',
        userPrompt: promptToSend,
      })
      .pipe(finalize(() => (this.isLoading = false)))
      .subscribe({
        next: (response: {prompt: string}) => {
          this.searchRequest.prompt = response.prompt;
          this.saveState();
        },
        error: error => {
          handleErrorSnackbar(this._snackBar, error, 'Rewrite prompt');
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
    this.searchRequest = {
      prompt: '',
      generationModel: 'gemini-3.1-flash-image',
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
      googleSearch: false,
      resolution: '1K',
    };
    this.negativePhrases = [];
    this.referenceImages = [];
    this.sourceMediaItems = [];
    this.parentMediaItemId = null;
    this.selectedGenerationModel = this.generationModels[0].viewValue;
    this.selectedGenerationModelObject = this.generationModels[0];
    this.selectedAspectRatio =
      this.aspectRatioOptions.find(r => r.value === '1:1')?.viewValue ||
      this.aspectRatioOptions[0].viewValue;
    this.imageStateService.resetState();
  }

  editResultImage(index: number) {
    if (!this.imagenDocuments || !this.imagenDocuments.presignedUrls) return;
    const imageUrl = this.imagenDocuments.presignedUrls[index];
    const mediaItemId = this.imagenDocuments.id;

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
        mediaIndex: index,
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
    this.searchRequest.prompt = state.prompt;
    this.searchRequest.aspectRatio = state.aspectRatio;
    this.searchRequest.generationModel = state.generationModel;
    this.searchRequest.style = state.style;
    this.searchRequest.lighting = state.lighting;
    this.searchRequest.colorAndTone = state.colorAndTone;
    this.searchRequest.composition = state.composition;
    this.searchRequest.negativePrompt = state.negativePrompt;
    this.negativePhrases = state.negativePrompt
      ? state.negativePrompt.split(', ')
      : [];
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

    this.selectModel(
      this.generationModels.find(m => m.value === state.generationModel) ||
        this.generationModels[0],
    );
    this.selectedAspectRatio =
      this.aspectRatioOptions.find(r => r.value === state.aspectRatio)
        ?.viewValue || this.aspectRatioOptions[0].viewValue;

    // Switch to Ingredients to Image mode if we have reference images
    if (this.referenceImages.length > 0) {
      const previousMode = this.currentMode;
      this.currentMode = 'Ingredients to Image';
      this.updateAspectRatioForMode(previousMode, 'Ingredients to Image');
      this.saveState();
    }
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
      const uploadWorkspaceId =
        this.workspaceStateService.personalWorkspaceId() ??
        this.workspaceStateService.getActiveWorkspaceId();
      // Handle multiple files if dropped
      for (let i = 0; i < files.length; i++) {
        const file = files[i];
        if (file.type.startsWith('image/')) {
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
      if (this.referenceImages.length === 0) {
        this.searchRequest.applyBrandStyleOnEdit = false;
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

    const sourceMediaItem: SourceMediaItemLink = {
      mediaItemId: this.imagenDocuments.id,
      mediaIndex: event.index,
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

    const navigationExtras: NavigationExtras = {
      state: {
        remixState: {
          modelImageAssetId: this.imagenDocuments.id,
          modelImagePreviewUrl: this.imagenDocuments.presignedUrls?.[index],
          modelImageMediaIndex: index,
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

    this.galleryService
      .bulkDelete(
        [{id: this.imagenDocuments.id, type: 'media_item'}],
        workspaceId,
      )
      .subscribe({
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
    const dialogRef = this.dialog.open(YouTubeInputComponent, {
      width: '50vw',
      panelClass: 'youtube-input-dialog',
    });

    dialogRef.afterClosed().subscribe((url: string | undefined) => {
      if (!url) return;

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
