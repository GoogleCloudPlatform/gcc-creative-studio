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
import {HttpClientTestingModule} from '@angular/common/http/testing';
import {ElementRef, NO_ERRORS_SCHEMA} from '@angular/core';
import {By, DomSanitizer} from '@angular/platform-browser';
import {MatIconModule} from '@angular/material/icon';
import {MatMenuModule} from '@angular/material/menu';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {
  ActivatedRoute,
  convertToParamMap,
  ParamMap,
  Router,
} from '@angular/router';
import {BehaviorSubject, Subject, of, throwError} from 'rxjs';
import {MediaGalleryComponent} from './media-gallery.component';
import {GalleryService} from '../gallery.service';
import {UserService} from '../../common/services/user.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {TagsService} from '../../common/services/tags.service';
import {MediaUploadService} from '../../common/services/media-upload/media-upload.service';
import {GoogleDriveService} from '../../common/services/google-drive/google-drive.service';
import {FolderService} from '../../common/services/folder.service';
import {
  Folder,
  FolderBreadcrumb,
  GalleryFolderLocation,
} from '../../common/models/folder.model';
import {NANO_BANANA_3_MODEL_ID} from '../../common/config/model-config';
import {WorkspaceService} from '../../services/workspace/workspace.service';
import {WorkspaceRole} from '../../common/models/workspace-member.model';
import {Workspace, WorkspaceScope} from '../../common/models/workspace.model';
import {FolderConflictDialogComponent} from '../../common/components/folder-conflict-dialog/folder-conflict-dialog.component';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';

const mockWorkspaces: Workspace[] = [
  {
    id: 1,
    name: 'Public',
    ownerId: '1',
    scope: WorkspaceScope.PUBLIC,
  } as Workspace,
  {
    id: 2,
    name: 'Private',
    ownerId: '7',
    scope: WorkspaceScope.PRIVATE,
  } as Workspace,
  {
    id: 3,
    name: 'Private Admin Team',
    ownerId: '99',
    scope: WorkspaceScope.PRIVATE,
    currentUserRole: WorkspaceRole.ADMIN,
  } as Workspace,
  {
    id: 4,
    name: 'Private Viewer Team',
    ownerId: '99',
    scope: WorkspaceScope.PRIVATE,
    currentUserRole: WorkspaceRole.VIEWER,
  } as Workspace,
  {
    id: 5,
    name: 'Private Editor Team',
    ownerId: '99',
    scope: WorkspaceScope.PRIVATE,
    currentUserRole: WorkspaceRole.EDITOR,
  } as Workspace,
];

