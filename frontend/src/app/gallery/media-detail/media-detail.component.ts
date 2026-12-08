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

import {Component, OnDestroy, computed, inject, signal} from '@angular/core';
import {Clipboard} from '@angular/cdk/clipboard';
import {MatSnackBar} from '@angular/material/snack-bar';
import {MatDialog} from '@angular/material/dialog';
import {DomSanitizer, SafeHtml} from '@angular/platform-browser';
import {ActivatedRoute, NavigationExtras, Router} from '@angular/router';
import {first, Subscription} from 'rxjs';
import {
  AudioMusicalProfile,
  AudioTrackAnalysis,
  EnrichedSourceAsset,
  EnrichedSourceMediaItem,
  ItemLineageResponse,
  LineageItemType,
  LineageNode,
  MediaItem,
  SongStructureEntry,
  buildAudioIterationRemixState,
  formatMusicalProfileEntries,
  getAudioIterationSteps,
  getAudioTrackAnalysis,
  getAudioTrackMusicalProfile,
} from '../../common/models/media-item.model';
import {
  GalleryItem,
  RevisionHistoryResponse,
} from '../../common/models/gallery-item.model';
import {CreatePromptMediaDto} from '../../common/models/prompt.model';
import {SourceMediaItemLink} from '../../common/models/search.model';
import {AuthService} from '../../common/services/auth.service';
import {LoadingService} from '../../common/services/loading.service';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../../utils/handleMessageSnackbar';
import {GalleryService} from '../gallery.service';
import {ConfirmationDialogComponent} from '../../common/components/confirmation-dialog/confirmation-dialog.component';
import {PromoteLauncherService} from '../../common/services/promote-launcher.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {FolderService} from '../../common/services/folder.service';
import {FolderBreadcrumb} from '../../common/models/folder.model';
import {
  MODEL_CONFIGS,
  isNanoBanana3Model,
  normalizeImageModelId,
} from '../../common/config/model-config';
import {DEFAULT_OMNI_MODEL} from '../../services/video-state.service';

/**
 * One segment of the location trail shown above the media details.
 * `id === null` marks the collapsed "…" segment that stands in for the
 * folders hidden between the root folder and the last two ancestors.
 */
export interface LocationCrumb {
  id: number | null;
  name: string;
  tooltip?: string;
}

/** Folder segments shown before the trail collapses the middle into "…". */
export const MAX_VISIBLE_FOLDER_CRUMBS = 3;

const SOURCE_ROLE_BADGES: Record<string, string> = {
  input: 'Input',
  image_edit_source: 'Edited',
  crop_source: 'Cropped',
  upscale_source: 'Upscaled',
  omni_edit_source: 'Omni Edit',
  audio_iteration_source: 'Iterated',
  audio_stem_source: 'Stem Mix',
  start_frame: 'Start Frame',
  end_frame: 'End Frame',
  style_reference: 'Style Ref',
  image_reference_style: 'Style Ref',
  image_reference_asset: 'Image Ref',
  video_reference: 'Video Ref',
  video_extension_source: 'Extended',
  concatenation_source: 'Clip Source',
  youtube_video_reference: 'YouTube Ref',
  vto_person: 'Person',
  vto_top: 'Top',
  vto_bottom: 'Bottom',
  vto_dress: 'Dress',
  vto_shoe: 'Shoes',
  mask: 'Mask',
};

@Component({
  selector: 'app-media-detail',
  templateUrl: './media-detail.component.html',
  styleUrls: ['./media-detail.component.scss'],
})
export class MediaDetailComponent implements OnDestroy {
  private routeSub?: Subscription;
  private mediaSub?: Subscription;
  private lineageSub?: Subscription;
  private clipboard = inject(Clipboard, {optional: true});

  private readonly mediaItemSignal = signal<GalleryItem | undefined>(undefined);
  private readonly currentImageIndexSignal = signal<number>(0);

  public isLoading = true;
  public get mediaItem(): GalleryItem | undefined {
    return this.mediaItemSignal();
  }
  public set mediaItem(val: GalleryItem | undefined) {
    this.mediaItemSignal.set(val);
  }

  public readonly lineage = signal<ItemLineageResponse>({
    spine: [],
    derivatives: [],
  });
  public readonly lineageSpine = computed<LineageNode[]>(() => {
    const spine = this.lineage().spine ?? [];
    return spine.length > 1 ? spine : [];
  });
  public readonly lineageSpineDescending = computed<LineageNode[]>(() =>
    [...this.lineageSpine()].reverse(),
  );
  public readonly audioIterationStepsDescending = computed<string[]>(() => {
    const steps = getAudioIterationSteps(this.mediaItemSignal());
    return steps.length > 1 ||
      (steps.length === 1 && this.hasAudioReferenceSource())
      ? [...steps].reverse()
      : [];
  });
  public readonly derivedItems = computed<LineageNode[]>(
    () => this.lineage().derivatives ?? [],
  );
  public readonly primaryParentNode = computed<LineageNode | null>(() => {
    const spine = this.lineageSpine();
    return spine.length > 1 ? spine[spine.length - 2] : null;
  });
  public readonly compositionSourceAssets = computed<EnrichedSourceAsset[]>(
    () => {
      const assets = this.mediaItemSignal()?.enrichedSourceAssets ?? [];
      const parent = this.primaryParentNode();
      if (!parent || parent.itemType !== 'source_asset') {
        return assets;
      }
      return assets.filter(
        a => Number(this.getSourceAssetRouteId(a)) !== parent.id,
      );
    },
  );
  public readonly compositionSourceMediaItems = computed<
    EnrichedSourceMediaItem[]
  >(() => {
    const items = this.mediaItemSignal()?.enrichedSourceMediaItems ?? [];
    const parent = this.primaryParentNode();
    if (!parent || parent.itemType !== 'media_item') {
      return items;
    }
    return items.filter(
      s =>
        !(
          s.mediaItemId === parent.id &&
          Number(s.mediaIndex ?? 0) === parent.mediaIndex
        ),
    );
  });

