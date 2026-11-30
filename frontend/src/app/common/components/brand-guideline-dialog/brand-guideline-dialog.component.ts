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
import {Component, Inject, signal} from '@angular/core';
import {FormBuilder, FormGroup, Validators} from '@angular/forms';
import {MAT_DIALOG_DATA, MatDialogRef} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {
  BRAND_GUIDELINE_CATEGORIES,
  BrandGuidelineModel,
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

export type BrandGuidelineDialogMode =
  | 'view'
  | 'upload'
  | 'manual'
  | 'edit'
  | 'replace';

export interface BrandGuidelineDialogData {
  workspaceId: number;
  guideline: BrandGuidelineModel | null;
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
  | {useIn: 'image' | 'video'};

@Component({
  selector: 'app-brand-guideline-dialog',
  templateUrl: './brand-guideline-dialog.component.html',
  styleUrls: ['./brand-guideline-dialog.component.scss'],
})
export class BrandGuidelineDialogComponent {
  readonly categories = BRAND_GUIDELINE_CATEGORIES;
  readonly JobStatus = JobStatus;
  readonly maxPaletteColors = MAX_PALETTE_COLORS;

  readonly dialogMode = signal<BrandGuidelineDialogMode>('upload');
  readonly paletteColors = signal<string[]>([]);
  readonly colorPickerValue = signal<string>('#1A73E8');
  readonly hexInput = signal<string>('');
  readonly hexError = signal<string | null>(null);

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

  get hasManualContent(): boolean {
    const tone = (
      this.manualForm.get('toneOfVoiceSummary')?.value ?? ''
    ).trim();
    const visual = (
      this.manualForm.get('visualStyleSummary')?.value ?? ''
    ).trim();
    return Boolean(tone || visual);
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
      isDefault: [false],
    });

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
      isDefault: !!kit.isDefault,
    });
    this.paletteColors.set(
      (kit.colorPalette ?? []).map(c => this.normalizeHex(c) ?? c),
    );
    this.hexInput.set('');
    this.hexError.set(null);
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
    const colorPalette = [...this.paletteColors()];

    if (this.dialogMode() === 'edit') {
      const inlineEdit: UpdateBrandGuidelinePayload = {
        name,
        description,
        category,
        tags,
        colorPalette,
        toneOfVoiceSummary,
        visualStyleSummary,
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

  onUseIn(target: 'image' | 'video'): void {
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
}
