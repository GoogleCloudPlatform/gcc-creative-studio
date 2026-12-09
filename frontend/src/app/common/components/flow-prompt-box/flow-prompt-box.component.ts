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
  Component,
  EventEmitter,
  Input,
  Output,
  signal,
  HostListener,
  ViewChild,
  ElementRef,
  computed,
  OnInit,
  OnDestroy,
  inject,
  OnChanges,
  SimpleChanges,
} from '@angular/core';
import {MatSnackBar} from '@angular/material/snack-bar';
import {ReferenceImage, ReferenceVideo} from '../../models/search.model';
import {
  GenerationModelConfig,
  getSupportedModelDurations,
  isGeminiOmniModel,
  isNanoBanana3Model,
  ResolutionTier,
} from '../../config/model-config';
import {MatIconModule} from '@angular/material/icon';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {MatButtonModule} from '@angular/material/button';
import {MatMenuModule} from '@angular/material/menu';
import {MatTooltipModule} from '@angular/material/tooltip';
import {
  extractYouTubeVideoId,
  getYouTubeThumbnailUrl,
} from '../../../utils/youtube.utils';

export type NumPos = 1 | 2;

@Component({
  standalone: true,
  selector: 'app-flow-prompt-box',
  templateUrl: './flow-prompt-box.component.html',
  styleUrls: ['./flow-prompt-box.component.scss'],
  imports: [
    CommonModule,
    FormsModule,
    MatIconModule,
    MatButtonModule,
    MatMenuModule,
    MatTooltipModule,
  ],
})
export class FlowPromptBoxComponent implements OnInit, OnChanges, OnDestroy {
  private snackBar = inject(MatSnackBar);

  @Input() searchRequest!: any; // Keep for now, but prefer individual inputs
  @Input() isLoading = false;
  @Input() prompt = '';
  @Input() aspectRatio = '16:9';
  private _outputs = 1;
  private outputsSignal = signal<number>(1);
  @Input() set outputs(val: number) {
    const normalized = val && val > 0 ? val : 1;
    this._outputs = normalized;
    this.outputsSignal.set(normalized);
  }
  get outputs(): number {
    return this._outputs;
  }
  @Input() aspectRatioOptions: {
    value: string;
    viewValue: string;
    disabled: boolean;
    icon?: string;
  }[] = [];
  @Input() modes: {value: string; icon: string; label: string}[] = [];
  @Input() showColorPicker = false;
  @Input() isLoadingBrandColors = false;
  @Input() canEditReferenceImages = true;

  private brandColorsSignal = signal<string[]>([]);
  @Input() set brandColors(val: string[]) {
    this.brandColorsSignal.set(Array.isArray(val) ? val : []);
  }
  get brandColors(): string[] {
    return this.brandColorsSignal();
  }

  private placeholderSignal = signal<string>('');
  @Input() set placeholder(val: string) {
    this.placeholderSignal.set(val || '');
  }
  get placeholder(): string {
    return this.placeholderSignal();
  }

  private showAspectRatioSignal = signal<boolean>(true);
  @Input() set showAspectRatio(val: boolean) {
    this.showAspectRatioSignal.set(val);
  }
  get showAspectRatio(): boolean {
    return this.showAspectRatioSignal();
  }

  private allowReferenceImagesSignal = signal<boolean>(false);
  @Input() set allowReferenceImages(val: boolean) {
    this.allowReferenceImagesSignal.set(val);
  }
  get allowReferenceImages(): boolean {
    return this.allowReferenceImagesSignal();
  }

  private allowReferenceAudioSignal = signal<boolean>(false);
  @Input() set allowReferenceAudio(val: boolean) {
    this.allowReferenceAudioSignal.set(val);
  }
  get allowReferenceAudio(): boolean {
    return this.allowReferenceAudioSignal();
  }

