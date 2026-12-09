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

import {
  Component,
  Inject,
  OnInit,
  Optional,
  computed,
  signal,
} from '@angular/core';
import {MAT_DIALOG_DATA, MatDialogRef} from '@angular/material/dialog';
import {
  BrandAssetRole,
  BrandGuidelineAssetModel,
  MAX_BRAND_ASSETS_PER_KIT,
  getBrandAssetRoleLabel,
} from '../../models/brand-guideline.model';
import {BrandGuidelineService} from '../../services/brand-guideline/brand-guideline.service';

export type BrandAssetPickerTab = 'all' | BrandAssetRole | 'selected';

export interface BrandAssetPickerDialogData {
  guidelineId?: number | null;
  guidelineName?: string | null;
  initialAssets: BrandGuidelineAssetModel[];
  selectedIds: number[] | null;
  maxRemainingSlots: number;
  userRefCount: number;
  modelCap: number;
  initialTab?: BrandAssetPickerTab;
}

export interface BrandAssetPickerDialogResult {
  selectedIds: number[] | null;
  loadedAssets?: BrandGuidelineAssetModel[];
}

@Component({
  selector: 'app-brand-asset-picker-modal',
  templateUrl: './brand-asset-picker-modal.component.html',
  styleUrls: ['./brand-asset-picker-modal.component.scss'],
})
export class BrandAssetPickerModalComponent implements OnInit {
  readonly assets = signal<BrandGuidelineAssetModel[]>([]);
  readonly isLoading = signal<boolean>(false);
  readonly loadError = signal<string | null>(null);
  readonly searchQuery = signal<string>('');
  readonly activeTab = signal<BrandAssetPickerTab>('all');
  readonly draftMode = signal<'auto' | 'custom'>('auto');
  readonly draftSelectedIds = signal<number[]>([]);
  private loadedFromApi = false;

  readonly maxRemainingSlots: number;
  readonly userRefCount: number;
  readonly modelCap: number;
  readonly guidelineName: string;

  constructor(
    public dialogRef: MatDialogRef<
      BrandAssetPickerModalComponent,
      BrandAssetPickerDialogResult
    >,
    @Inject(MAT_DIALOG_DATA) public data: BrandAssetPickerDialogData,
    @Optional() private brandGuidelineService?: BrandGuidelineService,
  ) {
    this.maxRemainingSlots = Math.max(0, data.maxRemainingSlots ?? 0);
    this.userRefCount = Math.max(0, data.userRefCount ?? 0);
    this.modelCap = Math.max(0, data.modelCap ?? 0);
    this.guidelineName = data.guidelineName?.trim() || 'Brand Kit';
    this.assets.set(data.initialAssets ?? []);
    if (data.initialTab) {
      this.activeTab.set(data.initialTab);
    }
    if (data.selectedIds === null || data.selectedIds === undefined) {
      this.draftMode.set('auto');
      this.draftSelectedIds.set([]);
    } else {
      this.draftMode.set('custom');
      this.draftSelectedIds.set([...data.selectedIds]);
    }
  }

  ngOnInit(): void {
    const guidelineId = this.data.guidelineId;
    if (!guidelineId || !this.brandGuidelineService) {
      return;
    }
    this.isLoading.set(true);
    this.loadError.set(null);
    this.brandGuidelineService
      .listBrandAssets(guidelineId, {
        effective: true,
        limit: MAX_BRAND_ASSETS_PER_KIT,
        offset: 0,
      })
      .subscribe({
        next: response => {
          this.assets.set(response.data ?? []);
          this.loadedFromApi = true;
          this.isLoading.set(false);
        },
        error: () => {
          this.loadError.set(
            'Could not load the full visual library. Showing available preview assets.',
          );
          this.isLoading.set(false);
        },
      });
  }

