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

import {Clipboard} from '@angular/cdk/clipboard';
import {Component, Inject, computed, signal} from '@angular/core';
import {FormBuilder, FormGroup, Validators} from '@angular/forms';
import {MAT_DIALOG_DATA, MatDialogRef} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {
  BRAND_GUIDELINE_CATEGORIES,
  BrandFieldSource,
  BrandGuidelineModel,
  BrandInheritableField,
  BrandInheritanceMode,
  CreateManualBrandGuidelinePayload,
  UpdateBrandGuidelinePayload,
} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../../../utils/handleMessageSnackbar';

const HEX_COLOR_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
const MAX_PALETTE_COLORS = 32;
const MAX_BRAND_DONTS = 30;
const MAX_BRAND_DONT_LENGTH = 120;
const MAX_MEDIUM_GUIDANCE_LENGTH = 2500;

export type BrandMediumTabKey = 'image' | 'video' | 'audio' | 'copy';

export interface BrandMediumTab {
  key: BrandMediumTabKey;
  label: string;
  content: string;
}

export type BrandGuidelineDialogMode =
  | 'view'
  | 'upload'
  | 'manual'
  | 'edit'
  | 'replace';

export interface BrandGuidelineDialogData {
  workspaceId: number;
  guideline: BrandGuidelineModel | null;
  parentGuideline?: BrandGuidelineModel | null;
  canEdit: boolean;
  showStudioActions?: boolean;
  allowDefaultToggle?: boolean;
  initialMode?: 'view' | 'upload' | 'manual' | 'edit';
}

export interface BrandGuidelineDialogUploadResult {
  name: string;
  file: File;
  description?: string;
  category?: string;
  tags?: string[];
  isDefault?: boolean;
  replaceGuidelineId?: number;
  parentGuidelineId?: number;
}

export interface BrandGuidelineDialogManualResult {
  manualCreate: CreateManualBrandGuidelinePayload;
}

export interface BrandGuidelineDialogEditResult {
  inlineEdit: UpdateBrandGuidelinePayload;
}

export type BrandGuidelineDialogResult =
  | BrandGuidelineDialogUploadResult
  | BrandGuidelineDialogManualResult
  | BrandGuidelineDialogEditResult
  | {delete: true}
  | {setDefault: true}
  | {detach: true}
  | {createSubGuideline: true}
  | {useIn: 'image' | 'video' | 'audio'};

@Component({
  selector: 'app-brand-guideline-dialog',
  templateUrl: './brand-guideline-dialog.component.html',
  styleUrls: ['./brand-guideline-dialog.component.scss'],
})
export class BrandGuidelineDialogComponent {
  readonly categories = BRAND_GUIDELINE_CATEGORIES;
  readonly JobStatus = JobStatus;
  readonly maxPaletteColors = MAX_PALETTE_COLORS;
  readonly maxBrandDonts = MAX_BRAND_DONTS;
  readonly maxBrandDontLength = MAX_BRAND_DONT_LENGTH;
  readonly maxMediumGuidanceLength = MAX_MEDIUM_GUIDANCE_LENGTH;

  readonly dialogMode = signal<BrandGuidelineDialogMode>('upload');
  readonly paletteColors = signal<string[]>([]);
  readonly colorPickerValue = signal<string>('#1A73E8');
  readonly hexInput = signal<string>('');
  readonly hexError = signal<string | null>(null);

