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

import {
  ChangeDetectorRef,
  Component,
  OnDestroy,
  OnInit,
  signal,
} from '@angular/core';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {Router} from '@angular/router';
import PhotoSwipeLightbox from 'photoswipe/lightbox';
import {Observable, Subject} from 'rxjs';
import {distinctUntilChanged, takeUntil} from 'rxjs/operators';
import {AssetTypeEnum} from '../admin/source-assets-management/source-asset.model';
import {ImageSelectorComponent} from '../common/components/image-selector/image-selector.component';
import {JobStatus, MediaItem} from '../common/models/media-item.model';
import {CleanUpscaleRequest} from '../common/models/search.model';
import {PromoteLauncherService} from '../common/services/promote-launcher.service';
import {SourceAssetResponseDto} from '../common/services/source-asset.service';
import {SearchService} from '../services/search/search.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {handleErrorSnackbar} from '../utils/handleMessageSnackbar';
import {
  computeLightboxFallbackDimensions,
  formatCssAspectRatio,
  ImageDimensions,
  resolveComparisonAspectRatio,
} from './upscale.utils';

export type UpscaleResolutionTier = '2K' | '4K' | '8K';

export interface SelectedUpscaleAsset extends SourceAssetResponseDto {
  itemType?: 'media_item' | 'source_asset';
  isMediaItem?: boolean;
  mediaIndex?: number;
}

interface UploadedAsset {
  name: string;
  url: string;
}

interface AssetPair {
  original: UploadedAsset | null;
  upscaled: UploadedAsset | null;
  aspectRatio?: string;
}

@Component({
  selector: 'app-upscale',
  templateUrl: './upscale.component.html',
  styleUrls: ['./upscale.component.scss'],
})
export class UpscaleComponent implements OnInit, OnDestroy {
  assetPair: AssetPair = {original: null, upscaled: null};
  isLoadingUpscale = false;
  sliderValue = 50;
  showErrorOverlay = true;
  readonly assetType = AssetTypeEnum.GENERIC_IMAGE;
  public readonly JobStatus = JobStatus;

  readonly resolutionTiers: ReadonlyArray<UpscaleResolutionTier> = [
    '2K',
    '4K',
    '8K',
  ];
  readonly targetResolution = signal<UpscaleResolutionTier>('2K');
  readonly measuredAspectRatio = signal<number | null>(null);
  readonly upscaledDimensions = signal<ImageDimensions | null>(null);

  selectedAsset: SelectedUpscaleAsset | null = null;
  completedJobId: number | null = null;
  completedJob: MediaItem | null = null;

  private readonly destroy$ = new Subject<void>();
  private lightbox: PhotoSwipeLightbox | null = null;

  activeUpscaleJob$: Observable<MediaItem | null>;

  constructor(
    private dialog: MatDialog,
    private cdr: ChangeDetectorRef,
    private searchService: SearchService,
    private _snackBar: MatSnackBar,
    private router: Router,
    private workspaceStateService: WorkspaceStateService,
    private promoteLauncher: PromoteLauncherService,
  ) {
    this.activeUpscaleJob$ = this.searchService.activeCleanUpscaleJob$;
  }

  get isCompletedInPersonalWorkspace(): boolean {
    return this.workspaceStateService.isPersonalItem(this.completedJob);
  }

  get promoteButtonLabel(): string {
    return this.promoteLauncher.getPromoteButtonLabel();
  }

  get aspectRatioValue(): number {
    return resolveComparisonAspectRatio(
      this.measuredAspectRatio(),
      this.assetPair.aspectRatio,
    );
  }

  get comparisonAspectRatioCss(): string {
    return formatCssAspectRatio(this.aspectRatioValue);
  }

  openPromoteDialog(): void {
    const jobId = this.completedJob?.id ?? this.completedJobId;
    if (!jobId) {
      return;
    }
    this.promoteLauncher
      .openPromoteDialog({
        sourceWorkspaceId: this.completedJob?.workspaceId,
        items: [{id: jobId, type: 'media_item'}],
        itemLabel:
          this.completedJob?.originalPrompt ||
          this.completedJob?.prompt ||
          'Upscaled image',
      })
      .subscribe();
  }

