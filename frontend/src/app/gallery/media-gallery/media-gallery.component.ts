import {trigger, style, transition, animate} from '@angular/animations';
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
  AfterViewInit,
  Component,
  ElementRef,
  EventEmitter,
  Input,
  NgZone,
  OnChanges,
  OnDestroy,
  OnInit,
  Output,
  Inject,
  PLATFORM_ID,
  HostListener,
  SimpleChanges,
  ViewChild,
} from '@angular/core';
import {isPlatformBrowser} from '@angular/common';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {MatIconRegistry} from '@angular/material/icon';
import {DomSanitizer} from '@angular/platform-browser';
import {ActivatedRoute, Router} from '@angular/router';
import {Subscription, forkJoin} from 'rxjs';
import type {MediaItemSelection} from '../../common/components/image-selector/image-selector.component';
import {AssetTypeEnum} from '../../admin/source-assets-management/source-asset.model';
import {SourceAssetResponseDto} from '../../common/services/source-asset.service';
import {PromoteLauncherService} from '../../common/services/promote-launcher.service';
import {
  CopyToFolderDialogComponent,
  CopyToFolderDialogResult,
} from '../../common/components/copy-to-folder-dialog/copy-to-folder-dialog.component';
import {DropdownOption} from '../../common/components/studio-dropdown/studio-dropdown.component';
import {
  MODEL_CONFIGS,
  isNanoBanana3Model,
  normalizeImageModelId,
} from '../../common/config/model-config';
import {JobStatus, MediaItem} from '../../common/models/media-item.model';
import {
  BulkCopyItem,
  GalleryItem,
} from '../../common/models/gallery-item.model';
import {
  GalleryFiltersState,
  GallerySearchDto,
} from '../../common/models/search.model';
import {UserService} from '../../common/services/user.service';
import {GalleryService} from '../gallery.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {WorkspaceService} from '../../services/workspace/workspace.service';
import {Workspace, WorkspaceScope} from '../../common/models/workspace.model';
import {TagsService, TagModel} from '../../common/services/tags.service';
import {AssignTagsDialogComponent} from '../../common/components/assign-tags-dialog/assign-tags-dialog.component';
import {UserRolesEnum} from '../../common/models/user.model';
import {TagsManagementDialogComponent} from '../../common/components/tags-management-dialog/tags-management-dialog.component';
import {ConfirmationDialogComponent} from '../../common/components/confirmation-dialog/confirmation-dialog.component';
import {MediaUploadService} from '../../common/services/media-upload/media-upload.service';
import {ACCEPTED_MEDIA_UPLOAD_FORMATS} from '../../common/services/media-upload/media-upload.constants';
import {GoogleDriveService} from '../../common/services/google-drive/google-drive.service';
import {
  ConflictStrategy,
  Folder,
  FolderBreadcrumb,
  GalleryDragPayload,
  GalleryFolderLocation,
} from '../../common/models/folder.model';
import {FolderService} from '../../common/services/folder.service';
import {CreateFolderDialogComponent} from '../../common/components/create-folder-dialog/create-folder-dialog.component';
import {
  MoveToFolderDialogComponent,
  MoveToFolderDialogResult,
} from '../../common/components/move-to-folder-dialog/move-to-folder-dialog.component';
import {
  FolderConflictChoice,
  FolderConflictDialogComponent,
} from '../../common/components/folder-conflict-dialog/folder-conflict-dialog.component';