  readonly brandDonts = signal<string[]>([]);
  readonly dontInput = signal<string>('');
  readonly dontError = signal<string | null>(null);
  readonly isBrandDontsExpanded = signal<boolean>(false);
  readonly maxCollapsedDonts = 6;
  readonly showMediumDirectives = signal<boolean>(false);
  readonly selectedMediumTab = signal<BrandMediumTabKey>('image');
  readonly previewEffective = signal<boolean>(true);
  readonly inheritanceModes = signal<Record<string, BrandInheritanceMode>>({});
  readonly inheritanceModeOptions: ReadonlyArray<{
    value: BrandInheritanceMode;
    label: string;
  }> = [
    {value: 'inherit', label: 'Inherit'},
    {value: 'extend', label: 'Extend'},
    {value: 'override', label: 'Override'},
  ];
  readonly mediumFieldConfigs: ReadonlyArray<{
    field: Exclude<
      BrandInheritableField,
      'color_palette' | 'visual_style_summary' | 'tone_of_voice_summary'
    >;
    controlName: string;
    label: string;
    rows: number;
    placeholder: string;
  }> = [
    {
      field: 'image_guidance',
      controlName: 'imageGuidance',
      label: 'Image Prompt Guidance',
      rows: 3,
      placeholder:
        'Concise (~120–250 words) still-image directives: lighting, framing, textures, photography style...',
    },
    {
      field: 'video_guidance',
      controlName: 'videoGuidance',
      label: 'Video Prompt Guidance',
      rows: 3,
      placeholder:
        'Concise (~120–250 words) video directives: camera motion, pacing, lighting transitions, cinematic mood...',
    },
    {
      field: 'audio_guidance',
      controlName: 'audioGuidance',
      label: 'Audio Prompt Guidance',
      rows: 2,
      placeholder:
        'Concise sonic identity rules: musical mood, tempo, instrumentation, narrator persona...',
    },
    {
      field: 'copy_guidance',
      controlName: 'copyGuidance',
      label: 'Copywriting Prompt Guidance',
      rows: 2,
      placeholder:
        'Concise copywriting rules: brand vocabulary, phrasing, mandatory disclaimers...',
    },
  ];

  readonly isSubGuideline = computed<boolean>(() =>
    Boolean(
      this.data.guideline?.parentGuidelineId || this.data.parentGuideline,
    ),
  );

  readonly parentGuidelineName = computed<string | null>(
    () =>
      this.data.guideline?.parentGuidelineName ??
      this.data.parentGuideline?.name ??
      null,
  );

  readonly hasEffectivePreview = computed<boolean>(() =>
    Boolean(this.data.guideline?.effective),
  );

  readonly useEffectiveView = computed<boolean>(
    () => this.hasEffectivePreview() && this.previewEffective(),
  );

  readonly displayColorPalette = computed<string[]>(() => {
    const kit = this.data.guideline;
    if (!kit) return [];
    return this.useEffectiveView()
      ? (kit.effective?.colorPalette ?? [])
      : (kit.colorPalette ?? []);
  });

  readonly displayBrandDonts = computed<string[]>(() => {
    const kit = this.data.guideline;
    if (!kit) return [];
    return this.useEffectiveView()
      ? (kit.effective?.brandDonts ?? [])
      : (kit.brandDonts ?? []);
  });

  readonly displayVisualStyle = computed<string>(() => {
    const kit = this.data.guideline;
    if (!kit) return '';
    return this.useEffectiveView()
      ? (kit.effective?.visualStyleSummary ?? '')
      : (kit.visualStyleSummary ?? '');
  });

  readonly displayToneOfVoice = computed<string>(() => {
    const kit = this.data.guideline;
    if (!kit) return '';
    return this.useEffectiveView()
      ? (kit.effective?.toneOfVoiceSummary ?? '')
      : (kit.toneOfVoiceSummary ?? '');
  });

  readonly visibleBrandDonts = computed<string[]>(() => {
    const all = this.displayBrandDonts();
    if (this.isBrandDontsExpanded() || all.length <= this.maxCollapsedDonts) {
      return all;
    }
    return all.slice(0, this.maxCollapsedDonts);
  });

  readonly hiddenBrandDontsCount = computed<number>(() => {
    const total = this.displayBrandDonts().length;
    return this.isBrandDontsExpanded()
      ? 0
      : Math.max(0, total - this.maxCollapsedDonts);
  });

  readonly availableMediumTabs = computed<BrandMediumTab[]>(() => {
    const kit = this.data.guideline;
    if (!kit) {
      return [];
    }
    const source =
      this.useEffectiveView() && kit.effective ? kit.effective : kit;
    const candidates: Array<{
      key: BrandMediumTabKey;
      label: string;
      content: string | null | undefined;
    }> = [
      {key: 'image', label: 'Image', content: source.imageGuidance},
      {key: 'video', label: 'Video', content: source.videoGuidance},
      {key: 'audio', label: 'Audio', content: source.audioGuidance},
      {key: 'copy', label: 'Copy', content: source.copyGuidance},
    ];
    return candidates
      .filter(tab => Boolean((tab.content ?? '').trim()))
      .map(tab => ({
        key: tab.key,
        label: tab.label,
        content: (tab.content ?? '').trim(),
      }));
  });

