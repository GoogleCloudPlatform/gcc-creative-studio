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
  EventEmitter,
  Input,
  Optional,
  Output,
  computed,
  signal,
} from '@angular/core';
import {MatDialog} from '@angular/material/dialog';
import {
  BrandGuidelineAssetModel,
  MAX_BRAND_ASSETS_PER_KIT,
} from '../../models/brand-guideline.model';
import {BrandGuidelineService} from '../../services/brand-guideline/brand-guideline.service';
import {
  BrandAssetPickerDialogData,
  BrandAssetPickerDialogResult,
  BrandAssetPickerModalComponent,
  BrandAssetPickerTab,
} from '../brand-asset-picker-modal/brand-asset-picker-modal.component';

export interface BrandAssetSelectionChange {
  includeBrandReferenceAssets: boolean;
  brandAssetIds: number[] | null;
}

const MAX_VISIBLE_CHIPS = 4;
const MAX_COMPACT_THUMBS = 3;

@Component({
  selector: 'app-brand-asset-selector',
  templateUrl: './brand-asset-selector.component.html',
  styleUrls: ['./brand-asset-selector.component.scss'],
})
export class BrandAssetSelectorComponent {
  private readonly assetsSignal = signal<BrandGuidelineAssetModel[]>([]);
  private readonly loadedAssetsSignal = signal<
    BrandGuidelineAssetModel[] | null
  >(null);
  private readonly guidelineIdSignal = signal<number | null>(null);
  private readonly guidelineNameSignal = signal<string | null>(null);
  private readonly totalAssetCountSignal = signal<number | null>(null);
  private readonly enabledSignal = signal<boolean>(false);
  private readonly selectedIdsSignal = signal<number[] | null>(null);
  private readonly userRefCountSignal = signal<number>(0);
  private readonly modelCapSignal = signal<number>(0);
  private readonly disabledSignal = signal<boolean>(false);
  private readonly disabledReasonSignal = signal<string | null>(null);
  private readonly compactSignal = signal<boolean>(false);
  private readonly autoOnlyModeSignal = signal<boolean>(false);
  private readonly labelSignal = signal<string>(
    'Include brand visual references',
  );

  private fetchedGuidelineId: number | null = null;

  constructor(
    @Optional() private dialog?: MatDialog,
    @Optional() private brandGuidelineService?: BrandGuidelineService,
  ) {}

  @Input()
  set guidelineId(value: number | null | undefined) {
    const next = value ?? null;
    if (this.guidelineIdSignal() !== next) {
      this.guidelineIdSignal.set(next);
      this.loadedAssetsSignal.set(null);
      this.fetchedGuidelineId = null;
      this.ensureSelectedAssetsHydrated();
    }
  }

  @Input()
  set guidelineName(value: string | null | undefined) {
    this.guidelineNameSignal.set(value ?? null);
  }

  @Input()
  set totalAssetCount(value: number | null | undefined) {
    this.totalAssetCountSignal.set(
      value === null || value === undefined ? null : Math.max(0, value),
    );
  }

  @Input()
  set assets(value: BrandGuidelineAssetModel[] | null | undefined) {
    this.assetsSignal.set(value ?? []);
    this.ensureSelectedAssetsHydrated();
  }

  @Input()
  set enabled(value: boolean | undefined) {
    this.enabledSignal.set(!!value);
    if (value) {
      this.ensureSelectedAssetsHydrated();
    }
  }

  @Input()
  set selectedIds(value: number[] | null | undefined) {
    this.selectedIdsSignal.set(value === undefined ? null : value);
    this.ensureSelectedAssetsHydrated();
  }

  @Input()
  set userRefCount(value: number | undefined) {
    this.userRefCountSignal.set(Math.max(0, value ?? 0));
  }

  @Input()
  set modelCap(value: number | undefined) {
    this.modelCapSignal.set(Math.max(0, value ?? 0));
  }

  @Input()
  set disabled(value: boolean | undefined) {
    this.disabledSignal.set(!!value);
  }

  @Input()
  set disabledReason(value: string | null | undefined) {
    this.disabledReasonSignal.set(value ?? null);
  }

  @Input()
  set compact(value: boolean | undefined) {
    this.compactSignal.set(!!value);
  }

  @Input()
  set autoOnlyMode(value: boolean | undefined) {
    this.autoOnlyModeSignal.set(!!value);
  }