  // --- setter inputs ---
  private _generationModels: GenerationModelConfig[] = [];
  private generationModelsSignal = signal<GenerationModelConfig[]>([]);
  @Input() set generationModels(val: GenerationModelConfig[]) {
    this._generationModels = val || [];
    this.generationModelsSignal.set(val || []);
    this.updateSupportedResolutions();
  }
  get generationModels(): GenerationModelConfig[] {
    return this._generationModels;
  }
  private _selectedGenerationModel = '';
  private selectedGenerationModelSignal = signal<string>('');
  @Input() set selectedGenerationModel(val: string) {
    this._selectedGenerationModel = val;
    this.selectedGenerationModelSignal.set(val);
    this.updateSupportedResolutions();
    this.clearExternalUrlIfUnsupported();
  }
  get selectedGenerationModel(): string {
    return this._selectedGenerationModel;
  }

  @Input() set mode(val: string) {
    if (val) {
      const oldMode = this.selectedMode();
      this.selectedMode.set(val);
      this.updateSupportedResolutions(
        undefined,
        oldMode !== '' && oldMode !== val,
      );
    }
  }
  get mode(): string {
    return this.selectedMode();
  }

  @Input() set resolution(val: ResolutionTier | undefined) {
    if (val) {
      this.selectedResolution.set(val);
      this.syncOutputsForResolution();
    }
  }
  @Input() set duration(val: number | undefined) {
    if (val) {
      this.selectedDuration.set(val);
    }
  }

  // --- outputs ---
  @Output() generateClicked = new EventEmitter<void>();
  @Output() modelSelected = new EventEmitter<any>();
  @Output() promptChanged = new EventEmitter<string>();
  @Output() resolutionChanged = new EventEmitter<ResolutionTier>();
  @Output() durationChanged = new EventEmitter<number>();
  @Output() aspectRatioChanged = new EventEmitter<string>();
  @Output() outputsChanged = new EventEmitter<number>();
  @Output() modeChanged = new EventEmitter<string>();
  @Output() openImageSelector = new EventEmitter<NumPos>();
  @Output() editImage = new EventEmitter<{num: NumPos}>();
  @Output() clearImage = new EventEmitter<{num: NumPos; event: Event}>();
  @Output() openImageSelectorForReference = new EventEmitter<void>();
  @Output() onReferenceImageDrop = new EventEmitter<DragEvent>();
  @Output() editReferenceImage = new EventEmitter<{
    index: number;
    ref: ReferenceImage;
  }>();
  @Output() clearReferenceImage = new EventEmitter<{
    index: number;
    event: Event;
  }>();
  @Output() toggleReferenceImagesType = new EventEmitter<boolean>();
  @Output() openVideoSelectorForReference = new EventEmitter<void>();
  @Output() onReferenceVideoDrop = new EventEmitter<DragEvent>();
  @Output() clearReferenceVideo = new EventEmitter<Event>();
  @Output() clearReferenceVideoItem = new EventEmitter<{
    index: number;
    event: Event;
  }>();
  @Output() openAudioSelectorForReference = new EventEmitter<void>();
  @Output() onReferenceAudioDrop = new EventEmitter<DragEvent>();
  @Output() clearReferenceAudio = new EventEmitter<Event>();
  @Output() openVideoUrlInputForReference = new EventEmitter<void>();
  @Output() clearExternalUrl = new EventEmitter<void>();
  @Output() colorPickerOpened = new EventEmitter<void>();

  @Input() image1Preview: string | null = null;
  @Input() image2Preview: string | null = null;
  @Input() referenceImages: ReferenceImage[] = [];
  @Input() referenceImagesType: 'ASSET' | 'STYLE' = 'ASSET';
  @Input() referenceVideo: any | null = null;
  @Input() referenceVideos: ReferenceVideo[] = [];
  @Input() referenceAudio: {
    id: number;
    type: 'source_asset' | 'media_item';
    name: string;
    index?: number;
  } | null = null;
  @Input() isUploadingReferenceImage = false;
  @Input() isUploadingReferenceAudio = false;
  private _externalUrl: string | null = null;
  private externalUrlSignal = signal<string | null>(null);
  @Input() set externalUrl(val: string | null) {
    if (val && this.isNanoBanana3Selected()) {
      this._externalUrl = null;
      this.externalUrlSignal.set(null);
      this.scheduleClearExternalUrl();
      return;
    }
    this._externalUrl = val;
    this.externalUrlSignal.set(val);
  }
  get externalUrl(): string | null {
    return this._externalUrl;
  }