  public isAdmin = false;
  public initialSlideIndex = 0;
  public get currentImageIndex(): number {
    return this.currentImageIndexSignal();
  }
  public set currentImageIndex(val: number) {
    this.currentImageIndexSignal.set(val);
  }
  readonly promptJsonSignal = computed<
    CreatePromptMediaDto | Record<string, any> | undefined
  >(() => {
    const item = this.mediaItemSignal();
    const rawToParse = item?.prompt || item?.originalPrompt;
    if (!rawToParse) {
      return undefined;
    }
    try {
      if (typeof rawToParse === 'string') {
        const parsed = JSON.parse(rawToParse);
        if (parsed && typeof parsed === 'object') {
          return parsed;
        }
      } else if (typeof rawToParse === 'object') {
        return rawToParse as CreatePromptMediaDto;
      }
    } catch {
      return undefined;
    }
    return undefined;
  });
  get promptJson(): any | undefined {
    return this.promptJsonSignal();
  }
  isPromptExpanded = false;
  isSynthesizedPromptExpanded = false;
  public isIdentityExpanded = false;
  public selectedAssetForLightbox: GalleryItem | null = null;
  public lightboxInitialIndex = 0;
  public revisionHistory: RevisionHistoryResponse | null = null;
  public revisionHistoryError = false;
  public isDeletingTake = false;
  private revisionSub?: Subscription;
  private revisionLoadSeq = 0;

  /**
   * Root→leaf ancestors of the folder that holds this item ([] = All Media).
   * Assigning recomputes `locationCrumbs` exactly once: the trail is rendered
   * with `*ngFor`, and a getter returning fresh objects on every change
   * detection would re-create the buttons between mousedown and mouseup,
   * silently swallowing clicks.
   */
  get folderBreadcrumbs(): FolderBreadcrumb[] {
    return this._folderBreadcrumbs;
  }
  set folderBreadcrumbs(crumbs: FolderBreadcrumb[]) {
    this._folderBreadcrumbs = crumbs ?? [];
    this.locationCrumbs = MediaDetailComponent.buildLocationCrumbs(
      this._folderBreadcrumbs,
    );
  }
  private _folderBreadcrumbs: FolderBreadcrumb[] = [];
  private breadcrumbSub?: Subscription;

  /** Stable, memoised folder segments for the location trail. */
  public locationCrumbs: LocationCrumb[] = [];

  /**
   * Long paths keep the first folder and the last two, and collapse
   * everything in between into a single "…" segment whose tooltip lists
   * the hidden folder names.
   */
  private static buildLocationCrumbs(
    crumbs: FolderBreadcrumb[],
  ): LocationCrumb[] {
    if (crumbs.length <= MAX_VISIBLE_FOLDER_CRUMBS) {
      return crumbs.map(c => ({id: c.id, name: c.name}));
    }
    const first = crumbs[0];
    const tail = crumbs.slice(-2);
    const hidden = crumbs.slice(1, -2);
    return [
      {id: first.id, name: first.name},
      {id: null, name: '…', tooltip: hidden.map(h => h.name).join(' › ')},
      ...tail.map(c => ({id: c.id, name: c.name})),
    ];
  }

  trackCrumb(_index: number, crumb: LocationCrumb): number | string {
    return crumb.id ?? 'ellipsis';
  }

  readonly isMusicItem = computed<boolean>(() =>
    String(this.mediaItemSignal()?.model ?? '')
      .toLowerCase()
      .startsWith('lyria'),
  );

  readonly isAudioItem = computed<boolean>(
    () =>
      Boolean(this.mediaItemSignal()?.mimeType?.startsWith('audio/')) ||
      this.isMusicItem(),
  );

  readonly currentTrackAnalysis = computed<AudioTrackAnalysis | null>(() =>
    getAudioTrackAnalysis(
      this.mediaItemSignal(),
      this.currentImageIndexSignal(),
    ),
  );

  readonly displaySeed = computed<number | null>(() => {
    const seed =
      this.currentTrackAnalysis()?.seed ?? this.mediaItemSignal()?.seed;
    return typeof seed === 'number' && Number.isFinite(seed) ? seed : null;
  });