  @Input()
  set label(value: string | undefined) {
    if (value) {
      this.labelSignal.set(value);
    }
  }

  @Output()
  selectionChange = new EventEmitter<BrandAssetSelectionChange>();

  readonly allAssets = computed<BrandGuidelineAssetModel[]>(() => {
    const loaded = this.loadedAssetsSignal();
    const preview = this.assetsSignal();
    if (loaded && loaded.length >= preview.length) {
      return loaded;
    }
    return preview;
  });

  readonly totalLibraryCount = computed<number>(() =>
    Math.max(this.totalAssetCountSignal() ?? 0, this.allAssets().length),
  );

  readonly isEnabled = computed(() => this.enabledSignal());
  readonly isCompact = computed(() => this.compactSignal());
  readonly isAutoOnlyMode = computed(() => this.autoOnlyModeSignal());
  readonly checkboxLabel = computed(() => this.labelSignal());
  readonly userRefs = computed(() => this.userRefCountSignal());
  readonly cap = computed(() => this.modelCapSignal());

  readonly remainingSlots = computed<number>(() =>
    Math.max(0, this.cap() - this.userRefs()),
  );

  readonly isEffectivelyDisabled = computed<boolean>(() => {
    if (this.disabledSignal()) return true;
    if (this.cap() <= 0) return true;
    if (this.remainingSlots() <= 0) return true;
    if (!this.isAutoOnlyMode() && this.totalLibraryCount() === 0) return true;
    return false;
  });

  readonly effectiveDisabledReason = computed<string | null>(() => {
    if (this.disabledSignal() && this.disabledReasonSignal()) {
      return this.disabledReasonSignal();
    }
    if (this.cap() <= 0) {
      return (
        this.disabledReasonSignal() ||
        'Active model does not support visual reference images.'
      );
    }
    if (this.remainingSlots() <= 0) {
      return `All ${this.cap()} reference slots are used by your inputs.`;
    }
    if (!this.isAutoOnlyMode() && this.totalLibraryCount() === 0) {
      return 'This brand kit has no visual assets yet.';
    }
    return this.disabledReasonSignal();
  });

  readonly isAutoSelection = computed<boolean>(
    () => this.selectedIdsSignal() === null,
  );

  readonly effectiveSelectedIds = computed<number[]>(() => {
    if (!this.isEnabled() || this.isEffectivelyDisabled()) {
      return [];
    }
    const assets = this.allAssets();
    const limit = this.remainingSlots();
    if (limit <= 0) {
      return [];
    }
    const explicit = this.selectedIdsSignal();
    if (explicit === null) {
      return assets.slice(0, limit).map(a => a.id);
    }
    const validIds = new Set(assets.map(a => a.id));
    const hasUnloadedAssets = this.totalLibraryCount() > assets.length;
    const filtered: number[] = [];
    for (const id of explicit) {
      if ((validIds.has(id) || hasUnloadedAssets) && !filtered.includes(id)) {
        filtered.push(id);
        if (filtered.length >= limit) break;
      }
    }
    return filtered;
  });

  readonly effectiveSelectedCount = computed<number>(() => {
    if (!this.isEnabled() || this.isEffectivelyDisabled()) {
      return 0;
    }
    const limit = this.remainingSlots();
    if (limit <= 0) return 0;
    if (this.isAutoSelection()) {
      return Math.min(this.totalLibraryCount(), limit);
    }
    return this.effectiveSelectedIds().length;
  });

  readonly selectedAssets = computed<BrandGuidelineAssetModel[]>(() => {
    const byId = new Map(this.allAssets().map(a => [a.id, a]));
    const resolved: BrandGuidelineAssetModel[] = [];
    for (const id of this.effectiveSelectedIds()) {
      const asset = byId.get(id);
      if (asset) {
        resolved.push(asset);
      }
    }
    return resolved;
  });

  readonly visibleSelectedChips = computed<BrandGuidelineAssetModel[]>(() => {
    const list = this.selectedAssets();
    const maxChips = this.isCompact() ? MAX_COMPACT_THUMBS : MAX_VISIBLE_CHIPS;
    return list.slice(0, maxChips);
  });

  readonly overflowSelectedCount = computed<number>(() =>
    Math.max(
      0,
      this.effectiveSelectedCount() - this.visibleSelectedChips().length,
    ),
  );