  readonly activeMediumTabContent = computed<string>(() => {
    const tabs = this.availableMediumTabs();
    if (!tabs.length) {
      return '';
    }
    const selected = this.selectedMediumTab();
    const match = tabs.find(t => t.key === selected) ?? tabs[0];
    return match.content;
  });

  readonly activeMediumTabKey = computed<BrandMediumTabKey | null>(() => {
    const tabs = this.availableMediumTabs();
    if (!tabs.length) {
      return null;
    }
    const selected = this.selectedMediumTab();
    return tabs.some(t => t.key === selected) ? selected : tabs[0].key;
  });

  form: FormGroup;
  manualForm: FormGroup;
  isUploading = false;
  fileName: string | null = null;
  isToneOfVoiceExpanded = false;
  isVisualStyleExpanded = false;
  toneOfVoicePreview = '';
  visualStylePreview = '';

  /** True when showing the details view of an existing guideline. */
  get isEditing(): boolean {
    return this.dialogMode() === 'view';
  }

  /** True when replacing an existing guideline's PDF. */
  get isReplacing(): boolean {
    return this.dialogMode() === 'replace';
  }

  get isInlineEditMode(): boolean {
    return this.dialogMode() === 'edit';
  }

  get isManualCreateMode(): boolean {
    return this.dialogMode() === 'manual';
  }

  get populatedMediumDirectivesCount(): number {
    const fields = [
      'imageGuidance',
      'videoGuidance',
      'audioGuidance',
      'copyGuidance',
    ];
    return fields.filter(f =>
      Boolean((this.manualForm.get(f)?.value ?? '').trim()),
    ).length;
  }

  get hasManualContent(): boolean {
    if (this.isSubGuideline()) {
      return true;
    }
    const fields = [
      'toneOfVoiceSummary',
      'visualStyleSummary',
      'imageGuidance',
      'videoGuidance',
      'audioGuidance',
      'copyGuidance',
    ];
    return fields.some(f =>
      Boolean((this.manualForm.get(f)?.value ?? '').trim()),
    );
  }

  get canSubmitManualOrEdit(): boolean {
    return (
      this.data.canEdit &&
      this.manualForm.valid &&
      this.hasManualContent &&
      !this.isUploading
    );
  }

  constructor(
    public dialogRef: MatDialogRef<BrandGuidelineDialogComponent>,
    @Inject(MAT_DIALOG_DATA) public data: BrandGuidelineDialogData,
    private fb: FormBuilder,
    private snackBar: MatSnackBar,
    private clipboard: Clipboard,
  ) {
    this.toneOfVoicePreview = this.getCollapsedPreview(
      this.data.guideline?.toneOfVoiceSummary,
    );
    this.visualStylePreview = this.getCollapsedPreview(
      this.data.guideline?.visualStyleSummary,
    );
    this.form = this.fb.group({
      name: [
        '',
        [
          Validators.required,
          Validators.minLength(3),
          Validators.maxLength(100),
        ],
      ],
      category: [''],
      description: ['', [Validators.maxLength(500)]],
      tagsText: [''],
      isDefault: [false],
      file: [null, Validators.required],
    });

    this.manualForm = this.fb.group({
      name: [
        '',
        [
          Validators.required,
          Validators.minLength(3),
          Validators.maxLength(100),
        ],
      ],
      category: [''],
      description: ['', [Validators.maxLength(500)]],
      tagsText: [''],
      toneOfVoiceSummary: ['', [Validators.maxLength(20000)]],
      visualStyleSummary: ['', [Validators.maxLength(100000)]],
      imageGuidance: ['', [Validators.maxLength(MAX_MEDIUM_GUIDANCE_LENGTH)]],
      videoGuidance: ['', [Validators.maxLength(MAX_MEDIUM_GUIDANCE_LENGTH)]],
      audioGuidance: ['', [Validators.maxLength(MAX_MEDIUM_GUIDANCE_LENGTH)]],
      copyGuidance: ['', [Validators.maxLength(MAX_MEDIUM_GUIDANCE_LENGTH)]],
      isDefault: [false],
    });

    const firstTab = this.availableMediumTabs()[0];
    if (firstTab) {
      this.selectedMediumTab.set(firstTab.key);
    }

    if (this.data.guideline) {
      if (
        this.data.initialMode === 'edit' &&
        this.data.canEdit &&
        this.data.guideline.status === JobStatus.COMPLETED
      ) {
        this.startInlineEdit();
      } else {
        this.dialogMode.set('view');
      }
    } else if (this.data.initialMode === 'manual' && this.data.canEdit) {
      this.dialogMode.set('manual');
    } else {
      this.dialogMode.set('upload');
    }
  }