  readonly currentTrackMusicalProfile = computed<AudioMusicalProfile | null>(
    () => getAudioTrackMusicalProfile(this.currentTrackAnalysis()),
  );

  readonly currentTrackMusicalProfileEntries = computed<SongStructureEntry[]>(
    () => formatMusicalProfileEntries(this.currentTrackMusicalProfile()),
  );

  readonly hasAudioReferenceSource = computed<boolean>(() => {
    const item = this.mediaItemSignal();
    return [
      ...(item?.enrichedSourceAssets ?? []),
      ...(item?.enrichedSourceMediaItems ?? []),
    ].some(r => this.isAudioReference(r));
  });

  readonly audioIterationSteps = computed<string[]>(() => {
    const steps = getAudioIterationSteps(this.mediaItemSignal());
    return steps.length > 1 ||
      (steps.length === 1 && this.hasAudioReferenceSource())
      ? steps
      : [];
  });

  readonly displayOriginalPrompt = computed<string>(() => {
    const item = this.mediaItemSignal();
    return (item?.originalPrompt ?? '').trim() || (item?.prompt ?? '').trim();
  });

  readonly synthesizedPrompt = computed<string | null>(() => {
    if (this.promptJsonSignal()) return null;
    const item = this.mediaItemSignal();
    const orig = (item?.originalPrompt ?? '').trim();
    const full = (item?.prompt ?? '').trim();
    return orig && full && orig !== full ? full : null;
  });

  trackByIndex(index: number): number {
    return index;
  }

  trackLineageNode(_index: number, node: LineageNode): string {
    return `${node.itemType}:${node.id}:${node.mediaIndex}`;
  }

  isExpandablePrompt(text: string | null | undefined): boolean {
    return Boolean(
      text &&
        (text.length > 160 ||
          text.split('\n').length > 4 ||
          text.split(/\s+/).length > 25),
    );
  }

  toggleSynthesizedPromptExpansion(): void {
    this.isSynthesizedPromptExpanded = !this.isSynthesizedPromptExpanded;
  }

  copyPromptText(text: string | null | undefined): void {
    const trimmed = (text ?? '').trim();
    if (!trimmed) return;
    if (this.clipboard) {
      this.clipboard.copy(trimmed);
    } else if (typeof navigator !== 'undefined' && navigator.clipboard) {
      void navigator.clipboard.writeText(trimmed);
    }
    handleSuccessSnackbar(this._snackBar, 'Copied to clipboard!');
  }

  getSourceAssetRouteId(
    asset: EnrichedSourceAsset | null | undefined,
  ): number | string | undefined {
    return asset?.assetId ?? asset?.sourceAssetId;
  }

  isAudioReference(ref: any): boolean {
    const role = String(ref?.role || '').toLowerCase();
    return Boolean(
      ref?.mimeType?.startsWith('audio/') ||
        role === 'audio_reference' ||
        role === 'audio_iteration_source' ||
        role === 'audio_stem_source',
    );
  }

  isAudioLineageNode(node: LineageNode | null | undefined): boolean {
    return Boolean(node?.mimeType?.toLowerCase().startsWith('audio/'));
  }

  isVideoLineageNode(node: LineageNode | null | undefined): boolean {
    return Boolean(node?.mimeType?.toLowerCase().startsWith('video/'));
  }

  getLineageNodeImageUrl(node: LineageNode | null | undefined): string | null {
    if (!node || this.isAudioLineageNode(node)) {
      return null;
    }
    const thumb = node.thumbnailUrl?.trim();
    if (thumb) {
      return thumb;
    }
    if (node.mimeType?.toLowerCase().startsWith('image/')) {
      const preview = node.previewUrl?.trim();
      if (preview) {
        return preview;
      }
    }
    return null;
  }

  getSourceRoleBadge(ref: any): string {
    const rawRole = String(ref?.role || '').toLowerCase();
    if (rawRole === 'video_extension_source') return 'Source Video';
    if (this.isAudioReference(ref) && !SOURCE_ROLE_BADGES[rawRole]) {
      return 'Audio Ref';
    }
    if (rawRole === 'audio_reference') return 'Audio Ref';
    const mapped = SOURCE_ROLE_BADGES[rawRole];
    if (mapped) return mapped;
    if (ref?.mimeType?.startsWith('video/')) return 'Video Ref';
    if (ref?.mimeType?.startsWith('image/')) return 'Image Ref';
    return 'Reference';
  }

  getSourceTooltip(ref: any): string {
    const label = this.getSourceRoleBadge(ref);
    return ref?.mediaIndex !== undefined && ref?.mediaIndex !== null
      ? `${label} · #${Number(ref.mediaIndex) + 1}`
      : label;
  }

  getLineageStepBadge(node: LineageNode, isFirst: boolean): string {
    if (isFirst) {
      return node.itemType === 'source_asset' ? 'Uploaded' : 'Original';
    }
    const rawRole = String(node.role || '').toLowerCase();
    return SOURCE_ROLE_BADGES[rawRole] ?? this.getSourceRoleBadge(node);
  }

