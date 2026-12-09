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

import {CUSTOM_ELEMENTS_SCHEMA, NO_ERRORS_SCHEMA} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {FormsModule} from '@angular/forms';
import {MatDialog} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {Router} from '@angular/router';
import {BehaviorSubject, of, throwError} from 'rxjs';
import {JobStatus, MediaItem} from '../common/models/media-item.model';
import {NotificationService} from '../common/services/notification.service';
import {PromoteLauncherService} from '../common/services/promote-launcher.service';
import {SearchService} from '../services/search/search.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {useTestBedAppInjector} from '../testing/app-injector.testing';
import {UpscaleComponent} from './upscale.component';

describe('UpscaleComponent', () => {
  let component: UpscaleComponent;
  let fixture: ComponentFixture<UpscaleComponent>;
  let mockSearchService: {
    activeCleanUpscaleJob$: BehaviorSubject<MediaItem | null>;
    startCleanUpscaleJob: jasmine.Spy;
    clearActiveCleanUpscaleJob: jasmine.Spy;
  };
  let mockWorkspaceStateService: {
    getTargetWorkspaceParam: jasmine.Spy;
    isPersonalItem: jasmine.Spy;
  };
  let promoteLauncherSpy: jasmine.SpyObj<PromoteLauncherService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let notifySpy: jasmine.Spy;
  let activeUpscaleJobSubject: BehaviorSubject<MediaItem | null>;

  beforeEach(async () => {
    activeUpscaleJobSubject = new BehaviorSubject<MediaItem | null>(null);
    mockSearchService = {
      activeCleanUpscaleJob$: activeUpscaleJobSubject,
      startCleanUpscaleJob: jasmine
        .createSpy('startCleanUpscaleJob')
        .and.returnValue(
          of({
            batchId: 'b-1',
            items: [{id: 901, status: JobStatus.PROCESSING, gcsUris: []}],
          }),
        ),
      clearActiveCleanUpscaleJob: jasmine
        .createSpy('clearActiveCleanUpscaleJob')
        .and.callFake(() => activeUpscaleJobSubject.next(null)),
    };
    mockWorkspaceStateService = {
      getTargetWorkspaceParam: jasmine
        .createSpy('getTargetWorkspaceParam')
        .and.returnValue({workspaceId: 11}),
      isPersonalItem: jasmine
        .createSpy('isPersonalItem')
        .and.returnValue(false),
    };
    promoteLauncherSpy = jasmine.createSpyObj<PromoteLauncherService>(
      'PromoteLauncherService',
      ['getPromoteButtonLabel', 'openPromoteDialog'],
    );
    promoteLauncherSpy.getPromoteButtonLabel.and.returnValue('Promote...');
    promoteLauncherSpy.openPromoteDialog.and.returnValue(of());
    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);

    await TestBed.configureTestingModule({
      declarations: [UpscaleComponent],
      imports: [FormsModule, NoopAnimationsModule],
      providers: [
        {provide: SearchService, useValue: mockSearchService},
        {provide: WorkspaceStateService, useValue: mockWorkspaceStateService},
        {provide: PromoteLauncherService, useValue: promoteLauncherSpy},
        {provide: MatDialog, useValue: dialogSpy},
        {
          provide: MatSnackBar,
          useValue: jasmine.createSpyObj('MatSnackBar', ['open']),
        },
        {
          provide: Router,
          useValue: jasmine.createSpyObj('Router', ['navigate']),
        },
      ],
      schemas: [CUSTOM_ELEMENTS_SCHEMA, NO_ERRORS_SCHEMA],
    }).compileComponents();

    useTestBedAppInjector();
    notifySpy = spyOn(TestBed.inject(NotificationService), 'show');
    fixture = TestBed.createComponent(UpscaleComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('defaults to 2K target resolution and routes sourceAssetIds to personal workspace', () => {
    expect(component.targetResolution()).toBe('2K');
    component.selectedAsset = {
      id: 42,
      gcsUri: 'gs://bucket/img.png',
      originalFilename: 'img.png',
      mimeType: 'image/png',
      aspectRatio: '1:1',
    } as any;

    component.startUpscale();

    expect(mockSearchService.startCleanUpscaleJob).toHaveBeenCalledOnceWith({
      workspaceId: 11,
      targetResolution: '2K',
      sourceAssetIds: [42],
    });
  });

  it('sends sourceMediaItems with selected mediaIndex and parentMediaItemId for gallery items', () => {
    component.setTargetResolution('4K');
    component.selectedAsset = {
      id: 42,
      itemType: 'media_item',
      mediaIndex: 2,
      gcsUri: 'gs://bucket/gen-2.png',
      originalFilename: 'gen.png',
      mimeType: 'image/png',
      aspectRatio: '16:9',
    } as any;

    component.startUpscale();

    expect(mockSearchService.startCleanUpscaleJob).toHaveBeenCalledOnceWith({
      workspaceId: 11,
      targetResolution: '4K',
      sourceMediaItems: [{mediaItemId: 42, mediaIndex: 2, role: 'input'}],
      parentMediaItemId: 42,
    });
  });

  it('coalesces missing mediaIndex to 0 when selecting a raw MediaItem from dialog', () => {
    dialogSpy.open.and.returnValue({
      afterClosed: () =>
        of({
          id: 55,
          gcsUris: ['gs://bucket/raw.png'],
          presignedUrls: ['https://signed/raw.png'],
          prompt: 'Raw item',
          aspectRatio: 'other',
        }),
    } as any);

    component.openUploaderDialog();
    expect(mockSearchService.clearActiveCleanUpscaleJob).toHaveBeenCalled();

    component.setTargetResolution('8K');
    component.startUpscale();

    expect(mockSearchService.startCleanUpscaleJob).toHaveBeenCalledOnceWith({
      workspaceId: 11,
      targetResolution: '8K',
      sourceMediaItems: [{mediaItemId: 55, mediaIndex: 0, role: 'input'}],
      parentMediaItemId: 55,
    });
  });

  it('fails closed when workspaceId is null without calling startCleanUpscaleJob', () => {
    mockWorkspaceStateService.getTargetWorkspaceParam.and.returnValue({
      workspaceId: null,
    });
    component.selectedAsset = {
      id: 42,
      gcsUri: 'gs://bucket/img.png',
      originalFilename: 'img.png',
      mimeType: 'image/png',
      aspectRatio: '1:1',
    } as any;

    component.startUpscale();

    expect(mockSearchService.startCleanUpscaleJob).not.toHaveBeenCalled();
    expect(component.isLoadingUpscale).toBeFalse();
    expect(notifySpy).toHaveBeenCalled();
  });

  it('shows Promote CTA for personal completed upscale and launches dialog', () => {
    mockWorkspaceStateService.isPersonalItem.and.returnValue(true);
    promoteLauncherSpy.getPromoteButtonLabel.and.returnValue(
      'Promote to Team Brand',
    );
    activeUpscaleJobSubject.next({
      id: 888,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      prompt: 'Crisp upscaled banner',
      originalPresignedUrls: ['https://signed/before.png'],
      presignedUrls: ['https://signed/after.png'],
    } as MediaItem);
    fixture.detectChanges();

    const promoteBtn = fixture.nativeElement.querySelector(
      '#upscale-promote-btn',
    ) as HTMLButtonElement;
    expect(promoteBtn).not.toBeNull();
    expect(promoteBtn.textContent).toContain('Promote to Team Brand');
    promoteBtn.click();

    expect(promoteLauncherSpy.openPromoteDialog).toHaveBeenCalledWith({
      sourceWorkspaceId: 10,
      items: [{id: 888, type: 'media_item'}],
      itemLabel: 'Crisp upscaled banner',
    });
  });

  it('renders a non-zero height comparison container when completed aspectRatio is "other"', () => {
    activeUpscaleJobSubject.next({
      id: 889,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      aspectRatio: 'other',
      originalPresignedUrls: ['https://signed/before.png'],
      presignedUrls: ['https://signed/after.png'],
    } as MediaItem);
    fixture.detectChanges();

    const container = fixture.nativeElement.querySelector(
      '.slider-comparison-container',
    ) as HTMLElement | null;
    expect(container).not.toBeNull();
    const computed = window.getComputedStyle(container!);
    expect(computed.aspectRatio).not.toBe('auto');
    expect(container!.getBoundingClientRect().height).toBeGreaterThan(0);
  });

  it('preserves local original URL fallback and renders single-image fallback when original is absent', () => {
    component.assetPair.original = {
      name: 'Local photo',
      url: 'https://signed/local-before.png',
    };
    activeUpscaleJobSubject.next({
      id: 890,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      aspectRatio: 'other',
      gcsUris: [],
      originalPresignedUrls: [],
      presignedUrls: ['https://signed/after-1.png'],
    } as MediaItem);
    fixture.detectChanges();
    expect(component.assetPair.original?.url).toBe(
      'https://signed/local-before.png',
    );
    expect(
      fixture.nativeElement.querySelector('.slider-comparison-container'),
    ).not.toBeNull();

    // Simulate remount where original is absent and backend returned no original URL.
    component.assetPair.original = null;
    activeUpscaleJobSubject.next({
      id: 891,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      aspectRatio: 'other',
      gcsUris: [],
      originalPresignedUrls: [],
      presignedUrls: ['https://signed/after-2.png'],
    } as MediaItem);
    fixture.detectChanges();
    const singleBox = fixture.nativeElement.querySelector(
      '.single-upscaled-container',
    ) as HTMLElement | null;
    expect(singleBox).not.toBeNull();
    expect(singleBox!.getBoundingClientRect().height).toBeGreaterThan(0);
  });

  it('retains selectedAsset after completion and preserves prior comparison on 400 validation error', () => {
    const asset = {
      id: 71,
      gcsUri: 'gs://bucket/img.png',
      originalFilename: 'img.png',
      mimeType: 'image/png',
      aspectRatio: '4:3',
    } as any;
    component.selectedAsset = asset;
    activeUpscaleJobSubject.next({
      id: 902,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      originalPresignedUrls: ['https://signed/before.png'],
      presignedUrls: ['https://signed/after-2k.png'],
    } as MediaItem);
    fixture.detectChanges();

    component.onUpscaledImageLoad({
      target: {naturalWidth: 2048, naturalHeight: 1536},
    } as unknown as Event);
    expect(component.selectedAsset).toBe(asset);
    expect(component.upscaledDimensions()).toEqual({width: 2048, height: 1536});

    mockSearchService.startCleanUpscaleJob.and.returnValue(
      throwError(() => ({
        error: {
          detail:
            'Image (1024x1024) is under 2K and cannot be upscaled directly to 8K; upscale to 2K or 4K first.',
        },
      })),
    );
    component.setTargetResolution('8K');
    component.startUpscale();

    expect(component.isLoadingUpscale).toBeFalse();
    expect(component.assetPair.upscaled?.url).toBe(
      'https://signed/after-2k.png',
    );
    expect(component.upscaledDimensions()).toEqual({width: 2048, height: 1536});
    expect(notifySpy).toHaveBeenCalled();
  });

  it('clears stale upscaled result on FAILED, STOPPED, null, and clearImage', () => {
    activeUpscaleJobSubject.next({
      id: 903,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      originalPresignedUrls: ['https://signed/before.png'],
      presignedUrls: ['https://signed/after.png'],
    } as MediaItem);
    fixture.detectChanges();
    expect(component.assetPair.upscaled).not.toBeNull();

    activeUpscaleJobSubject.next({
      id: 904,
      workspaceId: 10,
      status: JobStatus.FAILED,
      errorMessage: 'Upscale error',
    } as MediaItem);
    fixture.detectChanges();
    expect(component.assetPair.upscaled).toBeNull();
    expect(component.completedJobId).toBeNull();
    expect(component.isLoadingUpscale).toBeFalse();

    activeUpscaleJobSubject.next({
      id: 905,
      workspaceId: 10,
      status: JobStatus.PROCESSING,
    } as MediaItem);
    expect(component.isLoadingUpscale).toBeTrue();

    activeUpscaleJobSubject.next({
      id: 905,
      workspaceId: 10,
      status: JobStatus.STOPPED,
    } as MediaItem);
    expect(component.isLoadingUpscale).toBeFalse();
    expect(component.assetPair.upscaled).toBeNull();

    component.isLoadingUpscale = true;
    activeUpscaleJobSubject.next(null);
    expect(component.isLoadingUpscale).toBeFalse();

    component.clearImage(new MouseEvent('click'));
    expect(mockSearchService.clearActiveCleanUpscaleJob).toHaveBeenCalled();
  });

  it('tracks upscaled natural dimensions separately from original and opens/destroys PhotoSwipe', () => {
    activeUpscaleJobSubject.next({
      id: 906,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      prompt: 'Clean Upscale (4K)',
      originalPresignedUrls: ['https://signed/before.png'],
      presignedUrls: ['https://signed/after-4k.png'],
    } as MediaItem);
    fixture.detectChanges();

    component.onUpscaledImageLoad({
      target: {naturalWidth: 4096, naturalHeight: 2048},
    } as unknown as Event);
    // Smaller original image finishing afterward must NOT overwrite upscaledDimensions.
    component.onPreviewOrOriginalImageLoad({
      target: {naturalWidth: 1024, naturalHeight: 512},
    } as unknown as Event);

    expect(component.upscaledDimensions()).toEqual({width: 4096, height: 2048});
    expect(component.aspectRatioValue).toBeCloseTo(2, 4);

    const fakeLightbox = jasmine.createSpyObj('PhotoSwipeLightbox', [
      'init',
      'loadAndOpen',
      'destroy',
    ]);
    const createSpy = spyOn(
      component as unknown as {
        createLightbox: (
          src: string,
          dims: {width: number; height: number},
          alt: string,
        ) => typeof fakeLightbox;
      },
      'createLightbox',
    ).and.returnValue(fakeLightbox);

    const zoomBtn = fixture.nativeElement.querySelector(
      '#upscale-fullscreen-btn',
    ) as HTMLButtonElement | null;
    expect(zoomBtn).not.toBeNull();
    zoomBtn!.click();

    expect(createSpy).toHaveBeenCalledOnceWith(
      'https://signed/after-4k.png',
      {width: 4096, height: 2048},
      'Clean Upscale (4K)',
    );
    expect(fakeLightbox.init).toHaveBeenCalledOnceWith();
    expect(fakeLightbox.loadAndOpen).toHaveBeenCalledOnceWith(0);

    component.ngOnDestroy();
    expect(fakeLightbox.destroy).toHaveBeenCalledOnceWith();
  });

  it('clears active job on closeErrorOverlay so repeated empty-item failures unblock loading', () => {
    component.selectedAsset = {
      id: 42,
      gcsUri: 'gs://bucket/img.png',
      originalFilename: 'img.png',
      mimeType: 'image/png',
      aspectRatio: '1:1',
    } as any;
    activeUpscaleJobSubject.next({
      id: 0,
      gcsUris: [],
      status: JobStatus.FAILED,
      errorMessage: 'Upscale job started without an output item.',
    } as MediaItem);
    fixture.detectChanges();
    expect(component.showErrorOverlay).toBeTrue();

    component.closeErrorOverlay();
    expect(mockSearchService.clearActiveCleanUpscaleJob).toHaveBeenCalled();
    expect(component.showErrorOverlay).toBeFalse();
    expect(component.isLoadingUpscale).toBeFalse();

    // Retrying after dismissal with another {id: 0, status: FAILED} must not wedge isLoadingUpscale.
    mockSearchService.startCleanUpscaleJob.and.callFake(() => {
      activeUpscaleJobSubject.next({
        id: 0,
        gcsUris: [],
        status: JobStatus.FAILED,
        errorMessage: 'Upscale job started without an output item.',
      } as MediaItem);
      return of({batchId: 'empty', items: []});
    });
    component.startUpscale();
    expect(component.isLoadingUpscale).toBeFalse();
  });

  it('blocks uploader dialog and drop while loading and tears down afterClosed on destroy', () => {
    component.isLoadingUpscale = true;
    component.openUploaderDialog();
    component.onDrop(new DragEvent('drop'));
    expect(dialogSpy.open).not.toHaveBeenCalled();

    component.isLoadingUpscale = false;
    const afterClosed$ = new BehaviorSubject<any>(null);
    dialogSpy.open.and.returnValue({
      afterClosed: () => afterClosed$.asObservable(),
    } as any);
    component.openUploaderDialog();
    component.ngOnDestroy();

    mockSearchService.clearActiveCleanUpscaleJob.calls.reset();
    afterClosed$.next({
      mediaItem: {
        id: 99,
        gcsUris: [
          'gs://bucket/img0.png',
          'gs://bucket/img1.png',
          'gs://bucket/img2.png',
        ],
        presignedUrls: [
          'https://signed/img0',
          'https://signed/img1',
          'https://signed/img2',
        ],
      },
      selectedIndex: 2,
    });
    expect(mockSearchService.clearActiveCleanUpscaleJob).not.toHaveBeenCalled();
  });

  it('handles MediaItemSelection {mediaItem, selectedIndex} wrapper from ImageSelectorComponent', () => {
    dialogSpy.open.and.returnValue({
      afterClosed: () =>
        of({
          mediaItem: {
            id: 77,
            gcsUris: [
              'gs://bucket/img0.png',
              'gs://bucket/img1.png',
              'gs://bucket/img2.png',
            ],
            presignedUrls: [
              'https://signed/img0',
              'https://signed/img1',
              'https://signed/img2',
            ],
            titles: ['First', 'Second', 'Third'],
            aspectRatio: '16:9',
          },
          selectedIndex: 2,
        }),
    } as any);

    component.openUploaderDialog();
    component.setTargetResolution('4K');
    component.startUpscale();

    expect(mockSearchService.startCleanUpscaleJob).toHaveBeenCalledOnceWith({
      workspaceId: 11,
      targetResolution: '4K',
      sourceMediaItems: [{mediaItemId: 77, mediaIndex: 2, role: 'input'}],
      parentMediaItemId: 77,
    });
  });

  it('uses completedJob.resolution for download filename and originalPrompt for labels', async () => {
    mockWorkspaceStateService.isPersonalItem.and.returnValue(true);
    activeUpscaleJobSubject.next({
      id: 910,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      gcsUris: ['gs://b/after.png'],
      resolution: '4K',
      originalPrompt: 'Clean Upscale (4K)',
      originalPresignedUrls: ['https://signed/before.png'],
      presignedUrls: ['https://signed/after.png'],
    } as MediaItem);
    fixture.detectChanges();

    // Mutate picker away from completed job's resolution (4K -> 8K).
    component.setTargetResolution('8K');
    component.openPromoteDialog();
    expect(promoteLauncherSpy.openPromoteDialog).toHaveBeenCalledWith({
      sourceWorkspaceId: 10,
      items: [{id: 910, type: 'media_item'}],
      itemLabel: 'Clean Upscale (4K)',
    });

    const createdLinks: HTMLAnchorElement[] = [];
    const origCreateElement = document.createElement.bind(document);
    spyOn(document, 'createElement').and.callFake((tag: string) => {
      const el = origCreateElement(tag);
      if (tag === 'a') {
        spyOn(el as HTMLAnchorElement, 'click');
        createdLinks.push(el as HTMLAnchorElement);
      }
      return el;
    });
    spyOn(window, 'fetch').and.resolveTo(
      new Response(new Blob(['png'], {type: 'image/png'})),
    );
    spyOn(window.URL, 'createObjectURL').and.returnValue('blob:mock');
    spyOn(window.URL, 'revokeObjectURL');

    await component.downloadUpscaled();
    expect(createdLinks.length).toBe(1);
    expect(createdLinks[0].download).toMatch(/^upscaled-4k-\d+\.png$/);

    const fakeLightbox = jasmine.createSpyObj('PhotoSwipeLightbox', [
      'init',
      'loadAndOpen',
      'destroy',
    ]);
    const createSpy = spyOn(
      component as unknown as {
        createLightbox: (
          src: string,
          dims: {width: number; height: number},
          alt: string,
        ) => typeof fakeLightbox;
      },
      'createLightbox',
    ).and.returnValue(fakeLightbox);
    component.openFullSizeView();
    expect(createSpy).toHaveBeenCalledWith(
      'https://signed/after.png',
      jasmine.any(Object),
      'Clean Upscale (4K)',
    );
  });
});
