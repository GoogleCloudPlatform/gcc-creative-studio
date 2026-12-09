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

import {Clipboard} from '@angular/cdk/clipboard';
import {Component, computed, effect, signal} from '@angular/core';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {Router} from '@angular/router';
import {
  BrandGuidelineDialogComponent,
  BrandGuidelineDialogData,
  BrandGuidelineDialogResult,
  BrandGuidelineDialogUploadResult,
} from '../common/components/brand-guideline-dialog/brand-guideline-dialog.component';
import {ConfirmationDialogComponent} from '../common/components/confirmation-dialog/confirmation-dialog.component';
import {
  BrandGuidelineAssetModel,
  BrandGuidelineModel,
  CreateManualBrandGuidelinePayload,
  UpdateBrandGuidelinePayload,
  getEffectiveBrandPrimaryLogo,
  getEffectiveBrandVisualAssetCount,
} from '../common/models/brand-guideline.model';
import {JobStatus} from '../common/models/media-item.model';
import {WorkspaceScope} from '../common/models/workspace.model';
import {BrandGuidelineService} from '../common/services/brand-guideline/brand-guideline.service';
import {UserService} from '../common/services/user.service';
import {AudioStateService} from '../services/audio-state.service';
import {ImageStateService} from '../services/image-state.service';
import {VideoStateService} from '../services/video-state.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../utils/handleMessageSnackbar';

export interface BrandGuidelineFamily {
  parent: BrandGuidelineModel;
  children: BrandGuidelineModel[];
}

export interface BrandGuidelineCatalogueSections {
  families: BrandGuidelineFamily[];
  standalone: BrandGuidelineModel[];
}

function compareBrandGuidelines(
  a: BrandGuidelineModel,
  b: BrandGuidelineModel,
): number {
  const defDiff = Number(!!b.isDefault) - Number(!!a.isDefault);
  if (defDiff !== 0) {
    return defDiff;
  }
  const nameDiff = a.name.localeCompare(b.name, undefined, {
    sensitivity: 'base',
  });
  if (nameDiff !== 0) {
    return nameDiff;
  }
  return a.id - b.id;
}

@Component({
  selector: 'app-brand-guidelines-catalogue',
  templateUrl: './brand-guidelines-catalogue.component.html',
  styleUrls: ['./brand-guidelines-catalogue.component.scss'],
})
export class BrandGuidelinesCatalogueComponent {
  private lastLoadedWorkspaceId: number | null = null;

  readonly JobStatus = JobStatus;
  readonly WorkspaceScope = WorkspaceScope;

  readonly searchQuery = signal<string>('');
  readonly selectedCategory = signal<string>('All');
  readonly isLoading = signal<boolean>(false);
  readonly errorMessage = signal<string | null>(null);

  readonly activeWorkspace = computed(() =>
    this.workspaceStateService.activeWorkspace(),
  );
  readonly isPersonalWorkspace = computed(() =>
    this.workspaceStateService.isPersonalWorkspaceActive(),
  );

  readonly sharedWorkspaces = computed(() =>
    this.workspaceStateService
      .workspaces()
      .filter(w => w.scope !== WorkspaceScope.PERSONAL),
  );

  readonly canManage = computed(() => {
    const ws = this.activeWorkspace();
    if (!ws || ws.scope === WorkspaceScope.PERSONAL) {
      return false;
    }
    const currentUser = this.userService.getUserDetails();
    return this.workspaceStateService.canManageWorkspace(ws, currentUser);
  });

  readonly workspaceGuidelines = computed<BrandGuidelineModel[]>(() => {
    const ws = this.activeWorkspace();
    if (!ws || ws.scope === WorkspaceScope.PERSONAL) {
      return [];
    }
    return this.brandGuidelineService.catalogueByWorkspace()[ws.id] ?? [];
  });

  readonly totalCount = computed<number>(() => {
    const ws = this.activeWorkspace();
    if (!ws || ws.scope === WorkspaceScope.PERSONAL) {
      return 0;
    }
    return (
      this.brandGuidelineService.totalCountByWorkspace()[ws.id] ??
      this.workspaceGuidelines().length
    );
  });

  readonly availableCategories = computed<string[]>(() => {
    const cats = new Set<string>();
    for (const g of this.workspaceGuidelines()) {
      if (g.category?.trim()) {
        cats.add(g.category.trim());
      }
    }
    return ['All', ...Array.from(cats).sort()];
  });

  readonly processingCount = computed(
    () =>
      this.workspaceGuidelines().filter(g => g.status === JobStatus.PROCESSING)
        .length,
  );