  selectMediumTab(key: BrandMediumTabKey): void {
    this.selectedMediumTab.set(key);
  }

  toggleMediumDirectives(): void {
    this.showMediumDirectives.update(v => !v);
  }

  setCreateTab(tab: 'upload' | 'manual'): void {
    if (!this.data.canEdit || this.data.guideline) return;
    if (tab === 'manual' && this.dialogMode() === 'upload') {
      // Carry over shared metadata fields if the user already started typing.
      const current = this.form.value;
      this.manualForm.patchValue({
        name: current.name || this.manualForm.value.name,
        category: current.category || this.manualForm.value.category,
        description: current.description || this.manualForm.value.description,
        tagsText: current.tagsText || this.manualForm.value.tagsText,
        isDefault: current.isDefault,
      });
    } else if (tab === 'upload' && this.dialogMode() === 'manual') {
      const current = this.manualForm.value;
      this.form.patchValue({
        name: current.name || this.form.value.name,
        category: current.category || this.form.value.category,
        description: current.description || this.form.value.description,
        tagsText: current.tagsText || this.form.value.tagsText,
        isDefault: current.isDefault,
      });
    }
    this.hexError.set(null);
    this.dontError.set(null);
    this.dialogMode.set(tab);
  }

  startInlineEdit(): void {
    if (
      !this.data.canEdit ||
      !this.data.guideline ||
      this.data.guideline.status !== JobStatus.COMPLETED
    ) {
      return;
    }
    const kit = this.data.guideline;
    this.manualForm.patchValue({
      name: kit.name ?? '',
      category: kit.category ?? '',
      description: kit.description ?? '',
      tagsText: (kit.tags ?? []).join(', '),
      toneOfVoiceSummary: kit.toneOfVoiceSummary ?? '',
      visualStyleSummary: kit.visualStyleSummary ?? '',
      imageGuidance: kit.imageGuidance ?? '',
      videoGuidance: kit.videoGuidance ?? '',
      audioGuidance: kit.audioGuidance ?? '',
      copyGuidance: kit.copyGuidance ?? '',
      isDefault: !!kit.isDefault,
    });
    this.paletteColors.set(
      (kit.colorPalette ?? []).map(c => this.normalizeHex(c) ?? c),
    );
    this.brandDonts.set([...(kit.brandDonts ?? [])]);
    this.inheritanceModes.set({
      ...((kit.inheritanceModes ?? {}) as Record<string, BrandInheritanceMode>),
    });
    this.hexInput.set('');
    this.hexError.set(null);
    this.dontInput.set('');
    this.dontError.set(null);
    this.showMediumDirectives.set(false);
    this.dialogMode.set('edit');
  }

  onColorPickerChange(value: string): void {
    this.colorPickerValue.set(value.toUpperCase());
    this.hexError.set(null);
  }

  onHexInputChange(value: string): void {
    this.hexInput.set(value);
    if (this.hexError()) {
      this.hexError.set(null);
    }
  }

  addColorFromPicker(): void {
    this.addColorHex(this.colorPickerValue());
  }

  addColorFromInput(event?: Event): void {
    if (event) {
      event.preventDefault();
    }
    const raw = this.hexInput().trim();
    if (!raw) {
      this.addColorFromPicker();
      return;
    }
    if (this.addColorHex(raw)) {
      this.hexInput.set('');
    }
  }

  removeColor(color: string): void {
    this.paletteColors.update(list => list.filter(c => c !== color));
    this.hexError.set(null);
  }