  @ViewChild('modeTrigger') modeTrigger!: ElementRef;
  @ViewChild('modeMenu') modeMenu!: ElementRef;
  @ViewChild('settingsTrigger') settingsTrigger!: ElementRef;
  @ViewChild('settingsMenu') settingsMenu!: ElementRef;
  @ViewChild('promptTextarea')
  promptTextarea?: ElementRef<HTMLTextAreaElement>;
  @ViewChild('colorPickerTrigger', {read: ElementRef})
  colorPickerTrigger?: ElementRef<HTMLButtonElement>;
  @ViewChild('colorPickerMenu')
  colorPickerMenu?: ElementRef<HTMLDivElement>;

  private resolutionTimeoutId: ReturnType<typeof setTimeout> | null = null;
  private durationTimeoutId: ReturnType<typeof setTimeout> | null = null;
  private outputsTimeoutId: ReturnType<typeof setTimeout> | null = null;
  private externalUrlTimeoutId: ReturnType<typeof setTimeout> | null = null;
  private caretTimeoutId: ReturnType<typeof setTimeout> | null = null;
  private isDestroyed = false;
  private hasInitialized = false;

  constructor(private eRef: ElementRef) {}

  @HostListener('document:click', ['$event'])
  clickout(event: any) {
    const targetEl = event?.target as HTMLElement | null;
    if (targetEl?.closest?.('.cdk-overlay-container')) {
      return;
    }

    // Close Mode Menu if clicked outside trigger and menu
    if (
      this.isModeMenuOpen() &&
      this.modeTrigger &&
      !this.modeTrigger.nativeElement.contains(event.target) &&
      (!this.modeMenu || !this.modeMenu.nativeElement.contains(event.target))
    ) {
      this.isModeMenuOpen.set(false);
    }

    // Close Settings Menu if clicked outside trigger and menu
    if (
      this.isSettingsMenuOpen() &&
      this.settingsTrigger &&
      !this.settingsTrigger.nativeElement.contains(event.target) &&
      (!this.settingsMenu ||
        !this.settingsMenu.nativeElement.contains(event.target))
    ) {
      this.isSettingsMenuOpen.set(false);
    }

    // Close Color Picker popover if clicked outside trigger and menu
    if (
      this.isColorPickerOpen() &&
      this.colorPickerTrigger &&
      !this.colorPickerTrigger.nativeElement.contains(event.target) &&
      (!this.colorPickerMenu ||
        !this.colorPickerMenu.nativeElement.contains(event.target))
    ) {
      this.isColorPickerOpen.set(false);
    }
  }

  @HostListener('document:keydown.escape')
  onEscapeKey(): void {
    if (this.isColorPickerOpen()) {
      this.isColorPickerOpen.set(false);
      this.colorPickerTrigger?.nativeElement?.focus();
    }
  }

  // All possible resolutions
  readonly ALL_RESOLUTIONS: ResolutionTier[] = ['1K', '2K', '4K', '8K'];

  // --- Logic moved from VideoComponent ---

  promptText = signal<string>('');

  // Menu open/close states
  isModeMenuOpen = signal<boolean>(false);
  isSettingsMenuOpen = signal<boolean>(false);
  isColorPickerOpen = signal<boolean>(false);
  isEyeDropperActive = signal<boolean>(false);
  customColorHex = signal<string>('#4285F4');
  isSettingsDropdownOpen = signal<
    'aspect' | 'outputs' | 'model' | 'resolution' | 'duration' | null
  >(null);
  selectedMode = signal<string>('Text to Video');
  selectedPreset = signal<string>('');
  selectedResolution = signal<ResolutionTier>('1K');
  selectedDuration = signal<number>(4);

  supportedResolutions = signal<ResolutionTier[]>([]);