  getLineageItemLabel(node: LineageNode): string {
    if (node.itemType === 'source_asset') {
      return `Asset #${node.id}`;
    }
    const kind = node.mimeType?.startsWith('video/')
      ? 'Video'
      : node.mimeType?.startsWith('audio/')
        ? 'Audio'
        : 'Image';
    if (node.mediaIndex > 0) {
      const unit = node.mimeType?.startsWith('audio/') ? 'Track' : 'Var';
      return `${kind} #${node.id} · ${unit} ${node.mediaIndex + 1}`;
    }
    return `${kind} #${node.id}`;
  }

  getLineageNodeRoute(node: LineageNode): (string | number)[] {
    return node.itemType === 'source_asset'
      ? ['/asset-detail', node.id]
      : ['/gallery', node.id];
  }

  getLineageNodeQueryParams(
    node: LineageNode,
  ): Record<string, number> | undefined {
    return node.itemType === 'media_item' && node.mediaIndex > 0
      ? {img_index: node.mediaIndex}
      : undefined;
  }

  getDerivativeRoleBadge(node: LineageNode): string {
    const rawRole = String(node.role || '').toLowerCase();
    return SOURCE_ROLE_BADGES[rawRole] ?? this.getSourceRoleBadge(node);
  }

  getDerivativeTooltip(node: LineageNode): string {
    const badge = this.getDerivativeRoleBadge(node);
    const label = this.getLineageItemLabel(node);
    const detail = (node.title || node.prompt || '').trim();
    const snippet =
      detail.length > 72 ? `${detail.slice(0, 72).trimEnd()}…` : detail;
    return snippet ? `${badge} — ${label}: ${snippet}` : `${badge} — ${label}`;
  }
  get identityFields(): {label: string; value: any; type: string}[] {
    if (!this.mediaItem) return [];

    const isAsset = this.mediaItem.itemType === 'source_asset';

    const fields: {label: string; value: any; type: string}[] = [
      {
        label: 'Status',
        value: this.mediaItem.status
          ? this.mediaItem.status.toUpperCase()
          : null,
        type: 'status',
      },
      {label: 'Mime Type', value: this.mediaItem.mimeType, type: 'text'},
      {label: 'Aspect Ratio', value: this.mediaItem.aspectRatio, type: 'text'},
      {label: 'Resolution', value: this.mediaItem.resolution, type: 'text'},
    ];

    if (this.isIdentityExpanded) {
      fields.push(
        {label: 'Model', value: this.mediaItem.model, type: 'text'},
        {label: 'Created At', value: this.mediaItem.createdAt, type: 'date'},
        {label: 'Created By', value: this.mediaItem.userEmail, type: 'text'},
        {
          label: 'Generation Time',
          value: this.mediaItem.generationTime
            ? `${this.mediaItem.generationTime.toFixed(2)}s`
            : undefined,
          type: 'text',
        },
      );

      if (!isAsset) {
        fields.push(
          {label: 'Voice', value: this.mediaItem.voiceName, type: 'text'},
          {label: 'Language', value: this.mediaItem.languageCode, type: 'text'},
          {label: 'Seed', value: this.mediaItem.seed, type: 'text'},
          {label: 'Num Media', value: this.mediaItem.numMedia, type: 'text'},
          {
            label: 'Duration',
            value: this.mediaItem.duration
              ? `${this.mediaItem.duration}s`
              : undefined,
            type: 'text',
          },
          {
            label: 'Google Search',
            value:
              this.mediaItem.googleSearch !== undefined
                ? this.mediaItem.googleSearch
                  ? 'Enabled'
                  : 'Disabled'
                : undefined,
            type: 'text',
          },
        );

        const originalPrompt =
          this.mediaItem.originalPrompt ||
          (this.promptJson ? this.formattedPrompt : this.mediaItem.prompt);
        fields.push({
          label: 'Original Prompt',
          value: originalPrompt,
          type: 'prompt',
        });

        if (
          this.mediaItem.prompt &&
          this.mediaItem.prompt !== this.mediaItem.originalPrompt
        ) {
          fields.push({
            label: 'Prompt Used',
            value: this.mediaItem.prompt,
            type: 'prompt',
          });
        }
      }
    }

    return fields.filter(
      f =>
        f.value !== null &&
        f.value !== undefined &&
        f.value !== '' &&
        (Array.isArray(f.value) ? f.value.length > 0 : true),
    );
  }

  get isYoutubeVideo(): boolean {
    return (this.mediaItem as any)?.metadata?.assetType === 'youtube_video';
  }

  get displayModelName(): string {
    const rawModel = this.mediaItem?.model;
    if (!rawModel) {
      return 'N/A';
    }
    if (!isNanoBanana3Model(rawModel)) {
      return rawModel;
    }
    const normalized = normalizeImageModelId(rawModel);
    return (
      MODEL_CONFIGS.find(m => m.value === normalized)
        ?.viewValue.replace(/\s+/g, ' ')
        .trim() || normalized
    );
  }