describe('MediaGalleryComponent', () => {
  let component: MediaGalleryComponent;
  let fixture: ComponentFixture<MediaGalleryComponent>;
  let uploadService: MediaUploadService;
  let folderService: jasmine.SpyObj<FolderService>;
  let galleryService: GalleryService;
  let routerSpy: jasmine.SpyObj<Router>;
  let paramMapSubject: BehaviorSubject<ParamMap>;
  let activeWorkspaceIdSubject: BehaviorSubject<number | null>;

  beforeEach(async () => {
    paramMapSubject = new BehaviorSubject<ParamMap>(convertToParamMap({}));
    activeWorkspaceIdSubject = new BehaviorSubject<number | null>(1);
    routerSpy = jasmine.createSpyObj('Router', ['navigate', 'navigateByUrl'], {
      events: of(),
    });
    const folderServiceSpy = jasmine.createSpyObj('FolderService', [
      'getFolders',
      'getBreadcrumbs',
      'getFolderById',
      'moveItems',
      'copyItems',
      'createFolder',
      'updateFolder',
      'deleteFolder',
    ]);
    folderServiceSpy.getFolders.and.returnValue(of([]));
    folderServiceSpy.getBreadcrumbs.and.returnValue(of([]));
    folderServiceSpy.getFolderById.and.returnValue(of({} as Folder));
    folderServiceSpy.moveItems.and.returnValue(of({total_moved: 1}));
    folderServiceSpy.copyItems.and.returnValue(
      of({
        total_copied: 1,
        media_items_copied: 1,
        source_assets_copied: 0,
        folders_copied: 0,
      }),
    );

    await TestBed.configureTestingModule({
      declarations: [MediaGalleryComponent],
      imports: [
        HttpClientTestingModule,
        MatIconModule,
        MatMenuModule,
        NoopAnimationsModule,
      ],
      schemas: [NO_ERRORS_SCHEMA],
      providers: [
        MediaUploadService,
        {
          provide: WorkspaceService,
          useValue: {
            getWorkspaces: () => of(mockWorkspaces),
          },
        },
        {
          provide: FolderService,
          useValue: folderServiceSpy,
        },
        {
          provide: MatSnackBar,
          useValue: {
            open: jasmine.createSpy('open'),
          },
        },
        {
          provide: GoogleDriveService,
          useValue: {
            openPicker: () => of([]),
          },
        },
        {
          provide: GalleryService,
          useValue: {
            isLoading$: of(false),
            images$: of([]),
            allImagesLoaded: of(true),
            searchTerm: () => {},
            searchGalleryPage: jasmine
              .createSpy('searchGalleryPage')
              .and.returnValue(
                of({
                  count: 0,
                  page: 1,
                  pageSize: 40,
                  totalPages: 1,
                  data: [],
                }),
              ),
            filtersState: null,
            setFiltersState: () => {},
            setFilters: () => {},
            bulkDelete: () => of({deleted_count: 1}),
            bulkDownload: () => of(new Blob()),
            bulkCopy: () => of({}),
            bulkMove: () => of({moved_count: 1}),
          },
        },
        {
          provide: DomSanitizer,
          useValue: {
            bypassSecurityTrustResourceUrl: (url: string) => url,
            bypassSecurityTrustUrl: (url: string) => url,
            sanitize: (context: unknown, value: unknown) => value,
          },
        },
        {
          provide: UserService,
          useValue: {
            getUserDetails: () => ({
              email: 'test@google.com',
              roles: ['ADMIN'],
            }),
          },
        },
        {
          provide: WorkspaceStateService,
          deps: [UserService],
          useFactory: (userService: UserService) => {
            const real = new WorkspaceStateService();
            real.syncUser(userService.getUserDetails());
            real.setWorkspaces([
              ...mockWorkspaces,
              {
                id: 10,
                name: 'My Workspace',
                ownerId: '7',
                scope: WorkspaceScope.PERSONAL,
                members: [],
                memberIds: ['7'],
              } as Workspace,
            ]);
            return {
              activeWorkspaceId$: activeWorkspaceIdSubject.asObservable(),
              getActiveWorkspaceId: () => activeWorkspaceIdSubject.value,
              setActiveWorkspaceId: (id: number | null) =>
                activeWorkspaceIdSubject.next(id),
              syncUser: real.syncUser.bind(real),
              setWorkspaces: real.setWorkspaces.bind(real),
              workspaces: real.workspaces,
              personalWorkspaceId: real.personalWorkspaceId,
              activeWorkspace: real.activeWorkspace,
              canEditActiveWorkspace: real.canEditActiveWorkspace,
              canEditWorkspace: real.canEditWorkspace.bind(real),
              canManageWorkspace: real.canManageWorkspace.bind(real),
              isPersonalItem: real.isPersonalItem.bind(real),
            };
          },
        },
        {
          provide: ActivatedRoute,
          useValue: {
            paramMap: paramMapSubject.asObservable(),
          },
        },
        {
          provide: Router,
          useValue: routerSpy,
        },
        {
          provide: TagsService,
          useValue: {
            getTags: () => of({data: []}),
            deleteTag: () => of(null),
            bulkAssign: () => of(null),
          },
        },
        {
          provide: ElementRef,
          useValue: {nativeElement: {querySelectorAll: () => []}},
        },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(MediaGalleryComponent);
    component = fixture.componentInstance;
    uploadService = TestBed.inject(MediaUploadService);
    folderService = TestBed.inject(
      FolderService,
    ) as jasmine.SpyObj<FolderService>;
    galleryService = TestBed.inject(GalleryService);
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should trigger MediaUploadService.uploadFiles when files are selected', () => {
    spyOn(uploadService, 'uploadFiles');

    const dummyFile = new File(['test'], 'demo.png', {type: 'image/png'});
    const mockEvent = {
      target: {
        files: [dummyFile],
        value: 'demo.png',
      },
    } as unknown as Event;

    component.onFilesSelected(mockEvent);
    expect(uploadService.uploadFiles).toHaveBeenCalledWith(
      1,
      [dummyFile],
      null,
    );
  });

  it('should pass currentFolderId to MediaUploadService.uploadFiles when inside a subfolder', () => {
    spyOn(uploadService, 'uploadFiles');
    component.currentFolderId = 42;

    const dummyFile = new File(['test'], 'subfolder-demo.png', {
      type: 'image/png',
    });
    const mockEvent = {
      target: {
        files: [dummyFile],
        value: 'subfolder-demo.png',
      },
    } as unknown as Event;

    component.onFilesSelected(mockEvent);
    expect(uploadService.uploadFiles).toHaveBeenCalledWith(1, [dummyFile], 42);
  });

  it('should trigger MediaUploadService.uploadFiles when files are selected from Google Drive', () => {
    const driveService = TestBed.inject(GoogleDriveService);
    const dummyFile = new File(['test'], 'drive-demo.png', {type: 'image/png'});
    spyOn(driveService, 'openPicker').and.returnValue(of([dummyFile]));
    spyOn(uploadService, 'uploadFiles');

    component.openGoogleDrivePicker();
    expect(driveService.openPicker).toHaveBeenCalled();
    expect(uploadService.uploadFiles).toHaveBeenCalledWith(
      1,
      [dummyFile],
      null,
    );
  });

  describe('ngOnInit filters restoration', () => {
    it('should restore filters from GalleryService on init', () => {
      const mockState = {
        query: 'test query',
        mimeType: 'image/*',
        model: 'test-model',
        itemType: 'media_item',
        tags: ['tag1', 'tag2'],
        onlyMyMedia: true,
        startDate: new Date('2026-01-01T00:00:00.000Z'),
        endDate: new Date('2026-01-02T00:00:00.000Z'),
      };

      const galleryService = TestBed.inject(GalleryService);
      (galleryService as unknown as {filtersState: unknown}).filtersState =
        mockState;

      component.ngOnInit();

      expect(component.queryFilter).toBe('test query');
      expect(component.mediaTypeFilter).toBe('image/*');
      expect(component.generationModelFilter).toBe('test-model');
      expect(component.assetTypeFilter).toBe('media_item');
      expect(component.tagsFilter).toEqual(['tag1', 'tag2']);
      expect(component.onlyMyMedia).toBeTrue();
      expect(component.startDateFilter).toEqual(
        new Date('2026-01-01T00:00:00.000Z'),
      );
      expect(component.endDateFilter).toEqual(
        new Date('2026-01-02T00:00:00.000Z'),
      );
    });

    it('should use default values when no filtersState is stored', () => {
      const galleryService = TestBed.inject(GalleryService);
      (galleryService as unknown as {filtersState: unknown}).filtersState =
        null;

      component.ngOnInit();

      expect(component.queryFilter).toBe('');
      expect(component.mediaTypeFilter).toBe('');
      expect(component.generationModelFilter).toBe('');
      expect(component.assetTypeFilter).toBe('');
      expect(component.tagsFilter).toEqual([]);
      expect(component.onlyMyMedia).toBeFalse();
      expect(component.startDateFilter).toBeNull();
      expect(component.endDateFilter).toBeNull();
    });
  });

  describe('Drag and Drop moving', () => {
    it('should move items to a target folder on onItemDroppedOnFolder', () => {
      const targetFolder = {
        id: 5,
        workspaceId: 1,
        userEmail: 'test@google.com',
        name: 'Target Folder',
        itemCount: 0,
        subfolderCount: 0,
      };

      const payload = {
        mediaItemIds: [101, 102],
        sourceAssetIds: [201],
        itemCount: 3,
      };

      component.images = [
        {
          id: 101,
          itemType: 'media_item',
          workspaceId: 1,
          createdAt: '',
          metadata: {},
        },
        {
          id: 102,
          itemType: 'media_item',
          workspaceId: 1,
          createdAt: '',
          metadata: {},
        },
        {
          id: 999,
          itemType: 'media_item',
          workspaceId: 1,
          createdAt: '',
          metadata: {},
        },
      ];

      component.onItemDroppedOnFolder(targetFolder, payload);

      expect(folderService.moveItems).toHaveBeenCalledWith(
        jasmine.objectContaining({
          workspaceId: 1,
          mediaItemIds: [101, 102],
          sourceAssetIds: [201],
          folderIds: [],
          destinationFolderId: 5,
        }),
      );
      expect(component.images.length).toBe(1);
      expect(component.images[0].id).toBe(999);
    });

    it('should move items to root on onBreadcrumbDrop with null folderId', () => {
      component.currentFolderId = 5;
      const payload = {
        mediaItemIds: [101],
        sourceAssetIds: [],
        itemCount: 1,
      };

      const mockEvent = {
        preventDefault: jasmine.createSpy('preventDefault'),
        dataTransfer: {
          getData: (type: string) =>
            type === 'application/json' ? JSON.stringify(payload) : '',
        },
      } as unknown as DragEvent;

      component.onBreadcrumbDrop(mockEvent, null);

      expect(folderService.moveItems).toHaveBeenCalledWith(
        jasmine.objectContaining({
          workspaceId: 1,
          mediaItemIds: [101],
          sourceAssetIds: [],
          folderIds: [],
          destinationFolderId: null,
        }),
      );
    });

    it('should update dragOverBreadcrumbId on onBreadcrumbDragOver', () => {
      const mockEvent = {
        preventDefault: jasmine.createSpy('preventDefault'),
        dataTransfer: {
          types: ['application/json'],
          dropEffect: '',
        },
      } as unknown as DragEvent;

      component.currentFolderId = 5;
      component.onBreadcrumbDragOver(mockEvent, null);
      expect(component.dragOverBreadcrumbId).toBe('root');

      component.onBreadcrumbDragOver(mockEvent, 2);
      expect(component.dragOverBreadcrumbId).toBe(2);
    });

    it('should call galleryService.bulkMove when moving items across workspaces', () => {
      spyOn(galleryService, 'bulkMove').and.returnValue(of({moved_count: 2}));
      spyOn(component, 'searchTerm');
      component.images = [
        {id: 1, itemType: 'media_item'} as any,
        {id: 2, itemType: 'source_asset'} as any,
        {id: 3, itemType: 'media_item'} as any,
      ];
      component.selectedItems.add('media_item:1');
      component.selectedItems.add('source_asset:2');

      (component as any).executeMoveToWorkspace(
        [1],
        [2],
        [],
        88,
        'Target Workspace',
      );

      expect(galleryService.bulkMove).toHaveBeenCalledWith(
        [
          {id: 1, type: 'media_item'},
          {id: 2, type: 'source_asset'},
        ],
        88,
        undefined,
      );
      expect(component.images.length).toBe(1);
      expect(component.images[0].id).toBe(3);
      expect(component.selectedItems.size).toBe(0);
    });

    it('should rollback images, folders, and selectedItems if bulkMove across workspaces fails', () => {
      spyOn(galleryService, 'bulkMove').and.returnValue(
        throwError(() => new Error('Move failed')),
      );
      component.images = [
        {id: 1, itemType: 'media_item'} as any,
        {id: 2, itemType: 'source_asset'} as any,
      ];
      component.folders = [{id: 10, name: 'Folder 1'} as any];
      component.selectedItems.add('media_item:1');
      component.selectedItems.add('source_asset:2');

      (component as any).executeMoveToWorkspace(
        [1],
        [2],
        [10],
        88,
        'Target Workspace',
      );

      expect(component.images.length).toBe(2);
      expect(component.folders.length).toBe(1);
      expect(component.selectedItems.size).toBe(2);
      expect(component.selectedItems.has('media_item:1')).toBeTrue();
      expect(component.selectedItems.has('source_asset:2')).toBeTrue();
      expect(component.isMoving).toBeFalse();
    });

    it('should call galleryService.bulkMove when moving folder across workspaces', () => {
      spyOn(galleryService, 'bulkMove').and.returnValue(of({moved_count: 1}));
      spyOn(component, 'loadFolders');
      component.folders = [
        {id: 10, name: 'Folder 1', workspace_id: 1, parent_id: null} as any,
        {id: 20, name: 'Folder 2', workspace_id: 1, parent_id: null} as any,
      ];

      (component as any).executeMoveToWorkspace(
        [],
        [],
        [10],
        88,
        'Target Workspace',
      );

      expect(galleryService.bulkMove).toHaveBeenCalledWith(
        [{id: 10, type: 'folder'}],
        88,
        undefined,
      );
      expect(component.folders.length).toBe(1);
      expect(component.folders[0].id).toBe(20);
      expect(component.loadFolders).toHaveBeenCalled();
    });

    it('should handle openMoveFolderDialog when destination workspace is chosen', () => {
      const mockDialogRef = {
        afterClosed: () =>
          of({destinationWorkspaceId: 88, destinationName: 'Target Workspace'}),
      };
      spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);
      const executeSpy = spyOn(
        component as any,
        'executeMoveToWorkspace',
      ).and.callThrough();
      spyOn(galleryService, 'bulkMove').and.returnValue(of({moved_count: 1}));

      const folder = {
        id: 10,
        name: 'Folder 1',
        workspace_id: 1,
        parent_id: null,
      } as any;
      component.openMoveFolderDialog(folder);

      expect(executeSpy).toHaveBeenCalledWith(
        [],
        [],
        [10],
        88,
        'Target Workspace',
      );
    });

    it('should handle openCopyFolderDialog when destination workspace is chosen', () => {
      const mockDialogRef = {
        afterClosed: () =>
          of({destinationWorkspaceId: 88, destinationName: 'Target Workspace'}),
      };
      spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);
      const executeSpy = spyOn(
        component as any,
        'executeCopyFolderToWorkspace',
      ).and.callThrough();
      spyOn(galleryService, 'bulkCopy').and.returnValue(of({copied_count: 1}));

      const folder = {
        id: 10,
        name: 'Folder 1',
        workspace_id: 1,
        parent_id: null,
      } as any;
      component.openCopyFolderDialog(folder);

      expect(executeSpy).toHaveBeenCalledWith(
        folder,
        88,
        null,
        'Target Workspace',
      );
      expect(galleryService.bulkCopy).toHaveBeenCalledWith(
        [{id: 10, type: 'folder'}],
        88,
        null,
      );
    });

    it('should handle openCopyFolderDialog when destination folder is chosen', () => {
      const mockDialogRef = {
        afterClosed: () =>
          of({destinationFolderId: 25, destinationName: 'Subfolder'}),
      };
      spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);
      const executeSpy = spyOn(
        component as any,
        'executeCopy',
      ).and.callThrough();

      const folder = {
        id: 10,
        name: 'Folder 1',
        workspace_id: 1,
        parent_id: null,
      } as any;
      component.openCopyFolderDialog(folder);

      expect(executeSpy).toHaveBeenCalledWith([], [], [10], 25, 'Subfolder');
      expect(folderService.copyItems).toHaveBeenCalledWith({
        workspaceId: 1,
        mediaItemIds: [],
        sourceAssetIds: [],
        folderIds: [10],
        destinationFolderId: 25,
        conflictStrategy: undefined,
      });
    });

    it('should handle copySelected when destination folder is chosen', () => {
      component.selectedItems.add('media_item:101');
      component.selectedItems.add('source_asset:202');
      const mockDialogRef = {
        afterClosed: () =>
          of({destinationFolderId: 5, destinationName: 'Destination'}),
      };
      spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);
      const executeSpy = spyOn(
        component as any,
        'executeCopy',
      ).and.callThrough();

      component.copySelected();

      expect(executeSpy).toHaveBeenCalledWith(
        [101],
        [202],
        [],
        5,
        'Destination',
      );
      expect(folderService.copyItems).toHaveBeenCalledWith({
        workspaceId: 1,
        mediaItemIds: [101],
        sourceAssetIds: [202],
        folderIds: [],
        destinationFolderId: 5,
        conflictStrategy: undefined,
      });
    });

    it('should handle copySelected when destination workspace is chosen', () => {
      component.selectedItems.add('media_item:101');
      const mockDialogRef = {
        afterClosed: () =>
          of({destinationWorkspaceId: 99, destinationName: 'Other Workspace'}),
      };
      spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);
      spyOn(galleryService, 'bulkCopy').and.returnValue(of({copied_count: 1}));

      component.copySelected();

      expect(galleryService.bulkCopy).toHaveBeenCalledWith(
        [{id: 101, type: 'media_item'}],
        99,
        null,
      );
    });

    it('should open conflict dialog and retry copy with merge when 409 occurs during copyItems', () => {
      const conflictErr = {
        status: 409,
        error: {
          detail: {
            code: 'FOLDER_COLLISION',
            conflicts: [{folder_id: 10, folder_name: 'Folder A'}],
          },
        },
      };

      folderService.copyItems.and.returnValues(
        throwError(() => conflictErr),
        of({
          total_copied: 1,
          media_items_copied: 0,
          source_assets_copied: 0,
          folders_copied: 1,
        }),
      );

      const mockDialogRef = {
        afterClosed: () => of('merge'),
      };
      spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);

      (component as any).executeCopy([], [], [10], 5, 'Destination');

      expect(component.dialog.open).toHaveBeenCalledWith(
        FolderConflictDialogComponent,
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            folderNames: ['Folder A'],
            destinationName: 'Destination',
            isMove: false,
          }),
        }),
      );
      expect(folderService.copyItems).toHaveBeenCalledTimes(2);
      expect(folderService.copyItems).toHaveBeenCalledWith({
        workspaceId: 1,
        mediaItemIds: [],
        sourceAssetIds: [],
        folderIds: [10],
        destinationFolderId: 5,
        conflictStrategy: 'merge',
      });
    });

    describe('Folder Conflict Handling', () => {
      it('should open conflict dialog and retry move with keep_both when 409 FOLDER_COLLISION occurs', () => {
        const conflictErr = {
          status: 409,
          error: {
            detail: {
              code: 'FOLDER_COLLISION',
              conflicts: [{folder_id: 10, folder_name: 'Campaigns'}],
            },
          },
        };

        folderService.moveItems.and.returnValues(
          throwError(() => conflictErr),
          of({total_moved: 1}),
        );

        const mockDialogRef = {
          afterClosed: () => of('keep_both'),
        };
        spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);

        component.folders = [{id: 10, name: 'Campaigns'} as any];
        (component as any).executeMove([], [], [10], 5, 'Destination');

        expect(component.dialog.open).toHaveBeenCalledWith(
          FolderConflictDialogComponent,
          jasmine.objectContaining({
            data: jasmine.objectContaining({
              folderNames: ['Campaigns'],
              destinationName: 'Destination',
              isMove: true,
            }),
          }),
        );
        expect(folderService.moveItems).toHaveBeenCalledTimes(2);
        expect(folderService.moveItems).toHaveBeenCalledWith(
          jasmine.objectContaining({
            folderIds: [10],
            destinationFolderId: 5,
            conflictStrategy: 'keep_both',
          }),
        );
      });

      it('should open conflict dialog and retry move with merge when 409 FOLDER_COLLISION occurs', () => {
        const conflictErr = {
          status: 409,
          error: {
            detail: {
              code: 'FOLDER_COLLISION',
              conflicts: [{folder_id: 10, folder_name: 'Campaigns'}],
            },
          },
        };

        folderService.moveItems.and.returnValues(
          throwError(() => conflictErr),
          of({total_moved: 1}),
        );

        const mockDialogRef = {
          afterClosed: () => of('merge'),
        };
        spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);

        (component as any).executeMove([], [], [10], 5, 'Destination');

        expect(folderService.moveItems).toHaveBeenCalledTimes(2);
        expect(folderService.moveItems).toHaveBeenCalledWith(
          jasmine.objectContaining({
            folderIds: [10],
            destinationFolderId: 5,
            conflictStrategy: 'merge',
          }),
        );
      });

      it('should restore items and not retry when user cancels conflict dialog with stop', () => {
        const conflictErr = {
          status: 409,
          error: {
            detail: {
              code: 'FOLDER_COLLISION',
              conflicts: [{folder_id: 10, folder_name: 'Campaigns'}],
            },
          },
        };

        folderService.moveItems.and.returnValue(throwError(() => conflictErr));

        const mockDialogRef = {
          afterClosed: () => of('stop'),
        };
        spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);

        component.folders = [{id: 10, name: 'Campaigns'} as any];
        (component as any).executeMove([], [], [10], 5, 'Destination');

        expect(folderService.moveItems).toHaveBeenCalledTimes(1);
        expect(component.folders.length).toBe(1);
      });

      it('should rollback images, folders, and selectedItems if moveItems fails', () => {
        folderService.moveItems.and.returnValue(
          throwError(() => new Error('Move failed')),
        );
        component.images = [
          {id: 1, itemType: 'media_item'} as any,
          {id: 2, itemType: 'source_asset'} as any,
        ];
        component.folders = [{id: 10, name: 'Folder 1'} as any];
        component.selectedItems.add('media_item:1');
        component.selectedItems.add('source_asset:2');

        (component as any).executeMove([1], [2], [10], 5, 'Destination');

        expect(component.images.length).toBe(2);
        expect(component.folders.length).toBe(1);
        expect(component.selectedItems.size).toBe(2);
        expect(component.selectedItems.has('media_item:1')).toBeTrue();
        expect(component.selectedItems.has('source_asset:2')).toBeTrue();
        expect(component.isMoving).toBeFalse();
      });

      it('should open conflict dialog and retry bulkMove with merge on 409 FOLDER_COLLISION', () => {
        const conflictErr = {
          status: 409,
          error: {
            detail: {
              code: 'FOLDER_COLLISION',
              conflicts: [{folder_id: 10, folder_name: 'Campaigns'}],
            },
          },
        };

        spyOn(galleryService, 'bulkMove').and.returnValues(
          throwError(() => conflictErr),
          of({moved_count: 1}),
        );

        const mockDialogRef = {
          afterClosed: () => of('merge'),
        };
        spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);

        (component as any).executeMoveToWorkspace(
          [],
          [],
          [10],
          88,
          'Workspace',
        );

        expect(component.dialog.open).toHaveBeenCalledWith(
          FolderConflictDialogComponent,
          jasmine.objectContaining({
            data: jasmine.objectContaining({
              folderNames: ['Campaigns'],
              destinationName: 'Workspace',
              isMove: true,
            }),
          }),
        );
        expect(galleryService.bulkMove).toHaveBeenCalledTimes(2);
        expect(galleryService.bulkMove).toHaveBeenCalledWith(
          [{id: 10, type: 'folder'}],
          88,
          'merge',
        );
      });

      it('should open conflict dialog and retry bulkCopy with merge on 409 FOLDER_COLLISION', () => {
        const conflictErr = {
          status: 409,
          error: {
            detail: {
              code: 'FOLDER_COLLISION',
              conflicts: [{folder_id: 10, folder_name: 'Campaigns'}],
            },
          },
        };

        spyOn(galleryService, 'bulkCopy').and.returnValues(
          throwError(() => conflictErr),
          of({copied_count: 1}),
        );

        const mockDialogRef = {
          afterClosed: () => of('merge'),
        };
        spyOn(component.dialog, 'open').and.returnValue(mockDialogRef as any);

        const folder = {id: 10, name: 'Campaigns'} as any;
        (component as any).executeCopyFolderToWorkspace(folder, 88);

        expect(component.dialog.open).toHaveBeenCalledWith(
          FolderConflictDialogComponent,
          jasmine.objectContaining({
            data: jasmine.objectContaining({
              folderNames: ['Campaigns'],
              destinationName: 'target workspace',
              isMove: false,
            }),
          }),
        );
        expect(galleryService.bulkCopy).toHaveBeenCalledTimes(2);
        expect(galleryService.bulkCopy).toHaveBeenCalledWith(
          [{id: 10, type: 'folder'}],
          88,
          'merge',
        );
      });
    });
  });

  describe('Route-driven Folder Navigation', () => {
    it('should initialize at root when no folderId param is present', () => {
      expect(component.currentFolderId).toBeNull();
      expect(folderService.getFolders).toHaveBeenCalledWith(1, null);
    });

    it('should update currentFolderId and load folders/breadcrumbs when folderId route param changes', () => {
      spyOn(component, 'loadFolders').and.callThrough();
      spyOn(component, 'loadBreadcrumbs').and.callThrough();
      spyOn(component, 'searchTerm').and.callThrough();

      paramMapSubject.next(convertToParamMap({folderId: '42'}));

      expect(component.currentFolderId).toBe(42);
      expect(component.loadFolders).toHaveBeenCalled();
      expect(component.loadBreadcrumbs).toHaveBeenCalled();
      expect(folderService.getBreadcrumbs).toHaveBeenCalledWith(42, 1);
      expect(component.searchTerm).toHaveBeenCalled();
    });

    it('should default currentFolderId to null and redirect to /gallery when folderId is non-numeric', () => {
      routerSpy.navigate.calls.reset();
      spyOn(component, 'loadFolders').and.callThrough();
      spyOn(component, 'loadBreadcrumbs').and.callThrough();

      paramMapSubject.next(convertToParamMap({folderId: 'abc'}));

      expect(component.currentFolderId).toBeNull();
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
      expect(component.loadFolders).not.toHaveBeenCalled();
      expect(component.loadBreadcrumbs).not.toHaveBeenCalled();
    });

    it('should default currentFolderId to null and redirect to /gallery when folderId is not a positive integer', () => {
      routerSpy.navigate.calls.reset();

      paramMapSubject.next(convertToParamMap({folderId: '-5'}));
      expect(component.currentFolderId).toBeNull();
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);

      routerSpy.navigate.calls.reset();
      paramMapSubject.next(convertToParamMap({folderId: '0'}));
      expect(component.currentFolderId).toBeNull();
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);

      routerSpy.navigate.calls.reset();
      paramMapSubject.next(convertToParamMap({folderId: '1.5'}));
      expect(component.currentFolderId).toBeNull();
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should navigate via router when navigateToFolder is called in standalone mode', () => {
      component.isSelectorMode = false;
      component.isSelectionMode = false;

      const folder = {id: 15, name: 'Subfolder', workspaceId: 1} as any;
      component.navigateToFolder(folder);

      expect(routerSpy.navigate).toHaveBeenCalledWith(['/folders', 15]);
    });

    it('should update in-place without router when navigateToFolder is called in selector mode', () => {
      component.isSelectorMode = true;
      spyOn(component, 'loadFolders');
      spyOn(component, 'loadBreadcrumbs');
      spyOn(component, 'searchTerm');

      const folder = {id: 15, name: 'Subfolder', workspaceId: 1} as any;
      component.navigateToFolder(folder);

      expect(routerSpy.navigate).not.toHaveBeenCalled();
      expect(component.currentFolderId).toBe(15);
      expect(component.loadFolders).toHaveBeenCalled();
      expect(component.loadBreadcrumbs).toHaveBeenCalled();
      expect(component.searchTerm).toHaveBeenCalled();
    });

    it('should navigate to root /gallery when navigateToBreadcrumb is called with null', () => {
      component.isSelectorMode = false;
      component.isSelectionMode = false;

      component.navigateToBreadcrumb(null);

      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should navigate to /folders/:id when navigateToBreadcrumb is called with a breadcrumb', () => {
      component.isSelectorMode = false;
      component.isSelectionMode = false;

      const crumb = {id: 7, name: 'Crumb Folder'};
      component.navigateToBreadcrumb(crumb);

      expect(routerSpy.navigate).toHaveBeenCalledWith(['/folders', 7]);
    });

    it('should update in-place without router when navigateToBreadcrumb is called in selector mode', () => {
      component.isSelectorMode = true;
      spyOn(component, 'loadFolders');
      spyOn(component, 'loadBreadcrumbs');
      spyOn(component, 'searchTerm');

      const crumb = {id: 7, name: 'Crumb Folder'};
      component.navigateToBreadcrumb(crumb);

      expect(routerSpy.navigate).not.toHaveBeenCalled();
      expect(component.currentFolderId).toBe(7);
      expect(component.loadFolders).toHaveBeenCalled();
      expect(component.loadBreadcrumbs).toHaveBeenCalled();
      expect(component.searchTerm).toHaveBeenCalled();
    });

    it('should redirect to /gallery and show snackbar when breadcrumbs fail to load in standalone mode', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      folderService.getBreadcrumbs.and.returnValue(
        throwError(() => ({
          error: {detail: 'Folder with ID 999 not found in this workspace.'},
        })),
      );

      component.currentFolderId = 999;
      component.loadBreadcrumbs();

      expect(folderService.getBreadcrumbs).toHaveBeenCalledWith(999, 1);
      expect(snackBar.open).toHaveBeenCalledWith(
        'Folder with ID 999 not found in this workspace.',
        'Close',
        {duration: 3000},
      );
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should show fallback snackbar message when breadcrumb error has no detail', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      folderService.getBreadcrumbs.and.returnValue(
        throwError(() => new Error('Network error')),
      );

      component.currentFolderId = 999;
      component.loadBreadcrumbs();

      expect(snackBar.open).toHaveBeenCalledWith(
        'Folder not found in this workspace.',
        'Close',
        {duration: 3000},
      );
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should navigate to /gallery on workspace change if inside a folder in standalone mode', () => {
      component.isSelectorMode = false;
      component.isSelectionMode = false;
      component.currentFolderId = 5;

      activeWorkspaceIdSubject.next(2);

      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should reset currentFolderId and reload without navigating on workspace change if inside a folder in selector mode', () => {
      component.isSelectorMode = true;
      component.isSelectionMode = false;
      component.currentFolderId = 5;
      const reloadSpy = spyOn<any>(component, 'reload');

      activeWorkspaceIdSubject.next(2);

      expect(component.currentFolderId).toBeNull();
      expect(routerSpy.navigate).not.toHaveBeenCalled();
      expect(reloadSpy).toHaveBeenCalled();
    });

    it('should reload folders and tags on initialization when in selector mode', () => {
      const selFixture = TestBed.createComponent(MediaGalleryComponent);
      const selComp = selFixture.componentInstance;
      selComp.isSelectorMode = true;
      selComp.isSelectionMode = true;
      const reloadSpy = spyOn<any>(selComp, 'reload').and.callThrough();

      selFixture.detectChanges();

      expect(reloadSpy).toHaveBeenCalled();
    });

    it('should automatically switch workspace and show toast when folder belongs to another accessible workspace', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      component.isSelectorMode = false;
      component.isSelectionMode = false;
      component.currentFolderId = 5;

      folderService.getBreadcrumbs.and.callFake(
        (folderId: number, wsId?: number) => {
          if (wsId === 2) {
            return of([{id: 5, name: 'Folder 5', parentId: null}]);
          }
          return throwError(() => ({
            status: 404,
            error: {detail: 'Folder with ID 5 not found in this workspace.'},
          }));
        },
      );
      folderService.getFolderById.and.returnValue(
        of({
          id: 5,
          workspaceId: 2,
          name: 'Folder 5',
          userEmail: 'user@example.com',
          itemCount: 0,
          subfolderCount: 0,
        }),
      );

      component.loadBreadcrumbs();

      expect(folderService.getFolderById).toHaveBeenCalledWith(5);
      expect(snackBar.open).toHaveBeenCalledWith(
        "Switched to folder's workspace.",
        'Close',
        {duration: 3000},
      );
      expect(activeWorkspaceIdSubject.value).toBe(2);
      expect(routerSpy.navigate).not.toHaveBeenCalledWith(['/gallery']);
    });

    it('should redirect to /gallery and show error snackbar when user lacks permission to access folder workspace (403)', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      component.isSelectorMode = false;
      component.isSelectionMode = false;
      component.currentFolderId = 5;

      folderService.getBreadcrumbs.and.returnValue(
        throwError(() => ({status: 404})),
      );
      folderService.getFolderById.and.returnValue(
        throwError(() => ({
          status: 403,
          error: {
            detail: 'You do not have permission to access this workspace.',
          },
        })),
      );

      component.loadBreadcrumbs();

      expect(folderService.getFolderById).toHaveBeenCalledWith(5);
      expect(snackBar.open).toHaveBeenCalledWith(
        'You do not have permission to access this workspace.',
        'Close',
        {duration: 3000},
      );
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should redirect to /gallery and show error snackbar when folder does not exist at all (404 from getFolderById)', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      component.isSelectorMode = false;
      component.isSelectionMode = false;
      component.currentFolderId = 999;

      folderService.getBreadcrumbs.and.returnValue(
        throwError(() => ({status: 404})),
      );
      folderService.getFolderById.and.returnValue(
        throwError(() => ({
          status: 404,
          error: {detail: 'Folder with ID 999 not found.'},
        })),
      );

      component.loadBreadcrumbs();

      expect(folderService.getFolderById).toHaveBeenCalledWith(999);
      expect(snackBar.open).toHaveBeenCalledWith(
        'Folder with ID 999 not found.',
        'Close',
        {duration: 3000},
      );
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should redirect to /gallery when folder workspace matches current workspace but still returned 404', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      component.isSelectorMode = false;
      component.isSelectionMode = false;
      component.currentFolderId = 5;

      folderService.getBreadcrumbs.and.returnValue(
        throwError(() => ({status: 404})),
      );
      folderService.getFolderById.and.returnValue(
        of({
          id: 5,
          workspaceId: 1,
          name: 'Folder 5',
          userEmail: 'user@example.com',
          itemCount: 0,
          subfolderCount: 0,
        }),
      );

      component.loadBreadcrumbs();

      expect(folderService.getFolderById).toHaveBeenCalledWith(5);
      expect(snackBar.open).toHaveBeenCalledWith(
        'Folder not found in this workspace.',
        'Close',
        {duration: 3000},
      );
      expect(routerSpy.navigate).toHaveBeenCalledWith(['/gallery']);
    });

    it('should not navigate to /gallery on initial load when currentFolderId is set from route', () => {
      routerSpy.navigate.calls.reset();
      paramMapSubject.next(convertToParamMap({folderId: '42'}));

      expect(component.currentFolderId).toBe(42);
      expect(routerSpy.navigate).not.toHaveBeenCalledWith(['/gallery']);
    });
  });

  describe('canManageFolder', () => {
    const folderOwnedBy = (userId: number, workspaceId = 1): Folder =>
      ({
        id: 100,
        workspaceId,
        userId,
        userEmail: 'owner@example.com',
        name: 'F',
      }) as Folder;

    beforeEach(() => {
      // beforeEach above already ran ngOnInit → workspaces loaded from stub.
      component.isAdmin = false;
      component.userId = 5;
    });

    it('allows admins on any folder', () => {
      component.isAdmin = true;
      expect(component.canManageFolder(folderOwnedBy(99))).toBeTrue();
    });

    it('allows the creator of the folder', () => {
      expect(component.canManageFolder(folderOwnedBy(5))).toBeTrue();
    });

    it('denies other users on a public workspace', () => {
      expect(component.canManageFolder(folderOwnedBy(99, 1))).toBeFalse();
    });

    it('allows the owner of a private workspace on any folder in it', () => {
      component.userId = 7;
      expect(component.canManageFolder(folderOwnedBy(99, 2))).toBeTrue();
    });

    it('denies a non-owner member on a private workspace', () => {
      expect(component.canManageFolder(folderOwnedBy(99, 2))).toBeFalse();
    });

    it('denies the public workspace owner on folders they did not create', () => {
      component.userId = 1; // owner of public workspace 1
      expect(component.canManageFolder(folderOwnedBy(99, 1))).toBeFalse();
    });

    it('grants folder management parity to PRIVATE ADMIN members on folders created by others', () => {
      expect(component.canManageFolder(folderOwnedBy(99, 3))).toBeTrue();
    });

    it('denies folder management and edit controls for PRIVATE VIEWER members', () => {
      expect(component.canManageFolder(folderOwnedBy(5, 4))).toBeFalse();

      activeWorkspaceIdSubject.next(4);
      component.showAdvancedFilters = true;
      component.selectedItems.add('media_item:1');
      fixture.detectChanges();

      expect(component.canEditActiveWorkspace).toBeFalse();
      const host: HTMLElement = fixture.nativeElement;
      expect(host.querySelector('#gallery-bulk-move-btn')).toBeNull();
      expect(host.querySelector('#gallery-bulk-tag-btn')).toBeNull();
      expect(host.querySelector('#gallery-bulk-delete-btn')).toBeNull();
      expect(host.querySelector('#gallery-manage-tags-btn')).toBeNull();
    });

    it('denies when the current user id is unknown', () => {
      component.userId = undefined;
      expect(component.canManageFolder(folderOwnedBy(5))).toBeFalse();
    });

    it('surfaces the backend detail when deleting a folder is forbidden', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      const dialogRef = {afterClosed: () => of(true)};
      spyOn(component.dialog, 'open').and.returnValue(dialogRef as any);
      folderService.deleteFolder.and.returnValue(
        throwError(() => ({
          status: 403,
          error: {detail: 'This folder contains items owned by other users.'},
        })),
      );

      component.openDeleteFolderDialog(folderOwnedBy(5));

      expect(snackBar.open).toHaveBeenCalledWith(
        'This folder contains items owned by other users.',
        'Close',
        jasmine.objectContaining({duration: 4000}),
      );
    });
  });

  describe('Selector folder location', () => {
    const SUMMER_CRUMBS: FolderBreadcrumb[] = [
      {id: 1, name: 'Marketing', parentId: null},
      {id: 2, name: 'Summer', parentId: 1},
    ];

    function createSelectorGallery(
      initialFolderId: number | null,
    ): MediaGalleryComponent {
      const selFixture = TestBed.createComponent(MediaGalleryComponent);
      const selComp = selFixture.componentInstance;
      selComp.isSelectorMode = true;
      selComp.isSelectionMode = true;
      selComp.initialFolderId = initialFolderId;
      return selComp;
    }

    it('opens the initial folder in selector mode', () => {
      folderService.getBreadcrumbs.and.returnValue(of(SUMMER_CRUMBS));
      const selComp = createSelectorGallery(2);
      const emitted: GalleryFolderLocation[] = [];
      selComp.currentFolderChange.subscribe(location => emitted.push(location));

      selComp.ngOnInit();

      expect(selComp.currentFolderId).toBe(2);
      expect(folderService.getFolders).toHaveBeenCalledWith(1, 2);
      expect(emitted[emitted.length - 1]).toEqual({
        folderId: 2,
        breadcrumbs: SUMMER_CRUMBS,
      });
    });

    it('ignores an invalid initial folder id', () => {
      const selComp = createSelectorGallery(-4);
      selComp.ngOnInit();
      expect(selComp.currentFolderId).toBeNull();
    });

    it('ignores the initial folder id outside selector mode', () => {
      const standalone = TestBed.createComponent(MediaGalleryComponent);
      const standaloneComp = standalone.componentInstance;
      standaloneComp.initialFolderId = 2;
      standaloneComp.ngOnInit();
      expect(standaloneComp.currentFolderId).toBeNull();
    });

    it('emits the root location when no folder is open', () => {
      const selComp = createSelectorGallery(null);
      const emitSpy = spyOn(selComp.currentFolderChange, 'emit');
      selComp.ngOnInit();
      expect(emitSpy).toHaveBeenCalledWith({folderId: null, breadcrumbs: []});
    });

    it('emits the location after navigating to a folder and a breadcrumb', () => {
      const selComp = createSelectorGallery(null);
      selComp.ngOnInit();
      const emitSpy = spyOn(selComp.currentFolderChange, 'emit');

      folderService.getBreadcrumbs.and.returnValue(of(SUMMER_CRUMBS));
      selComp.navigateToFolder({id: 2, name: 'Summer'} as Folder);
      expect(emitSpy).toHaveBeenCalledWith({
        folderId: 2,
        breadcrumbs: SUMMER_CRUMBS,
      });

      selComp.navigateToBreadcrumb(null);
      expect(emitSpy).toHaveBeenCalledWith({folderId: null, breadcrumbs: []});
    });

    it('ignores breadcrumb responses for a folder that is no longer open', () => {
      const selComp = createSelectorGallery(null);
      selComp.ngOnInit();
      const pending = new Subject<FolderBreadcrumb[]>();
      folderService.getBreadcrumbs.and.returnValue(pending.asObservable());
      const emitSpy = spyOn(selComp.currentFolderChange, 'emit');

      selComp.navigateToFolder({id: 2, name: 'Summer'} as Folder);
      folderService.getBreadcrumbs.and.returnValue(
        of([{id: 4, name: 'Archive', parentId: null}]),
      );
      selComp.navigateToFolder({id: 4, name: 'Archive'} as Folder);
      pending.next(SUMMER_CRUMBS);

      expect(selComp.currentFolderId).toBe(4);
      expect(selComp.breadcrumbs).toEqual([
        {id: 4, name: 'Archive', parentId: null},
      ]);
      expect(emitSpy).not.toHaveBeenCalledWith({
        folderId: 2,
        breadcrumbs: SUMMER_CRUMBS,
      });
    });

    it('ignores breadcrumb errors for a folder that is no longer open', () => {
      spyOn(console, 'error');
      const selComp = createSelectorGallery(null);
      selComp.ngOnInit();
      const pending = new Subject<FolderBreadcrumb[]>();
      folderService.getBreadcrumbs.and.returnValue(pending.asObservable());

      selComp.navigateToFolder({id: 2, name: 'Summer'} as Folder);
      folderService.getBreadcrumbs.and.returnValue(of([]));
      selComp.navigateToFolder({id: 4, name: 'Archive'} as Folder);
      pending.error({status: 404});

      expect(selComp.currentFolderId).toBe(4);
    });

    it('falls back to the root when the initial folder cannot be loaded', () => {
      spyOn(console, 'error');
      folderService.getBreadcrumbs.and.returnValue(
        throwError(() => ({status: 404})),
      );
      const selComp = createSelectorGallery(77);
      const emitSpy = spyOn(selComp.currentFolderChange, 'emit');

      selComp.ngOnInit();

      expect(selComp.currentFolderId).toBeNull();
      expect(emitSpy).toHaveBeenCalledWith({folderId: null, breadcrumbs: []});
      expect(routerSpy.navigate).not.toHaveBeenCalled();
    });
  });

  describe('Startup search deduplication', () => {
    it('triggers searchTerm only once during ngOnInit and ignores unchanged itemType', () => {
      const freshFixture = TestBed.createComponent(MediaGalleryComponent);
      const freshComp = freshFixture.componentInstance;
      const searchSpy = spyOn(freshComp, 'searchTerm').and.callThrough();

      freshComp.ngOnInit();
      expect(searchSpy).toHaveBeenCalledTimes(1);

      freshComp.itemType = '';
      expect(searchSpy).toHaveBeenCalledTimes(1);

      freshComp.itemType = 'media_item';
      expect(searchSpy).toHaveBeenCalledTimes(2);
    });

    it('keeps isLoading true and defers searchTerm while activeWorkspaceId is null', () => {
      activeWorkspaceIdSubject.next(null);
      const loadingSubject = new BehaviorSubject<boolean>(false);
      (
        galleryService as unknown as {isLoading$: BehaviorSubject<boolean>}
      ).isLoading$ = loadingSubject;

      const freshFixture = TestBed.createComponent(MediaGalleryComponent);
      const freshComp = freshFixture.componentInstance;
      const searchSpy = spyOn(freshComp, 'searchTerm').and.callThrough();
      const setFiltersSpy = spyOn(galleryService, 'setFilters');

      freshComp.ngOnInit();
      expect(freshComp.isLoading).toBeTrue();
      expect(searchSpy).not.toHaveBeenCalled();
      expect(setFiltersSpy).not.toHaveBeenCalled();

      activeWorkspaceIdSubject.next(1);
      expect(searchSpy).toHaveBeenCalledTimes(1);
      expect(setFiltersSpy).toHaveBeenCalledTimes(1);

      loadingSubject.next(true);
      expect(freshComp.isLoading).toBeTrue();
      loadingSubject.next(false);
      expect(freshComp.isLoading).toBeFalse();
    });

    it('clears isLoading when getWorkspaces fails or returns empty while activeWorkspaceId is null', () => {
      spyOn(console, 'error');
      activeWorkspaceIdSubject.next(null);
      const workspaceService = TestBed.inject(WorkspaceService);

      spyOn(workspaceService, 'getWorkspaces').and.returnValue(
        throwError(() => new Error('Workspaces failed')),
      );
      const errFixture = TestBed.createComponent(MediaGalleryComponent);
      const errComp = errFixture.componentInstance;
      errComp.ngOnInit();
      expect(errComp.isLoading).toBeFalse();

      (workspaceService.getWorkspaces as jasmine.Spy).and.returnValue(of([]));
      const emptyFixture = TestBed.createComponent(MediaGalleryComponent);
      const emptyComp = emptyFixture.componentInstance;
      emptyComp.ngOnInit();
      expect(emptyComp.isLoading).toBeFalse();
    });

    it('clears images and groups synchronously when searchTerm runs', () => {
      const sampleItem = {
        id: 1,
        itemType: 'media_item' as const,
        workspaceId: 1,
        createdAt: new Date().toISOString(),
        metadata: {},
      };
      component.images = [sampleItem];
      component.groups = [{title: 'Today', items: [sampleItem]}];

      component.searchTerm();
      expect(component.images).toEqual([]);
      expect(component.groups).toEqual([]);
    });

    it('fails closed when active workspace is unknown and blocks VIEWER drag-moves and tag deletion', () => {
      activeWorkspaceIdSubject.next(999);
      expect(component.canEditActiveWorkspace).toBeFalse();

      activeWorkspaceIdSubject.next(4);
      component.isAdmin = false;
      component.availableTags = [
        {id: 77, name: 'draft', color: '#ccc', workspaceId: 4, userId: 7},
      ];
      const tagsService = TestBed.inject(TagsService);
      const deleteSpy = spyOn(tagsService, 'deleteTag').and.callThrough();

      const dropEvent = {
        preventDefault: jasmine.createSpy('preventDefault'),
        dataTransfer: {
          types: ['application/json'],
          getData: () =>
            JSON.stringify({
              mediaItemIds: [11],
              sourceAssetIds: [],
              itemCount: 1,
            }),
        },
      } as unknown as DragEvent;
      component.onBreadcrumbDragOver(dropEvent, 5);
      expect(dropEvent.preventDefault).not.toHaveBeenCalled();

      component.onBreadcrumbDrop(dropEvent, 5);
      component.onItemDroppedOnFolder(
        {id: 5, name: 'F', workspaceId: 4} as Folder,
        {mediaItemIds: [11], sourceAssetIds: [], itemCount: 1},
      );
      expect(folderService.moveItems).not.toHaveBeenCalled();

      component.onTagDelete({label: 'draft', value: 'draft'});
      expect(deleteSpy).not.toHaveBeenCalled();
    });

    it('gates Manage Tags button on canEditActiveWorkspace and per-tag deletable on creator or manager', () => {
      component.isAdmin = false;
      component.userId = 7;
      component.showAdvancedFilters = true;
      activeWorkspaceIdSubject.next(5);
      component.availableTags = [
        {id: 1, name: 'mine', color: '#aaa', workspaceId: 5, userId: 7},
        {id: 2, name: 'theirs', color: '#bbb', workspaceId: 5, userId: 99},
      ];
      fixture.detectChanges();

      const host: HTMLElement = fixture.nativeElement;
      expect(host.querySelector('#gallery-manage-tags-btn')).not.toBeNull();
      component.isSelectorMode = true;
      fixture.detectChanges();
      expect(host.querySelector('#gallery-manage-tags-btn')).toBeNull();
      component.isSelectorMode = false;
      fixture.detectChanges();
      expect(
        component.displayedTagOptions.map(o => [o.value, o.deletable]),
      ).toEqual([
        ['', false],
        ['mine', true],
        ['theirs', false],
      ]);

      activeWorkspaceIdSubject.next(3);
      component.availableTags = [
        {id: 1, name: 'mine', color: '#aaa', workspaceId: 3, userId: 7},
        {id: 2, name: 'theirs', color: '#bbb', workspaceId: 3, userId: 99},
      ];
      fixture.detectChanges();
      expect(
        component.displayedTagOptions.map(o => [o.value, o.deletable]),
      ).toEqual([
        ['', false],
        ['mine', true],
        ['theirs', true],
      ]);
    });

    it('shows error snackbar when deleting a tag fails', () => {
      component.isAdmin = false;
      component.userId = 7;
      activeWorkspaceIdSubject.next(5);
      component.availableTags = [
        {id: 1, name: 'mine', color: '#aaa', workspaceId: 5, userId: 7},
      ];
      const dialogRef = {afterClosed: () => of(true)};
      spyOn(component.dialog, 'open').and.returnValue(dialogRef as any);
      const tagsService = TestBed.inject(TagsService);
      spyOn(tagsService, 'deleteTag').and.returnValue(
        throwError(() => ({
          status: 403,
          error: {detail: 'Only tag creator or workspace manager can delete.'},
        })),
      );
      const snackBar = TestBed.inject(MatSnackBar);

      component.onTagDelete({label: 'mine', value: 'mine'});

      expect(snackBar.open).toHaveBeenCalledWith(
        'Only tag creator or workspace manager can delete.',
        'Close',
        jasmine.objectContaining({duration: 4000}),
      );
    });

    it('uses searchGalleryPage and loadMore pagination when workspaceIdOverride is set without mutating shared filters', () => {
      const setFiltersSpy = spyOn(galleryService, 'setFilters');
      const overrideSpy = (
        galleryService as unknown as {searchGalleryPage: jasmine.Spy}
      ).searchGalleryPage;
      const item1 = {
        id: 701,
        itemType: 'media_item' as const,
        workspaceId: 99,
        createdAt: new Date().toISOString(),
        metadata: {},
      };
      const item2 = {
        id: 702,
        itemType: 'media_item' as const,
        workspaceId: 99,
        createdAt: new Date().toISOString(),
        metadata: {},
      };

      overrideSpy.and.returnValues(
        of({
          count: 2,
          page: 1,
          pageSize: 1,
          totalPages: 2,
          data: [item1],
        }),
        of({
          count: 2,
          page: 2,
          pageSize: 1,
          totalPages: 2,
          data: [item2],
        }),
      );

      const freshFixture = TestBed.createComponent(MediaGalleryComponent);
      const overrideComp = freshFixture.componentInstance;
      overrideComp.isSelectorMode = true;
      overrideComp.workspaceIdOverride = 99;
      overrideComp.ngOnInit();

      expect(setFiltersSpy).not.toHaveBeenCalled();
      expect(overrideSpy).toHaveBeenCalledTimes(1);
      expect(overrideSpy.calls.argsFor(0)[0].offset).toBe(0);
      expect(overrideSpy.calls.argsFor(0)[1]).toBe(99);
      expect(overrideComp.images.map(i => i.id)).toEqual([701]);
      expect(overrideComp.allImagesLoaded).toBeFalse();

      overrideComp.loadMore();
      expect(overrideSpy).toHaveBeenCalledTimes(2);
      expect(overrideSpy.calls.argsFor(1)[0].offset).toBeGreaterThan(0);
      expect(overrideSpy.calls.argsFor(1)[1]).toBe(99);
      expect(overrideComp.images.map(i => i.id)).toEqual([701, 702]);
      expect(overrideComp.allImagesLoaded).toBeTrue();
    });

    it('cancels in-flight override search on null transition, preserves external selectedKeys across reloads, and passes workspaceId to AssignTagsDialog', () => {
      const lateOverride$ = new Subject<any>();
      const overrideSpy = (
        galleryService as unknown as {searchGalleryPage: jasmine.Spy}
      ).searchGalleryPage;
      overrideSpy.and.returnValue(lateOverride$.asObservable());

      const freshFixture = TestBed.createComponent(MediaGalleryComponent);
      const comp = freshFixture.componentInstance;
      comp.isSelectorMode = true;
      comp.workspaceIdOverride = 99;
      comp.selectedKeys = new Set(['media_item:55']);
      comp.ngOnInit();

      expect(comp.selectedItems.has('media_item:55')).toBeTrue();

      comp.workspaceIdOverride = null;
      comp.ngOnChanges({
        workspaceIdOverride: {
          previousValue: 99,
          currentValue: null,
          firstChange: false,
          isFirstChange: () => false,
        },
      });
      lateOverride$.next({
        count: 1,
        page: 1,
        pageSize: 40,
        totalPages: 1,
        data: [
          {id: 888, itemType: 'media_item', workspaceId: 99, metadata: {}},
        ],
      });
      expect(comp.images.some(i => i.id === 888)).toBeFalse();
      expect(comp.selectedItems.has('media_item:55')).toBeTrue();

      const dialog = TestBed.inject(MatDialog);
      const openSpy = spyOn(dialog, 'open').and.returnValue({
        afterClosed: () => of(undefined),
      } as any);
      comp.openBulkAssignTagsDialog();
      expect(openSpy).toHaveBeenCalledWith(
        jasmine.anything(),
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            workspaceId: activeWorkspaceIdSubject.value,
          }),
        }),
      );
    });

    it('launches bulk promote and folder promote from personal workspace', () => {
      activeWorkspaceIdSubject.next(10);
      expect(component.isPersonalEffectiveWorkspace).toBeTrue();

      const openDialogSpy = spyOn(component.dialog, 'open').and.returnValue({
        afterClosed: () =>
          of({
            response: {
              promotedCount: 2,
              createdCount: 2,
              updatedCount: 0,
              promotedItems: [],
            },
            targetWorkspaceName: 'Private',
          }),
      } as never);
      component.selectedItems = new Set(['media_item:5', 'source_asset:9']);
      component.isSelectionMode = true;
      let clearedCount = 0;
      const clearedSub = component.selectionCleared.subscribe(
        () => clearedCount++,
      );

      component.openBulkPromoteDialog();

      expect(openDialogSpy).toHaveBeenCalledWith(
        jasmine.any(Function),
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            sourceWorkspaceId: 10,
            items: [
              {id: 5, type: 'media_item'},
              {id: 9, type: 'source_asset'},
            ],
          }),
        }),
      );
      expect(component.selectedItems.size).toBe(0);
      expect(component.isSelectionMode).toBeFalse();
      expect(clearedCount).toBe(1);
      clearedSub.unsubscribe();

      openDialogSpy.calls.reset();
      component.openPromoteFolderDialog({
        id: 77,
        name: 'Finals',
        workspaceId: 10,
      } as Folder);
      expect(openDialogSpy).toHaveBeenCalledWith(
        jasmine.any(Function),
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            sourceWorkspaceId: 10,
            items: [{id: 77, type: 'folder'}],
          }),
        }),
      );
    });

    it('hides bulk and folder promote controls when isSelectorMode is true', () => {
      activeWorkspaceIdSubject.next(10);
      component.isLoading = false;
      component.folders = [
        {
          id: 77,
          name: 'Finals',
          workspaceId: 10,
        } as Folder,
      ];
      component.selectedItems = new Set(['media_item:5']);

      component.isSelectorMode = false;
      fixture.detectChanges();
      const root = fixture.nativeElement as HTMLElement;
      expect(root.querySelector('#gallery-bulk-promote-btn')).not.toBeNull();
      expect(
        fixture.debugElement.query(By.css('app-folder-card')).properties[
          'canPromote'
        ],
      ).toBeTrue();

      component.isSelectorMode = true;
      fixture.detectChanges();
      expect(root.querySelector('#gallery-bulk-promote-btn')).toBeNull();
      expect(
        fixture.debugElement.query(By.css('app-folder-card')).properties[
          'canPromote'
        ],
      ).toBeFalse();

      const openDialogSpy = spyOn(component.dialog, 'open');
      component.openBulkPromoteDialog();
      expect(openDialogSpy).not.toHaveBeenCalled();
    });

    it('renders empty shared workspace CTAs by role and locks Promote picker', async () => {
      component.isAdmin = false;
      component.isLoading = false;
      component.allImagesLoaded = true;
      component.images = [];
      component.folders = [];
      component.isSelectorMode = false;
      component.currentFolderId = null;

      activeWorkspaceIdSubject.next(3);
      fixture.detectChanges();

      const root = fixture.nativeElement as HTMLElement;
      expect(
        root.querySelector('#shared-workspace-empty-state'),
      ).not.toBeNull();
      expect(root.querySelector('#empty-upload-team-btn')).not.toBeNull();
      expect(root.querySelector('#empty-promote-personal-btn')).not.toBeNull();

      const openDialogSpy = spyOn(component.dialog, 'open').and.returnValue({
        afterClosed: () => of(undefined),
      } as never);
      component.promoteFromPersonalWorkspace();
      for (let i = 0; i < 40 && !openDialogSpy.calls.any(); i++) {
        await new Promise(resolve => setTimeout(resolve, 25));
      }
      expect(openDialogSpy).toHaveBeenCalledWith(
        jasmine.anything(),
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            defaultSourceMode: 'personal',
            lockToPersonalWorkspace: true,
          }),
        }),
      );

      activeWorkspaceIdSubject.next(4);
      fixture.detectChanges();
      expect(
        root.querySelector('#shared-workspace-empty-state'),
      ).not.toBeNull();
      expect(root.querySelector('#empty-upload-team-btn')).toBeNull();
      expect(root.querySelector('#empty-promote-personal-btn')).toBeNull();
    });

    it('exposes Nano Banana 3 in modelOptions, filters by NB3, and normalizes mixed-case/padded NB3 filter state', () => {
      component.mediaTypeFilter = '';
      expect(
        component.modelOptions.some(
          o =>
            o.value === NANO_BANANA_3_MODEL_ID && o.label === 'Nano Banana 3',
        ),
      ).toBeTrue();

      component.onMediaTypeChange('image/*');
      expect(
        component.modelOptions.some(o => o.value === NANO_BANANA_3_MODEL_ID),
      ).toBeTrue();

      const galleryService = TestBed.inject(GalleryService);
      const setFiltersSpy = spyOn(galleryService, 'setFilters');
      component.generationModelFilter = NANO_BANANA_3_MODEL_ID;
      component.searchTerm();
      expect(setFiltersSpy).toHaveBeenCalledWith(
        jasmine.objectContaining({model: NANO_BANANA_3_MODEL_ID}),
      );

      component.onMediaTypeChange('video/*');
      expect(
        component.modelOptions.some(o => o.value === NANO_BANANA_3_MODEL_ID),
      ).toBeFalse();
      expect(component.generationModelFilter).toBe('');

      (galleryService as unknown as {filtersState: unknown}).filtersState = {
        query: '',
        startDate: null,
        endDate: null,
        mimeType: 'image/*',
        model: '  GEMINI-NANO-BANANA-3  ',
        itemType: '',
        tags: [],
        onlyMyMedia: false,
      };
      component.ngOnInit();
      expect(component.generationModelFilter).toBe(NANO_BANANA_3_MODEL_ID);
    });
  });
});
