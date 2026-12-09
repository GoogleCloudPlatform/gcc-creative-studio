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

import {HttpClientTestingModule} from '@angular/common/http/testing';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {MatCheckboxModule} from '@angular/material/checkbox';
import {MatDialog} from '@angular/material/dialog';
import {MatIconModule} from '@angular/material/icon';
import {MatTooltipModule} from '@angular/material/tooltip';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {of} from 'rxjs';
import {BrandGuidelineAssetModel} from '../../models/brand-guideline.model';
import {
  BrandAssetSelectionChange,
  BrandAssetSelectorComponent,
} from './brand-asset-selector.component';

function makeAsset(
  id: number,
  role: 'logo' | 'product' | 'style_reference' = 'style_reference',
  isPrimaryLogo = false,
): BrandGuidelineAssetModel {
  return {
    id,
    guidelineId: 10,
    presignedUrl: `https://example.com/${id}.png`,
    presignedThumbnailUrl: `https://example.com/${id}_thumb.webp`,
    originalFilename: `asset-${id}.png`,
    mimeType: 'image/png',
    role,
    isPrimaryLogo,
    displayOrder: id,
    origin: 'upload',
  };
}

describe('BrandAssetSelectorComponent', () => {
  let component: BrandAssetSelectorComponent;
  let fixture: ComponentFixture<BrandAssetSelectorComponent>;
  let mockDialog: jasmine.SpyObj<MatDialog>;

  beforeEach(async () => {
    mockDialog = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);

    await TestBed.configureTestingModule({
      declarations: [BrandAssetSelectorComponent],
      imports: [
        HttpClientTestingModule,
        NoopAnimationsModule,
        MatCheckboxModule,
        MatIconModule,
        MatTooltipModule,
      ],
      providers: [{provide: MatDialog, useValue: mockDialog}],
    }).compileComponents();

    fixture = TestBed.createComponent(BrandAssetSelectorComponent);
    component = fixture.componentInstance;
  });

  it('auto-selects top fitting assets up to remaining slots when selectedIds is null', () => {
    component.assets = [
      makeAsset(1, 'logo', true),
      makeAsset(2, 'product'),
      makeAsset(3, 'style_reference'),
    ];
    component.enabled = true;
    component.selectedIds = null;
    component.modelCap = 3;
    component.userRefCount = 1;
    fixture.detectChanges();

    expect(component.remainingSlots()).toBe(2);
    expect(component.effectiveSelectedIds()).toEqual([1, 2]);
    expect(component.totalUsedSlots()).toBe(3);
    expect(component.slotCounterText()).toBe('1 user + 2 brand / 3');
  });

  it('computes accurate overflow and total counts when totalAssetCount exceeds preview slice', () => {
    component.assets = [
      makeAsset(1, 'logo', true),
      makeAsset(2, 'product'),
      makeAsset(3, 'product'),
      makeAsset(4, 'style_reference'),
      makeAsset(5, 'style_reference'),
      makeAsset(6, 'style_reference'),
    ];
    component.totalAssetCount = 50;
    component.enabled = true;
    component.selectedIds = null;
    component.modelCap = 14;
    component.userRefCount = 0;
    fixture.detectChanges();

    expect(component.totalLibraryCount()).toBe(50);
    expect(component.effectiveSelectedCount()).toBe(14);
    expect(component.visibleSelectedChips().length).toBe(4);
    expect(component.overflowSelectedCount()).toBe(10);
    expect(component.slotCounterText()).toBe('14 / 14 slots');
  });

  it('removes individual chips and preserves explicit empty selection', () => {
    const emissions: BrandAssetSelectionChange[] = [];
    component.selectionChange.subscribe(e => emissions.push(e));

    const a1 = makeAsset(1, 'logo', true);
    const a2 = makeAsset(2, 'product');
    component.assets = [a1, a2];
    component.enabled = true;
    component.selectedIds = [1, 2];
    component.modelCap = 2;
    component.userRefCount = 0;
    fixture.detectChanges();

    component.removeAsset(a1);
    expect(emissions[emissions.length - 1]).toEqual({
      includeBrandReferenceAssets: true,
      brandAssetIds: [2],
    });

    component.selectedIds = [2];
    fixture.detectChanges();
    component.removeAsset(a2);
    expect(emissions[emissions.length - 1]).toEqual({
      includeBrandReferenceAssets: true,
      brandAssetIds: [],
    });
  });

  it('opens shared picker modal and emits returned selection', () => {
    const emissions: BrandAssetSelectionChange[] = [];
    component.selectionChange.subscribe(e => emissions.push(e));

    const a1 = makeAsset(1, 'logo', true);
    const a2 = makeAsset(2, 'product');
    const a50 = makeAsset(50, 'style_reference');
    mockDialog.open.and.returnValue({
      afterClosed: () =>
        of({
          selectedIds: [1, 50],
          loadedAssets: [a1, a2, a50],
        }),
    } as never);

    component.guidelineId = 10;
    component.guidelineName = 'Acme';
    component.assets = [a1, a2];
    component.totalAssetCount = 50;
    component.enabled = true;
    component.modelCap = 14;
    fixture.detectChanges();

    component.openPickerModal('all');
    expect(mockDialog.open).toHaveBeenCalled();
    expect(emissions[emissions.length - 1]).toEqual({
      includeBrandReferenceAssets: true,
      brandAssetIds: [1, 50],
    });
    expect(component.allAssets().length).toBe(3);
  });

  it('supports Logo only and Auto quick actions', () => {
    const emissions: BrandAssetSelectionChange[] = [];
    component.selectionChange.subscribe(e => emissions.push(e));

    component.assets = [
      makeAsset(1, 'logo', true),
      makeAsset(2, 'product'),
      makeAsset(3, 'style_reference'),
    ];
    component.enabled = true;
    component.modelCap = 14;
    fixture.detectChanges();

    component.selectLogoOnly();
    expect(emissions[emissions.length - 1]).toEqual({
      includeBrandReferenceAssets: true,
      brandAssetIds: [1],
    });

    component.selectAuto();
    expect(emissions[emissions.length - 1]).toEqual({
      includeBrandReferenceAssets: true,
      brandAssetIds: null,
    });
  });

  it('supports autoOnlyMode for Workflow Workspace Default without static assets', () => {
    component.assets = [];
    component.autoOnlyMode = true;
    component.enabled = true;
    component.modelCap = 3;
    component.userRefCount = 0;
    fixture.detectChanges();

    expect(component.isEffectivelyDisabled()).toBeFalse();
    expect(component.slotCounterText()).toBe('Up to 3 slots');
  });
});