  constructor(
    private route: ActivatedRoute,
    private router: Router,
    private galleryService: GalleryService,
    private loadingService: LoadingService,
    private _snackBar: MatSnackBar,
    private authService: AuthService,
    private sanitizer: DomSanitizer,
    private workspaceStateService: WorkspaceStateService,
    private folderService: FolderService,
    private promoteLauncher: PromoteLauncherService,
    public dialog: MatDialog,
  ) {
    // Check if user is admin
    this.isAdmin = this.authService.isUserAdmin() ?? false;

    // Always trigger fetch to get full source assets, metadata, etc.
    this.fetchMediaItem();
  }

  get canPromoteItem(): boolean {
    return (
      !!this.mediaItem &&
      this.workspaceStateService.isPersonalItem(this.mediaItem)
    );
  }

  openPromoteDialog(
    targetItem: GalleryItem | undefined = this.mediaItem,
  ): void {
    if (!targetItem) {
      return;
    }
    this.promoteLauncher
      .openPromoteDialog({
        sourceWorkspaceId: targetItem.workspaceId,
        items: [{id: targetItem.id, type: targetItem.itemType || 'media_item'}],
        itemLabel:
          targetItem.titles?.[0] || targetItem.prompt || 'Selected item',
      })
      .subscribe(() => this.onMediaPromoted());
  }

  onMediaPromoted(): void {
    if (!this.mediaItem) {
      return;
    }
    const isAsset = this.mediaItem.itemType === 'source_asset';
    this.fetchMediaDetails(this.mediaItem.id, isAsset);
  }

  fetchMediaItem() {
    this.routeSub = this.route.paramMap.subscribe(params => {
      const id = params.get('id');
      if (id) {
        // Check if we are on the asset-detail or gallery route
        const isAsset = this.router.url.includes('/asset-detail');
        this.fetchMediaDetails(Number(id), isAsset);
      }
    });
  }

  ngOnDestroy(): void {
    this.routeSub?.unsubscribe();
    this.mediaSub?.unsubscribe();
    this.breadcrumbSub?.unsubscribe();
    this.revisionSub?.unsubscribe();
    this.lineageSub?.unsubscribe();
  }

  fetchMediaDetails(id: number, isAsset = false): void {
    this.mediaSub?.unsubscribe();
    this.lineageSub?.unsubscribe();
    this.lineage.set({spine: [], derivatives: []});
    if (!this.revisionHistory?.takes.some(t => t.id === id)) {
      this.revisionHistory = null;
      this.revisionHistoryError = false;
    }
    const fetchObs = isAsset
      ? this.galleryService.getAsset(id)
      : this.galleryService.getMedia(id);

    this.mediaSub = fetchObs.subscribe({
      next: (data: GalleryItem) => {
        this.mediaItem = data;
        this.initialSlideIndex = 0;
        this.currentImageIndex = 0;
        this.isLoading = false;
        this.isPromptExpanded = false;
        this.isSynthesizedPromptExpanded = false;
        this.loadingService.hide();
        this.readInitialIndexFromUrl();
        this.loadFolderBreadcrumbs();
        if (!isAsset) {
          this.loadRevisionHistory(data.id);
        } else {
          this.revisionHistory = null;
          this.revisionHistoryError = false;
        }
        this.loadItemLineage(isAsset);
      },
      error: err => {
        console.error('Failed to fetch media details', err);
        this.isLoading = false;
        this.loadingService.hide();
        handleErrorSnackbar(this._snackBar, err, 'Fetch details');
      },
    });
  }

  loadRevisionHistory(itemId: number): void {
    this.revisionSub?.unsubscribe();
    this.revisionHistoryError = false;
    const seq = ++this.revisionLoadSeq;
    this.revisionSub = this.galleryService.getItemRevisions(itemId).subscribe({
      next: history => {
        if (seq !== this.revisionLoadSeq) {
          return;
        }
        this.revisionHistory = history;
        this.revisionHistoryError = false;
      },
      error: err => {
        if (seq !== this.revisionLoadSeq) {
          return;
        }
        console.error('Failed to load revision history', err);
        this.revisionHistory = null;
        this.revisionHistoryError = true;
      },
    });
  }

  onRevisionTakeSelected(take: GalleryItem): void {
    if (!this.mediaItem) {
      return;
    }
    this.mediaItem = {...take};
    this.initialSlideIndex = 0;
    this.currentImageIndex = 0;
    this.loadFolderBreadcrumbs();
    this.loadItemLineage(take.itemType === 'source_asset');
  }

  onEditFromRevisionTake(take: GalleryItem): void {
    const selectedIdx =
      this.mediaItem?.id === take.id ? this.currentImageIndex : 0;
    this.onRevisionTakeSelected(take);
    const mime = take.mimeType || '';
    if (mime.startsWith('video/')) {
      this.handleEditWithOmni({mediaItem: take, selectedIndex: selectedIdx});
      return;
    }
    if (mime.startsWith('audio/')) {
      const model = take.model;
      if (model && !model.toLowerCase().startsWith('lyria')) {
        return;
      }
      this.handleIterateAudio({mediaItem: take, selectedIndex: selectedIdx});
      return;
    }
    this.generateWithThisImage(selectedIdx);
  }

