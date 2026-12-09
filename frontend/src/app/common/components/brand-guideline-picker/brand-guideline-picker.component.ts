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
  computed,
  effect,
  EventEmitter,
  Input,
  Output,
  signal,
} from '@angular/core';
import {Router} from '@angular/router';
import {
  BrandGuidelineAssetModel,
  BrandGuidelineModel,
  getEffectiveBrandPrimaryLogo,
  getEffectiveBrandVisualAssetCount,
} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {WorkspaceScope} from '../../models/workspace.model';
import {BrandGuidelineService} from '../../services/brand-guideline/brand-guideline.service';
import {WorkspaceStateService} from '../../../services/workspace/workspace-state.service';

export interface BrandGuidelineSelectionChange {
  useBrandGuidelines: boolean;
  brandGuidelineId: number | null;
}

@Component({
  selector: 'app-brand-guideline-picker',
  templateUrl: './brand-guideline-picker.component.html',
  styleUrls: ['./brand-guideline-picker.component.scss'],
})
export class BrandGuidelinePickerComponent {
  private readonly useFlag = signal<boolean>(false);
  private readonly selectedId = signal<number | null>(null);
  private lastLoadedWorkspaceId: number | null = null;
  readonly isLoading = signal<boolean>(false);

  @Input()
  set useBrandGuidelines(value: boolean | undefined) {
    this.useFlag.set(!!value);
  }

  @Input()
  set selectedGuidelineId(value: number | null | undefined) {
    this.selectedId.set(value ?? null);
  }

  @Output()
  selectionChange = new EventEmitter<BrandGuidelineSelectionChange>();

  readonly activeWorkspace = computed(() =>
    this.workspaceStateService.activeWorkspace(),
  );

  readonly isPersonalWorkspace = computed(
    () => this.activeWorkspace()?.scope === WorkspaceScope.PERSONAL,
  );

  readonly isDisabled = computed(
    () => !this.activeWorkspace() || this.isPersonalWorkspace(),
  );

  readonly completedGuidelines = computed<BrandGuidelineModel[]>(() => {
    const ws = this.activeWorkspace();
    if (!ws || ws.scope === WorkspaceScope.PERSONAL) {
      return [];
    }
    const items =
      this.brandGuidelineService.catalogueByWorkspace()[ws.id] ?? [];
    return items.filter(g => g.status === JobStatus.COMPLETED);
  });

  readonly selectedGuideline = computed<BrandGuidelineModel | null>(() => {
    if (this.isDisabled() || !this.useFlag()) {
      return null;
    }
    const list = this.completedGuidelines();
    if (!list.length) {
      return null;
    }
    const explicitId = this.selectedId();
    if (explicitId !== null) {
      return list.find(g => g.id === explicitId) ?? null;
    }
    return list.find(g => g.isDefault) ?? list[0] ?? null;
  });

  readonly isActive = computed(() => this.selectedGuideline() !== null);

  readonly buttonTooltip = computed(() => {
    if (!this.activeWorkspace()) {
      return 'Loading workspace...';
    }
    if (this.isPersonalWorkspace()) {
      return 'Switch to a shared workspace to use Brand Guidelines';
    }
    const selected = this.selectedGuideline();
    if (selected) {
      return `Active Brand Guideline: ${selected.name}`;
    }
    if (!this.completedGuidelines().length) {
      return 'No brand guidelines in this workspace yet';
    }
    return 'Select a Brand Guideline from this workspace';
  });

  readonly buttonLabel = computed(() => {
    const selected = this.selectedGuideline();
    if (selected) {
      return selected.name;
    }
    return 'Brand Guidelines';
  });

  constructor(
    private workspaceStateService: WorkspaceStateService,
    private brandGuidelineService: BrandGuidelineService,
    private router: Router,
  ) {
    effect(
      () => {
        const ws = this.activeWorkspace();
        if (!ws) {
          // Workspaces are still loading — preserve restored selection until resolved.
          this.lastLoadedWorkspaceId = null;
          return;
        }
        if (ws.scope === WorkspaceScope.PERSONAL) {
          this.lastLoadedWorkspaceId = null;
          if (this.useFlag() || this.selectedId() !== null) {
            this.emitSelection(false, null);
          }
          return;
        }

        if (this.lastLoadedWorkspaceId !== ws.id) {
          this.lastLoadedWorkspaceId = ws.id;
          this.loadWorkspaceCatalogue(ws.id);
        }
      },
      {allowSignalWrites: true},
    );

    // If the user switches shared workspaces and the previously selected kit
    // does not belong to the newly active workspace, clear the stale selection.
    effect(
      () => {
        const ws = this.activeWorkspace();
        const explicitId = this.selectedId();
        if (
          !ws ||
          ws.scope === WorkspaceScope.PERSONAL ||
          explicitId === null
        ) {
          return;
        }
        const cached = this.brandGuidelineService.catalogueByWorkspace()[ws.id];
        if (!cached) {
          return;
        }
        const stillValid = cached.some(
          g => g.id === explicitId && g.status === JobStatus.COMPLETED,
        );
        if (!stillValid) {
          this.emitSelection(false, null);
        }
      },
      {allowSignalWrites: true},
    );
  }

  private loadWorkspaceCatalogue(workspaceId: number): void {
    this.isLoading.set(true);
    this.brandGuidelineService
      .listBrandGuidelinesForWorkspace(workspaceId, {limit: 100})
      .subscribe({
        next: () => this.isLoading.set(false),
        error: () => this.isLoading.set(false),
      });
  }

  selectOff(): void {
    this.emitSelection(false, null);
  }

  selectGuideline(guideline: BrandGuidelineModel): void {
    this.emitSelection(true, guideline.id);
  }

  openCatalogue(): void {
    void this.router.navigate(['/brand-guidelines']);
  }

  getPrimaryLogo(kit: BrandGuidelineModel): BrandGuidelineAssetModel | null {
    return getEffectiveBrandPrimaryLogo(kit);
  }

  getVisualAssetsCount(kit: BrandGuidelineModel): number {
    return getEffectiveBrandVisualAssetCount(kit);
  }

  private emitSelection(
    useBrandGuidelines: boolean,
    brandGuidelineId: number | null,
  ): void {
    this.useFlag.set(useBrandGuidelines);
    this.selectedId.set(brandGuidelineId);
    this.selectionChange.emit({useBrandGuidelines, brandGuidelineId});
  }
}