  // --- Computed Values ---
  isExtendVideo = computed(() => this.selectedMode() === 'Extend Video');
  isConcatenateVideo = computed(
    () => this.selectedMode() === 'Concatenate Video',
  );
  isFramesToVideo = computed(() => this.selectedMode() === 'Frames to Video');
  isIngredientsToVideo = computed(
    () => this.selectedMode() === 'Ingredients to Video',
  );
  isIngredientsToImage = computed(
    () => this.selectedMode() === 'Ingredients to Image',
  );
  isTextToVideo = computed(() => this.selectedMode() === 'Text to Video');
  isVideoToImage = computed(() => this.selectedMode() === 'Video to Image');
  isImageMode = computed(() => this.selectedMode().includes('Image'));
  isAudioMode = computed(() => /audio|music|speech/i.test(this.selectedMode()));
  effectivePlaceholder = computed(() => {
    if (this.placeholderSignal()) return this.placeholderSignal();
    if (this.isConcatenateVideo()) return 'Prompt not needed for concatenation';
    if (this.isImageMode()) return 'Generate an image with text...';
    if (this.isAudioMode()) return 'Describe the audio to generate...';
    return 'Generate a video with text...';
  });
  canEditImgSlot = computed(
    () => !this.isExtendVideo() && !this.isConcatenateVideo(),
  );
  hasAspectRatioOptions = computed(() => {
    if (!this.showAspectRatioSignal()) return false;
    const model = this.getSelectedModelObject();
    return model
      ? (model.capabilities?.supportedAspectRatios ?? []).length > 0
      : true;
  });
  canShowReferenceImages = computed(() => {
    const maxRefs =
      this.getSelectedModelObject()?.capabilities?.maxReferenceImages ?? 0;
    return (
      maxRefs > 0 &&
      (this.isIngredientsToVideo() ||
        this.isIngredientsToImage() ||
        this.allowReferenceImagesSignal())
    );
  });
  canShowReferenceAudio = computed(
    () =>
      this.allowReferenceAudioSignal() &&
      Boolean(
        this.getSelectedModelObject()?.capabilities?.supportsAudioReference,
      ),
  );
  hasResolutionOptions = computed(() => this.supportedResolutions().length > 0);
  visibleResolutions = computed<ResolutionTier[]>(() => {
    const supported = this.supportedResolutions();
    return this.ALL_RESOLUTIONS.filter(
      r => r !== '8K' || supported.includes('8K'),
    );
  });
  is8kResolution = computed(() => this.selectedResolution() === '8K');
  effectiveOutputs = computed(() =>
    this.is8kResolution() ? 1 : this.outputsSignal(),
  );
  isNanoBanana3Selected = computed(() => {
    const activeModel = this.getSelectedModelObject();
    return isNanoBanana3Model(
      activeModel?.value ?? this.selectedGenerationModelSignal(),
    );
  });
  canUseExternalVideoUrl = computed(() => !this.isNanoBanana3Selected());
  hasDurationOptions = computed(
    () =>
      (this.getSelectedModelObject()?.capabilities?.supportedDurations ?? [])
        .length > 0,
  );

  youtubeVideoId = computed(() =>
    extractYouTubeVideoId(this.externalUrlSignal()),
  );

  youtubeThumbnailUrl = computed(() =>
    getYouTubeThumbnailUrl(this.youtubeVideoId()),
  );

  normalizedBrandColors = computed<string[]>(() => {
    const seen = new Set<string>();
    const result: string[] = [];
    for (const raw of this.brandColorsSignal()) {
      const hex = this.normalizeHexColor(raw);
      if (hex && !seen.has(hex)) {
        seen.add(hex);
        result.push(hex);
      }
    }
    return result;
  });

  get supportsEyeDropper(): boolean {
    return typeof window !== 'undefined' && 'EyeDropper' in window;
  }

  // --- Lifecycle Hooks ---
  ngOnInit(): void {
    this.updateSupportedResolutions();
    this.syncSelectedDuration(true);
    this.hasInitialized = true;
  }

