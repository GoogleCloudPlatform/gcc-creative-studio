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
import {HttpClientTestingModule} from '@angular/common/http/testing';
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
import {of} from 'rxjs';
import {BrandGuidelineService} from '../../services/brand-guideline/brand-guideline.service';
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
        HttpClientTestingModule,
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

  it('groups Image, Video, and Audio studio buttons on the left when showStudioActions is true', async () => {
    await setup({
      workspaceId: 4,
      guideline: sampleGuideline,
      canEdit: true,
      showStudioActions: true,
    });

    const el = fixture.nativeElement as HTMLElement;
    const leftButtons = Array.from(
      el.querySelectorAll('.studio-actions button'),
    ).map(btn =>
      btn.textContent?.replace(/image|movie|music_note/g, '').trim(),
    );
    expect(leftButtons).toEqual(['Image', 'Video', 'Audio']);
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

  it('renders Markdown summaries in collapsible markdown boxes and preserves getCollapsedPreview stripping', async () => {
    const toneSummary =
      '### Brand Tone\nAdopt **confident**, ***bold italic***, **bold *nested* copy**, and _modern_ tone for `brand_voice_v2` and __snake_case__.\n* **Clarity:** Use [guides](https://example.com) and ![icon](https://example.com/i.png).\n1. Stay concise.';
    const visualSummary =
      '#### 1. Core Aesthetic\n> Clean **Bauhaus** lines.\n---\n| Key | Val |\n| --- | --- |\n| Accent | Orange |';
    await setup({
      workspaceId: 4,
      canEdit: false,
      guideline: {
        ...sampleGuideline,
        toneOfVoiceSummary: toneSummary,
        visualStyleSummary: visualSummary,
      },
    });

    const el = fixture.nativeElement as HTMLElement;
    const boxes = Array.from(el.querySelectorAll('.markdown-box'));
    expect(boxes.length).toBe(2);
    expect(boxes.every(b => b.classList.contains('collapsed'))).toBeTrue();
    expect(el.querySelectorAll('markdown.markdown-content').length).toBe(2);

    const tonePreview = component.getCollapsedPreview(toneSummary);
    const visualPreview = component.getCollapsedPreview(visualSummary);
    expect(tonePreview).not.toContain('###');
    expect(tonePreview).not.toContain('*');
    expect(tonePreview).not.toContain('__');
    expect(tonePreview).not.toContain('https://example.com');
    expect(tonePreview).toContain('Brand Tone');
    expect(tonePreview).toContain('confident');
    expect(tonePreview).toContain('bold italic');
    expect(tonePreview).toContain('bold nested copy');
    expect(tonePreview).toContain('brand_voice_v2');
    expect(tonePreview).toContain('snake_case');
    expect(tonePreview).toContain('guides');
    expect(visualPreview).not.toContain('####');
    expect(visualPreview).not.toContain('*');
    expect(visualPreview).not.toContain('---');
    expect(visualPreview).toContain('Core Aesthetic');
    expect(visualPreview).toContain('Bauhaus');

    component.toggleVisualStyleExpansion();
    fixture.detectChanges();
    expect(boxes[0].classList.contains('collapsed')).toBeFalse();
    expect(boxes[1].classList.contains('collapsed')).toBeTrue();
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

    // Add Brand Don'ts (deduplicated case-insensitively) and reject >120 chars
    component.onDontInputChange('x'.repeat(121));
    component.addBrandDont();
    expect(component.dontError()).toContain('120 characters');

    component.onDontInputChange('Neon colors');
    component.addBrandDont();
    component.onDontInputChange('neon colors');
    component.addBrandDont();
    expect(component.dontError()).toContain('already in the list');
    component.onDontInputChange('Cluttered backgrounds');
    component.addBrandDont();
    expect(component.brandDonts()).toEqual([
      'Neon colors',
      'Cluttered backgrounds',
    ]);
    component.removeBrandDont('Cluttered backgrounds');
    expect(component.brandDonts()).toEqual(['Neon colors']);

    // Open collapsible per-medium directives and fill Image & Video guidance
    expect(component.showMediumDirectives()).toBeFalse();
    component.toggleMediumDirectives();
    expect(component.showMediumDirectives()).toBeTrue();
    component.manualForm.patchValue({
      imageGuidance: 'Minimalist studio stills.',
      videoGuidance: 'Slow 24fps dolly motion.',
    });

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
        brandDonts: ['Neon colors'],
        toneOfVoiceSummary: 'Warm and optimistic.',
        visualStyleSummary: 'Golden hour photography with soft grain.',
        imageGuidance: 'Minimalist studio stills.',
        videoGuidance: 'Slow 24fps dolly motion.',
        audioGuidance: null,
        copyGuidance: null,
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
        brandDonts: [],
        toneOfVoiceSummary: 'Clear and confident.',
        visualStyleSummary: 'Refined minimal geometric style.',
        imageGuidance: null,
        videoGuidance: null,
        audioGuidance: null,
        copyGuidance: null,
      },
    });
  });

  it('renders Brand Donts pills and per-medium prompt directive tabs with legacy fallback note in view mode', async () => {
    await setup({
      workspaceId: 4,
      guideline: {
        ...sampleGuideline,
        brandDonts: ['Neon colors', 'Harsh flash'],
        imageGuidance: 'Warm natural studio lighting.',
        videoGuidance: null,
        audioGuidance: 'Soft acoustic instrumental bed.',
        copyGuidance: null,
      },
      canEdit: true,
    });

    const el = fixture.nativeElement as HTMLElement;
    const pills = Array.from(el.querySelectorAll('.dont-pill span')).map(node =>
      node.textContent?.trim(),
    );
    expect(pills).toEqual(['Neon colors', 'Harsh flash']);

    // Populated medium tabs are Image and Audio; default active is Image
    expect(component.availableMediumTabs().map(t => t.key)).toEqual([
      'image',
      'audio',
    ]);
    expect(component.activeMediumTabKey()).toBe('image');
    expect(component.activeMediumTabContent()).toBe(
      'Warm natural studio lighting.',
    );

    // Switch to Audio tab
    component.selectMediumTab('audio');
    fixture.detectChanges();
    expect(component.activeMediumTabKey()).toBe('audio');
    expect(component.activeMediumTabContent()).toBe(
      'Soft acoustic instrumental bed.',
    );

    // Legacy kit with no per-medium directives shows fallback note
    TestBed.resetTestingModule();
    await setup({
      workspaceId: 4,
      guideline: {
        ...sampleGuideline,
        brandDonts: [
          'Rule 1',
          'Rule 2',
          'Rule 3',
          'Rule 4',
          'Rule 5',
          'Rule 6',
          'Rule 7',
          'Rule 8',
        ],
        imageGuidance: null,
        videoGuidance: null,
        audioGuidance: null,
        copyGuidance: null,
      },
      canEdit: true,
    });
    expect(component.availableMediumTabs()).toEqual([]);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain(
      'Using the general Visual Style summary as fallback',
    );
    // Collapses > 6 brandDonts by default and expands on toggle
    expect(component.visibleBrandDonts().length).toBe(6);
    expect(component.hiddenBrandDontsCount()).toBe(2);
    component.toggleBrandDontsExpansion();
    fixture.detectChanges();
    expect(component.visibleBrandDonts().length).toBe(8);
    expect(component.hiddenBrandDontsCount()).toBe(0);
  });

  it('renders sub-guideline provenance badges, toggles effective preview, and emits detach/createSubGuideline', async () => {
    const parentKit: BrandGuidelineModel = {
      ...sampleGuideline,
      id: 7,
      name: 'Core Brand',
      colorPalette: ['#0058A3'],
      brandDonts: ['neon colors'],
      imageGuidance: 'Bright Scandinavian daylight.',
    };
    const subKit: BrandGuidelineModel = {
      ...sampleGuideline,
      id: 12,
      name: 'Q4 Holiday',
      parentGuidelineId: 7,
      parentGuidelineName: 'Core Brand',
      inheritanceModes: {color_palette: 'extend', image_guidance: 'override'},
      colorPalette: ['#B91C1C'],
      brandDonts: ['plastic glitter'],
      imageGuidance: 'Warm candlelight studio.',
      effective: {
        colorPalette: ['#0058A3', '#B91C1C'],
        visualStyleSummary: 'Bright natural lighting.',
        toneOfVoiceSummary: 'Clear and confident.',
        brandDonts: ['neon colors', 'plastic glitter'],
        imageGuidance: 'Warm candlelight studio.',
        fieldSources: {
          color_palette: 'extended',
          visual_style_summary: 'inherited',
          tone_of_voice_summary: 'inherited',
          brand_donts: 'extended',
          image_guidance: 'overridden',
        },
      },
    };

    await setup({
      workspaceId: 4,
      guideline: subKit,
      parentGuideline: parentKit,
      canEdit: true,
    });

    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Core Brand');
    expect(el.textContent).not.toContain('Sub-kit of');
    expect(component.displayColorPalette()).toEqual(['#0058A3', '#B91C1C']);
    expect(component.displayBrandDonts()).toEqual([
      'neon colors',
      'plastic glitter',
    ]);
    expect(component.getFieldSourceLabel('color_palette')).toBe('Extended');
    expect(component.getFieldSourceLabel('image_guidance')).toBe('Overridden');
    expect(component.getFieldSourceLabel('visual_style_summary')).toBe(
      'Inherited',
    );

    // Toggle to Sub-Kit Own Rules
    component.setPreviewEffective(false);
    fixture.detectChanges();
    expect(component.displayColorPalette()).toEqual(['#B91C1C']);
    expect(component.displayBrandDonts()).toEqual(['plastic glitter']);

    expect(buttonLabels()).toContain('Detach to Standalone');
    component.onDetach();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({detach: true});

    // Root kit shows Create Sub-Guideline action
    TestBed.resetTestingModule();
    await setup({workspaceId: 4, guideline: parentKit, canEdit: true});
    expect(buttonLabels()).toContain('Create Sub-Guideline');
    component.onCreateSubGuideline();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({createSubGuideline: true});
  });

  it('submits manual sub-guideline with parentGuidelineId and inheritanceModes without requiring local content', async () => {
    const parentKit: BrandGuidelineModel = {
      ...sampleGuideline,
      id: 7,
      name: 'Core Brand',
    };
    await setup({
      workspaceId: 4,
      guideline: null,
      parentGuideline: parentKit,
      canEdit: true,
      initialMode: 'manual',
    });

    component.manualForm.patchValue({name: 'Holiday Sub-Kit'});
    component.setInheritanceMode('color_palette', 'extend');
    component.onHexInputChange('#B91C1C');
    component.addColorFromInput();
    expect(component.canSubmitManualOrEdit).toBeTrue();

    component.onSaveManualOrEdit();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({
      manualCreate: jasmine.objectContaining({
        workspaceId: 4,
        name: 'Holiday Sub-Kit',
        parentGuidelineId: 7,
        inheritanceModes: {color_palette: 'extend'},
        colorPalette: ['#B91C1C'],
      }),
    });
  });

  it('extracts visual assets only from a PDF in Edit mode and lets the user select the extracted batch', async () => {
    await setup({
      workspaceId: 4,
      guideline: {
        ...sampleGuideline,
        id: 12,
        visualAssets: [
          {
            id: 1,
            guidelineId: 12,
            originalFilename: 'existing-logo.png',
            mimeType: 'image/png',
            role: 'logo',
            isPrimaryLogo: true,
            displayOrder: 0,
            origin: 'upload',
            presignedUrl: 'https://example.com/1.png',
          },
        ],
      },
      canEdit: true,
      initialMode: 'edit',
    });

    const service = TestBed.inject(BrandGuidelineService);
    spyOn(service, 'extractBrandAssetsFromPdf').and.returnValue(
      of({
        extractedCount: 2,
        skippedDueToLimit: 0,
        addedAssets: [
          {
            id: 21,
            guidelineId: 12,
            originalFilename: 'bottle-front.png',
            mimeType: 'image/png',
            role: 'product',
            isPrimaryLogo: false,
            displayOrder: 1,
            origin: 'pdf_extracted',
            presignedUrl: 'https://example.com/21.png',
          },
          {
            id: 22,
            guidelineId: 12,
            originalFilename: 'packaging-box.png',
            mimeType: 'image/png',
            role: 'product',
            isPrimaryLogo: false,
            displayOrder: 2,
            origin: 'pdf_extracted',
            presignedUrl: 'https://example.com/22.png',
          },
        ],
      }),
    );
    const getByIdSpy = spyOn(service, 'getBrandGuidelineById');
    const cacheSyncSpy = spyOn(service, 'syncGuidelineVisualAssetsCache');

    const pdf = new File(['%PDF-1.4'], 'Packaging_Catalog.pdf', {
      type: 'application/pdf',
    });
    component.setActiveDialogTab('assets');
    component.extractAssetsFromPdfFile(pdf);

    expect(service.extractBrandAssetsFromPdf).toHaveBeenCalledWith(12, pdf);
    expect(getByIdSpy).not.toHaveBeenCalled();
    expect(cacheSyncSpy).toHaveBeenCalled();
    expect(component.ownVisualAssets().map(a => a.id)).toEqual([1, 21, 22]);
    expect(component.recentPdfExtraction()).toEqual({
      filename: 'Packaging_Catalog.pdf',
      assetIds: [21, 22],
      skippedDueToLimit: 0,
    });

    component.selectRecentlyExtractedAssets();
    expect(Array.from(component.selectedAssetIds())).toEqual([21, 22]);

    component.dismissRecentPdfExtraction();
    expect(component.recentPdfExtraction()).toBeNull();
  });
});