  readonly effectiveSelectedIds = computed<number[]>(() => {
    const all = this.assets();
    if (this.maxRemainingSlots <= 0 || !all.length) {
      return [];
    }
    if (this.draftMode() === 'auto') {
      return all.slice(0, this.maxRemainingSlots).map(a => a.id);
    }
    const validIds = new Set(all.map(a => a.id));
    const filtered: number[] = [];
    for (const id of this.draftSelectedIds()) {
      if (validIds.has(id) && !filtered.includes(id)) {
        filtered.push(id);
        if (filtered.length >= this.maxRemainingSlots) break;
      }
    }
    return filtered;
  });

  readonly selectionOrderMap = computed<Map<number, number>>(() => {
    const map = new Map<number, number>();
    this.effectiveSelectedIds().forEach((id, idx) => {
      map.set(id, idx + 1);
    });
    return map;
  });

  readonly isAtSlotCap = computed<boolean>(
    () => this.effectiveSelectedIds().length >= this.maxRemainingSlots,
  );

  readonly hasLogoAsset = computed<boolean>(() =>
    this.assets().some(a => a.role === 'logo'),
  );

  readonly countsByRole = computed<Record<BrandAssetRole, number>>(() => {
    const counts: Record<BrandAssetRole, number> = {
      logo: 0,
      product: 0,
      style_reference: 0,
    };
    for (const asset of this.assets()) {
      counts[asset.role] = (counts[asset.role] ?? 0) + 1;
    }
    return counts;
  });

  readonly filteredAssets = computed<BrandGuidelineAssetModel[]>(() => {
    const tab = this.activeTab();
    const q = this.searchQuery().trim().toLowerCase();
    const orderMap = this.selectionOrderMap();
    let list = this.assets();

    if (tab === 'selected') {
      list = list
        .filter(a => orderMap.has(a.id))
        .sort((a, b) => (orderMap.get(a.id) ?? 0) - (orderMap.get(b.id) ?? 0));
    } else if (tab !== 'all') {
      list = list.filter(a => a.role === tab);
    }

    if (q) {
      list = list.filter(
        a =>
          a.originalFilename.toLowerCase().includes(q) ||
          (a.notes ?? '').toLowerCase().includes(q),
      );
    }
    return list;
  });

  readonly slotSummaryText = computed<string>(() => {
    const selectedCount = this.effectiveSelectedIds().length;
    if (this.userRefCount > 0) {
      return `${this.userRefCount} user + ${selectedCount} brand / ${this.modelCap} slots`;
    }
    return `${selectedCount} / ${this.modelCap} reference slots`;
  });

  setTab(tab: BrandAssetPickerTab): void {
    this.activeTab.set(tab);
  }

  onSearchInput(value: string): void {
    this.searchQuery.set(value);
  }

  clearSearch(): void {
    this.searchQuery.set('');
  }

  selectAuto(): void {
    this.draftMode.set('auto');
    this.draftSelectedIds.set([]);
  }

  selectLogoOnly(): void {
    const all = this.assets();
    const logo =
      all.find(a => a.isPrimaryLogo) ?? all.find(a => a.role === 'logo');
    if (!logo) return;
    this.draftMode.set('custom');
    this.draftSelectedIds.set([logo.id]);
  }

  clearSelection(): void {
    this.draftMode.set('custom');
    this.draftSelectedIds.set([]);
  }

  toggleAsset(asset: BrandGuidelineAssetModel): void {
    const current = [...this.effectiveSelectedIds()];
    const idx = current.indexOf(asset.id);
    if (idx >= 0) {
      current.splice(idx, 1);
      this.draftMode.set('custom');
      this.draftSelectedIds.set(current);
      return;
    }
    if (current.length >= this.maxRemainingSlots) {
      return;
    }
    current.push(asset.id);
    this.draftMode.set('custom');
    this.draftSelectedIds.set(current);
  }

  getRoleLabel(role: BrandAssetRole): string {
    return getBrandAssetRoleLabel(role, true);
  }

  cancel(): void {
    this.dialogRef.close();
  }

  apply(): void {
    this.dialogRef.close({
      selectedIds:
        this.draftMode() === 'auto' ? null : [...this.effectiveSelectedIds()],
      loadedAssets: this.loadedFromApi ? this.assets() : undefined,
    });
  }
}