  ngOnChanges(changes: SimpleChanges): void {
    if (
      ('isLoading' in changes && this.isLoading) ||
      ('showColorPicker' in changes && !this.showColorPicker)
    ) {
      this.isColorPickerOpen.set(false);
    }

    const relevantKeys = [
      'mode',
      'selectedGenerationModel',
      'resolution',
      'outputs',
      'duration',
      'image1Preview',
      'image2Preview',
    ];
    const changedRelevant = relevantKeys.filter(key => key in changes);
    if (changedRelevant.length === 0) {
      return;
    }

    if ('selectedGenerationModel' in changes || 'mode' in changes) {
      this.updateSupportedResolutions();
    }

    if ('resolution' in changes || 'outputs' in changes) {
      this.syncOutputsForResolution();
    }

    const isInitialChange =
      !this.hasInitialized ||
      changedRelevant.some(key => changes[key].isFirstChange());
    this.syncSelectedDuration(isInitialChange);
  }

  ngOnDestroy(): void {
    this.isDestroyed = true;
    if (this.resolutionTimeoutId) {
      clearTimeout(this.resolutionTimeoutId);
    }
    if (this.durationTimeoutId) {
      clearTimeout(this.durationTimeoutId);
    }
    if (this.outputsTimeoutId) {
      clearTimeout(this.outputsTimeoutId);
    }
    if (this.externalUrlTimeoutId) {
      clearTimeout(this.externalUrlTimeoutId);
    }
    if (this.caretTimeoutId) {
      clearTimeout(this.caretTimeoutId);
      this.caretTimeoutId = null;
    }
  }

  // --- Event Handlers ---

  onPromptInput(event: Event) {
    const target = event.target as HTMLTextAreaElement;
    this.promptChanged.emit(target.value);
  }

  /**
   * Handles Ctrl+Enter inside the prompt and stops it here: Home and Video
   * also listen for Ctrl+Enter on `window`, so a bubbling event would start a
   * second generation.
   */
  onPromptCtrlEnter(event: Event): void {
    event.preventDefault();
    event.stopPropagation();
    if (!this.isLoading && !this.isConcatenateVideo()) {
      this.generateClicked.emit();
    }
  }

  onEditOverlayClick(num?: NumPos, index?: number, ref?: ReferenceImage): void {
    if (num) {
      this.editImage.emit({num});
    } else if (index !== undefined && ref) {
      this.editReferenceImage.emit({index, ref});
    }
  }

  // --- Menu Toggles ---

  toggleModeMenu() {
    this.isModeMenuOpen.set(!this.isModeMenuOpen());
    this.isSettingsMenuOpen.set(false);
    this.isColorPickerOpen.set(false);
  }

  toggleSettingsMenu() {
    this.isSettingsMenuOpen.set(!this.isSettingsMenuOpen());
    this.isModeMenuOpen.set(false);
    this.isColorPickerOpen.set(false);
    this.isSettingsDropdownOpen.set(null); // Close inner dropdowns
  }

  toggleColorPicker(event?: Event): void {
    event?.stopPropagation();
    if (!this.showColorPicker || this.isLoading || this.isConcatenateVideo()) {
      this.isColorPickerOpen.set(false);
      return;
    }
    const nextOpen = !this.isColorPickerOpen();
    this.isColorPickerOpen.set(nextOpen);
    if (nextOpen) {
      this.isModeMenuOpen.set(false);
      this.isSettingsMenuOpen.set(false);
      this.isSettingsDropdownOpen.set(null);
      this.colorPickerOpened.emit();
    }
  }

  normalizeHexColor(raw: unknown): string | null {
    if (typeof raw !== 'string') {
      return null;
    }
    const trimmed = raw.trim();
    const match = /^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.exec(trimmed);
    if (!match) {
      return null;
    }
    const digits = match[1].toUpperCase();
    const expanded =
      digits.length === 3
        ? digits
            .split('')
            .map(ch => ch + ch)
            .join('')
        : digits;
    return `#${expanded}`;
  }

  onCustomColorInput(event: Event): void {
    const target = event.target as HTMLInputElement | null;
    const normalized = this.normalizeHexColor(target?.value);
    if (normalized) {
      this.customColorHex.set(normalized);
    }
  }