  onDeleteRevisionTake(take: GalleryItem): void {
    const takes = this.revisionHistory?.takes ?? [];
    if (takes.length <= 1 || this.isDeletingTake) {
      return;
    }
    const workspaceId =
      take.workspaceId ??
      this.mediaItem?.workspaceId ??
      this.workspaceStateService.personalWorkspaceId();
    if (!workspaceId) {
      return;
    }
    const removedIdx = takes.findIndex(t => t.id === take.id);
    this.isDeletingTake = true;
    this.galleryService
      .bulkDelete(
        [{id: take.id, type: take.itemType || 'media_item'}],
        workspaceId,
      )
      .subscribe({
        next: () => {
          this.isDeletingTake = false;
          handleSuccessSnackbar(this._snackBar, 'Version deleted');
          const remaining = takes.filter(t => t.id !== take.id);
          const nextTake =
            remaining[
              Math.min(Math.max(0, removedIdx), remaining.length - 1)
            ] ?? remaining[0];
          if (nextTake) {
            this.onRevisionTakeSelected(nextTake);
            this.loadRevisionHistory(nextTake.id);
          }
        },
        error: err => {
          this.isDeletingTake = false;
          handleErrorSnackbar(this._snackBar, err, 'Delete version');
        },
      });
  }

  private loadItemLineage(isAsset: boolean): void {
    this.lineageSub?.unsubscribe();
    const current = this.mediaItem;
    if (
      !current?.id ||
      typeof this.galleryService.getItemLineage !== 'function'
    ) {
      this.lineage.set({spine: [], derivatives: []});
      return;
    }
    const itemType: LineageItemType =
      isAsset || current.itemType === 'source_asset'
        ? 'source_asset'
        : 'media_item';
    this.lineageSub = this.galleryService
      .getItemLineage(itemType, current.id)
      .subscribe({
        next: res => {
          this.lineage.set(res ?? {spine: [], derivatives: []});
        },
        error: err => {
          console.warn('Could not resolve lineage for media', err);
          this.lineage.set({spine: [], derivatives: []});
        },
      });
  }

  /**
   * Resolves the folder path of the current item for the location trail.
   * Uses the item's own workspace (not the active one) so direct links to
   * items in other workspaces still render where the file lives. Failures
   * only degrade the trail to "All Media" — they never block the page.
   */
  private loadFolderBreadcrumbs(): void {
    this.breadcrumbSub?.unsubscribe();
    const folderId = this.mediaItem?.folderId;
    if (!folderId) {
      this.folderBreadcrumbs = [];
      return;
    }
    this.breadcrumbSub = this.folderService
      .getBreadcrumbs(folderId, this.mediaItem?.workspaceId)
      .subscribe({
        next: crumbs => {
          this.folderBreadcrumbs = crumbs ?? [];
        },
        error: err => {
          console.warn('Could not resolve folder location for media', err);
          this.folderBreadcrumbs = [];
        },
      });
  }

  /** Called by the lightbox after a successful "Move to folder". */
  onMediaMoved(folderId: number | null): void {
    if (!this.mediaItem) return;
    this.mediaItem.folderId = folderId ?? undefined;
    this.loadFolderBreadcrumbs();
  }

  /** Navigates to a folder in the gallery; `null` means "All Media". */
  navigateToFolder(crumb: LocationCrumb | null): void {
    if (crumb && crumb.id === null) return; // collapsed "…" segment
    void this.router.navigate(crumb ? ['/folders', crumb.id] : ['/gallery']);
  }

  private readInitialIndexFromUrl(): void {
    const indexStr = this.route.snapshot.queryParamMap.get('img_index');
    if (indexStr) {
      const index = parseInt(indexStr, 10);
      if (
        !isNaN(index) &&
        index >= 0 &&
        index < (this.mediaItem?.presignedUrls?.length || 0)
      ) {
        this.initialSlideIndex = index;
        this.currentImageIndex = index;
      }
    }
  }

  get currentTitle(): string {
    if (!this.mediaItem) return 'Details';
    const index = this.currentImageIndex;
    const titles = this.mediaItem.titles;
    if (titles && titles[index]) {
      return titles[index];
    }
    return titles?.[0] || 'Details';
  }

  get currentDescription(): string | undefined {
    if (!this.mediaItem) return undefined;
    const index = this.currentImageIndex;
    const descriptions = this.mediaItem.descriptions;
    if (descriptions && descriptions[index]) {
      return descriptions[index];
    }
    return descriptions?.[0];
  }

  /**
   * Gets the prompt, formatted as a beautified JSON string if it's a
   * valid JSON object or stringified JSON. Otherwise, returns the original prompt.
   */
  get formattedPrompt(): string {
    const rawPrompt = this.mediaItem?.prompt || this.mediaItem?.originalPrompt;
    if (!rawPrompt) {
      return 'N/A';
    }

    if (this.promptJson) {
      return JSON.stringify(this.promptJson, null, 2);
    }

    // Return the original string if it's not an object or valid stringified JSON.
    return rawPrompt;
  }

  /**
   * Converts a GCS URI (gs://...) to a clickable console URL.
   * @param uri The GCS URI.
   * @returns A URL to the GCS object in the Google Cloud Console.
   */
  public getGcsLink(uri: string): string {
    if (!uri || !uri.startsWith('gs://')) {
      return '#';
    }
    return `https://console.cloud.google.com/storage/browser/${uri.substring(5)}`;
  }