@Component({
  selector: 'app-media-gallery',
  templateUrl: './media-gallery.component.html',
  styleUrl: './media-gallery.component.scss',
  animations: [
    trigger('fadeSlideInOut', [
      transition(':enter', [
        style({opacity: 0, transform: 'translateY(-10px)'}),
        animate(
          '300ms ease-out',
          style({opacity: 1, transform: 'translateY(0)'}),
        ),
      ]),
      transition(':leave', [
        animate(
          '300ms ease-in',
          style({opacity: 0, transform: 'translateY(-10px)'}),
        ),
      ]),
    ]),
  ],
})
export class MediaGalleryComponent
  implements OnInit, OnChanges, OnDestroy, AfterViewInit
{
  @Output() mediaItemSelected = new EventEmitter<MediaItemSelection>();
  @Input() filterByType:
    | 'image/png'
    | 'video/mp4'
    | 'audio/mpeg'
    | 'audio/wav'
    | 'image/*'
    | 'video/*'
    | 'audio/*'
    | null = null;
  @Input() statusFilter: string | null = JobStatus.COMPLETED;

  @Input() isSelectionMode = false;
  @Input() isSelectorMode = false;
  @Input() maxSelection: number | null = null;
  @Input() filterByUserEmail: string | null = null;
  @Input() showFiltersInSelector = false;
  @Input() includeExternal = false;
  /** Restrict picks to the first image of each media item (see GalleryCard). */
  @Input() firstIndexOnly = false;
  /** Folder opened first in selector/selection mode (null = root). */
  @Input() initialFolderId: number | null = null;
  /** Optional explicit workspace to browse without mutating WorkspaceStateService. */
  @Input() workspaceIdOverride: number | null = null;
  /** Optional externally managed selection keys (used by ImageSelectorComponent). */
  @Input() selectedKeys: ReadonlySet<string> | null = null;
  /** Emits the current folder location once its breadcrumbs are resolved. */
  @Output() currentFolderChange = new EventEmitter<GalleryFolderLocation>();
  /** Emits when the user clears all selections (e.g. Escape key). */
  @Output() selectionCleared = new EventEmitter<void>();
  private isInitialized = false;
  private searchOverrideSub: Subscription | undefined;
  private overrideCurrentPage = 0;
  private overrideLastFilters: GallerySearchDto | null = null;
  private readonly overridePageSize = 40;

  @Input() set itemType(value: string) {
    if (this.assetTypeFilter === value) {
      return;
    }
    this.assetTypeFilter = value;
    if (this.isInitialized) {
      this.searchTerm();
    }
  }
  @Output() mediaSelected = new EventEmitter<MediaItemSelection>();

  images: GalleryItem[] = [];
  filteredImages: GalleryItem[] = [];
  groups: {title: string; items: GalleryItem[]}[] = [];
  readonly acceptedMediaUploadFormats = ACCEPTED_MEDIA_UPLOAD_FORMATS;

  folders: Folder[] = [];
  currentFolderId: number | null = null;
  breadcrumbs: FolderBreadcrumb[] = [];
  isLoadingFolders = false;
  dragOverBreadcrumbId: number | string | null = null;
  private isProgrammaticWorkspaceSwitch = false;

  selectedItems: Set<string> = new Set();
  lastSelectedIndex: number | null = null;

  public allImagesLoaded = false;

  public isLoading = true;
  public isDeleting = false;
  public isDownloading = false;
  public isCopying = false;
  public isMoving = false;
  public showAdvancedFilters = false;

  toggleAdvancedFilters() {
    this.showAdvancedFilters = !this.showAdvancedFilters;
  }
  private routeSub: Subscription | undefined;
  private workspaceSub: Subscription | undefined;
  private imagesSubscription: Subscription | undefined;
  private allImagesLoadedSubscription: Subscription | undefined;
  private loadingSubscription: Subscription | undefined;
  private resizeSubscription: Subscription | undefined;
  private uploadBatchSubscription: Subscription | undefined;
  private foldersSub?: Subscription;
  private _hostVisibilityObserver!: IntersectionObserver;
  private _scrollObserver!: IntersectionObserver;
  public userEmailFilter = '';
  public mediaTypeFilter = '';
  public generationModelFilter = '';
  public queryFilter = '';
  public startDateFilter: Date | null = null;
  public endDateFilter: Date | null = null;
  public assetTypeFilter = '';
  public isAdmin = false;
  public tagsFilter: string[] = [];
  public assetTypeOptions: DropdownOption[] = [
    {value: '', label: 'All Assets'},
    {value: 'media_item', label: 'Generated Media'},
    {value: 'source_asset', label: 'Uploaded Assets'},
  ];
  public availableTags: TagModel[] = [];
  tagsPageSize = 10;
  tagsCurrentPage = 1;
  onlyMyTags = true;
  onlyMyMedia = false;
  userId: number | undefined;

  get displayedTagOptions(): DropdownOption[] {
    const options: DropdownOption[] = [
      {value: '', label: 'All Tags', deletable: false},
      ...this.availableTags.map(t => ({
        value: t.name,
        label: t.name,
        color: t.color,
        deletable: this.canManageTag(t),
      })),
    ];
    return options.slice(0, 1 + this.tagsCurrentPage * this.tagsPageSize);
  }

  canManageTag(tag: TagModel): boolean {
    const wsId = this.workspaceStateService.getActiveWorkspaceId();
    const workspace = this.findWorkspace(wsId);
    if (
      workspace &&
      this.workspaceStateService.canManageWorkspace(
        workspace,
        this.permissionUser(),
      )
    ) {
      return true;
    }
    return this.userId !== undefined && tag.userId === this.userId;
  }

  loadMoreTags(): void {
    this.tagsCurrentPage++;
  }

  hasMoreTags(): boolean {
    return this.availableTags.length > this.tagsCurrentPage * this.tagsPageSize;
  }
  public generationModels = MODEL_CONFIGS.map(config => ({
    value: config.value,
    viewValue: config.viewValue.replace('\n', ''), // Remove newlines for dropdown
  }));

  public mediaTypeOptions: DropdownOption[] = [
    {value: '', label: 'All Types'},
    {value: 'image/*', label: 'Image'},
    {value: 'video/*', label: 'Video'},
    {value: 'audio/*', label: 'Audio'},
  ];

  public get modelOptions(): DropdownOption[] {
    let filteredModels = MODEL_CONFIGS;

    if (this.mediaTypeFilter === 'image/*') {
      filteredModels = MODEL_CONFIGS.filter(m => m.type === 'IMAGE');
    } else if (this.mediaTypeFilter === 'video/*') {
      filteredModels = MODEL_CONFIGS.filter(m => m.type === 'VIDEO');
    } else if (this.mediaTypeFilter === 'audio/*') {
      filteredModels = MODEL_CONFIGS.filter(m => m.type === 'AUDIO');
    }

    return [
      {value: '', label: 'All Models'},
      ...filteredModels.map(m => ({
        value: m.value,
        label: m.viewValue.replace('\n', ''),
      })),
    ];
  }

  onMediaTypeChange(value: string): void {
    this.mediaTypeFilter = value;

    // Reset model filter if not valid for new media type
    const validModels = this.modelOptions.map(o => o.value);
    if (!validModels.includes(this.generationModelFilter)) {
      this.generationModelFilter = ''; // Reset to All Models
    }

    this.searchTerm(); // Trigger search
  }

  get folderMaxDepth(): number {
    return this.folderService.maxDepth;
  }

  isBrowser: boolean;
  /** Workspaces visible to the user; used to resolve scope/owner for folder permissions. */
  private workspaces: Workspace[] = [];
  private waitingForInitialWorkspace = false;
  private isGalleryServiceLoading = false;

  constructor(
    private galleryService: GalleryService,
    private sanitizer: DomSanitizer,
    public matIconRegistry: MatIconRegistry,
    private userService: UserService,
    private elementRef: ElementRef,
    private ngZone: NgZone,
    private workspaceStateService: WorkspaceStateService,
    private workspaceService: WorkspaceService,
    private snackBar: MatSnackBar,
    public dialog: MatDialog,
    private tagsService: TagsService,
    public uploadService: MediaUploadService,
    private googleDriveService: GoogleDriveService,
    private folderService: FolderService,
    private route: ActivatedRoute,
    private router: Router,
    private promoteLauncher: PromoteLauncherService,
    @Inject(PLATFORM_ID) platformId: Object,
  ) {
    this.isBrowser = isPlatformBrowser(platformId);
    const user = this.userService.getUserDetails();
    this.userId = user?.id as number;
  }

  @ViewChild('fileInput') fileInputRef?: ElementRef<HTMLInputElement>;

  private get effectiveWorkspaceId(): number | null {
    return (
      this.workspaceIdOverride ??
      this.workspaceStateService.getActiveWorkspaceId()
    );
  }

  private resetSelectionFromExternal(): void {
    this.selectedItems = this.selectedKeys
      ? new Set(this.selectedKeys)
      : new Set();
    this.lastSelectedIndex = null;
  }

  get personalWorkspaceId(): number | null {
    return this.workspaceStateService.personalWorkspaceId();
  }

  get isPersonalEffectiveWorkspace(): boolean {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) {
      return false;
    }
    const workspace = this.findWorkspace(workspaceId);
    if (workspace) {
      return workspace.scope === WorkspaceScope.PERSONAL;
    }
    return (
      this.personalWorkspaceId !== null &&
      workspaceId === this.personalWorkspaceId
    );
  }

  get hasActiveSearchFilter(): boolean {
    return !!(
      this.queryFilter.trim() ||
      this.startDateFilter ||
      this.endDateFilter ||
      this.mediaTypeFilter ||
      this.generationModelFilter ||
      this.assetTypeFilter ||
      this.tagsFilter.length > 0 ||
      this.onlyMyMedia ||
      this.currentFolderId !== null
    );
  }

  triggerUploadPicker(): void {
    this.fileInputRef?.nativeElement?.click();
  }

  onCardPromoted(): void {
    this.searchTerm();
  }

  openBulkPromoteDialog(): void {
    const sourceWorkspaceId = this.effectiveWorkspaceId;
    if (
      this.isSelectorMode ||
      !sourceWorkspaceId ||
      this.selectedItems.size === 0
    ) {
      return;
    }
    const items: BulkCopyItem[] = [];
    for (const key of Array.from(this.selectedItems)) {
      const [type, rawId] = key.split(':');
      const id = Number(rawId);
      if (
        !Number.isNaN(id) &&
        (type === 'media_item' || type === 'source_asset')
      ) {
        items.push({id, type});
      }
    }
    if (items.length === 0) {
      return;
    }
    this.promoteLauncher
      .openPromoteDialog({
        sourceWorkspaceId,
        items,
        itemLabel: `${items.length} selected item${items.length === 1 ? '' : 's'}`,
      })
      .subscribe(() => {
        this.deselectAll();
        if (!this.isSelectorMode) {
          this.isSelectionMode = false;
        }
        this.searchTerm();
      });
  }

  openPromoteFolderDialog(folder: Folder): void {
    const sourceWorkspaceId = folder.workspaceId || this.effectiveWorkspaceId;
    if (!sourceWorkspaceId) {
      return;
    }
    this.promoteLauncher
      .openPromoteDialog({
        sourceWorkspaceId,
        items: [{id: folder.id, type: 'folder'}],
        itemLabel: `Folder "${folder.name}"`,
        successPrefix: 'Promoted folder',
      })
      .subscribe(() => this.reload());
  }

  promoteFromPersonalWorkspace(): void {
    const sourceWorkspaceId = this.personalWorkspaceId;
    const targetWorkspaceId = this.effectiveWorkspaceId;
    if (!sourceWorkspaceId || !targetWorkspaceId) {
      return;
    }
    void import(
      '../../common/components/image-selector/image-selector.component'
    ).then(({ImageSelectorComponent}) => {
      const selectorRef = this.dialog.open(ImageSelectorComponent, {
        width: '90vw',
        height: '85vh',
        data: {
          mimeType: null,
          assetType: AssetTypeEnum.GENERIC_IMAGE,
          multiSelect: true,
          showFooter: true,
          defaultSourceMode: 'personal',
          lockToPersonalWorkspace: true,
          titleOverride: 'Select Items from My Workspace to Promote',
        },
      });
      selectorRef
        .afterClosed()
        .subscribe(
          (
            picked:
              | Array<MediaItemSelection | SourceAssetResponseDto>
              | MediaItemSelection
              | SourceAssetResponseDto
              | undefined,
          ) => {
            if (!picked) {
              return;
            }
            const pickedList = Array.isArray(picked) ? picked : [picked];
            const items: BulkCopyItem[] = [];
            for (const entry of pickedList) {
              if ('gcsUri' in entry) {
                items.push({id: entry.id, type: 'source_asset'});
              } else if (entry.mediaItem?.id) {
                const galleryItem = entry.mediaItem as unknown as GalleryItem;
                items.push({
                  id: entry.mediaItem.id,
                  type: galleryItem.itemType || 'media_item',
                });
              }
            }
            if (items.length === 0) {
              return;
            }
            this.promoteLauncher
              .openPromoteDialog({
                sourceWorkspaceId,
                items,
                defaultTargetWorkspaceId: targetWorkspaceId,
                itemLabel: `${items.length} item${items.length === 1 ? '' : 's'} from My Workspace`,
              })
              .subscribe(() => this.reload());
          },
        );
    });
  }

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['selectedKeys']) {
      this.selectedItems = this.selectedKeys
        ? new Set(this.selectedKeys)
        : new Set();
    }
    if (changes['workspaceIdOverride'] && this.isInitialized) {
      this.searchOverrideSub?.unsubscribe();
      this.currentFolderId = null;
      this.breadcrumbs = [];
      this.currentFolderChange.emit({folderId: null, breadcrumbs: []});
      this.reload();
    }
  }

  ngOnInit(): void {
    this.isInitialized = true;
    this.resetSelectionFromExternal();
    this.waitingForInitialWorkspace =
      this.isBrowser &&
      this.workspaceIdOverride === null &&
      !this.workspaceStateService.getActiveWorkspaceId();
    const userDetails = this.userService.getUserDetails();
    this.workspaceStateService.syncUser(userDetails);
    this.isAdmin = userDetails?.roles?.includes(UserRolesEnum.ADMIN) || false;
    this.loadWorkspaces();

    this.mediaTypeFilter = this.filterByType || '';

    if (!this.isSelectionMode && !this.isSelectorMode) {
      this.includeExternal = true;
      const savedState = this.galleryService.filtersState;
      if (savedState) {
        this.queryFilter = savedState.query;
        this.startDateFilter = savedState.startDate;
        this.endDateFilter = savedState.endDate;
        this.mediaTypeFilter = savedState.mimeType;
        this.generationModelFilter =
          savedState.model && isNanoBanana3Model(savedState.model)
            ? normalizeImageModelId(savedState.model)
            : savedState.model;
        this.assetTypeFilter = savedState.itemType;
        this.tagsFilter = savedState.tags;
        this.onlyMyMedia = savedState.onlyMyMedia;
      }
    }

    this.loadingSubscription = this.galleryService.isLoading$.subscribe(
      loading => {
        if (this.workspaceIdOverride !== null) {
          return;
        }
        this.isGalleryServiceLoading = loading;
        this.isLoading = loading || this.waitingForInitialWorkspace;
        if (!loading && this.isBrowser) {
          // Re-check loading finishes
          setTimeout(() => {
            // Logic to handle post-loading if needed
          }, 100);
        }
      },
    );

    this.imagesSubscription = this.galleryService.images$.subscribe(images => {
      if (this.workspaceIdOverride !== null) {
        return;
      }
      if (images) {
        // Find only the new images that have been added
        const newImages = images.slice(this.images.length);
        newImages.forEach(() => {
          // Intervals now handled by child component
        });
        this.images = images as GalleryItem[]; // Cast to GalleryItem[]
        this.filterImages();
      }
    });

    this.allImagesLoadedSubscription =
      this.galleryService.allImagesLoaded.subscribe(loaded => {
        if (this.workspaceIdOverride !== null) {
          return;
        }
        this.allImagesLoaded = loaded;
      });

    this.uploadBatchSubscription =
      this.uploadService.uploadBatchComplete$.subscribe(() => {
        this.searchTerm();
      });

    // Guard against SSR - do not load folders and breadcrumbs on server
    if (!this.isBrowser) {
      return;
    }

    this.showFeaturesHint();

    let lastWorkspaceId = this.effectiveWorkspaceId;

    if (this.isSelectionMode || this.isSelectorMode) {
      const initialFolderId = this.initialFolderId;
      if (
        initialFolderId !== null &&
        Number.isInteger(initialFolderId) &&
        initialFolderId > 0
      ) {
        this.currentFolderId = initialFolderId;
      }
      this.reload();
    } else {
      this.routeSub = this.route.paramMap.subscribe(params => {
        const folderIdParam = params.get('folderId');
        if (folderIdParam !== null) {
          const parsedFolderId = Number(folderIdParam);
          if (
            !Number.isNaN(parsedFolderId) &&
            Number.isInteger(parsedFolderId) &&
            parsedFolderId > 0
          ) {
            this.currentFolderId = parsedFolderId;
          } else {
            this.currentFolderId = null;
            void this.router.navigate(['/gallery']);
            return;
          }
        } else {
          this.currentFolderId = null;
        }

        if (!this.isInitialized) {
          return;
        }

        this.reload();
      });
    }

    this.workspaceSub = this.workspaceStateService.activeWorkspaceId$.subscribe(
      workspaceId => {
        if (this.workspaceIdOverride !== null || !workspaceId) {
          return;
        }
        this.waitingForInitialWorkspace = false;

        if (lastWorkspaceId !== workspaceId) {
          if (lastWorkspaceId !== null && this.currentFolderId !== null) {
            if (this.isProgrammaticWorkspaceSwitch) {
              this.isProgrammaticWorkspaceSwitch = false;
              lastWorkspaceId = workspaceId;
              this.reload();
            } else if (this.isSelectionMode || this.isSelectorMode) {
              lastWorkspaceId = workspaceId;
              this.currentFolderId = null;
              this.reload();
            } else {
              lastWorkspaceId = workspaceId;
              void this.router.navigate(['/gallery']);
            }
          } else {
            lastWorkspaceId = workspaceId;
            this.reload();
          }
        }
      },
    );
  }

  private reload() {
    this.tagsCurrentPage = 1;
    this.loadTags();
    this.loadFolders();
    this.loadBreadcrumbs();
    if (this.effectiveWorkspaceId) {
      this.searchTerm();
    }
  }

  private loadTags(search?: string): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (workspaceId) {
      const filterUserId = this.onlyMyTags ? this.userId : undefined;
      this.tagsService
        .getTags(
          workspaceId,
          search,
          this.tagsCurrentPage,
          this.tagsPageSize,
          filterUserId,
        )
        .subscribe(response => {
          if (this.tagsCurrentPage === 1) {
            this.availableTags = response.data;
          } else {
            this.availableTags = [...this.availableTags, ...response.data];
          }
        });
    }
  }

  toggleOnlyMyTags(checked: boolean): void {
    this.onlyMyTags = checked;
    this.tagsCurrentPage = 1; // Reset pagination
    this.loadTags();
  }

  toggleOnlyMyMedia(checked: boolean): void {
    this.onlyMyMedia = checked;
    this.searchTerm();
  }

  onTagSearch(search: string): void {
    this.tagsCurrentPage = 1;
    this.loadTags(search);
  }

  onTagDelete(option: DropdownOption): void {
    const tag = this.availableTags.find(t => t.name === option.value);
    if (!this.canEditActiveWorkspace || (tag && !this.canManageTag(tag))) {
      return;
    }
    const dialogRef = this.dialog.open(ConfirmationDialogComponent, {
      data: {
        title: 'Delete Tag',
        message: `Are you sure you want to delete tag "${option.label}"? This action cannot be undone.`,
      },
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        const workspaceId = this.effectiveWorkspaceId;
        if (workspaceId && tag) {
          this.tagsService.deleteTag(workspaceId, tag.id).subscribe({
            next: () => {
              this.snackBar.open(`Tag "${option.label}" deleted.`, 'Close', {
                duration: 3000,
              });
              this.loadTags(); // Reload
            },
            error: err => {
              const detail = err?.error?.detail || 'Failed to delete tag.';
              this.snackBar.open(detail, 'Close', {duration: 4000});
            },
          });
        }
      }
    });
  }

  openTagsManagement(): void {
    const dialogRef = this.dialog.open(TagsManagementDialogComponent, {
      width: '600px',
    });

    dialogRef.afterClosed().subscribe(() => {
      this.tagsCurrentPage = 1; // Reset pagination
      this.loadTags(); // Reload tags after management!
    });
  }

  ngAfterViewInit(): void {
    if (!this.isBrowser) return;
  }

  ngOnDestroy(): void {
    if (this.isBrowser) {
      // Force pause any lingering audio elements to prevent them from playing after component destruction
      const audios = this.elementRef.nativeElement.querySelectorAll('audio');
      audios.forEach((a: HTMLAudioElement) => {
        a.pause();
        a.src = '';
      });
    }

    this.routeSub?.unsubscribe();
    this.workspaceSub?.unsubscribe();
    this.imagesSubscription?.unsubscribe();
    this.loadingSubscription?.unsubscribe();
    this.allImagesLoadedSubscription?.unsubscribe();
    this.resizeSubscription?.unsubscribe();
    this.uploadBatchSubscription?.unsubscribe();
    this.searchOverrideSub?.unsubscribe();
    this.foldersSub?.unsubscribe();
    this._hostVisibilityObserver?.disconnect();
    this._scrollObserver?.disconnect();
  }

  onFilesSelected(event: Event): void {
    const input = event.target as HTMLInputElement;
    if (input.files && input.files.length > 0) {
      const workspaceId = this.effectiveWorkspaceId;
      if (workspaceId !== null) {
        this.uploadService.uploadFiles(
          workspaceId,
          Array.from(input.files),
          this.currentFolderId,
        );
      }
      input.value = '';
    }
  }

  openGoogleDrivePicker(): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (workspaceId === null) return;

    this.googleDriveService.openPicker().subscribe(files => {
      if (files && files.length > 0) {
        this.uploadService.uploadFiles(
          workspaceId,
          files,
          this.currentFolderId,
        );
      }
    });
  }

  public trackByImage(index: number, image: GalleryItem): number | string {
    return `${image.itemType}:${image.id}`;
  }

  public trackByGroup(index: number, group: {title: string}): string {
    return group.title;
  }

  public loadMore(): void {
    if (!this.isLoading && !this.allImagesLoaded) {
      if (this.workspaceIdOverride !== null) {
        this.fetchOverrideGalleryPage(true);
      } else {
        this.galleryService.loadGallery();
      }
    }
  }

  @HostListener('window:keydown.escape', ['$event'])
  onEscapePressed(_event: Event): void {
    this.deselectAll();
  }

  toggleSelection(
    item: GalleryItem,
    event?: MouseEvent,
    selectedIndex = 0,
  ): void {
    if (event) {
      event.preventDefault();
      event.stopPropagation();
    }
    if (this.firstIndexOnly) selectedIndex = 0;

    const currentIndex = this.images.findIndex(
      img => img.id === item.id && img.itemType === item.itemType,
    );

    if (event?.shiftKey && this.lastSelectedIndex !== null) {
      const start = Math.min(this.lastSelectedIndex, currentIndex);
      const end = Math.max(this.lastSelectedIndex, currentIndex);

      for (let i = start; i <= end; i++) {
        const rangeItem = this.images[i];
        const id = `${rangeItem.itemType}:${rangeItem.id}`;
        if (!this.selectedItems.has(id)) {
          this.selectedItems.add(id);
          this.mediaSelected.emit({
            mediaItem: rangeItem as unknown as MediaItem,
            selectedIndex: 0,
          });
        }
      }
    } else {
      const id = `${item.itemType}:${item.id}`;
      if (this.selectedItems.has(id)) {
        this.selectedItems.delete(id);
        this.mediaSelected.emit({
          mediaItem: item as unknown as MediaItem,
          selectedIndex,
        });
      } else {
        // If maxSelection is 1, clear previous and select new
        if (this.maxSelection === 1) {
          this.selectedItems.clear();
        } else if (
          this.maxSelection &&
          this.selectedItems.size >= this.maxSelection
        ) {
          return;
        }
        this.selectedItems.add(id);
        this.mediaSelected.emit({
          mediaItem: item as unknown as MediaItem,
          selectedIndex,
        });
      }
    }
    this.lastSelectedIndex = currentIndex;
  }

  selectAll(): void {
    this.images.forEach(item => {
      const id = `${item.itemType}:${item.id}`;
      this.selectedItems.add(id);
    });
  }

  deselectAll(): void {
    this.selectedItems.clear();
    this.lastSelectedIndex = null;
    this.selectionCleared.emit();
  }

  toggleSelectAll(): void {
    if (this.isAllSelected) {
      this.deselectAll();
    } else {
      this.selectAll();
    }
  }

  get isAllSelected(): boolean {
    return (
      this.images.length > 0 && this.selectedItems.size === this.images.length
    );
  }

  isItemSelected(item: GalleryItem): boolean {
    return this.selectedItems.has(`${item.itemType}:${item.id}`);
  }

  deleteSelected(): void {
    if (this.selectedItems.size === 0 || this.isDeleting) return;
    const itemsToDelete = Array.from(this.selectedItems).map(id => {
      const [type, itemId] = id.split(':');
      return {id: parseInt(itemId), type};
    });

    if (
      confirm(`Are you sure you want to delete ${itemsToDelete.length} items?`)
    ) {
      this.isDeleting = true;
      const workspaceId = this.effectiveWorkspaceId || 0;
      this.galleryService.bulkDelete(itemsToDelete, workspaceId).subscribe({
        next: () => {
          // Remove deleted items from local state
          this.images = this.images.filter(
            img => !this.selectedItems.has(`${img.itemType}:${img.id}`),
          );
          this.selectedItems.clear();
          this.updateGroups();
          this.isDeleting = false;
        },
        error: err => {
          console.error('Error deleting items:', err);
          this.isDeleting = false;
        },
      });
    }
  }

  copySelected(): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId || this.selectedItems.size === 0) return;

    const selected = Array.from(this.selectedItems);
    const mediaItemIds = selected
      .filter(id => id.startsWith('media_item:'))
      .map(id => parseInt(id.split(':')[1]));
    const sourceAssetIds = selected
      .filter(id => id.startsWith('source_asset:'))
      .map(id => parseInt(id.split(':')[1]));

    const dialogRef = this.dialog.open(CopyToFolderDialogComponent, {
      width: '480px',
      data: {
        workspaceId,
        itemCount: this.selectedItems.size,
        currentFolderId: this.currentFolderId,
        title: 'Copy Items',
        subtitle: `Select a destination for ${this.selectedItems.size} selected item${this.selectedItems.size === 1 ? '' : 's'}`,
      },
    });

    dialogRef
      .afterClosed()
      .subscribe((result: CopyToFolderDialogResult | null | undefined) => {
        if (!result) return;

        if (result.destinationFolderId !== undefined) {
          const destName =
            result.destinationFolderId === null
              ? 'All Media'
              : result.destinationName || 'Folder';
          this.executeCopy(
            mediaItemIds,
            sourceAssetIds,
            [],
            result.destinationFolderId,
            destName,
          );
        } else if (result.destinationWorkspaceId !== undefined) {
          const destName = result.destinationName || 'target workspace';
          this.performCopy(result.destinationWorkspaceId, null, destName);
        }
      });
  }

  private performCopy(
    targetWorkspaceId: number,
    conflictStrategy?: ConflictStrategy | null,
    destinationName = 'target workspace',
  ): void {
    const itemsToCopy = Array.from(this.selectedItems).map(id => {
      const [type, itemId] = id.split(':');
      return {id: parseInt(itemId), type};
    });

    this.isCopying = true;
    this.galleryService
      .bulkCopy(itemsToCopy, targetWorkspaceId, conflictStrategy)
      .subscribe({
        next: result => {
          this.snackBar.open(
            `${result.copied_count} item${result.copied_count === 1 ? '' : 's'} copied to "${destinationName}"`,
            'Close',
            {duration: 3000},
          );
          this.selectedItems.clear();
          this.isCopying = false;
        },
        error: err => {
          console.error('Error copying items:', err);
          this.isCopying = false;
          const detail = err.error?.detail;
          if (err.status === 409 && detail?.code === 'FOLDER_COLLISION') {
            const conflicts: Array<{folder_name?: string; name?: string}> =
              detail.conflicts || [];
            const folderNames = conflicts.map(
              c => c.folder_name || c.name || 'Folder',
            );

            const dialogRef = this.dialog.open(FolderConflictDialogComponent, {
              data: {
                folderNames,
                destinationName,
                isMove: false,
              },
            });

            dialogRef
              .afterClosed()
              .subscribe((choice: FolderConflictChoice | null | undefined) => {
                if (choice === 'keep_both' || choice === 'merge') {
                  this.performCopy(targetWorkspaceId, choice, destinationName);
                }
              });
            return;
          }

          this.snackBar.open('Failed to copy items', 'Close', {duration: 3000});
        },
      });
  }

  private executeCopy(
    mediaItemIds: number[],
    sourceAssetIds: number[],
    folderIds: number[],
    destinationFolderId: number | null,
    destinationName: string,
    conflictStrategy?: ConflictStrategy | null,
  ): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) return;

    const totalCount =
      mediaItemIds.length + sourceAssetIds.length + folderIds.length;
    if (totalCount === 0) return;

    this.isCopying = true;

    this.folderService
      .copyItems({
        workspaceId,
        mediaItemIds,
        sourceAssetIds,
        folderIds,
        destinationFolderId,
        conflictStrategy,
      })
      .subscribe({
        next: res => {
          this.snackBar.open(
            `${res.total_copied} item${res.total_copied === 1 ? '' : 's'} copied to "${destinationName}"`,
            'Close',
            {duration: 3000},
          );
          this.isCopying = false;
          this.selectedItems.clear();
          this.loadFolders();
          this.searchTerm();
        },
        error: err => {
          console.error('Error copying items:', err);
          this.isCopying = false;

          const detail = err.error?.detail;
          if (err.status === 409 && detail?.code === 'FOLDER_COLLISION') {
            const conflicts: Array<{folder_name?: string; name?: string}> =
              detail.conflicts || [];
            const folderNames = conflicts.map(
              c => c.folder_name || c.name || 'Folder',
            );

            const dialogRef = this.dialog.open(FolderConflictDialogComponent, {
              data: {
                folderNames,
                destinationName,
                isMove: false,
              },
            });

            dialogRef
              .afterClosed()
              .subscribe((choice: FolderConflictChoice | null | undefined) => {
                if (choice === 'keep_both' || choice === 'merge') {
                  this.executeCopy(
                    mediaItemIds,
                    sourceAssetIds,
                    folderIds,
                    destinationFolderId,
                    destinationName,
                    choice,
                  );
                }
              });
            return;
          }

          const message =
            typeof detail === 'string' ? detail : 'Failed to copy items';
          this.snackBar.open(message, 'Close', {
            duration: 3000,
          });
        },
      });
  }

  downloadSelected(): void {
    if (this.selectedItems.size === 0 || this.isDownloading) return;
    this.isDownloading = true;
    const itemsToDownload = Array.from(this.selectedItems).map(id => {
      const [type, itemId] = id.split(':');
      return {id: parseInt(itemId), type};
    });

    const workspaceId = this.effectiveWorkspaceId || 0;
    this.galleryService.bulkDownload(itemsToDownload, workspaceId).subscribe({
      next: blob => {
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `gallery_export_${new Date().getTime()}.zip`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        window.URL.revokeObjectURL(url);
        this.isDownloading = false;
      },
      error: err => {
        console.error('Error downloading items:', err);
        this.isDownloading = false;
      },
    });
  }

  getCombinedTags(): string[] {
    const tags = new Set<string>();
    this.selectedItems.forEach(selectedId => {
      const [type, id] = selectedId.split(':');
      const item = this.images.find(
        img => img.id === parseInt(id) && img.itemType === type,
      );
      if (item && item.tags) {
        item.tags.forEach(t => tags.add(t.name));
      }
    });
    return Array.from(tags);
  }

  openBulkAssignTagsDialog(): void {
    if (this.selectedItems.size === 0) return;

    const dialogRef = this.dialog.open(AssignTagsDialogComponent, {
      width: '400px',
      data: {
        assetId: 0,
        assetType: '',
        existingTags: this.getCombinedTags(),
        workspaceId: this.effectiveWorkspaceId,
      },
    });

    dialogRef.afterClosed().subscribe((selectedTags: string[]) => {
      if (selectedTags) {
        this.performBulkTag(selectedTags);
      }
    });
  }

  private performBulkTag(selectedTags: string[]): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) return;

    const selected = Array.from(this.selectedItems);
    const mediaItemIds = selected
      .filter(id => id.startsWith('media_item:'))
      .map(id => parseInt(id.split(':')[1]));
    const sourceAssetIds = selected
      .filter(id => id.startsWith('source_asset:'))
      .map(id => parseInt(id.split(':')[1]));

    const observables = [];
    if (mediaItemIds.length > 0) {
      observables.push(
        this.tagsService.bulkAssign(
          workspaceId,
          mediaItemIds,
          'media_item',
          selectedTags,
        ),
      );
    }
    if (sourceAssetIds.length > 0) {
      observables.push(
        this.tagsService.bulkAssign(
          workspaceId,
          sourceAssetIds,
          'source_asset',
          selectedTags,
        ),
      );
    }

    if (observables.length > 0) {
      forkJoin(observables).subscribe({
        next: () => {
          this.snackBar.open('Tags assigned successfully', 'Close', {
            duration: 3000,
          });
          this.selectedItems.clear();
          this.lastSelectedIndex = null;
          this.searchTerm();
          this.tagsCurrentPage = 1; // Reset tags pagination
          this.loadTags(); // Reload tags to show new ones
        },
        error: err => console.error('Error assigning tags:', err),
      });
    }
  }

  private updateGroups(): void {
    // 1. Group images
    const groupsMap = new Map<string, GalleryItem[]>();
    // We want to preserve order of groups based on time
    const groupOrder: string[] = [];

    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const yesterday = new Date(today);
    yesterday.setDate(yesterday.getDate() - 1);

    // Helper to get start of week (Sunday)
    const getStartOfWeek = (d: Date) => {
      const date = new Date(d);
      const day = date.getDay();
      const diff = date.getDate() - day;
      return new Date(date.setDate(diff));
    };

    this.images.forEach(image => {
      if (!image.createdAt) return;
      const date = new Date(image.createdAt);
      // Reset time for comparison
      const dateOnly = new Date(
        date.getFullYear(),
        date.getMonth(),
        date.getDate(),
      );

      let groupName = '';

      const diffTime = today.getTime() - dateOnly.getTime();
      const diffDays = diffTime / (1000 * 3600 * 24);

      if (dateOnly.getTime() === today.getTime()) {
        groupName = 'Today';
      } else if (dateOnly.getTime() === yesterday.getTime()) {
        groupName = 'Yesterday';
      } else if (diffDays <= 60) {
        // Weekly for last 2 months
        const startOfWeek = getStartOfWeek(dateOnly);
        const endOfWeek = new Date(startOfWeek);
        endOfWeek.setDate(endOfWeek.getDate() + 6);

        const startOption: Intl.DateTimeFormatOptions = {
          month: 'short',
          day: 'numeric',
        };
        const endOption: Intl.DateTimeFormatOptions = {day: 'numeric'};

        // If end of week is in different month, show both months
        if (startOfWeek.getMonth() !== endOfWeek.getMonth()) {
          groupName = `${startOfWeek.toLocaleDateString('en-US', startOption)} - ${endOfWeek.toLocaleDateString('en-US', startOption)}`;
        } else {
          groupName = `${startOfWeek.toLocaleDateString('en-US', startOption)} - ${endOfWeek.toLocaleDateString('en-US', endOption)}`;
        }
      } else {
        // Monthly for older
        const options: Intl.DateTimeFormatOptions = {
          month: 'long',
          year: 'numeric',
        };
        groupName = dateOnly.toLocaleDateString('en-US', options);
      }

      if (!groupsMap.has(groupName)) {
        groupsMap.set(groupName, []);
        groupOrder.push(groupName);
      }
      groupsMap.get(groupName)?.push(image);
    });

    // 2. Assign items to each group
    this.groups = groupOrder.map(title => {
      const items = groupsMap.get(title) || [];
      return {title, items};
    });
  }

  isWide(media: GalleryItem): boolean {
    const rawRatio = media.aspectRatio;
    if (!rawRatio) {
      return media.mimeType?.startsWith('audio/') || false;
    }
    const parts = rawRatio.split(':').map(Number);
    if (
      parts.length !== 2 ||
      isNaN(parts[0]) ||
      isNaN(parts[1]) ||
      parts[1] === 0
    ) {
      return false;
    }
    const ratio = parts[0] / parts[1];
    return ratio >= 2;
  }

  isTall(media: GalleryItem): boolean {
    const rawRatio = media.aspectRatio;
    if (!rawRatio) return false;
    const parts = rawRatio.split(':').map(Number);
    if (
      parts.length !== 2 ||
      isNaN(parts[0]) ||
      isNaN(parts[1]) ||
      parts[1] === 0
    ) {
      return false;
    }
    const ratio = parts[0] / parts[1];
    return ratio <= 0.5;
  }

  private filterImages() {
    this.updateGroups();
  }

  private showFeaturesHint(): void {
    if (!this.isBrowser) return;

    const hintSeen = localStorage.getItem('gallery_features_hint_seen');
    if (!hintSeen) {
      this.snackBar.open(
        'New: Use Shift + Click for range selection and Esc to deselect all!',
        'Got it',
        {
          duration: 10000,
          panelClass: ['gallery-hint-snackbar'],
        },
      );
      localStorage.setItem('gallery_features_hint_seen', 'true');
    }
  }

  public searchTerm(): void {
    // Reset local component state for a new search to show the main loader
    this.images = [];
    this.filterImages();
    this.resetSelectionFromExternal();
    this.tagsCurrentPage = 1; // Reset tags pagination on search

    const filters: GallerySearchDto = {
      limit: 40,
      includeExternal: this.includeExternal,
    };
    if (this.queryFilter.trim()) {
      const term = this.queryFilter.trim();
      if (term.includes('@')) {
        filters['userEmail'] = term;
      } else {
        filters['query'] = term;
      }
    }
    if (this.startDateFilter) {
      filters['startDate'] = this.startDateFilter.toISOString();
    }
    if (this.filterByUserEmail) {
      filters['userEmail'] = this.filterByUserEmail;
    }
    if (this.onlyMyMedia) {
      const user = this.userService.getUserDetails();
      if (user?.email) {
        filters['userEmail'] = user.email;
      }
    }
    if (this.endDateFilter) {
      filters['endDate'] = this.endDateFilter.toISOString();
    }

    // userEmailFilter is no longer used directly from its own input field
    const mimeType = this.filterByType
      ? this.filterByType
      : this.isSelectionMode
        ? null
        : this.mediaTypeFilter;
    if (mimeType) {
      filters['mimeType'] = mimeType;
    }
    if (this.generationModelFilter) {
      filters['model'] = this.generationModelFilter;
    }
    if (this.statusFilter) {
      filters['status'] = this.statusFilter;
    }
    if (this.assetTypeFilter) {
      filters['itemType'] = this.assetTypeFilter;
    }
    if (this.tagsFilter.length > 0) {
      filters['tags'] = this.tagsFilter;
    }

    // Folder filtering: when browsing without freeform query, filter by folder or root
    if (!this.queryFilter.trim()) {
      if (this.currentFolderId !== null) {
        filters['folderId'] = this.currentFolderId;
      } else {
        filters['isRoot'] = true;
      }
    }

    if (this.workspaceIdOverride !== null) {
      this.overrideCurrentPage = 0;
      this.overrideLastFilters = filters;
      this.fetchOverrideGalleryPage(false);
      return;
    }

    if (!this.isSelectionMode && !this.isSelectorMode) {
      const state: GalleryFiltersState = {
        query: this.queryFilter,
        startDate: this.startDateFilter,
        endDate: this.endDateFilter,
        mimeType: this.mediaTypeFilter,
        model: this.generationModelFilter,
        itemType: this.assetTypeFilter,
        tags: this.tagsFilter,
        onlyMyMedia: this.onlyMyMedia,
      };
      this.galleryService.setFiltersState(state);
    }
    this.galleryService.setFilters(filters);
  }

  private fetchOverrideGalleryPage(append: boolean): void {
    const workspaceId = this.workspaceIdOverride;
    if (workspaceId === null || !this.overrideLastFilters) {
      return;
    }
    this.isLoading = true;
    this.searchOverrideSub?.unsubscribe();
    const request: GallerySearchDto = {
      ...this.overrideLastFilters,
      offset: this.overrideCurrentPage * this.overridePageSize,
      limit: this.overrideLastFilters.limit ?? this.overridePageSize,
    };
    this.searchOverrideSub = this.galleryService
      .searchGalleryPage(request, workspaceId)
      .subscribe({
        next: response => {
          const pageItems = response.data || [];
          this.images = append ? [...this.images, ...pageItems] : pageItems;
          this.overrideCurrentPage++;
          this.allImagesLoaded =
            response.totalPages <= this.overrideCurrentPage ||
            pageItems.length === 0;
          this.filterImages();
          this.isLoading = false;
        },
        error: err => {
          console.error('Error loading workspace gallery page:', err);
          this.allImagesLoaded = true;
          this.isLoading = false;
        },
      });
  }

  public onTagChange(tags: string[]): void {
    this.tagsFilter = tags;
    this.searchTerm();
  }

  loadFolders(): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) {
      this.folders = [];
      return;
    }
    this.isLoadingFolders = true;
    this.foldersSub?.unsubscribe();
    this.foldersSub = this.folderService
      .getFolders(workspaceId, this.currentFolderId)
      .subscribe({
        next: folders => {
          this.folders = folders;
          this.isLoadingFolders = false;
        },
        error: err => {
          console.error('Error loading folders:', err);
          this.isLoadingFolders = false;
        },
      });
  }

  loadBreadcrumbs(): void {
    const requestedFolderId = this.currentFolderId;
    if (requestedFolderId === null) {
      this.breadcrumbs = [];
      this.currentFolderChange.emit({folderId: null, breadcrumbs: []});
      return;
    }

    const workspaceId = this.effectiveWorkspaceId;
    this.folderService
      .getBreadcrumbs(requestedFolderId, workspaceId ?? undefined)
      .subscribe({
        next: crumbs => {
          // Ignore responses for a folder the user already navigated away from.
          if (this.currentFolderId !== requestedFolderId) {
            return;
          }
          this.breadcrumbs = crumbs;
          this.currentFolderChange.emit({
            folderId: requestedFolderId,
            breadcrumbs: crumbs,
          });
        },
        error: err => {
          console.error('Error loading breadcrumbs:', err);
          if (this.currentFolderId !== requestedFolderId) {
            return;
          }
          if (!this.isSelectionMode && !this.isSelectorMode) {
            this.handleFolderLoadError(err);
            return;
          }
          // In selector mode an unreachable folder falls back to the root.
          this.currentFolderId = null;
          this.reload();
        },
      });
  }

  private handleFolderLoadError(err: any): void {
    if (this.isSelectionMode || this.isSelectorMode) {
      return;
    }

    if (err?.status === 404 && this.currentFolderId !== null) {
      const requestedFolderId = this.currentFolderId;
      this.folderService.getFolderById(requestedFolderId).subscribe({
        next: folder => {
          if (this.currentFolderId !== requestedFolderId) {
            return;
          }
          const currentWorkspaceId = this.effectiveWorkspaceId;
          if (folder.workspaceId && folder.workspaceId !== currentWorkspaceId) {
            this.isProgrammaticWorkspaceSwitch = true;
            this.snackBar.open("Switched to folder's workspace.", 'Close', {
              duration: 3000,
            });
            this.workspaceStateService.syncUser(
              this.userService.getUserDetails(),
            );
            this.workspaceStateService.setActiveWorkspaceId(folder.workspaceId);
            return;
          }
          this.snackBar.open('Folder not found in this workspace.', 'Close', {
            duration: 3000,
          });
          void this.router.navigate(['/gallery']);
        },
        error: folderErr => {
          if (folderErr?.status === 403) {
            const message =
              folderErr?.error?.detail ||
              'You do not have permission to access this folder.';
            this.snackBar.open(message, 'Close', {duration: 3000});
          } else {
            const message = folderErr?.error?.detail || 'Folder not found.';
            this.snackBar.open(message, 'Close', {duration: 3000});
          }
          void this.router.navigate(['/gallery']);
        },
      });
      return;
    }

    if (err?.status === 403) {
      const message =
        err?.error?.detail ||
        'You do not have permission to access this folder.';
      this.snackBar.open(message, 'Close', {duration: 3000});
      void this.router.navigate(['/gallery']);
      return;
    }

    const message = err?.error?.detail || 'Folder not found in this workspace.';
    this.snackBar.open(message, 'Close', {duration: 3000});
    void this.router.navigate(['/gallery']);
  }

  navigateToFolder(folder: Folder): void {
    if (!this.isSelectionMode && !this.isSelectorMode) {
      void this.router.navigate(['/folders', folder.id]);
    } else {
      this.currentFolderId = folder.id;
      this.loadFolders();
      this.loadBreadcrumbs();
      this.searchTerm();
    }
  }

  navigateToBreadcrumb(breadcrumb: FolderBreadcrumb | null): void {
    if (!this.isSelectionMode && !this.isSelectorMode) {
      if (breadcrumb) {
        void this.router.navigate(['/folders', breadcrumb.id]);
      } else {
        void this.router.navigate(['/gallery']);
      }
    } else {
      this.currentFolderId = breadcrumb ? breadcrumb.id : null;
      this.loadFolders();
      this.loadBreadcrumbs();
      this.searchTerm();
    }
  }

  openCreateFolderDialog(): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) return;

    if (this.breadcrumbs.length >= this.folderService.maxDepth) {
      this.snackBar.open(
        `Maximum folder tree depth of ${this.folderService.maxDepth} levels reached.`,
        'Close',
        {duration: 3000},
      );
      return;
    }

    const dialogRef = this.dialog.open(CreateFolderDialogComponent, {
      data: {
        workspaceId,
        parentId: this.currentFolderId,
        existingFolderNames: this.folders.map(f => f.name),
      },
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        this.folderService
          .createFolder({
            workspaceId,
            parentId: this.currentFolderId,
            name: result.name,
            color: result.color,
          })
          .subscribe({
            next: created => {
              this.snackBar.open(`Folder "${created.name}" created`, 'Close', {
                duration: 3000,
              });
              this.loadFolders();
            },
            error: err => {
              console.error('Error creating folder:', err);
              const message = err.error?.detail || 'Failed to create folder';
              this.snackBar.open(message, 'Close', {
                duration: 4000,
              });
            },
          });
      }
    });
  }

  openEditFolderDialog(folder: Folder): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) return;

    const dialogRef = this.dialog.open(CreateFolderDialogComponent, {
      data: {
        workspaceId,
        parentId: folder.parentId,
        folder,
        existingFolderNames: this.folders.map(f => f.name),
      },
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        this.folderService
          .updateFolder(folder.id, {
            name: result.name,
            color: result.color,
          })
          .subscribe({
            next: updated => {
              this.snackBar.open(
                `Folder renamed to "${updated.name}"`,
                'Close',
                {duration: 3000},
              );
              this.loadFolders();
              this.loadBreadcrumbs();
            },
            error: err => {
              console.error('Error updating folder:', err);
              const message = err.error?.detail || 'Failed to rename folder';
              this.snackBar.open(message, 'Close', {
                duration: 4000,
              });
            },
          });
      }
    });
  }

  openDeleteFolderDialog(folder: Folder): void {
    const dialogRef = this.dialog.open(ConfirmationDialogComponent, {
      data: {
        title: 'Delete Folder',
        message: `Are you sure you want to delete folder "${folder.name}" and all its subfolders?`,
      },
    });

    dialogRef.afterClosed().subscribe(confirmed => {
      if (confirmed) {
        this.folderService.deleteFolder(folder.id).subscribe({
          next: () => {
            this.snackBar.open(`Folder "${folder.name}" deleted`, 'Close', {
              duration: 3000,
            });
            this.loadFolders();
            this.searchTerm();
          },
          error: err => {
            console.error('Error deleting folder:', err);
            const detail = err?.error?.detail;
            const message =
              typeof detail === 'string' ? detail : 'Failed to delete folder';
            this.snackBar.open(message, 'Close', {
              duration: 4000,
            });
          },
        });
      }
    });
  }

  private loadWorkspaces(): void {
    this.workspaceService.getWorkspaces().subscribe({
      next: workspaces => {
        this.workspaces = workspaces;
        if (workspaces.length === 0) {
          this.waitingForInitialWorkspace = false;
          this.isLoading = this.isGalleryServiceLoading;
        }
      },
      error: err => {
        // Non-fatal: without workspace metadata we fall back to the
        // stricter creator-only rule and let the backend decide.
        console.error('Error loading workspaces for folder permissions:', err);
        this.waitingForInitialWorkspace = false;
        this.isLoading = this.isGalleryServiceLoading;
      },
    });
  }

  private findWorkspace(workspaceId: number | null): Workspace | undefined {
    if (!workspaceId) {
      return undefined;
    }
    return (
      this.workspaceStateService.workspaces().find(w => w.id === workspaceId) ??
      this.workspaces.find(w => w.id === workspaceId)
    );
  }

  private permissionUser(): {id?: number | string; roles?: UserRolesEnum[]} {
    const details = this.userService.getUserDetails();
    return {
      id: this.userId ?? details?.id,
      roles: this.isAdmin
        ? [UserRolesEnum.ADMIN]
        : (details?.roles ?? []).filter(r => r !== UserRolesEnum.ADMIN),
    };
  }

  get newFolderTooltip(): string {
    if (this.breadcrumbs.length >= this.folderMaxDepth) {
      return `Maximum folder depth of ${this.folderMaxDepth} reached`;
    }
    return 'Create a new folder';
  }

  get canEditActiveWorkspace(): boolean {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) {
      return false;
    }
    const workspace = this.findWorkspace(workspaceId);
    if (!workspace) {
      return false;
    }
    return this.workspaceStateService.canEditWorkspace(
      workspace,
      this.permissionUser(),
    );
  }

  /**
   * Client-side mirror of the backend folder policy
   * (`FolderService.ensure_can_manage_folder`): workspace managers (admins and
   * private-workspace OWNER/ADMIN members) manage every folder; other editors
   * manage only the folders they created; viewers cannot manage folders.
   */
  canManageFolder(folder: Folder): boolean {
    const workspace = this.findWorkspace(folder.workspaceId);
    if (this.isAdmin) {
      if (workspace?.scope === WorkspaceScope.PERSONAL) {
        return Number(workspace.ownerId) === Number(this.userId);
      }
      return true;
    }
    if (this.userId === undefined || this.userId === null) {
      return false;
    }
    const user = this.permissionUser();
    if (
      workspace &&
      this.workspaceStateService.canManageWorkspace(workspace, user)
    ) {
      return true;
    }
    if (
      workspace &&
      !this.workspaceStateService.canEditWorkspace(workspace, user)
    ) {
      return false;
    }
    return folder.userId === this.userId;
  }

  openCopyFolderDialog(folder: Folder): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) return;

    const dialogRef = this.dialog.open(CopyToFolderDialogComponent, {
      width: '480px',
      data: {
        workspaceId,
        itemCount: 1,
        copyingFolderIds: [folder.id],
        currentFolderId: folder.parentId ?? null,
        title: 'Copy Folder',
        subtitle: `Select a destination for "${folder.name}" and its contents`,
      },
    });

    dialogRef
      .afterClosed()
      .subscribe((result: CopyToFolderDialogResult | null | undefined) => {
        if (!result) return;

        if (result.destinationFolderId !== undefined) {
          const destName =
            result.destinationFolderId === null
              ? 'All Media'
              : result.destinationName || 'Folder';
          this.executeCopy(
            [],
            [],
            [folder.id],
            result.destinationFolderId,
            destName,
          );
        } else if (result.destinationWorkspaceId !== undefined) {
          const destName = result.destinationName || 'target workspace';
          this.executeCopyFolderToWorkspace(
            folder,
            result.destinationWorkspaceId,
            null,
            destName,
          );
        }
      });
  }

  private executeCopyFolderToWorkspace(
    folder: Folder,
    targetWorkspaceId: number,
    conflictStrategy?: ConflictStrategy | null,
    destinationName = 'target workspace',
  ): void {
    this.isCopying = true;
    const itemsToCopy = [{id: folder.id, type: 'folder'}];
    this.galleryService
      .bulkCopy(itemsToCopy, targetWorkspaceId, conflictStrategy)
      .subscribe({
        next: () => {
          this.snackBar.open(
            `Folder "${folder.name}" copied to "${destinationName}"`,
            'Close',
            {duration: 3000},
          );
          this.isCopying = false;
        },
        error: err => {
          console.error('Error copying folder to workspace:', err);
          this.isCopying = false;
          const detail = err.error?.detail;
          if (err.status === 409 && detail?.code === 'FOLDER_COLLISION') {
            const conflicts: Array<{folder_name?: string; name?: string}> =
              detail.conflicts || [];
            const folderNames =
              conflicts.length > 0
                ? conflicts.map(c => c.folder_name || c.name || folder.name)
                : [folder.name];

            const dialogRef = this.dialog.open(FolderConflictDialogComponent, {
              data: {
                folderNames,
                destinationName,
                isMove: false,
              },
            });

            dialogRef
              .afterClosed()
              .subscribe((choice: FolderConflictChoice | null | undefined) => {
                if (choice === 'keep_both' || choice === 'merge') {
                  this.executeCopyFolderToWorkspace(
                    folder,
                    targetWorkspaceId,
                    choice,
                    destinationName,
                  );
                }
              });
            return;
          }

          this.snackBar.open('Failed to copy folder', 'Close', {
            duration: 3000,
          });
        },
      });
  }

  openMoveFolderDialog(folder: Folder): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) return;

    const dialogRef = this.dialog.open(MoveToFolderDialogComponent, {
      data: {
        workspaceId,
        itemCount: 1,
        movingFolderIds: [folder.id],
        currentFolderId: folder.parentId ?? null,
      },
    });

    dialogRef
      .afterClosed()
      .subscribe((result: MoveToFolderDialogResult | null) => {
        if (!result) {
          return;
        }

        if (result.destinationFolderId !== undefined) {
          const destName =
            result.destinationFolderId === null
              ? 'All Media'
              : result.destinationName || 'Folder';
          this.executeMove(
            [],
            [],
            [folder.id],
            result.destinationFolderId,
            destName,
          );
        } else if (result.destinationWorkspaceId !== undefined) {
          const destName = result.destinationName || 'Workspace';
          this.executeMoveToWorkspace(
            [],
            [],
            [folder.id],
            result.destinationWorkspaceId,
            destName,
          );
        }
      });
  }

  openBatchMoveDialog(): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId || this.selectedItems.size === 0) return;

    const selected = Array.from(this.selectedItems);
    const mediaItemIds = selected
      .filter(id => id.startsWith('media_item:'))
      .map(id => parseInt(id.split(':')[1]));
    const sourceAssetIds = selected
      .filter(id => id.startsWith('source_asset:'))
      .map(id => parseInt(id.split(':')[1]));

    const dialogRef = this.dialog.open(MoveToFolderDialogComponent, {
      data: {
        workspaceId,
        itemCount: this.selectedItems.size,
        currentFolderId: this.currentFolderId,
      },
    });

    dialogRef
      .afterClosed()
      .subscribe((result: MoveToFolderDialogResult | null) => {
        if (!result) {
          return;
        }
        if (result.destinationFolderId !== undefined) {
          const destName =
            result.destinationFolderId === null
              ? 'All Media'
              : result.destinationName || 'Folder';
          this.executeMove(
            mediaItemIds,
            sourceAssetIds,
            [],
            result.destinationFolderId,
            destName,
          );
        } else if (result.destinationWorkspaceId !== undefined) {
          const destName = result.destinationName || 'Workspace';
          this.executeMoveToWorkspace(
            mediaItemIds,
            sourceAssetIds,
            [],
            result.destinationWorkspaceId,
            destName,
          );
        }
      });
  }

  onBreadcrumbDragOver(event: DragEvent, folderId: number | null): void {
    if (!this.canEditActiveWorkspace || this.currentFolderId === folderId) {
      return;
    }
    if (event.dataTransfer?.types.includes('application/json')) {
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      this.dragOverBreadcrumbId = folderId === null ? 'root' : folderId;
    }
  }

  onBreadcrumbDragLeave(event: DragEvent, folderId: number | null): void {
    const currentTarget = event.currentTarget as HTMLElement;
    const relatedTarget = event.relatedTarget as Node | null;
    if (!currentTarget || !currentTarget.contains(relatedTarget)) {
      if (
        (folderId === null && this.dragOverBreadcrumbId === 'root') ||
        this.dragOverBreadcrumbId === folderId
      ) {
        this.dragOverBreadcrumbId = null;
      }
    }
  }

  onBreadcrumbDrop(event: DragEvent, targetFolderId: number | null): void {
    event.preventDefault();
    this.dragOverBreadcrumbId = null;
    if (
      !this.canEditActiveWorkspace ||
      this.currentFolderId === targetFolderId
    ) {
      return;
    }
    const data = event.dataTransfer?.getData('application/json');
    if (data) {
      try {
        const payload: GalleryDragPayload = JSON.parse(data);
        const targetName =
          targetFolderId === null
            ? 'All Media'
            : this.breadcrumbs.find(b => b.id === targetFolderId)?.name ||
              'Folder';
        this.executeMove(
          payload.mediaItemIds || [],
          payload.sourceAssetIds || [],
          payload.folderIds || [],
          targetFolderId,
          targetName,
        );
      } catch (e) {
        console.error('Failed to parse drag payload on breadcrumb drop:', e);
      }
    }
  }

  onItemDroppedOnFolder(
    targetFolder: Folder,
    payload: GalleryDragPayload,
  ): void {
    if (
      !this.canEditActiveWorkspace ||
      this.currentFolderId === targetFolder.id
    ) {
      return;
    }
    this.executeMove(
      payload.mediaItemIds || [],
      payload.sourceAssetIds || [],
      payload.folderIds || [],
      targetFolder.id,
      targetFolder.name,
    );
  }

  private executeMove(
    mediaItemIds: number[],
    sourceAssetIds: number[],
    folderIds: number[],
    destinationFolderId: number | null,
    destinationName: string,
    conflictStrategy?: ConflictStrategy | null,
  ): void {
    const workspaceId = this.effectiveWorkspaceId;
    if (!workspaceId) return;

    const totalCount =
      mediaItemIds.length + sourceAssetIds.length + folderIds.length;
    if (totalCount === 0) return;

    // Optimistic UI update: remove moved items from current view
    const movedMediaSet = new Set(mediaItemIds.map(id => `media_item:${id}`));
    const movedAssetSet = new Set(
      sourceAssetIds.map(id => `source_asset:${id}`),
    );
    const movedFolderSet = new Set(folderIds);

    const prevImages = [...this.images];
    const prevFolders = [...this.folders];
    const prevSelectedItems = new Set(this.selectedItems);

    this.images = this.images.filter(
      img =>
        !movedMediaSet.has(`${img.itemType}:${img.id}`) &&
        !movedAssetSet.has(`${img.itemType}:${img.id}`),
    );
    this.folders = this.folders.filter(f => !movedFolderSet.has(f.id));
    this.updateGroups();

    // Clear selection for moved items
    for (const key of movedMediaSet) {
      this.selectedItems.delete(key);
    }
    for (const key of movedAssetSet) {
      this.selectedItems.delete(key);
    }
    if (this.selectedItems.size === 0) {
      this.lastSelectedIndex = null;
    }

    this.isMoving = true;

    this.folderService
      .moveItems({
        workspaceId,
        mediaItemIds,
        sourceAssetIds,
        folderIds,
        destinationFolderId,
        conflictStrategy,
      })
      .subscribe({
        next: res => {
          this.snackBar.open(
            `${res.total_moved} item${res.total_moved === 1 ? '' : 's'} moved to "${destinationName}"`,
            'Close',
            {duration: 3000},
          );
          this.isMoving = false;
          this.loadFolders();
        },
        error: err => {
          console.error('Error moving items via drag and drop:', err);
          // Rollback optimistic update
          this.images = prevImages;
          this.folders = prevFolders;
          this.selectedItems = prevSelectedItems;
          this.updateGroups();
          this.isMoving = false;

          const detail = err.error?.detail;
          if (err.status === 409 && detail?.code === 'FOLDER_COLLISION') {
            const conflicts: Array<{folder_name?: string; name?: string}> =
              detail.conflicts || [];
            const folderNames = conflicts.map(
              c => c.folder_name || c.name || 'Folder',
            );

            const dialogRef = this.dialog.open(FolderConflictDialogComponent, {
              data: {
                folderNames,
                destinationName,
                isMove: true,
              },
            });

            dialogRef
              .afterClosed()
              .subscribe((choice: FolderConflictChoice | null | undefined) => {
                if (choice === 'keep_both' || choice === 'merge') {
                  this.executeMove(
                    mediaItemIds,
                    sourceAssetIds,
                    folderIds,
                    destinationFolderId,
                    destinationName,
                    choice,
                  );
                }
              });
            return;
          }

          const message =
            typeof detail === 'string' ? detail : 'Failed to move items';
          this.snackBar.open(message, 'Close', {
            duration: 3000,
          });
        },
      });
  }

  private executeMoveToWorkspace(
    mediaItemIds: number[],
    sourceAssetIds: number[],
    folderIds: number[] = [],
    destinationWorkspaceId: number,
    destinationName: string,
    conflictStrategy?: ConflictStrategy | null,
  ): void {
    const totalCount =
      mediaItemIds.length + sourceAssetIds.length + folderIds.length;
    if (totalCount === 0) return;

    // Optimistic UI update: remove moved items from current view
    const movedMediaSet = new Set(mediaItemIds.map(id => `media_item:${id}`));
    const movedAssetSet = new Set(
      sourceAssetIds.map(id => `source_asset:${id}`),
    );
    const movedFolderSet = new Set(folderIds);

    const prevImages = [...this.images];
    const prevFolders = [...this.folders];
    const prevSelectedItems = new Set(this.selectedItems);

    this.images = this.images.filter(
      img =>
        !movedMediaSet.has(`${img.itemType}:${img.id}`) &&
        !movedAssetSet.has(`${img.itemType}:${img.id}`),
    );
    this.folders = this.folders.filter(f => !movedFolderSet.has(f.id));
    this.updateGroups();

    // Clear selection for moved items
    for (const key of movedMediaSet) {
      this.selectedItems.delete(key);
    }
    for (const key of movedAssetSet) {
      this.selectedItems.delete(key);
    }
    if (this.selectedItems.size === 0) {
      this.lastSelectedIndex = null;
    }

    const itemsToMove = [
      ...mediaItemIds.map(id => ({id, type: 'media_item'})),
      ...sourceAssetIds.map(id => ({id, type: 'source_asset'})),
      ...folderIds.map(id => ({id, type: 'folder'})),
    ];

    this.isMoving = true;

    this.galleryService
      .bulkMove(itemsToMove, destinationWorkspaceId, conflictStrategy)
      .subscribe({
        next: res => {
          this.snackBar.open(
            `${res.moved_count} item${res.moved_count === 1 ? '' : 's'} moved to "${destinationName}"`,
            'Close',
            {duration: 3000},
          );
          this.searchTerm();
          this.loadFolders();
          this.isMoving = false;
        },
        error: err => {
          console.error('Error moving items to workspace:', err);
          // Rollback optimistic update
          this.images = prevImages;
          this.folders = prevFolders;
          this.selectedItems = prevSelectedItems;
          this.updateGroups();
          this.isMoving = false;

          const detail = err.error?.detail;
          if (err.status === 409 && detail?.code === 'FOLDER_COLLISION') {
            const conflicts: Array<{folder_name?: string; name?: string}> =
              detail.conflicts || [];
            const folderNames = conflicts.map(
              c => c.folder_name || c.name || 'Folder',
            );

            const dialogRef = this.dialog.open(FolderConflictDialogComponent, {
              data: {
                folderNames,
                destinationName,
                isMove: true,
              },
            });

            dialogRef
              .afterClosed()
              .subscribe((choice: FolderConflictChoice | null | undefined) => {
                if (choice === 'keep_both' || choice === 'merge') {
                  this.executeMoveToWorkspace(
                    mediaItemIds,
                    sourceAssetIds,
                    folderIds,
                    destinationWorkspaceId,
                    destinationName,
                    choice,
                  );
                }
              });
            return;
          }

          const message =
            typeof detail === 'string' ? detail : 'Failed to move items';
          this.snackBar.open(message, 'Close', {
            duration: 3000,
          });
        },
      });
  }
}
