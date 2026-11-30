/**
 * Copyright 2026 Google LLC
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

import {ClipboardModule} from '@angular/cdk/clipboard';
import {NO_ERRORS_SCHEMA} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {ReactiveFormsModule} from '@angular/forms';
import {MatButtonModule} from '@angular/material/button';
import {MatCheckboxModule} from '@angular/material/checkbox';
import {
  MAT_DIALOG_DATA,
  MatDialogModule,
  MatDialogRef,
} from '@angular/material/dialog';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatIconModule} from '@angular/material/icon';
import {MatInputModule} from '@angular/material/input';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {MatSelectModule} from '@angular/material/select';
import {MatSnackBar} from '@angular/material/snack-bar';
import {MatTooltipModule} from '@angular/material/tooltip';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {BrandGuidelineModel} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {
  BrandGuidelineDialogComponent,
  BrandGuidelineDialogData,
} from './brand-guideline-dialog.component';

describe('BrandGuidelineDialogComponent', () => {
  let fixture: ComponentFixture<BrandGuidelineDialogComponent>;
  let component: BrandGuidelineDialogComponent;
  let dialogRefSpy: jasmine.SpyObj<MatDialogRef<BrandGuidelineDialogComponent>>;
  let snackBarSpy: jasmine.SpyObj<MatSnackBar>;

  const sampleGuideline: BrandGuidelineModel = {
    id: 7,
    name: 'Brand Book',
    workspaceId: 3,
    sourcePdfGcsUris: ['gs://bucket/brand.pdf'],
    colorPalette: ['#112233'],
    toneOfVoiceSummary: 'Clear and confident.',
    visualStyleSummary: 'Minimal geometric.',
    presignedSourcePdfUrls: ['https://example.com/brand.pdf'],
    status: JobStatus.COMPLETED,
  };

  async function setup(data: BrandGuidelineDialogData): Promise<void> {
    dialogRefSpy = jasmine.createSpyObj<
      MatDialogRef<BrandGuidelineDialogComponent>
    >('MatDialogRef', ['close']);
    snackBarSpy = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);

    await TestBed.configureTestingModule({
      declarations: [BrandGuidelineDialogComponent],
      imports: [
        ClipboardModule,
        ReactiveFormsModule,
        NoopAnimationsModule,
        MatCheckboxModule,
        MatDialogModule,
        MatFormFieldModule,
        MatInputModule,
        MatButtonModule,
        MatIconModule,
        MatProgressSpinnerModule,
        MatSelectModule,
        MatTooltipModule,
      ],
      providers: [
        {provide: MatDialogRef, useValue: dialogRefSpy},
        {provide: MAT_DIALOG_DATA, useValue: data},
        {provide: MatSnackBar, useValue: snackBarSpy},
      ],
      schemas: [NO_ERRORS_SCHEMA],
    }).compileComponents();

    fixture = TestBed.createComponent(BrandGuidelineDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  function buttonLabels(): string[] {
    const buttons = Array.from(
      fixture.nativeElement.querySelectorAll('button'),
    ) as HTMLButtonElement[];
    return buttons.map(btn => btn.textContent?.trim() ?? '');
  }

  it('shows read-only empty state and blocks upload/delete/replace for non-editors when no guideline exists', async () => {
    await setup({workspaceId: 3, guideline: null, canEdit: false});

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.empty-read-only-state')?.textContent).toContain(
      'Only workspace owners and admins can upload or update brand guidelines.',
    );
    expect(el.querySelector('form')).toBeNull();
    expect(buttonLabels()).toEqual(['Close']);

    component.form.patchValue({
      name: 'Bypass Attempt',
      file: new File(['pdf'], 'brand.pdf', {type: 'application/pdf'}),
    });
    component.onUpload();
    component.onDelete();
    component.replaceGuideline();

    expect(dialogRefSpy.close).not.toHaveBeenCalled();
    expect(component.isEditing).toBeFalse();
  });

  it('shows upload form and submits validated guideline when canEdit is true and no guideline exists', async () => {
    await setup({workspaceId: 4, guideline: null, canEdit: true});

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.empty-read-only-state')).toBeNull();
    expect(el.querySelector('form')).not.toBeNull();
    expect(buttonLabels()).toContain('Upload');

    const file = new File(['pdf'], 'brand.pdf', {type: 'application/pdf'});
    component.form.patchValue({name: 'Acme Brand', file});
    component.onUpload();

    expect(dialogRefSpy.close).toHaveBeenCalledWith({
      name: 'Acme Brand',
      file,
    });

    component.onCancel();
    expect(dialogRefSpy.close).toHaveBeenCalledWith();
  });

  it('hides Delete and Replace actions in view mode when canEdit is false and blocks handlers', async () => {
    await setup({workspaceId: 3, guideline: sampleGuideline, canEdit: false});

    expect(buttonLabels()).not.toContain('Delete');
    expect(buttonLabels()).not.toContain('Replace');
    expect(buttonLabels()).toContain('Close');

    component.onDelete();
    component.replaceGuideline();
    expect(dialogRefSpy.close).not.toHaveBeenCalled();
    expect(component.isEditing).toBeTrue();
  });

  it('allows Delete and Replace actions in view mode when canEdit is true', async () => {
    await setup({workspaceId: 4, guideline: sampleGuideline, canEdit: true});

    expect(buttonLabels()).toContain('Delete');
    expect(buttonLabels()).toContain('Replace');

    component.onDelete();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({delete: true});

    component.replaceGuideline();
    fixture.detectChanges();
    expect(component.isEditing).toBeFalse();
    expect(fixture.nativeElement.querySelector('form')).not.toBeNull();

    const replacementFile = new File(['pdf'], 'v2.pdf', {
      type: 'application/pdf',
    });
    component.form.patchValue({
      name: 'Brand Book v2',
      category: 'Core Brand',
      description: 'Updated edition',
      tagsText: 'core, v2',
      isDefault: true,
      file: replacementFile,
    });
    component.onUpload();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({
      name: 'Brand Book v2',
      file: replacementFile,
      description: 'Updated edition',
      category: 'Core Brand',
      tags: ['core', 'v2'],
      isDefault: true,
      replaceGuidelineId: 7,
    });
  });

  it('supports Set as Default action for managers on non-default completed kits', async () => {
    await setup({
      workspaceId: 4,
      guideline: {...sampleGuideline, isDefault: false},
      canEdit: true,
    });

    expect(buttonLabels()).toContain('Set as Default');
    component.onSetDefault();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({setDefault: true});
  });

  it('groups Image and Video studio buttons on the left when showStudioActions is true', async () => {
    await setup({
      workspaceId: 4,
      guideline: sampleGuideline,
      canEdit: true,
      showStudioActions: true,
    });

    const el = fixture.nativeElement as HTMLElement;
    const leftButtons = Array.from(
      el.querySelectorAll('.studio-actions button'),
    ).map(btn => btn.textContent?.replace(/image|movie/g, '').trim());
    expect(leftButtons).toEqual(['Image', 'Video']);
  });

  it('sends explicit isDefault: false when unchecking default during replacement', async () => {
    await setup({
      workspaceId: 4,
      guideline: {...sampleGuideline, isDefault: true},
      canEdit: true,
    });

    component.replaceGuideline();
    fixture.detectChanges();
    const file = new File(['pdf'], 'v2.pdf', {type: 'application/pdf'});
    component.form.patchValue({
      name: 'Brand Book v2',
      isDefault: false,
      file,
    });
    component.onUpload();

    expect(dialogRefSpy.close).toHaveBeenCalledWith({
      name: 'Brand Book v2',
      file,
      isDefault: false,
      replaceGuidelineId: 7,
    });
  });

  it('strips Markdown syntax in collapsed summaries while preserving snake_case and expanded markdown', async () => {
    await setup({
      workspaceId: 4,
      canEdit: false,
      guideline: {
        ...sampleGuideline,
        toneOfVoiceSummary:
          '### Brand Tone\nAdopt **confident**, ***bold italic***, **bold *nested* copy**, and _modern_ tone for `brand_voice_v2` and __snake_case__.\n* **Clarity:** Use [guides](https://example.com) and ![icon](https://example.com/i.png).\n1. Stay concise.',
        visualStyleSummary:
          '#### 1. Core Aesthetic\n> Clean **Bauhaus** lines.\n---\n| Key | Val |\n| --- | --- |\n| Accent | Orange |',
      },
    });

    const el = fixture.nativeElement as HTMLElement;
    const previews = Array.from(el.querySelectorAll('p.line-clamp-3')).map(
      p => p.textContent?.trim() ?? '',
    );
    expect(previews.length).toBe(2);
    expect(previews[0]).not.toContain('###');
    expect(previews[0]).not.toContain('*');
    expect(previews[0]).not.toContain('__');
    expect(previews[0]).not.toContain('https://example.com');
    expect(previews[0]).toContain('Brand Tone');
    expect(previews[0]).toContain('confident');
    expect(previews[0]).toContain('bold italic');
    expect(previews[0]).toContain('bold nested copy');
    expect(previews[0]).toContain('brand_voice_v2');
    expect(previews[0]).toContain('snake_case');
    expect(previews[0]).toContain('guides');
    expect(previews[1]).not.toContain('####');
    expect(previews[1]).not.toContain('*');
    expect(previews[1]).not.toContain('---');
    expect(previews[1]).toContain('Core Aesthetic');
    expect(previews[1]).toContain('Bauhaus');

    component.toggleToneOfVoiceExpansion();
    fixture.detectChanges();
    expect(el.querySelector('markdown.markdown-content')).not.toBeNull();
  });

  it('keeps spaced asterisks in collapsed previews while stripping emphasis', async () => {
    await setup({workspaceId: 4, canEdit: false, guideline: sampleGuideline});

    expect(component.getCollapsedPreview('a * b * c')).toBe('a * b * c');
    expect(component.getCollapsedPreview('***x***')).toBe('x');
    expect(component.getCollapsedPreview('**bold** and *it*')).toBe(
      'bold and it',
    );
  });

  it('supports switching to Create Manually mode, editing color palette, and submitting manual kit', async () => {
    await setup({
      workspaceId: 4,
      guideline: null,
      canEdit: true,
      allowDefaultToggle: true,
    });

    component.setCreateTab('manual');
    fixture.detectChanges();
    expect(component.dialogMode()).toBe('manual');
    expect(component.canSubmitManualOrEdit).toBeFalse();

    component.manualForm.patchValue({
      name: 'Summer Manual Kit',
      category: 'Campaign',
      description: 'Warm coastal campaign',
      tagsText: 'summer, beach, summer',
      visualStyleSummary: 'Golden hour photography with soft grain.',
      toneOfVoiceSummary: 'Warm and optimistic.',
      isDefault: true,
    });
    component.manualForm.get('isDefault')?.markAsDirty();

    component.onHexInputChange('not-hex');
    component.addColorFromInput();
    expect(component.hexError()).toContain('valid hex color');

    component.onHexInputChange('#abc');
    component.addColorFromInput();
    component.onHexInputChange('#1a73e8');
    component.addColorFromInput();
    expect(component.paletteColors()).toEqual(['#AABBCC', '#1A73E8']);

    component.removeColor('#AABBCC');
    expect(component.paletteColors()).toEqual(['#1A73E8']);

    expect(component.canSubmitManualOrEdit).toBeTrue();
    component.onSaveManualOrEdit();

    expect(dialogRefSpy.close).toHaveBeenCalledWith({
      manualCreate: {
        workspaceId: 4,
        name: 'Summer Manual Kit',
        description: 'Warm coastal campaign',
        category: 'Campaign',
        tags: ['summer', 'beach'],
        colorPalette: ['#1A73E8'],
        toneOfVoiceSummary: 'Warm and optimistic.',
        visualStyleSummary: 'Golden hour photography with soft grain.',
        isDefault: true,
      },
    });
  });

  it('supports inline editing from details view and blocks inline editing for read-only users', async () => {
    await setup({workspaceId: 3, guideline: sampleGuideline, canEdit: false});
    expect(buttonLabels()).not.toContain('Edit');
    component.startInlineEdit();
    expect(component.dialogMode()).toBe('view');

    TestBed.resetTestingModule();
    await setup({workspaceId: 4, guideline: sampleGuideline, canEdit: true});
    expect(buttonLabels()).toContain('Edit');

    component.startInlineEdit();
    fixture.detectChanges();
    expect(component.dialogMode()).toBe('edit');
    expect(component.manualForm.value.name).toBe('Brand Book');
    expect(component.paletteColors()).toEqual(['#112233']);

    component.manualForm.patchValue({
      name: 'Brand Book Refined',
      visualStyleSummary: 'Refined minimal geometric style.',
    });
    component.onHexInputChange('#ff00aa');
    component.addColorFromInput();
    component.onSaveManualOrEdit();

    expect(dialogRefSpy.close).toHaveBeenCalledWith({
      inlineEdit: {
        name: 'Brand Book Refined',
        description: null,
        category: null,
        tags: [],
        colorPalette: ['#112233', '#FF00AA'],
        toneOfVoiceSummary: 'Clear and confident.',
        visualStyleSummary: 'Refined minimal geometric style.',
      },
    });
  });
});