  ngOnInit(): void {
    this.activeUpscaleJob$
      .pipe(
        takeUntil(this.destroy$),
        distinctUntilChanged(
          (prev, curr) =>
            prev?.id === curr?.id &&
            prev?.status === curr?.status &&
            prev?.presignedUrls?.[0] === curr?.presignedUrls?.[0] &&
            prev?.originalPresignedUrls?.[0] ===
              curr?.originalPresignedUrls?.[0],
        ),
      )
      .subscribe(activeJob => {
        if (!activeJob) {
          this.isLoadingUpscale = false;
          this.cdr.detectChanges();
          return;
        }

        this.isLoadingUpscale = activeJob.status === JobStatus.PROCESSING;

        if (activeJob.status === JobStatus.PROCESSING) {
          this.upscaledDimensions.set(null);
        } else if (activeJob.status === JobStatus.COMPLETED) {
          this.showErrorOverlay = true;
          if (this.completedJobId !== activeJob.id) {
            this.upscaledDimensions.set(null);
          }
          this.completedJobId = activeJob.id;
          this.completedJob = activeJob;
          this.destroyLightbox();

          const originalUrl =
            activeJob.originalPresignedUrls?.[0] ||
            this.assetPair.original?.url ||
            '';
          const upscaledUrl = activeJob.presignedUrls?.[0] || '';

          this.assetPair.original = originalUrl
            ? {
                name: this.assetPair.original?.name || 'Original Image',
                url: originalUrl,
              }
            : null;
          this.assetPair.upscaled = upscaledUrl
            ? {
                name: 'Upscaled Image',
                url: upscaledUrl,
              }
            : null;
          this.assetPair.aspectRatio =
            activeJob.aspectRatio || this.assetPair.aspectRatio;
        } else if (
          activeJob.status === JobStatus.FAILED ||
          activeJob.status === JobStatus.STOPPED
        ) {
          this.isLoadingUpscale = false;
          this.showErrorOverlay = activeJob.status === JobStatus.FAILED;
          this.completedJobId = null;
          this.completedJob = null;
          this.assetPair.upscaled = null;
          this.upscaledDimensions.set(null);
          this.destroyLightbox();
        }

        this.cdr.detectChanges();
      });
  }

  ngOnDestroy(): void {
    this.destroyLightbox();
    this.destroy$.next();
    this.destroy$.complete();
  }

  closeErrorOverlay(): void {
    this.showErrorOverlay = false;
    this.isLoadingUpscale = false;
    this.searchService.clearActiveCleanUpscaleJob();
  }

  setTargetResolution(tier: UpscaleResolutionTier): void {
    this.targetResolution.set(tier);
  }

  onPreviewOrOriginalImageLoad(event: Event): void {
    const img = event.target as HTMLImageElement | null;
    if (!img || !img.naturalWidth || !img.naturalHeight) {
      return;
    }
    this.measuredAspectRatio.set(img.naturalWidth / img.naturalHeight);
    this.cdr.markForCheck();
  }

  onUpscaledImageLoad(event: Event): void {
    const img = event.target as HTMLImageElement | null;
    if (!img || !img.naturalWidth || !img.naturalHeight) {
      return;
    }
    this.upscaledDimensions.set({
      width: img.naturalWidth,
      height: img.naturalHeight,
    });
    this.measuredAspectRatio.set(img.naturalWidth / img.naturalHeight);
    this.cdr.markForCheck();
  }

  openFullSizeView(): void {
    const upscaledUrl = this.assetPair.upscaled?.url;
    if (!upscaledUrl) {
      return;
    }
    this.destroyLightbox();
    const dims =
      this.upscaledDimensions() ??
      computeLightboxFallbackDimensions(this.aspectRatioValue);
    this.lightbox = this.createLightbox(
      upscaledUrl,
      dims,
      this.completedJob?.originalPrompt ||
        this.completedJob?.prompt ||
        'Upscaled image',
    );
    this.lightbox.init();
    this.lightbox.loadAndOpen(0);
  }

  protected createLightbox(
    src: string,
    dims: ImageDimensions,
    alt: string,
  ): PhotoSwipeLightbox {
    return new PhotoSwipeLightbox({
      dataSource: [{src, width: dims.width, height: dims.height, alt}],
      pswpModule: () => import('photoswipe'),
    });
  }

  private destroyLightbox(): void {
    if (this.lightbox) {
      this.lightbox.destroy();
      this.lightbox = null;
    }
  }

  openUploaderDialog(event?: MouseEvent): void {
    if (event) event.stopPropagation();
    if (this.isLoadingUpscale) {
      return;
    }

    const dialogRef = this.dialog.open(ImageSelectorComponent, {
      width: '90vw',
      height: '80vh',
      maxWidth: '90vw',
      data: {
        mimeType: 'image/*',
        assetType: this.assetType,
        enableUpscale: false,
        showFooter: true,
        maxSelection: 1,
      },
    });

    dialogRef
      .afterClosed()
      .pipe(takeUntil(this.destroy$))
      .subscribe(result => {
        if (!result) {
          return;
        }

        const asset = this.extractSelectedAsset(result);
        if (!asset) {
          return;
        }

        this.searchService.clearActiveCleanUpscaleJob();
        this.destroyLightbox();
        this.measuredAspectRatio.set(null);
        this.upscaledDimensions.set(null);
        this.selectedAsset = asset;
        this.assetPair = {
          original: {
            name: asset.originalFilename || 'Original Image',
            url: asset.presignedUrl || asset.gcsUri,
          },
          upscaled: null,
          aspectRatio: asset.aspectRatio,
        };
        this.sliderValue = 50;
        this.completedJobId = null;
        this.completedJob = null;
        this.cdr.detectChanges();
      });
  }