  onDontInputChange(value: string): void {
    this.dontInput.set(value);
    if (this.dontError()) {
      this.dontError.set(null);
    }
  }

  addBrandDont(event?: Event): void {
    if (event) {
      event.preventDefault();
    }
    const cleaned = this.dontInput().replace(/\s+/g, ' ').trim();
    if (!cleaned) {
      return;
    }
    if (cleaned.length > MAX_BRAND_DONT_LENGTH) {
      this.dontError.set(
        `Each rule must be ${MAX_BRAND_DONT_LENGTH} characters or fewer.`,
      );
      return;
    }
    const current = this.brandDonts();
    if (current.some(item => item.toLowerCase() === cleaned.toLowerCase())) {
      this.dontError.set(`"${cleaned}" is already in the list.`);
      return;
    }
    if (current.length >= MAX_BRAND_DONTS) {
      this.dontError.set(`Maximum of ${MAX_BRAND_DONTS} rules reached.`);
      return;
    }
    this.brandDonts.set([...current, cleaned]);
    this.dontInput.set('');
    this.dontError.set(null);
  }

  removeBrandDont(rule: string): void {
    this.brandDonts.update(list => list.filter(item => item !== rule));
    this.dontError.set(null);
  }

  private normalizeHex(raw: string): string | null {
    const trimmed = raw.trim();
    if (!trimmed) return null;
    const withHash = trimmed.startsWith('#') ? trimmed : `#${trimmed}`;
    if (!HEX_COLOR_RE.test(withHash)) {
      return null;
    }
    if (withHash.length === 4) {
      return `#${withHash[1]}${withHash[1]}${withHash[2]}${withHash[2]}${withHash[3]}${withHash[3]}`.toUpperCase();
    }
    return withHash.toUpperCase();
  }

  private addColorHex(raw: string): boolean {
    const normalized = this.normalizeHex(raw);
    if (!normalized) {
      this.hexError.set('Enter a valid hex color (e.g. #1A73E8 or #FFF).');
      return false;
    }
    const current = this.paletteColors();
    if (current.includes(normalized)) {
      this.hexError.set(`${normalized} is already in the palette.`);
      return false;
    }
    if (current.length >= MAX_PALETTE_COLORS) {
      this.hexError.set(`Maximum of ${MAX_PALETTE_COLORS} colors reached.`);
      return false;
    }
    this.paletteColors.set([...current, normalized]);
    this.colorPickerValue.set(normalized);
    this.hexError.set(null);
    return true;
  }

  private parseTags(tagsText: string | null | undefined): string[] {
    const seen = new Set<string>();
    const tags: string[] = [];
    for (const part of (tagsText ?? '').split(',')) {
      const cleaned = part.trim();
      if (cleaned && !seen.has(cleaned)) {
        seen.add(cleaned);
        tags.push(cleaned);
      }
    }
    return tags;
  }

