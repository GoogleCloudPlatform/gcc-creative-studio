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

import {Component, Inject} from '@angular/core';
import {FormBuilder, FormGroup, Validators} from '@angular/forms';
import {MAT_DIALOG_DATA, MatDialogRef} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {BrandGuidelineModel} from '../../models/brand-guideline.model';
import {handleErrorSnackbar} from '../../../utils/handleMessageSnackbar';

export interface BrandGuidelineDialogData {
  workspaceId: number;
  guideline: BrandGuidelineModel | null;
  canEdit: boolean;
}

@Component({
  selector: 'app-brand-guideline-dialog',
  templateUrl: './brand-guideline-dialog.component.html',
  styleUrls: ['./brand-guideline-dialog.component.scss'],
})
export class BrandGuidelineDialogComponent {
  form: FormGroup;
  isUploading = false;
  isEditing = false;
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
  ) {
    this.isEditing = !!this.data.guideline;
    this.toneOfVoicePreview = this.getCollapsedPreview(
      this.data.guideline?.toneOfVoiceSummary,
    );
    this.visualStylePreview = this.getCollapsedPreview(
      this.data.guideline?.visualStyleSummary,
    );
    this.form = this.fb.group({
      name: ['', [Validators.required, Validators.minLength(3)]],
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
        input.value = ''; // Reset file input to allow re-selection of the same file
        return;
      }

      this.form.patchValue({file: file});
      this.fileName = file.name;
      // Reset the input so the same file can be re-selected if needed.
      input.value = '';
    }
  }

  onCancel(): void {
    this.dialogRef.close();
  }

  onUpload(): void {
    if (!this.data.canEdit) return;
    this.dialogRef.close(this.form.value);
  }

  onDelete(): void {
    if (!this.data.canEdit) return;
    this.dialogRef.close({delete: true});
  }

  replaceGuideline(): void {
    if (!this.data.canEdit) return;
    this.isEditing = false;
  }

  toggleToneOfVoiceExpansion(): void {
    this.isToneOfVoiceExpanded = !this.isToneOfVoiceExpanded;
  }

  toggleVisualStyleExpansion(): void {
    this.isVisualStyleExpanded = !this.isVisualStyleExpanded;
  }
}