  private extractSelectedAsset(result: {
    asset?: SelectedUpscaleAsset;
    mediaItem?: MediaItem;
    selectedIndex?: number;
    gcsUris?: string[];
    id?: number;
  }): SelectedUpscaleAsset | null {
    if (result.asset) {
      return result.asset;
    }
    if (result.mediaItem) {
      return this.mediaItemToSelectedAsset(
        result.mediaItem,
        result.selectedIndex ?? 0,
      );
    }
    if (result.gcsUris && result.gcsUris.length > 0) {
      return this.mediaItemToSelectedAsset(result as unknown as MediaItem, 0);
    }
    if (result.id) {
      return result as unknown as SelectedUpscaleAsset;
    }
    return null;
  }

  private mediaItemToSelectedAsset(
    mediaItem: MediaItem,
    index: number,
  ): SelectedUpscaleAsset {
    const safeIndex = Math.max(0, index);
    const gcsUri = mediaItem.gcsUris?.[safeIndex] || '';
    const presignedUrl = mediaItem.presignedUrls?.[safeIndex] || gcsUri;
    const presignedThumb =
      mediaItem.presignedThumbnailUrls?.[safeIndex] || presignedUrl;

    return {
      id: mediaItem.id,
      userId: mediaItem.userEmail || '',
      gcsUri,
      originalFilename:
        mediaItem.titles?.[safeIndex] || mediaItem.prompt || 'Generated Image',
      mimeType: mediaItem.mimeType || 'image/png',
      aspectRatio: mediaItem.aspectRatio || '1:1',
      fileHash: '',
      createdAt: mediaItem.createdAt || '',
      updatedAt: mediaItem.updatedAt || '',
      presignedUrl,
      presignedThumbnailUrl: presignedThumb,
      presignedOriginalUrl:
        mediaItem.originalPresignedUrls?.[safeIndex] || presignedUrl,
      itemType: 'media_item',
      mediaIndex: safeIndex,
    };
  }

  startUpscale(): void {
    if (!this.selectedAsset || this.isLoadingUpscale) {
      return;
    }

    const {workspaceId} = this.workspaceStateService.getTargetWorkspaceParam();
    if (workspaceId === null || workspaceId === undefined) {
      handleErrorSnackbar(
        this._snackBar,
        {message: 'No active workspace is available for upscaling.'},
        'Upscale Start Failed',
      );
      return;
    }

    const isMediaItem =
      this.selectedAsset.itemType === 'media_item' ||
      this.selectedAsset.isMediaItem === true;

    const req: CleanUpscaleRequest = {
      workspaceId,
      targetResolution: this.targetResolution(),
      ...(isMediaItem
        ? {
            sourceMediaItems: [
              {
                mediaItemId: this.selectedAsset.id,
                mediaIndex: this.selectedAsset.mediaIndex ?? 0,
                role: 'input',
              },
            ],
            parentMediaItemId: this.selectedAsset.id,
          }
        : {
            sourceAssetIds: [this.selectedAsset.id],
          }),
    };

    this.isLoadingUpscale = true;
    this.searchService.startCleanUpscaleJob(req).subscribe({
      next: () => {
        // State updates are driven by activeUpscaleJob$.
      },
      error: err => {
        console.error('Failed to start clean upscale:', err);
        this.isLoadingUpscale = false;
        handleErrorSnackbar(this._snackBar, err, 'Upscale Start Failed');
        this.cdr.detectChanges();
      },
    });
  }

  async downloadUpscaled(): Promise<void> {
    if (!this.assetPair.upscaled) return;
    const imageUrl = this.assetPair.upscaled.url;

    try {
      const response = await fetch(imageUrl);
      const blob = await response.blob();
      const blobUrl = window.URL.createObjectURL(blob);

      const link = document.createElement('a');
      link.href = blobUrl;
      const resolutionTag = (
        this.completedJob?.resolution || this.targetResolution()
      ).toLowerCase();
      link.download = `upscaled-${resolutionTag}-${Date.now()}.png`;

      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(blobUrl);
    } catch (error) {
      console.error(
        'Download failed. Falling back to default link behavior.',
        error,
      );
      window.open(imageUrl, '_blank');
    }
  }

  navigateToDetails(): void {
    if (this.completedJobId) {
      void this.router.navigate(['/gallery', this.completedJobId]);
    }
  }

  clearImage(event: MouseEvent): void {
    event.stopPropagation();
    this.destroyLightbox();
    this.assetPair = {original: null, upscaled: null};
    this.isLoadingUpscale = false;
    this.selectedAsset = null;
    this.completedJobId = null;
    this.completedJob = null;
    this.sliderValue = 50;
    this.measuredAspectRatio.set(null);
    this.upscaledDimensions.set(null);
    this.searchService.clearActiveCleanUpscaleJob();
  }

  onDragOver(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();
  }

  onDrop(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();
    if (this.isLoadingUpscale) {
      return;
    }
    this.openUploaderDialog();
  }
}