  insertColorHex(rawHex: string): void {
    if (this.isDestroyed || this.isLoading || this.isConcatenateVideo()) {
      return;
    }
    const normalized = this.normalizeHexColor(rawHex);
    if (!normalized) {
      return;
    }
    const textarea = this.promptTextarea?.nativeElement;
    const currentPrompt = this.prompt ?? '';
    const start = Math.max(
      0,
      Math.min(
        textarea?.selectionStart ?? currentPrompt.length,
        currentPrompt.length,
      ),
    );
    const end = Math.max(
      start,
      Math.min(textarea?.selectionEnd ?? start, currentPrompt.length),
    );
    const before = currentPrompt.slice(0, start);
    const after = currentPrompt.slice(end);
    const leadingSpace =
      before.length > 0 && !/[\s([]$/.test(before) ? ' ' : '';
    const trailingSpace =
      after.length > 0 && !/^[\s.,!?;:)\]]/.test(after) ? ' ' : '';
    const insertion = `${leadingSpace}${normalized}${trailingSpace}`;
    const nextPrompt = `${before}${insertion}${after}`;
    const caretPos = before.length + leadingSpace.length + normalized.length;

    this.prompt = nextPrompt;
    this.isColorPickerOpen.set(false);

    if (textarea) {
      textarea.value = nextPrompt;
      textarea.focus();
      textarea.setSelectionRange(caretPos, caretPos);
    }

    this.promptChanged.emit(nextPrompt);

    if (textarea) {
      if (this.caretTimeoutId) {
        clearTimeout(this.caretTimeoutId);
      }
      this.caretTimeoutId = setTimeout(() => {
        this.caretTimeoutId = null;
        if (
          !this.isDestroyed &&
          textarea.value === nextPrompt &&
          document.activeElement === textarea
        ) {
          textarea.setSelectionRange(caretPos, caretPos);
        }
      }, 0);
    }
  }

  async openEyeDropper(): Promise<void> {
    if (
      !this.supportsEyeDropper ||
      this.isEyeDropperActive() ||
      this.isDestroyed ||
      this.isLoading ||
      this.isConcatenateVideo()
    ) {
      return;
    }
    const EyeDropperCtor = (
      window as unknown as {
        EyeDropper?: new () => {open: () => Promise<{sRGBHex?: string}>};
      }
    ).EyeDropper;
    if (!EyeDropperCtor) {
      return;
    }

    this.isEyeDropperActive.set(true);
    try {
      const eyeDropper = new EyeDropperCtor();
      const result = await eyeDropper.open();
      if (this.isDestroyed || this.isLoading || this.isConcatenateVideo()) {
        return;
      }
      const normalized = this.normalizeHexColor(result?.sRGBHex);
      if (normalized) {
        this.customColorHex.set(normalized);
        this.insertColorHex(normalized);
      }
    } catch (err: unknown) {
      if (this.isDestroyed) {
        return;
      }
      const errName =
        err && typeof err === 'object' && 'name' in err
          ? String((err as {name?: unknown}).name)
          : '';
      if (errName !== 'AbortError') {
        this.snackBar.open(
          'Unable to sample a color from the screen.',
          'Close',
          {duration: 3000},
        );
      }
    } finally {
      if (!this.isDestroyed) {
        this.isEyeDropperActive.set(false);
      }
    }
  }

  // --- Select Handlers ---

  selectMode(mode: string) {
    const oldMode = this.selectedMode();
    this.selectedMode.set(mode);
    this.modeChanged.emit(mode);
    this.isModeMenuOpen.set(false);

    // Call the centralized update method and explicitly pass modeChanged=true
    this.updateSupportedResolutions(
      undefined,
      oldMode !== '' && oldMode !== mode,
    );

    this.syncSelectedDuration(oldMode === mode);
  }

  selectResolution(resolution: ResolutionTier, model?: any) {
    if (!this.supportedResolutions().includes(resolution)) return;

    this.selectedResolution.set(resolution);
    this.resolutionChanged.emit(resolution);
    this.isSettingsDropdownOpen.set(null);

    if (resolution === '8K' && this.outputs > 1) {
      this.outputs = 1;
      this.outputsChanged.emit(1);
    }

    if (resolution !== '1K') {
      const longest = this.getSelectedModelDurations(model).at(-1);
      if (longest) this.selectDuration(longest);
    }
  }

