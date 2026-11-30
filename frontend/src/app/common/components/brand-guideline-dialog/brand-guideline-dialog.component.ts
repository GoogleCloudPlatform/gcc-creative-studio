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
import {Component, Inject} from '@angular/core';
import {FormBuilder, FormGroup, Validators} from '@angular/forms';
import {MAT_DIALOG_DATA, MatDialogRef} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {
  BRAND_GUIDELINE_CATEGORIES,
  BrandGuidelineModel,
} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../../../utils/handleMessageSnackbar';

export interface BrandGuidelineDialogData {
  workspaceId: number;
  guideline: BrandGuidelineModel | null;
  canEdit: boolean;
  showStudioActions?: boolean;
  allowDefaultToggle?: boolean;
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

export type BrandGuidelineDialogResult =
  | BrandGuidelineDialogUploadResult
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
  form: FormGroup;
  isUploading = false;
  isEditing = false;
  isReplacing = false;
  fileName: string | null = null;
  isToneOfVoiceExpanded = false;
  isVisualStyleExpanded = false;
  toneOfVoicePreview = '';
  visualStylePreview = '';

  constructor(
    public dialogRef: MatDialogRef<BrandGuidelineDialogComponent>,
    @Inject(MAT_DIALOG_DATA) public data: BrandGuidelineDialogData,
    private fb: FormBuilder,
    private snackBar: MatSnackBar,
    private clipboard: Clipboard,
  ) {
    this.isEditing = !!this.data.guideline;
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

    const tags = (raw.tagsText ?? '')
      .split(',')
      .map((t: string) => t.trim())
      .filter(Boolean);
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
    this.isReplacing = true;
    this.isEditing = false;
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