  getCollapsedPreview(markdown: string | null | undefined): string {
    if (!markdown) return '';
    return markdown
      .replace(/^```[^\n]*$/gm, '')
      .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/^[ \t]*#{1,6}[ \t]+/gm, '')
      .replace(/^[ \t]*>[ \t]?/gm, '')
      .replace(/^[ \t]*(?:[-*_][ \t]*){3,}$/gm, '')
      .replace(/^\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)+\|?$/gm, '')
      .replace(/^[ \t]*(?:[-*+]|\d+\.)[ \t]+/gm, '')
      .replace(/`([^`\n]+)`/g, '$1')
      .replace(/~~([^~\n]+)~~/g, '$1')
      .replace(/\*\*(\S(?:[^*\n]*\S)?)\*\*/g, '$1')
      .replace(/(?<!\*)\*(\S(?:[^*\n]*\S)?)\*(?!\*)/g, '$1')
      .replace(/\*\*(\S(?:[^*\n]*\S)?)\*\*/g, '$1')
      .replace(/\*(\S(?:[^*\n]*\S)?)\*/g, '$1')
      .replace(/(^|[\s(])__([^\n]+?)__(?=[\s).,!?:;]|$)/g, '$1$2')
      .replace(/(^|[\s(])_([^_\n]+)_(?=[\s).,!?:;]|$)/g, '$1$2')
      .replace(/\|/g, ' ')
      .replace(/\\([\\`*_{}[\]()#+\-.!])/g, '$1')
      .replace(/\s+/g, ' ')
      .trim();
  }

  onFileSelected(event: Event): void {
    const input = event.target as HTMLInputElement;
    if (input.files && input.files.length > 0) {
      const file = input.files[0];
      const maxSize = 500 * 1024 * 1024; // 500MB
      if (file.size > maxSize) {
        handleErrorSnackbar(
          this.snackBar,
          {message: 'File size cannot exceed 500MB.'},
          'File Upload',
        );
        this.form.get('file')?.setValue(null);
        this.fileName = null;
        input.value = '';
        return;
      }

      this.form.patchValue({file: file});
      this.fileName = file.name;
      input.value = '';
    }
  }

  copyColor(color: string): void {
    this.clipboard.copy(color);
    handleSuccessSnackbar(this.snackBar, `Copied ${color}`);
  }

  onCancel(): void {
    if (
      (this.dialogMode() === 'edit' || this.dialogMode() === 'replace') &&
      this.data.guideline &&
      this.data.initialMode !== 'edit'
    ) {
      this.dialogMode.set('view');
      return;
    }
    this.dialogRef.close();
  }

  onUpload(): void {
    if (!this.data.canEdit) return;
    const raw = this.form.value;
    const result: BrandGuidelineDialogUploadResult = {
      name: (raw.name ?? '').trim(),
      file: raw.file,
    };

    const description = (raw.description ?? '').trim();
    if (description) {
      result.description = description;
    }

    const category = (raw.category ?? '').trim();
    if (category) {
      result.category = category;
    }

    const tags = this.parseTags(raw.tagsText);
    if (tags.length > 0) {
      result.tags = tags;
    }

    if (
      this.isReplacing ||
      this.form.get('isDefault')?.dirty ||
      raw.isDefault
    ) {
      result.isDefault = !!raw.isDefault;
    }

    if (this.isReplacing && this.data.guideline?.id) {
      result.replaceGuidelineId = this.data.guideline.id;
    } else if (this.data.parentGuideline?.id) {
      result.parentGuidelineId = this.data.parentGuideline.id;
    }

    this.dialogRef.close(result);
  }

  onSaveManualOrEdit(): void {
    if (!this.canSubmitManualOrEdit) return;
    const raw = this.manualForm.value;
    const name = (raw.name ?? '').trim();
    const description = (raw.description ?? '').trim() || null;
    const category = (raw.category ?? '').trim() || null;
    const tags = this.parseTags(raw.tagsText);
    const toneOfVoiceSummary = (raw.toneOfVoiceSummary ?? '').trim() || null;
    const visualStyleSummary = (raw.visualStyleSummary ?? '').trim() || null;
    const imageGuidance = (raw.imageGuidance ?? '').trim() || null;
    const videoGuidance = (raw.videoGuidance ?? '').trim() || null;
    const audioGuidance = (raw.audioGuidance ?? '').trim() || null;
    const copyGuidance = (raw.copyGuidance ?? '').trim() || null;
    const colorPalette = [...this.paletteColors()];
    const brandDonts = [...this.brandDonts()];
    const activeModes = this.isSubGuideline()
      ? {...this.inheritanceModes()}
      : undefined;

    if (this.dialogMode() === 'edit') {
      const inlineEdit: UpdateBrandGuidelinePayload = {
        name,
        description,
        category,
        tags,
        colorPalette,
        toneOfVoiceSummary,
        visualStyleSummary,
        brandDonts,
        imageGuidance,
        videoGuidance,
        audioGuidance,
        copyGuidance,
        ...(activeModes !== undefined ? {inheritanceModes: activeModes} : {}),
      };
      this.dialogRef.close({inlineEdit});
      return;
    }

    const manualCreate: CreateManualBrandGuidelinePayload = {
      workspaceId: this.data.workspaceId,
      name,
      description,
      category,
      tags,
      colorPalette,
      toneOfVoiceSummary,
      visualStyleSummary,
      brandDonts,
      imageGuidance,
      videoGuidance,
      audioGuidance,
      copyGuidance,
      ...(this.data.parentGuideline?.id
        ? {
            parentGuidelineId: this.data.parentGuideline.id,
            inheritanceModes: activeModes,
          }
        : {}),
    };
    if (this.manualForm.get('isDefault')?.dirty || raw.isDefault) {
      manualCreate.isDefault = !!raw.isDefault;
    }
    this.dialogRef.close({manualCreate});
  }

  onDelete(): void {
    if (!this.data.canEdit) return;
    this.dialogRef.close({delete: true});
  }

  onSetDefault(): void {
    if (!this.data.canEdit || !this.data.guideline) return;
    this.dialogRef.close({setDefault: true});
  }

  onDetach(): void {
    if (!this.data.canEdit || !this.data.guideline?.parentGuidelineId) return;
    this.dialogRef.close({detach: true});
  }

  onCreateSubGuideline(): void {
    if (
      !this.data.canEdit ||
      !this.data.guideline ||
      this.data.guideline.parentGuidelineId
    ) {
      return;
    }
    this.dialogRef.close({createSubGuideline: true});
  }

  setPreviewEffective(effective: boolean): void {
    this.previewEffective.set(effective);
  }

  getFieldSource(field: string): BrandFieldSource | null {
    return this.data.guideline?.effective?.fieldSources?.[field] ?? null;
  }

  getFieldSourceLabel(field: string): string | null {
    const source = this.getFieldSource(field);
    if (source === 'inherited') return 'Inherited';
    if (source === 'extended') return 'Extended';
    if (source === 'overridden') return 'Overridden';
    return null;
  }

  getActiveMediumFieldSource(): BrandFieldSource | null {
    const key = this.activeMediumTabKey();
    if (!key) return null;
    return this.getFieldSource(`${key}_guidance`);
  }

  getActiveMediumFieldSourceLabel(): string | null {
    const key = this.activeMediumTabKey();
    if (!key) return null;
    return this.getFieldSourceLabel(`${key}_guidance`);
  }

  getInheritanceMode(field: BrandInheritableField): BrandInheritanceMode {
    return this.inheritanceModes()[field] ?? 'inherit';
  }

  setInheritanceMode(
    field: BrandInheritableField,
    mode: BrandInheritanceMode,
  ): void {
    this.inheritanceModes.update(current => {
      const next = {...current};
      if (mode === 'inherit') {
        delete next[field];
      } else {
        next[field] = mode;
      }
      return next;
    });
  }

  getParentFieldPreview(
    field: Exclude<BrandInheritableField, 'color_palette'>,
  ): string {
    const parent = this.data.parentGuideline;
    if (!parent) return '';
    const map: Record<
      Exclude<BrandInheritableField, 'color_palette'>,
      string | null | undefined
    > = {
      visual_style_summary: parent.visualStyleSummary,
      tone_of_voice_summary: parent.toneOfVoiceSummary,
      image_guidance: parent.imageGuidance,
      video_guidance: parent.videoGuidance,
      audio_guidance: parent.audioGuidance,
      copy_guidance: parent.copyGuidance,
    };
    const preview = this.getCollapsedPreview(map[field]);
    if (!preview) return '';
    return preview.length > 180 ? `${preview.slice(0, 179).trim()}…` : preview;
  }

  onUseIn(target: 'image' | 'video' | 'audio'): void {
    this.dialogRef.close({useIn: target});
  }

  replaceGuideline(): void {
    if (!this.data.canEdit) return;
    this.dialogMode.set('replace');
    if (this.data.guideline) {
      this.form.patchValue({
        name: this.data.guideline.name ?? '',
        category: this.data.guideline.category ?? '',
        description: this.data.guideline.description ?? '',
        tagsText: (this.data.guideline.tags ?? []).join(', '),
        isDefault: !!this.data.guideline.isDefault,
      });
    }
  }

  toggleToneOfVoiceExpansion(): void {
    this.isToneOfVoiceExpanded = !this.isToneOfVoiceExpanded;
  }

  toggleVisualStyleExpansion(): void {
    this.isVisualStyleExpanded = !this.isVisualStyleExpanded;
  }

  toggleBrandDontsExpansion(): void {
    this.isBrandDontsExpanded.update(v => !v);
  }
}