  selectDuration(duration: number) {
    this.selectedDuration.set(duration);
    this.durationChanged.emit(duration);
    this.isSettingsDropdownOpen.set(null);
  }

  selectNewAspectRatio(ratio: string) {
    this.aspectRatioChanged.emit(ratio);
    this.isSettingsDropdownOpen.set(null);
  }

  getAspectRatioIcon(aspectRatio: string): string {
    if (!aspectRatio) return 'crop_landscape';
    const matched = this.aspectRatioOptions?.find(
      o => o.viewValue === aspectRatio || o.value === aspectRatio,
    );
    if (matched && matched.icon) {
      return matched.icon;
    }
    const lowerRatio = aspectRatio.toLowerCase();
    if (lowerRatio.includes('auto')) {
      return 'hdr_auto';
    }
    if (lowerRatio.includes('1:1') || lowerRatio.includes('square')) {
      return 'crop_square';
    }
    return aspectRatio.includes('16:9') ? 'crop_landscape' : 'crop_portrait';
  }

  selectOutputs(count: number) {
    const effectiveCount =
      this.is8kResolution() || this.isOmniModel() ? 1 : count;
    this.outputs = effectiveCount;
    this.outputsChanged.emit(effectiveCount);
    this.isSettingsDropdownOpen.set(null);
  }

  onOpenVideoUrlInputForReference(): void {
    if (!this.canUseExternalVideoUrl() || this.externalUrl) {
      return;
    }
    this.openVideoUrlInputForReference.emit();
  }

  // Triggered from internal dropdown
  selectInternalModel(model: any) {
    if (this.isVideoToImage() && !model?.capabilities?.supportsVideoReference) {
      return;
    }
    this.isSettingsDropdownOpen.set(null);
    if (
      isNanoBanana3Model(model?.value ?? model?.viewValue) &&
      this._externalUrl
    ) {
      this._externalUrl = null;
      this.externalUrlSignal.set(null);
      this.clearExternalUrl.emit();
    }
    this.modelSelected.emit(model);

    this.updateSupportedResolutions(model);
    this.syncSelectedDuration(false, model);
  }

  selectPreset(preset: string) {
    this.selectedPreset.set(preset);
  }

  getSelectedModelObject(): GenerationModelConfig | undefined {
    const selected = this.selectedGenerationModelSignal();
    const models = this.generationModelsSignal();
    return (
      models.find(m => m.viewValue === selected) ??
      models.find(m => m.value === selected)
    );
  }

  isOmniModel(model?: any): boolean {
    const activeModel = model || this.getSelectedModelObject();
    return isGeminiOmniModel(activeModel?.value || activeModel?.viewValue);
  }

  getSelectedModelResolutions(model?: any): ResolutionTier[] {
    const activeModel = model || this.getSelectedModelObject();
    if (this.isExtendVideo()) {
      const smallest = activeModel?.capabilities?.supportedResolutions?.[0];
      return smallest ? [smallest] : [];
    }
    return activeModel?.capabilities?.supportedResolutions ?? [];
  }

  getSelectedModelDurations(model?: any): number[] {
    const activeModel = model || this.getSelectedModelObject();
    const effectiveResolution =
      (activeModel?.capabilities?.supportedResolutions?.length ?? 0) === 0
        ? '1K'
        : this.selectedResolution();
    return getSupportedModelDurations(
      activeModel,
      this.selectedMode(),
      effectiveResolution,
      Boolean(this.image2Preview),
    );
  }