  /**
   * Creates a new template from the current media item.
   * This is intended for admin users.
   */
  createTemplateFromMediaItem(): void {
    if (!this.mediaItem?.id) {
      return;
    }

    this.loadingService.show();

    // Note: The 'createTemplateFromMediaItem' method should be implemented in a relevant service (e.g., TemplateService or GalleryService).
    // It should perform a POST request to the `/from-media-item/{media_item_id}` endpoint.
    this.galleryService
      .createTemplateFromMediaItem(this.mediaItem.id)
      .pipe(first())
      .subscribe({
        next: (newTemplate: {id: string}) => {
          this.loadingService.hide();
          handleSuccessSnackbar(
            this._snackBar,
            'Template created successfully!',
          );
          void this.router.navigate(['/admin/media-templates']);
        },
        error: err => {
          this.loadingService.hide();
          console.error('Failed to create template from media item', err);
          handleErrorSnackbar(this._snackBar, err, 'Create template');
        },
      });
  }

  togglePromptExpansion(): void {
    this.isPromptExpanded = !this.isPromptExpanded;
  }

  toggleIdentityExpansion(): void {
    this.isIdentityExpanded = !this.isIdentityExpanded;
  }

  generateWithThisImage(index: number): void {
    const item = this.mediaItem;
    if (!item) {
      return;
    }

    const meta = item.metadata as Record<string, unknown> | undefined;
    const raw = item.rawData as Record<string, unknown> | undefined;
    const rec = item as unknown as Record<string, unknown>;
    const rawModel = item.model ?? (meta?.['model'] as string | undefined);
    const model = rawModel
      ? normalizeImageModelId(rawModel) || undefined
      : undefined;
    const fmt = String(item.outputFormat ?? raw?.['outputFormat'] ?? '')
      .toUpperCase()
      .replace('IMAGE/', '');
    const srcLink: SourceMediaItemLink = {
      mediaItemId: item.id,
      mediaIndex: index,
      role: 'input',
    };

    const remixState: Record<string, unknown> = {
      ...(item.itemType === 'source_asset'
        ? {sourceAssetIds: [item.id]}
        : {sourceMediaItems: [srcLink], parentMediaItemId: item.id}),
      prompt: item.originalPrompt || item.prompt,
      previewUrl: item.presignedUrls?.[index] ?? item.presignedUrls?.[0],
      ...(model ? {model, generationModel: model} : {}),
      outputFormat:
        fmt === 'PNG' || fmt === 'JPEG' || fmt === 'AUTO' ? fmt : undefined,
      background:
        item.backgroundMode ?? raw?.['background'] ?? raw?.['backgroundMode'],
      colorAndTone:
        item.colorAndTone ?? meta?.['colorAndTone'] ?? meta?.['color_and_tone'],
      useBrandGuidelines:
        item.useBrandGuidelines ??
        raw?.['useBrandGuidelines'] ??
        raw?.['use_brand_guidelines'],
      enhancePrompt:
        item.enhancePrompt ?? raw?.['enhancePrompt'] ?? raw?.['enhance_prompt'],
    };

    for (const k of [
      'aspectRatio',
      'resolution',
      'thinkingLevel',
      'negativePrompt',
      'style',
      'lighting',
      'composition',
    ]) {
      remixState[k] = rec[k] ?? meta?.[k] ?? raw?.[k];
    }

    for (const k of [
      'ultraHighReferenceDetail',
      'googleSearch',
      'imageSearch',
      'urlContext',
    ]) {
      remixState[k] = Boolean(rec[k] ?? meta?.[k] ?? raw?.[k]);
    }

    void this.router.navigate(['/'], {state: {remixState}});
  }

  generateVideoWithImage(event: {role: 'start' | 'end'; index: number}): void {
    if (!this.mediaItem) {
      return;
    }

    const sourceMediaItem: SourceMediaItemLink = {
      mediaItemId: this.mediaItem.id,
      mediaIndex: event.index,
      role: event.role === 'start' ? 'start_frame' : 'end_frame',
    };

    const remixState = {
      prompt: this.mediaItem.prompt,
      sourceMediaItems: [sourceMediaItem],
      startImagePreviewUrl:
        event.role === 'start'
          ? this.mediaItem.presignedUrls?.[event.index]
          : undefined,
      endImagePreviewUrl:
        event.role === 'end'
          ? this.mediaItem.presignedUrls?.[event.index]
          : undefined,
    };

    const navigationExtras: NavigationExtras = {
      state: {remixState},
    };
    void this.router.navigate(['/video'], navigationExtras);
  }