  readonly totalUsedSlots = computed<number>(
    () => this.userRefs() + this.effectiveSelectedCount(),
  );

  readonly hasLogoAsset = computed<boolean>(() =>
    this.allAssets().some(a => a.role === 'logo'),
  );

  readonly slotCounterText = computed<string>(() => {
    const cap = this.cap();
    if (cap <= 0) return '';
    if (this.isAutoOnlyMode()) {
      const slots = this.remainingSlots();
      return `Up to ${slots} ${slots === 1 ? 'slot' : 'slots'}`;
    }
    const brandCount = this.effectiveSelectedCount();
    const userCount = this.userRefs();
    if (userCount > 0) {
      return `${userCount} user + ${brandCount} brand / ${cap}`;
    }
    return `${brandCount} / ${cap} slots`;
  });

  private ensureSelectedAssetsHydrated(): void {
    const guidelineId = this.guidelineIdSignal();
    const explicit = this.selectedIdsSignal();
    if (
      !guidelineId ||
      !this.brandGuidelineService ||
      !this.isEnabled() ||
      !explicit?.length
    ) {
      return;
    }
    if (this.fetchedGuidelineId === guidelineId) {
      return;
    }
    const knownIds = new Set(this.allAssets().map(a => a.id));
    const hasMissing = explicit.some(id => !knownIds.has(id));
    if (!hasMissing) {
      return;
    }
    this.fetchedGuidelineId = guidelineId;
    this.brandGuidelineService
      .listBrandAssets(guidelineId, {
        effective: true,
        limit: MAX_BRAND_ASSETS_PER_KIT,
        offset: 0,
      })
      .subscribe({
        next: response => {
          if (this.guidelineIdSignal() === guidelineId) {
            this.loadedAssetsSignal.set(response.data ?? []);
          }
        },
        error: () => {
          // Keep preview assets if hydration fails.
        },
      });
  }

  onToggleEnabled(checked: boolean): void {
    if (this.isEffectivelyDisabled() && checked) {
      return;
    }
    this.selectionChange.emit({
      includeBrandReferenceAssets: checked,
      brandAssetIds: null,
    });
  }

  selectAuto(): void {
    this.selectionChange.emit({
      includeBrandReferenceAssets: true,
      brandAssetIds: null,
    });
  }

  selectLogoOnly(): void {
    const assets = this.allAssets();
    const logo =
      assets.find(a => a.isPrimaryLogo) ?? assets.find(a => a.role === 'logo');
    if (!logo) return;
    this.selectionChange.emit({
      includeBrandReferenceAssets: true,
      brandAssetIds: [logo.id],
    });
  }

  removeAsset(asset: BrandGuidelineAssetModel, event?: Event): void {
    event?.stopPropagation();
    if (!this.isEnabled() || this.isEffectivelyDisabled()) {
      return;
    }
    const next = this.effectiveSelectedIds().filter(id => id !== asset.id);
    this.selectionChange.emit({
      includeBrandReferenceAssets: true,
      brandAssetIds: next,
    });
  }

  openPickerModal(initialTab: BrandAssetPickerTab = 'all'): void {
    if (!this.dialog || !this.isEnabled() || this.isEffectivelyDisabled()) {
      return;
    }
    const data: BrandAssetPickerDialogData = {
      guidelineId: this.guidelineIdSignal(),
      guidelineName: this.guidelineNameSignal(),
      initialAssets: this.allAssets(),
      selectedIds: this.selectedIdsSignal(),
      maxRemainingSlots: this.remainingSlots(),
      userRefCount: this.userRefs(),
      modelCap: this.cap(),
      initialTab,
    };
    const dialogRef = this.dialog.open<
      BrandAssetPickerModalComponent,
      BrandAssetPickerDialogData,
      BrandAssetPickerDialogResult
    >(BrandAssetPickerModalComponent, {
      data,
      width: '920px',
      maxWidth: '94vw',
      maxHeight: '88vh',
      panelClass: 'brand-asset-picker-dialog-panel',
    });

    dialogRef.afterClosed().subscribe(result => {
      if (!result) return;
      if (result.loadedAssets) {
        this.loadedAssetsSignal.set(result.loadedAssets);
        this.fetchedGuidelineId = this.guidelineIdSignal();
      }
      this.selectionChange.emit({
        includeBrandReferenceAssets: true,
        brandAssetIds: result.selectedIds,
      });
    });
  }
}