  readonly filteredGuidelines = computed<BrandGuidelineModel[]>(() => {
    const q = this.searchQuery().trim().toLowerCase();
    const category = this.selectedCategory();
    return this.workspaceGuidelines().filter(g => {
      if (category !== 'All' && (g.category ?? '').trim() !== category) {
        return false;
      }
      if (!q) {
        return true;
      }
      const haystack = [
        g.name,
        g.parentGuidelineName ?? '',
        g.description ?? '',
        g.category ?? '',
        ...(g.tags ?? []),
        ...(g.effective?.colorPalette ?? g.colorPalette ?? []),
        g.toneOfVoiceSummary ?? '',
        g.visualStyleSummary ?? '',
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(q);
    });
  });

  readonly catalogueSections = computed<BrandGuidelineCatalogueSections>(() => {
    const items = this.filteredGuidelines();
    const byId = new Map<number, BrandGuidelineModel>();
    for (const item of items) {
      byId.set(item.id, item);
    }

    const childrenByParent = new Map<number, BrandGuidelineModel[]>();
    const unmatchedChildren: BrandGuidelineModel[] = [];

    for (const item of items) {
      if (item.parentGuidelineId && byId.has(item.parentGuidelineId)) {
        const list = childrenByParent.get(item.parentGuidelineId) ?? [];
        list.push(item);
        childrenByParent.set(item.parentGuidelineId, list);
      } else if (item.parentGuidelineId) {
        unmatchedChildren.push(item);
      }
    }

    const families: BrandGuidelineFamily[] = [];
    const standalone: BrandGuidelineModel[] = [...unmatchedChildren];

    for (const item of items) {
      if (item.parentGuidelineId) {
        continue;
      }
      const children = childrenByParent.get(item.id);
      if (children?.length) {
        families.push({
          parent: item,
          children: [...children].sort(compareBrandGuidelines),
        });
      } else {
        standalone.push(item);
      }
    }

    families.sort((a, b) => {
      const aHasDefault =
        !!a.parent.isDefault || a.children.some(c => !!c.isDefault);
      const bHasDefault =
        !!b.parent.isDefault || b.children.some(c => !!c.isDefault);
      const defDiff = Number(bHasDefault) - Number(aHasDefault);
      if (defDiff !== 0) {
        return defDiff;
      }
      return compareBrandGuidelines(a.parent, b.parent);
    });
    standalone.sort(compareBrandGuidelines);

    return {families, standalone};
  });

  getEffectivePalette(kit: BrandGuidelineModel): string[] {
    return kit.effective?.colorPalette ?? kit.colorPalette ?? [];
  }

  getPrimaryLogo(kit: BrandGuidelineModel): BrandGuidelineAssetModel | null {
    return getEffectiveBrandPrimaryLogo(kit);
  }

  getVisualAssetsCount(kit: BrandGuidelineModel): number {
    return getEffectiveBrandVisualAssetCount(kit);
  }

  getCardPreviewText(kit: BrandGuidelineModel): string {
    const raw =
      kit.description ||
      kit.effective?.visualStyleSummary ||
      kit.visualStyleSummary ||
      kit.effective?.toneOfVoiceSummary ||
      kit.toneOfVoiceSummary ||
      '';
    return raw
      .replace(/^#{1,6}\s+/gm, '')
      .replace(/^\s*[-*+]\s+/gm, '')
      .replace(/\*\*([^*]+)\*\*/g, '$1')
      .replace(/__([^_]+)__/g, '$1')
      .replace(/\*([^*]+)\*/g, '$1')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/\s+/g, ' ')
      .trim();
  }

  getCustomizationBadges(kit: BrandGuidelineModel): string[] {
    const sources = kit.effective?.fieldSources;
    if (!sources) {
      return [];
    }
    const labels: Record<string, string> = {
      color_palette: 'Palette',
      visual_assets: 'Assets',
      brand_donts: "Don'ts",
      image_guidance: 'Image',
      video_guidance: 'Video',
      audio_guidance: 'Audio',
      copy_guidance: 'Copy',
      visual_style_summary: 'Visual',
      tone_of_voice_summary: 'Tone',
    };
    const out: string[] = [];
    for (const [field, src] of Object.entries(sources)) {
      if (src === 'extended' || src === 'overridden') {
        const label = labels[field];
        if (label) {
          out.push(
            `${label} ${src === 'extended' ? 'Extended' : 'Overridden'}`,
          );
        }
      }
    }
    return out.slice(0, 3);
  }

  constructor(
    private workspaceStateService: WorkspaceStateService,
    private brandGuidelineService: BrandGuidelineService,
    private userService: UserService,
    private imageStateService: ImageStateService,
    private videoStateService: VideoStateService,
    private audioStateService: AudioStateService,
    private dialog: MatDialog,
    private snackBar: MatSnackBar,
    private clipboard: Clipboard,
    private router: Router,
  ) {
    effect(
      () => {
        const ws = this.activeWorkspace();
        if (!ws || ws.scope === WorkspaceScope.PERSONAL) {
          this.lastLoadedWorkspaceId = null;
          this.isLoading.set(false);
          this.errorMessage.set(null);
          return;
        }
        if (this.lastLoadedWorkspaceId !== ws.id) {
          this.lastLoadedWorkspaceId = ws.id;
          this.selectedCategory.set('All');
          this.searchQuery.set('');
          this.loadCatalogue(ws.id);
        }
      },
      {allowSignalWrites: true},
    );
  }

  loadCatalogue(workspaceId?: number): void {
    const targetId = workspaceId ?? this.activeWorkspace()?.id;
    if (!targetId) {
      return;
    }
    this.isLoading.set(true);
    this.errorMessage.set(null);
    this.brandGuidelineService
      .listBrandGuidelinesForWorkspace(targetId, {limit: 100})
      .subscribe({
        next: () => {
          this.isLoading.set(false);
        },
        error: err => {
          this.isLoading.set(false);
          this.errorMessage.set(
            err?.error?.detail || 'Could not load brand guidelines catalogue.',
          );
        },
      });
  }

  switchToWorkspace(workspaceId: number): void {
    this.workspaceStateService.setActiveWorkspaceId(workspaceId);
  }

  onSearchInput(value: string): void {
    this.searchQuery.set(value);
  }

  selectCategory(category: string): void {
    this.selectedCategory.set(category);
  }

  copyColor(event: MouseEvent, color: string): void {
    event.stopPropagation();
    this.clipboard.copy(color);
    handleSuccessSnackbar(this.snackBar, `Copied ${color}`);
  }

  openAddDialog(): void {
    const ws = this.activeWorkspace();
    if (!ws || ws.scope === WorkspaceScope.PERSONAL || !this.canManage()) {
      return;
    }
    this.openCreateDialog(ws.id);
  }

  openCreateSubGuidelineDialog(
    parent: BrandGuidelineModel,
    event?: MouseEvent,
  ): void {
    event?.stopPropagation();
    const ws = this.activeWorkspace();
    if (
      !ws ||
      ws.scope === WorkspaceScope.PERSONAL ||
      !this.canManage() ||
      parent.status !== JobStatus.COMPLETED ||
      parent.parentGuidelineId
    ) {
      return;
    }
    this.openCreateDialog(ws.id, parent);
  }

  private openCreateDialog(
    workspaceId: number,
    parentGuideline?: BrandGuidelineModel,
  ): void {
    const dialogRef = this.dialog.open<
      BrandGuidelineDialogComponent,
      BrandGuidelineDialogData,
      BrandGuidelineDialogResult | undefined
    >(BrandGuidelineDialogComponent, {
      width: '680px',
      maxWidth: '92vw',
      panelClass: 'brand-guideline-dialog',
      data: {
        workspaceId,
        guideline: null,
        parentGuideline: parentGuideline ?? null,
        canEdit: this.canManage(),
        allowDefaultToggle: true,
        initialMode: parentGuideline ? 'manual' : undefined,
      },
    });

    dialogRef.afterClosed().subscribe(result => {
      if (!result) {
        return;
      }
      if ('manualCreate' in result) {
        this.createManualGuideline(result.manualCreate);
      } else if ('file' in result && result.file && result.name) {
        this.startUpload(workspaceId, result);
      }
    });
  }

  openEditDialog(guideline: BrandGuidelineModel, event?: MouseEvent): void {
    event?.stopPropagation();
    const ws = this.activeWorkspace();
    if (
      !ws ||
      ws.scope === WorkspaceScope.PERSONAL ||
      !this.canManage() ||
      guideline.status !== JobStatus.COMPLETED
    ) {
      return;
    }
    this.showGuidelineDetailModal(ws.id, guideline, 'edit');
  }

  openDetailDialog(guideline: BrandGuidelineModel): void {
    const ws = this.activeWorkspace();
    if (!ws || ws.scope === WorkspaceScope.PERSONAL) {
      return;
    }

    // Fetch fresh details (with presigned source PDF URLs) when completed.
    if (guideline.status === JobStatus.COMPLETED) {
      this.brandGuidelineService.getBrandGuidelineById(guideline.id).subscribe({
        next: full => this.showGuidelineDetailModal(ws.id, full),
        error: () => this.showGuidelineDetailModal(ws.id, guideline),
      });
    } else {
      this.showGuidelineDetailModal(ws.id, guideline);
    }
  }

  private showGuidelineDetailModal(
    workspaceId: number,
    guideline: BrandGuidelineModel,
    initialMode: 'view' | 'edit' = 'view',
  ): void {
    const parentGuideline = guideline.parentGuidelineId
      ? (this.workspaceGuidelines().find(
          g => g.id === guideline.parentGuidelineId,
        ) ?? null)
      : null;
    const dialogRef = this.dialog.open<
      BrandGuidelineDialogComponent,
      BrandGuidelineDialogData,
      BrandGuidelineDialogResult | undefined
    >(BrandGuidelineDialogComponent, {
      width: '800px',
      maxWidth: '92vw',
      panelClass: 'brand-guideline-dialog',
      data: {
        workspaceId,
        guideline,
        parentGuideline,
        canEdit: this.canManage(),
        showStudioActions: true,
        allowDefaultToggle: true,
        initialMode,
      },
    });

    dialogRef.afterClosed().subscribe(result => {
      if (!result) {
        return;
      }
      if ('useIn' in result) {
        this.useInStudio(guideline, result.useIn);
      } else if ('setDefault' in result && result.setDefault) {
        this.setDefault(guideline);
      } else if ('createSubGuideline' in result && result.createSubGuideline) {
        this.openCreateSubGuidelineDialog(guideline);
      } else if ('detach' in result && result.detach) {
        this.confirmDetach(guideline);
      } else if ('delete' in result && result.delete) {
        this.confirmDelete(guideline);
      } else if ('inlineEdit' in result) {
        this.saveInlineEdit(guideline, result.inlineEdit);
      } else if ('file' in result && result.file && result.name) {
        this.startUpload(workspaceId, result);
      }
    });
  }

  setDefault(guideline: BrandGuidelineModel, event?: MouseEvent): void {
    event?.stopPropagation();
    if (
      !this.canManage() ||
      guideline.isDefault ||
      guideline.status !== JobStatus.COMPLETED
    ) {
      return;
    }
    this.brandGuidelineService
      .setDefaultBrandGuideline(guideline.id)
      .subscribe({
        next: () => {
          handleSuccessSnackbar(
            this.snackBar,
            `"${guideline.name}" is now the workspace default.`,
          );
        },
        error: err => {
          handleErrorSnackbar(
            this.snackBar,
            err,
            'Could not set workspace default',
          );
        },
      });
  }

  confirmDetach(guideline: BrandGuidelineModel, event?: MouseEvent): void {
    event?.stopPropagation();
    if (!this.canManage() || !guideline.parentGuidelineId) {
      return;
    }
    const parentLabel = guideline.parentGuidelineName || 'its parent kit';
    const visualAssetsMode =
      guideline.inheritanceModes?.['visual_assets'] ?? 'inherit';
    const hiddenOwnAssetCount =
      visualAssetsMode === 'inherit'
        ? (guideline.visualAssetCount ?? guideline.visualAssets?.length ?? 0)
        : 0;
    const hiddenAssetsNotice =
      hiddenOwnAssetCount > 0
        ? ` Note: ${hiddenOwnAssetCount} hidden sub-kit visual ${
            hiddenOwnAssetCount === 1 ? 'asset' : 'assets'
          } under Inherit mode will be removed (switch Visual Brand Assets to Extend or Override first to keep them).`
        : '';
    const confirmRef = this.dialog.open(ConfirmationDialogComponent, {
      data: {
        title: 'Detach Sub-Guideline to Standalone?',
        message: `Detach "${guideline.name}" from "${parentLabel}"? The effective inherited and extended rules shown in Preview Effective Rules will be copied onto this kit, and future updates to "${parentLabel}" will no longer flow down.${hiddenAssetsNotice}`,
        confirmLabel: 'Detach',
        confirmColor: 'primary',
      },
    });

    confirmRef.afterClosed().subscribe(confirmed => {
      if (!confirmed) {
        return;
      }
      this.brandGuidelineService
        .detachBrandGuideline(guideline.id, guideline.parentGuidelineId)
        .subscribe({
          next: detached => {
            handleSuccessSnackbar(
              this.snackBar,
              `Detached "${detached.name}" into a standalone brand kit.`,
            );
          },
          error: err => {
            handleErrorSnackbar(
              this.snackBar,
              err,
              'Could not detach sub-guideline',
            );
          },
        });
    });
  }

  confirmDelete(guideline: BrandGuidelineModel, event?: MouseEvent): void {
    event?.stopPropagation();
    if (!this.canManage()) {
      return;
    }
    if ((guideline.childCount ?? 0) > 0) {
      handleErrorSnackbar(
        this.snackBar,
        {
          message: `Cannot delete "${guideline.name}" because ${guideline.childCount} sub-guideline(s) inherit from it. Detach or delete the sub-guidelines first.`,
        },
        'Delete Blocked',
      );
      return;
    }
    const confirmRef = this.dialog.open(ConfirmationDialogComponent, {
      data: {
        title: 'Delete Brand Guideline?',
        message: `Are you sure you want to delete "${guideline.name}"? This will remove its PDF assets and cannot be undone.`,
      },
    });

    confirmRef.afterClosed().subscribe(confirmed => {
      if (!confirmed) {
        return;
      }
      const wsId = this.activeWorkspace()?.id;
      this.brandGuidelineService
        .deleteBrandGuideline(guideline.id, wsId)
        .subscribe({
          next: () => {
            handleSuccessSnackbar(
              this.snackBar,
              `Deleted "${guideline.name}".`,
            );
            if (wsId && guideline.isDefault) {
              // Refresh so the backend-promoted next default reflects immediately.
              this.loadCatalogue(wsId);
            }
          },
          error: err => {
            handleErrorSnackbar(
              this.snackBar,
              err,
              'Could not delete brand guideline',
            );
          },
        });
    });
  }

  useInStudio(
    guideline: BrandGuidelineModel,
    target: 'image' | 'video' | 'audio',
    event?: MouseEvent,
  ): void {
    event?.stopPropagation();
    if (guideline.status !== JobStatus.COMPLETED) {
      return;
    }
    if (target === 'image') {
      this.imageStateService.updateState({
        useBrandGuidelines: true,
        brandGuidelineId: guideline.id,
      });
      void this.router.navigate(['/']);
    } else if (target === 'audio') {
      this.audioStateService.updateState({
        useBrandGuidelines: true,
        brandGuidelineId: guideline.id,
      });
      void this.router.navigate(['/audio']);
    } else {
      this.videoStateService.updateState({
        useBrandGuidelines: true,
        brandGuidelineId: guideline.id,
      });
      void this.router.navigate(['/video']);
    }
  }

  private createManualGuideline(
    payload: CreateManualBrandGuidelinePayload,
  ): void {
    if (!this.canManage()) {
      return;
    }
    this.brandGuidelineService.createManualBrandGuideline(payload).subscribe({
      next: created => {
        handleSuccessSnackbar(
          this.snackBar,
          `Created "${created.name}" brand guideline.`,
        );
      },
      error: err => {
        handleErrorSnackbar(
          this.snackBar,
          err,
          'Could not create brand guideline',
        );
      },
    });
  }

  private saveInlineEdit(
    guideline: BrandGuidelineModel,
    payload: UpdateBrandGuidelinePayload,
  ): void {
    if (!this.canManage()) {
      return;
    }
    this.brandGuidelineService
      .updateBrandGuideline(guideline.id, payload)
      .subscribe({
        next: updated => {
          handleSuccessSnackbar(this.snackBar, `Saved "${updated.name}".`);
          const wsId = this.activeWorkspace()?.id;
          if (wsId && (guideline.childCount ?? 0) > 0) {
            this.loadCatalogue(wsId);
          }
        },
        error: err => {
          handleErrorSnackbar(
            this.snackBar,
            err,
            'Could not save brand guideline',
          );
        },
      });
  }

  private startUpload(
    workspaceId: number,
    payload: BrandGuidelineDialogUploadResult,
  ): void {
    if (!this.canManage()) {
      return;
    }
    handleSuccessSnackbar(
      this.snackBar,
      `Uploading "${payload.name}", please keep this tab open until upload completes...`,
    );

    this.brandGuidelineService
      .createBrandGuideline(workspaceId, payload.file, payload.name, {
        description: payload.description,
        category: payload.category,
        tags: payload.tags,
        isDefault: payload.isDefault,
        replaceGuidelineId: payload.replaceGuidelineId,
        parentGuidelineId: payload.parentGuidelineId,
      })
      .subscribe({
        next: () => {
          handleSuccessSnackbar(
            this.snackBar,
            `"${payload.name}" uploaded! Gemini is extracting guidelines in the background.`,
          );
        },
        error: err => {
          handleErrorSnackbar(this.snackBar, err, 'Upload failed');
        },
      });
  }
}