  handleEditWithOmni(event: {mediaItem: any; selectedIndex: number}): void {
    if (!this.mediaItem) {
      return;
    }

    const index = event.selectedIndex;
    const mime = this.mediaItem.mimeType || '';
    if (mime.startsWith('audio/')) {
      return;
    }

    const itemModelConfig = MODEL_CONFIGS.find(
      cfg => cfg.type === 'VIDEO' && cfg.value === this.mediaItem?.model,
    );
    const activeOmniModel =
      (itemModelConfig?.capabilities.maxReferenceVideos ?? 0) > 0
        ? itemModelConfig!.value
        : DEFAULT_OMNI_MODEL;

    const videoRef = {
      id: this.mediaItem.id,
      type: this.mediaItem.itemType || 'media_item',
      index: index,
      previewUrl:
        this.mediaItem.presignedThumbnailUrls?.[index] ||
        this.mediaItem.presignedUrls?.[index] ||
        '',
    };

    const remixState = {
      parentMediaItemId: this.mediaItem.id,
      parentMediaIndex: index,
      generationModel: activeOmniModel,
      isOmniMode: true,
      referenceVideos: [videoRef],
    };

    const navigationExtras: NavigationExtras = {
      state: {remixState},
    };
    void this.router.navigate(['/video'], navigationExtras);
  }

  handleIterateAudio(event: {
    mediaItem: GalleryItem | MediaItem;
    selectedIndex: number;
  }): void {
    const targetItem = event.mediaItem ?? this.mediaItem;
    if (!targetItem) return;
    const remixState = buildAudioIterationRemixState(
      targetItem,
      event.selectedIndex,
    );
    void this.router.navigate(['/audio'], {state: {remixState}});
  }

  sendToVto(index: number): void {
    if (!this.mediaItem) {
      return;
    }

    const navigationExtras: NavigationExtras = {
      state: {
        remixState: {
          modelImageAssetId: this.mediaItem.id,
          modelImagePreviewUrl: this.mediaItem.presignedUrls?.[index],
          modelImageMediaIndex: index,
          modelImageGcsUri: this.mediaItem.gcsUris?.[index],
        },
      },
    };
    void this.router.navigate(['/vto'], navigationExtras);
  }

  handleExtendWithAi(event: {
    mediaItem: MediaItem;
    selectedIndex: number;
  }): void {
    if (!this.mediaItem) {
      return;
    }

    const sourceMediaItem: SourceMediaItemLink = {
      mediaItemId: this.mediaItem.id,
      mediaIndex: event.selectedIndex,
      role: 'video_extension_source',
    };

    const currentModelConfig = MODEL_CONFIGS.find(
      m => m.type === 'VIDEO' && m.value === this.mediaItem?.model,
    );
    const supportsExtend =
      currentModelConfig?.capabilities.supportedModes.includes('Extend Video');
    const extendModel =
      supportsExtend && currentModelConfig
        ? currentModelConfig.value
        : DEFAULT_OMNI_MODEL;

    const remixState = {
      sourceMediaItems: [sourceMediaItem],
      startImagePreviewUrl:
        this.mediaItem.presignedThumbnailUrls?.[event.selectedIndex] ||
        this.mediaItem.presignedUrls?.[event.selectedIndex],
      generationModel: extendModel,
    };

    const navigationExtras: NavigationExtras = {
      state: {remixState},
    };
    void this.router.navigate(['/video'], navigationExtras);
  }

  handleConcatenate(event: {
    mediaItem: MediaItem;
    selectedIndex: number;
  }): void {
    if (!this.mediaItem) {
      return;
    }

    const sourceMediaItem: SourceMediaItemLink = {
      mediaItemId: this.mediaItem.id,
      mediaIndex: event.selectedIndex,
      role: 'concatenation_source', // Generic role for concatenation
    };

    const remixState = {
      sourceMediaItems: [sourceMediaItem],
      parentMediaItemId:
        this.mediaItem.itemType === 'media_item'
          ? this.mediaItem.id
          : undefined,
      startImagePreviewUrl:
        this.mediaItem.presignedThumbnailUrls?.[event.selectedIndex],
      startConcatenation: true,
    };

    void this.router.navigate(['/video'], {state: {remixState}});
  }

  public getSafeHtml(html: string): SafeHtml {
    return this.sanitizer.bypassSecurityTrustHtml(html);
  }

  public onTagsChanged(tags: any[]): void {
    if (this.mediaItem) {
      this.fetchMediaDetails(
        this.mediaItem.id,
        this.mediaItem.itemType === 'source_asset',
      );
    }
  }

  public deleteCurrentMedia(): void {
    if (!this.mediaItem?.id) return;

    const workspaceId =
      this.mediaItem.workspaceId ??
      this.workspaceStateService.getActiveWorkspaceId();
    if (workspaceId === null || workspaceId === undefined) return;

    const dialogRef = this.dialog.open(ConfirmationDialogComponent, {
      data: {
        title: 'Delete Media',
        message: 'Are you sure you want to delete this media item?',
      },
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        this.galleryService
          .bulkDelete(
            [{id: this.mediaItem!.id, type: this.mediaItem!.itemType}],
            workspaceId,
          )
          .subscribe({
            next: () => {
              handleSuccessSnackbar(
                this._snackBar,
                'Media deleted successfully',
              );
              void this.router.navigate(['/gallery']);
            },
            error: err => {
              handleErrorSnackbar(this._snackBar, err, 'Delete media');
            },
          });
      }
    });
  }
}