  private syncSelectedDuration(suppressNotice = false, model?: any): void {
    const supportedDurations = this.getSelectedModelDurations(model);
    if (
      supportedDurations.length === 0 ||
      supportedDurations.includes(this.selectedDuration())
    ) {
      return;
    }

    const fallbackDuration = supportedDurations.at(-1);
    if (!fallbackDuration) {
      return;
    }

    const previousDuration = this.selectedDuration();
    this.selectedDuration.set(fallbackDuration);

    if (this.durationTimeoutId) {
      clearTimeout(this.durationTimeoutId);
    }
    this.durationTimeoutId = setTimeout(() => {
      this.durationChanged.emit(fallbackDuration);
    });

    if (!suppressNotice && previousDuration > fallbackDuration) {
      const reason =
        this.selectedMode() === 'Frames to Video' && Boolean(this.image2Preview)
          ? 'when using an end frame'
          : `for ${this.selectedMode()} mode`;
      this.snackBar.open(
        `Duration adjusted to ${fallbackDuration}s ${reason}.`,
        'Close',
        {duration: 4000},
      );
    }
  }

  isVideoPreviewUrl(url?: string | null, defaultToVideo = false): boolean {
    if (!url) return false;
    if (url.startsWith('data:image/')) return false;
    if (url.startsWith('data:video/')) return true;
    const lowerUrl = url.toLowerCase();
    if (lowerUrl.includes('presignedthumbnailurls')) return false;
    const cleanPath = lowerUrl.split('?')[0].split('#')[0];
    if (/\.(png|webp|jpg|jpeg|gif|avif|svg)$/.test(cleanPath)) return false;
    if (/\.(mp4|mov|webm|mpeg|mpg|avi|mkv|m4v)$/.test(cleanPath)) return true;
    return defaultToVideo;
  }

  private updateSupportedResolutions(model?: any, modeChanged = false) {
    const supported = this.getSelectedModelResolutions(model);
    this.supportedResolutions.set(supported);

    const activeModel = model || this.getSelectedModelObject();

    // Notify user if resolution was artificially restricted by the current mode
    if (
      activeModel &&
      activeModel.capabilities?.supportedResolutions?.length > 1 &&
      supported.length === 1
    ) {
      if (
        model ||
        modeChanged ||
        !supported.includes(this.selectedResolution())
      ) {
        this.snackBar.open(
          `For ${this.selectedMode()} mode, ${activeModel.viewValue} supports only ${supported[0]} resolution.`,
          'Close',
          {duration: 5000},
        );
      }
    }

    if (supported.length === 0 && this.selectedResolution() !== '1K') {
      this.selectedResolution.set('1K');
      if (this.resolutionTimeoutId) clearTimeout(this.resolutionTimeoutId);
      this.resolutionTimeoutId = setTimeout(() =>
        this.resolutionChanged.emit('1K'),
      );
    } else if (
      supported.length > 0 &&
      !supported.includes(this.selectedResolution())
    ) {
      const preferred = activeModel?.capabilities?.defaultResolution;
      const fallbackResolution =
        preferred && supported.includes(preferred) ? preferred : supported[0];
      this.selectedResolution.set(fallbackResolution);
      // Defer event emission to avoid ExpressionChangedAfterItHasBeenCheckedError in parent during change detection
      if (this.resolutionTimeoutId) clearTimeout(this.resolutionTimeoutId);
      this.resolutionTimeoutId = setTimeout(() =>
        this.resolutionChanged.emit(fallbackResolution),
      );
    }
  }

  private syncOutputsForResolution(): void {
    if (this.selectedResolution() === '8K' && this._outputs > 1) {
      this.outputs = 1;
      if (this.outputsTimeoutId) {
        clearTimeout(this.outputsTimeoutId);
      }
      this.outputsTimeoutId = setTimeout(() => {
        this.outputsChanged.emit(1);
      });
    }
  }

  private clearExternalUrlIfUnsupported(): void {
    if (this.isNanoBanana3Selected() && this._externalUrl) {
      this._externalUrl = null;
      this.externalUrlSignal.set(null);
      this.scheduleClearExternalUrl();
    }
  }

  private scheduleClearExternalUrl(): void {
    if (this.externalUrlTimeoutId) {
      clearTimeout(this.externalUrlTimeoutId);
    }
    this.externalUrlTimeoutId = setTimeout(() => {
      this.clearExternalUrl.emit();
    });
  }
}
