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

import {ComponentFixture, TestBed} from '@angular/core/testing';
import {MatButtonModule} from '@angular/material/button';
import {MAT_DIALOG_DATA, MatDialogRef} from '@angular/material/dialog';
import {MatIconModule} from '@angular/material/icon';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {MatTooltipModule} from '@angular/material/tooltip';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {of} from 'rxjs';
import {BrandGuidelineAssetModel} from '../../models/brand-guideline.model';
import {BrandGuidelineService} from '../../services/brand-guideline/brand-guideline.service';
import {
  BrandAssetPickerDialogData,
  BrandAssetPickerModalComponent,
} from './brand-asset-picker-modal.component';

function makeAsset(
  id: number,
  role: 'logo' | 'product' | 'style_reference',
  options: {
    filename?: string;
    notes?: string;
    isPrimaryLogo?: boolean;
    isPinned?: boolean;
  } = {},
): BrandGuidelineAssetModel {
  return {
    id,
    guidelineId: 10,
    originalFilename: options.filename ?? `asset-${id}.png`,
    mimeType: 'image/png',
    role,
    isPrimaryLogo: !!options.isPrimaryLogo,
    isPinned: !!options.isPinned,
    displayOrder: id,
    notes: options.notes ?? null,
    origin: 'upload',
    presignedUrl: `https://example.com/${id}.png`,
    presignedThumbnailUrl: `https://example.com/${id}_thumb.webp`,
  };
}

describe('BrandAssetPickerModalComponent', () => {
  let component: BrandAssetPickerModalComponent;
  let fixture: ComponentFixture<BrandAssetPickerModalComponent>;
  let mockDialogRef: jasmine.SpyObj<
    MatDialogRef<BrandAssetPickerModalComponent>
  >;
  let mockService: jasmine.SpyObj<BrandGuidelineService>;

  const fullAssets: BrandGuidelineAssetModel[] = [
    makeAsset(1, 'logo', {
      filename: 'acme-wordmark.png',
      isPrimaryLogo: true,
      notes: 'Main mark',
    }),
    makeAsset(2, 'product', {
      filename: 'winter-bottle.png',
      isPinned: true,
      notes: 'Hero cold brew',
    }),
    makeAsset(3, 'style_reference', {
      filename: 'warm-studio-lighting.jpg',
      notes: 'Soft amber highlights',
    }),
  ];

  beforeEach(async () => {
    mockDialogRef = jasmine.createSpyObj('MatDialogRef', ['close']);
    mockService = jasmine.createSpyObj('BrandGuidelineService', [
      'listBrandAssets',
    ]);
    mockService.listBrandAssets.and.returnValue(
      of({
        data: fullAssets,
        total: fullAssets.length,
        countsByRole: {logo: 1, product: 1, style_reference: 1},
        limit: 100,
        offset: 0,
      }),
    );

    const dialogData: BrandAssetPickerDialogData = {
      guidelineId: 10,
      guidelineName: 'Acme Core',
      initialAssets: [fullAssets[0]],
      selectedIds: null,
      maxRemainingSlots: 2,
      userRefCount: 1,
      modelCap: 3,
    };

    await TestBed.configureTestingModule({
      declarations: [BrandAssetPickerModalComponent],
      imports: [
        NoopAnimationsModule,
        MatButtonModule,
        MatIconModule,
        MatProgressSpinnerModule,
        MatTooltipModule,
      ],
      providers: [
        {provide: MatDialogRef, useValue: mockDialogRef},
        {provide: MAT_DIALOG_DATA, useValue: dialogData},
        {provide: BrandGuidelineService, useValue: mockService},
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(BrandAssetPickerModalComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('hydrates full asset list on init and auto-selects top priority slots', () => {
    expect(mockService.listBrandAssets).toHaveBeenCalledWith(10, {
      effective: true,
      limit: 100,
      offset: 0,
    });
    expect(component.assets().length).toBe(3);
    expect(component.effectiveSelectedIds()).toEqual([1, 2]);
    expect(component.selectionOrderMap().get(1)).toBe(1);
    expect(component.selectionOrderMap().get(2)).toBe(2);
    expect(component.isAtSlotCap()).toBeTrue();
  });

  it('filters by search query, role tab, and Selected tab', () => {
    component.onSearchInput('cold brew');
    expect(component.filteredAssets().map(a => a.id)).toEqual([2]);

    component.clearSearch();
    component.setTab('style_reference');
    expect(component.filteredAssets().map(a => a.id)).toEqual([3]);

    component.setTab('selected');
    expect(component.filteredAssets().map(a => a.id)).toEqual([1, 2]);
  });

  it('switches to custom mode when toggling, respects slot cap, and applies selection', () => {
    // Deselect #2, then select #3 -> custom [1, 3]
    component.toggleAsset(fullAssets[1]);
    expect(component.draftMode()).toBe('custom');
    expect(component.effectiveSelectedIds()).toEqual([1]);

    component.toggleAsset(fullAssets[2]);
    expect(component.effectiveSelectedIds()).toEqual([1, 3]);

    // Attempting to add #2 while at cap (2) is ignored
    component.toggleAsset(fullAssets[1]);
    expect(component.effectiveSelectedIds()).toEqual([1, 3]);

    component.apply();
    expect(mockDialogRef.close).toHaveBeenCalledWith({
      selectedIds: [1, 3],
      loadedAssets: fullAssets,
    });
  });

  it('supports Logo only, Clear, and Auto reset', () => {
    component.selectLogoOnly();
    expect(component.effectiveSelectedIds()).toEqual([1]);

    component.clearSelection();
    expect(component.effectiveSelectedIds()).toEqual([]);

    component.selectAuto();
    expect(component.draftMode()).toBe('auto');
    component.apply();
    expect(mockDialogRef.close).toHaveBeenCalledWith({
      selectedIds: null,
      loadedAssets: fullAssets,
    });
  });
});
