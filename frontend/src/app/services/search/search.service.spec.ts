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

import {HttpErrorResponse, provideHttpClient} from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import {fakeAsync, TestBed, tick} from '@angular/core/testing';
import {of, throwError} from 'rxjs';
import {environment} from '../../../environments/environment';
import {NANO_BANANA_3_MODEL_ID} from '../../common/config/model-config';
import {JobStatus, MediaItem} from '../../common/models/media-item.model';
import {ImagenRequest} from '../../common/models/search.model';
import {
  AuthRenewalError,
  markSessionHandled,
} from '../../common/services/auth-token.utils';
import {NotificationService} from '../../common/services/notification.service';
import {useTestBedAppInjector} from '../../testing/app-injector.testing';

import {SearchService} from './search.service';

describe('SearchService', () => {
  let service: SearchService;
  let httpMock: HttpTestingController;
  let notifySpy: jasmine.Spy;

  const baseNb3Request = (
    overrides: Partial<ImagenRequest> = {},
  ): ImagenRequest => ({
    prompt: 'Studio product hero shot',
    generationModel: NANO_BANANA_3_MODEL_ID,
    aspectRatio: '1:1',
    resolution: '2K',
    numberOfMedia: 1,
    negativePrompt: '',
    addWatermark: false,
    useBrandGuidelines: false,
    ...overrides,
  });

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    useTestBedAppInjector();
    service = TestBed.inject(SearchService);
    httpMock = TestBed.inject(HttpTestingController);
    notifySpy = spyOn(TestBed.inject(NotificationService), 'show');
  });

  afterEach(() => {
    service.ngOnDestroy();
    httpMock.verify();
  });

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  describe('sanitizeImagenRequest', () => {
    it('strips all NB3-only keys and clamps resolution when generationModel is a legacy model', () => {
      const legacyReq: ImagenRequest = {
        prompt: 'A red apple',
        generationModel: 'gemini-3.1-flash-image',
        aspectRatio: '1:1',
        resolution: '8K',
        numberOfMedia: 2,
        negativePrompt: null,
        addWatermark: false,
        useBrandGuidelines: false,
        googleSearch: true,
        externalUrl: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
        background: 'TRANSPARENT',
        outputFormat: 'PNG',
        thinkingLevel: 'HIGH',
        imageSearch: true,
        urlContext: true,
        ultraHighReferenceDetail: true,
      };

      const sanitized = service.sanitizeImagenRequest(legacyReq);
      expect(sanitized.generationModel).toBe('gemini-3.1-flash-image');
      expect(sanitized.negativePrompt).toBe('');
      expect(sanitized.resolution).toBe('1K');
      expect(sanitized.googleSearch).toBeTrue();
      expect(sanitized.externalUrl).toBe(
        'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
      );
      for (const nb3Key of [
        'background',
        'outputFormat',
        'thinkingLevel',
        'imageSearch',
        'urlContext',
        'ultraHighReferenceDetail',
      ] as const) {
        expect(Object.prototype.hasOwnProperty.call(sanitized, nb3Key))
          .withContext(`expected ${nb3Key} to be stripped`)
          .toBeFalse();
      }
      // Original object must not be mutated.
      expect(legacyReq.background).toBe('TRANSPARENT');
    });

    it('strips googleSearch on legacy models without supportsGoogleSearch', () => {
      const sanitized = service.sanitizeImagenRequest({
        prompt: 'Minimalist chair',
        generationModel: 'gemini-2.5-flash-image',
        aspectRatio: '1:1',
        resolution: '2K',
        numberOfMedia: 1,
        negativePrompt: '',
        addWatermark: false,
        useBrandGuidelines: false,
        googleSearch: true,
      });
      expect(
        Object.prototype.hasOwnProperty.call(sanitized, 'googleSearch'),
      ).toBeFalse();
    });

    it('normalizes mixed-case/padded gemini-nano-banana-3, strips externalUrl, omits AUTO outputFormat, and forwards active NB3 fields', () => {
      const req = baseNb3Request({
        generationModel: '  GEMINI-NANO-BANANA-3  ',
        background: 'OPAQUE',
        outputFormat: 'AUTO',
        thinkingLevel: 'MEDIUM',
        imageSearch: true,
        urlContext: true,
        ultraHighReferenceDetail: true,
        externalUrl: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
      });

      service.searchImagen(req).subscribe();
      const httpReq = httpMock.expectOne(
        `${environment.backendURL}/images/generate-images`,
      );
      const body = httpReq.request.body as Record<string, unknown>;
      expect(body['generationModel']).toBe(NANO_BANANA_3_MODEL_ID);
      expect(body['background']).toBe('OPAQUE');
      expect(body['thinkingLevel']).toBe('MEDIUM');
      expect(body['imageSearch']).toBeTrue();
      expect(body['urlContext']).toBeTrue();
      expect(body['ultraHighReferenceDetail']).toBeTrue();
      expect(body['aspectRatio']).toBe('1:1');
      expect(body['resolution']).toBe('2K');
      expect(
        Object.prototype.hasOwnProperty.call(body, 'externalUrl'),
      ).toBeFalse();
      expect(
        Object.prototype.hasOwnProperty.call(body, 'outputFormat'),
      ).toBeFalse();
      httpReq.flush({id: 2, gcsUris: []});
    });

    it('enforces fail-closed PNG coercion for transparent background', () => {
      const fromJpeg = service.sanitizeImagenRequest(
        baseNb3Request({background: 'TRANSPARENT', outputFormat: 'JPEG'}),
      );
      expect(fromJpeg.outputFormat).toBe('PNG');

      const fromAuto = service.sanitizeImagenRequest(
        baseNb3Request({background: 'TRANSPARENT', outputFormat: 'AUTO'}),
      );
      expect(fromAuto.outputFormat).toBe('PNG');

      const fromOmitted = service.sanitizeImagenRequest(
        baseNb3Request({background: 'TRANSPARENT'}),
      );
      expect(fromOmitted.outputFormat).toBe('PNG');
    });

    it('enforces NB3 safety invariants (8K x1, thinking level normalization, case-folding)', () => {
      const req1 = service.sanitizeImagenRequest(
        baseNb3Request({
          resolution: '8K',
          numberOfMedia: 4,
          thinkingLevel: 'MINIMAL',
          googleSearch: true,
          imageSearch: true,
          urlContext: true,
          externalUrl: 'https://example.com/video',
        }),
      );
      expect(req1.numberOfMedia).toBe(1);
      expect(req1.thinkingLevel).toBe('MINIMAL');
      expect(
        Object.prototype.hasOwnProperty.call(req1, 'externalUrl'),
      ).toBeFalse();

      // Case-folded background / outputFormat / thinkingLevel.
      const req2 = service.sanitizeImagenRequest(
        baseNb3Request({
          background: ' transparent ' as any,
          outputFormat: 'jpeg' as any,
          thinkingLevel: ' low ' as any,
        }),
      );
      expect(req2.background).toBe('TRANSPARENT');
      expect(req2.outputFormat).toBe('PNG');
      expect(req2.thinkingLevel).toBe('LOW');

      // Unsupported thinking level values are dropped cleanly.
      const req3 = service.sanitizeImagenRequest(
        baseNb3Request({
          thinkingLevel: 'UNSUPPORTED' as any,
        }),
      );
      expect(
        Object.prototype.hasOwnProperty.call(req3, 'thinkingLevel'),
      ).toBeFalse();

      const req4 = service.sanitizeImagenRequest(
        baseNb3Request({
          outputFormat: ' auto ' as any,
          background: 'opaque' as any,
        }),
      );
      expect(req4.background).toBe('OPAQUE');
      expect('outputFormat' in req4).toBeFalse();
    });
  });

  describe('startCleanUpscale', () => {
    it('posts CleanUpscaleRequest cleanly to /images/clean-upscale without undefined or empty fields', () => {
      service
        .startCleanUpscale({
          workspaceId: 7,
          targetResolution: '4K',
          mediaItemIds: [101],
          sourceMediaItems: [{mediaItemId: 101, mediaIndex: 2, role: 'input'}],
          sourceAssetIds: [],
          folderId: null,
          parentMediaItemId: 101,
        })
        .subscribe(res => {
          expect(res.batchId).toBe('batch-1');
          expect(res.items.length).toBe(1);
        });

      const httpReq = httpMock.expectOne(
        `${environment.backendURL}/images/clean-upscale`,
      );
      expect(httpReq.request.method).toBe('POST');
      expect(httpReq.request.body).toEqual({
        workspaceId: 7,
        targetResolution: '4K',
        mediaItemIds: [101],
        sourceMediaItems: [{mediaItemId: 101, mediaIndex: 2, role: 'input'}],
        parentMediaItemId: 101,
      });
      httpReq.flush({batchId: 'batch-1', items: [{id: 501, gcsUris: []}]});
    });

    it('polls startCleanUpscaleJob until COMPLETED and supports clearActiveCleanUpscaleJob', fakeAsync(() => {
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();

      const postReq = httpMock.expectOne(
        `${environment.backendURL}/images/clean-upscale`,
      );
      postReq.flush({
        batchId: 'batch-2',
        items: [{id: 601, status: JobStatus.PROCESSING, gcsUris: []}],
      });
      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );

      tick(2000);
      const poll1 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/601`,
      );
      poll1.flush({
        id: 601,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://b/up.png'],
        presignedUrls: ['https://signed/up.png'],
        originalPresignedUrls: ['https://signed/orig.png'],
      });

      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.COMPLETED);
      expect(notifySpy).toHaveBeenCalled();

      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/601`);

      service.clearActiveCleanUpscaleJob();
      expect(emissions[emissions.length - 1]).toBeNull();
      sub.unsubscribe();
    }));

    it('emits FAILED immediately when POST returns empty items', () => {
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();

      const postReq = httpMock.expectOne(
        `${environment.backendURL}/images/clean-upscale`,
      );
      postReq.flush({batchId: 'empty', items: []});

      const last = emissions[emissions.length - 1];
      expect(last?.status).toBe(JobStatus.FAILED);
      expect(last?.errorMessage).toContain('without an output item');
      expect(notifySpy).toHaveBeenCalled();
      sub.unsubscribe();
    });

    it('stops polling cleanly on STOPPED status', fakeAsync(() => {
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '4K',
          sourceAssetIds: [55],
        })
        .subscribe();

      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-stop',
          items: [{id: 602, status: JobStatus.PROCESSING, gcsUris: []}],
        });

      tick(2000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/602`)
        .flush({id: 602, status: JobStatus.STOPPED, gcsUris: []});

      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.STOPPED);
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/602`);
      sub.unsubscribe();
    }));

    it('retries transient 503 poll errors up to 3 times before failing closed', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();

      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-503',
          items: [{id: 603, status: JobStatus.PROCESSING, gcsUris: []}],
        });

      tick(2000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/603`)
        .flush(
          {detail: 'Service unavailable'},
          {status: 503, statusText: 'Service Unavailable'},
        );
      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );

      tick(5000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/603`)
        .flush(
          {detail: 'Service unavailable'},
          {status: 503, statusText: 'Service Unavailable'},
        );
      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );

      tick(5000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/603`)
        .flush(
          {detail: 'Service unavailable'},
          {status: 503, statusText: 'Service Unavailable'},
        );
      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.FAILED);
      expect(emissions[emissions.length - 1]?.errorMessage).toBe(
        'Service unavailable',
      );
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/603`);
      sub.unsubscribe();
    }));

    it('fails closed immediately on non-retryable 403 poll errors', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();

      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-403',
          items: [{id: 604, status: JobStatus.PROCESSING, gcsUris: []}],
        });

      tick(2000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/604`)
        .flush({detail: 'Forbidden'}, {status: 403, statusText: 'Forbidden'});

      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.FAILED);
      expect(emissions[emissions.length - 1]?.errorMessage).toBe('Forbidden');
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/604`);
      sub.unsubscribe();
    }));

    it('recovers after a transient 503 poll error and handles polled FAILED status', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();

      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-recover',
          items: [{id: 605, status: JobStatus.PROCESSING, gcsUris: []}],
        });

      tick(2000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/605`)
        .flush({detail: 'Transient'}, {status: 503, statusText: 'Unavailable'});

      tick(5000);
      httpMock.expectOne(`${environment.backendURL}/gallery/item/605`).flush({
        id: 605,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://b/ok.png'],
        presignedUrls: ['https://s/ok.png'],
      });
      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.COMPLETED);

      // Polled FAILED status stops polling and notifies once.
      notifySpy.calls.reset();
      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '4K',
          sourceAssetIds: [55],
        })
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-polled-fail',
          items: [{id: 606, status: JobStatus.PROCESSING, gcsUris: []}],
        });
      tick(2000);
      httpMock.expectOne(`${environment.backendURL}/gallery/item/606`).flush({
        id: 606,
        status: JobStatus.FAILED,
        gcsUris: [],
        errorMessage: 'Upstream error',
      });
      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.FAILED);
      expect(notifySpy).toHaveBeenCalledTimes(1);
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/606`);
      sub.unsubscribe();
    }));

    it('ignores stale in-flight POST responses after clearActiveCleanUpscaleJob or newer start', fakeAsync(() => {
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();
      const firstReq = httpMock.expectOne(
        `${environment.backendURL}/images/clean-upscale`,
      );

      service.clearActiveCleanUpscaleJob();
      firstReq.flush({
        batchId: 'stale-1',
        items: [{id: 607, status: JobStatus.PROCESSING, gcsUris: []}],
      });
      expect(emissions[emissions.length - 1]).toBeNull();
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/607`);

      // Newer start supersedes older in-flight POST.
      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();
      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '4K',
          sourceAssetIds: [56],
        })
        .subscribe();
      const reqs = httpMock.match(
        `${environment.backendURL}/images/clean-upscale`,
      );
      expect(reqs.length).toBe(2);
      reqs[1].flush({
        batchId: 'newer',
        items: [{id: 609, status: JobStatus.PROCESSING, gcsUris: []}],
      });
      reqs[0].flush({
        batchId: 'older',
        items: [{id: 608, status: JobStatus.PROCESSING, gcsUris: []}],
      });

      expect(emissions[emissions.length - 1]?.id).toBe(609);
      tick(2000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/608`);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/609`)
        .flush({id: 609, status: JobStatus.COMPLETED, gcsUris: []});
      sub.unsubscribe();
    }));

    it('stops polling immediately without retries or duplicate toasts on session-handled auth errors', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeCleanUpscaleJob$.subscribe(item =>
        emissions.push(item),
      );

      const renewalErr = markSessionHandled(
        new AuthRenewalError('Session expired'),
      );
      const getItemSpy = spyOn(
        service as unknown as {getImagenMediaItem: () => unknown},
        'getImagenMediaItem',
      ).and.returnValues(
        throwError(() => renewalErr),
        throwError(() =>
          markSessionHandled(
            new HttpErrorResponse({status: 401, statusText: 'Unauthorized'}),
          ),
        ),
      );

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-auth-1',
          items: [{id: 610, status: JobStatus.PROCESSING, gcsUris: []}],
        });

      tick(2000);
      expect(emissions[emissions.length - 1]).toBeNull();
      expect(notifySpy).not.toHaveBeenCalled();
      tick(15000);
      expect(getItemSpy).toHaveBeenCalledTimes(1);
      expect(notifySpy).not.toHaveBeenCalled();

      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-auth-2',
          items: [{id: 611, status: JobStatus.PROCESSING, gcsUris: []}],
        });

      tick(2000);
      expect(emissions[emissions.length - 1]).toBeNull();
      expect(notifySpy).not.toHaveBeenCalled();
      tick(15000);
      expect(getItemSpy).toHaveBeenCalledTimes(2);
      expect(notifySpy).not.toHaveBeenCalled();
      sub.unsubscribe();
    }));

    it('cancels active Clean Upscale polling on ngOnDestroy', fakeAsync(() => {
      service
        .startCleanUpscaleJob({
          workspaceId: 7,
          targetResolution: '2K',
          sourceAssetIds: [55],
        })
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/clean-upscale`)
        .flush({
          batchId: 'batch-destroy',
          items: [{id: 612, status: JobStatus.PROCESSING, gcsUris: []}],
        });

      service.ngOnDestroy();
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/612`);
    }));
  });

  describe('startImagenPolling', () => {
    it('polls a single async item until completed and then stops polling', fakeAsync(() => {
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeImageJob$.subscribe(item =>
        emissions.push(item),
      );

      service.startImagenGeneration(baseNb3Request()).subscribe();

      const postReq = httpMock.expectOne(
        `${environment.backendURL}/images/generate-images`,
      );
      postReq.flush({
        id: 101,
        status: JobStatus.PROCESSING,
        gcsUris: [],
        presignedUrls: [],
      });

      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );

      tick(2000);
      const poll1 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/101`,
      );
      poll1.flush({
        id: 101,
        status: JobStatus.PROCESSING,
        gcsUris: [],
        presignedUrls: [],
      });

      tick(5000);
      const poll2 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/101`,
      );
      poll2.flush({
        id: 101,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://bucket/101.png'],
        presignedUrls: ['https://signed/101.png'],
      });

      const latest = emissions[emissions.length - 1];
      expect(latest?.status).toBe(JobStatus.COMPLETED);
      expect(latest?.presignedUrls).toEqual(['https://signed/101.png']);
      expect(notifySpy).toHaveBeenCalledWith(
        'Your images are ready!',
        'success',
        undefined,
        'check_small',
        5000,
      );

      // Advance time further: no additional poll requests should fire.
      tick(15000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/101`);
      sub.unsubscribe();
    }));

    it('polls 2-4 batchItems concurrently via forkJoin, caches completed children, and emits merged MediaItem', fakeAsync(() => {
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeImageJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startImagenGeneration(baseNb3Request({numberOfMedia: 3}))
        .subscribe();

      const postReq = httpMock.expectOne(
        `${environment.backendURL}/images/generate-images`,
      );
      postReq.flush({
        id: 201,
        batchId: 'batch-abc',
        status: JobStatus.PROCESSING,
        gcsUris: [],
        presignedUrls: [],
        batchItems: [
          {id: 201, status: JobStatus.PROCESSING, gcsUris: []},
          {id: 202, status: JobStatus.PROCESSING, gcsUris: []},
          {id: 203, status: JobStatus.PROCESSING, gcsUris: []},
        ],
      });

      // Tick 1: all 3 children are polled concurrently.
      tick(2000);
      const r201 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/201`,
      );
      const r202 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/202`,
      );
      const r203 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/203`,
      );

      r201.flush({
        id: 201,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://bucket/201.png'],
        presignedUrls: ['https://signed/201.png'],
        presignedThumbnailUrls: ['https://signed/thumb-201.png'],
        hasAlpha: true,
      });
      r202.flush({id: 202, status: JobStatus.PROCESSING, gcsUris: []});
      r203.flush({id: 203, status: JobStatus.PROCESSING, gcsUris: []});

      const mid = emissions[emissions.length - 1]!;
      expect(mid.status).toBe(JobStatus.PROCESSING);
      expect(mid.presignedUrls).toEqual(['https://signed/201.png']);
      expect(mid.gcsUris).toEqual(['gs://bucket/201.png']);
      expect(mid.batchItems?.length).toBe(3);

      // Tick 2: already-completed 201 is cached; only 202 and 203 are polled.
      tick(5000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/201`);
      const r202b = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/202`,
      );
      const r203b = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/203`,
      );

      r202b.flush({
        id: 202,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://bucket/202.png'],
        presignedUrls: ['https://signed/202.png'],
        presignedThumbnailUrls: ['https://signed/thumb-202.png'],
      });
      r203b.flush({
        id: 203,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://bucket/203.png'],
        presignedUrls: ['https://signed/203.png'],
        presignedThumbnailUrls: ['https://signed/thumb-203.png'],
      });

      const done = emissions[emissions.length - 1]!;
      expect(done.status).toBe(JobStatus.COMPLETED);
      expect(done.batchId).toBe('batch-abc');
      expect(done.numMedia).toBe(3);
      expect(done.hasAlpha).toBeTrue();
      expect(done.gcsUris).toEqual([
        'gs://bucket/201.png',
        'gs://bucket/202.png',
        'gs://bucket/203.png',
      ]);
      expect(done.presignedUrls).toEqual([
        'https://signed/201.png',
        'https://signed/202.png',
        'https://signed/203.png',
      ]);
      expect(done.presignedThumbnailUrls).toEqual([
        'https://signed/thumb-201.png',
        'https://signed/thumb-202.png',
        'https://signed/thumb-203.png',
      ]);
      expect(done.errorMessage).toBeUndefined();
      expect(notifySpy).toHaveBeenCalledWith(
        'Your images are ready!',
        'success',
        undefined,
        'check_small',
        5000,
      );

      tick(15000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/201`);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/202`);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/203`);
      sub.unsubscribe();
    }));

    it('stops batch polling immediately without FAILED snapshot or duplicate toasts on session-handled auth errors', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeImageJob$.subscribe(item =>
        emissions.push(item),
      );

      // Tick 1: child 211 completes, child 212 still processing;
      // Tick 2: child 212 fails with a session-handled AuthRenewalError.
      const getItemSpy = spyOn(
        service as unknown as {
          getImagenMediaItem: (id: number) => unknown;
        },
        'getImagenMediaItem',
      ).and.returnValues(
        of({
          id: 211,
          status: JobStatus.COMPLETED,
          gcsUris: ['gs://bucket/211.png'],
          presignedUrls: ['https://signed/211.png'],
        }),
        of({
          id: 212,
          status: JobStatus.PROCESSING,
          gcsUris: [],
        }),
        throwError(() =>
          markSessionHandled(new AuthRenewalError('Session expired')),
        ),
      );

      service
        .startImagenGeneration(baseNb3Request({numberOfMedia: 2}))
        .subscribe();

      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 211,
          batchId: 'batch-auth-err',
          status: JobStatus.PROCESSING,
          gcsUris: [],
          presignedUrls: [],
          batchItems: [
            {id: 211, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 212, status: JobStatus.PROCESSING, gcsUris: []},
          ],
        });

      // Tick 1: 211 completes, 212 remains processing.
      tick(2000);
      expect(getItemSpy).toHaveBeenCalledTimes(2);
      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );

      // Tick 2: 212 hits session-handled AuthRenewalError -> emits null, stops polling, zero toasts.
      tick(5000);
      expect(getItemSpy).toHaveBeenCalledTimes(3);
      expect(emissions[emissions.length - 1]).toBeNull();
      expect(emissions.some(e => e?.status === JobStatus.FAILED)).toBeFalse();
      expect(notifySpy).not.toHaveBeenCalled();

      tick(15000);
      expect(getItemSpy).toHaveBeenCalledTimes(3);
      expect(notifySpy).not.toHaveBeenCalled();
      sub.unsubscribe();
    }));

    it('handles partial completions and partial failures (including HTTP poll error) cleanly', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeImageJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startImagenGeneration(baseNb3Request({numberOfMedia: 4}))
        .subscribe();

      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 301,
          batchId: 'batch-partial',
          status: JobStatus.PROCESSING,
          gcsUris: [],
          batchItems: [
            {id: 301, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 302, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 303, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 304, status: JobStatus.PROCESSING, gcsUris: []},
          ],
        });

      tick(2000);
      httpMock.expectOne(`${environment.backendURL}/gallery/item/301`).flush({
        id: 301,
        status: JobStatus.FAILED,
        gcsUris: [],
        errorMessage: 'Safety filter blocked output',
      });
      httpMock.expectOne(`${environment.backendURL}/gallery/item/302`).flush({
        id: 302,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://bucket/302.png'],
        presignedUrls: ['https://signed/302.png'],
      });
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/303`)
        .flush(
          {detail: 'Upstream worker timeout'},
          {status: 500, statusText: 'Server Error'},
        );
      httpMock.expectOne(`${environment.backendURL}/gallery/item/304`).flush({
        id: 304,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://bucket/304.png'],
        presignedUrls: ['https://signed/304.png'],
      });

      // Child 303 retries transient 500 errors up to 3 consecutive ticks before failing.
      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );
      tick(5000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/303`)
        .flush(
          {detail: 'Upstream worker timeout'},
          {status: 500, statusText: 'Server Error'},
        );
      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );
      tick(5000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/303`)
        .flush(
          {detail: 'Upstream worker timeout'},
          {status: 500, statusText: 'Server Error'},
        );

      const merged = emissions[emissions.length - 1]!;
      expect(merged.status).toBe(JobStatus.COMPLETED);
      expect(merged.id).toBe(302); // First completed item ID
      expect(merged.gcsUris).toEqual([
        'gs://bucket/302.png',
        'gs://bucket/304.png',
      ]);
      expect(merged.presignedUrls).toEqual([
        'https://signed/302.png',
        'https://signed/304.png',
      ]);
      expect(merged.batchItems?.length).toBe(4);
      expect(merged.errorMessage).toContain('Safety filter blocked output');
      expect(merged.errorMessage).toContain('Upstream worker timeout');
      expect(notifySpy).toHaveBeenCalledWith(
        jasmine.stringContaining('2 of 4 images ready (2 failed)'),
        'error',
        'cross-in-circle-white',
        undefined,
        5000,
      );

      tick(15000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/301`);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/302`);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/303`);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/304`);
      sub.unsubscribe();
    }));

    it('emits FAILED aggregate status and combined errors when every batch child fails', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeImageJob$.subscribe(item =>
        emissions.push(item),
      );

      service
        .startImagenGeneration(baseNb3Request({numberOfMedia: 2}))
        .subscribe();

      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 401,
          status: JobStatus.PROCESSING,
          gcsUris: [],
          batchItems: [
            {id: 401, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 402, status: JobStatus.PROCESSING, gcsUris: []},
          ],
        });

      tick(2000);
      httpMock.expectOne(`${environment.backendURL}/gallery/item/401`).flush({
        id: 401,
        status: JobStatus.FAILED,
        gcsUris: [],
        errorMessage: 'Quota exceeded',
      });
      httpMock.expectOne(`${environment.backendURL}/gallery/item/402`).flush({
        id: 402,
        status: JobStatus.FAILED,
        gcsUris: [],
        error_message: 'Model busy',
      });

      const merged = emissions[emissions.length - 1]!;
      expect(merged.status).toBe(JobStatus.FAILED);
      expect(merged.presignedUrls).toEqual([]);
      expect(merged.gcsUris).toEqual([]);
      expect(merged.errorMessage).toBe('Quota exceeded | Model busy');
      expect(notifySpy).toHaveBeenCalledWith(
        'Quota exceeded | Model busy',
        'error',
        'cross-in-circle-white',
        undefined,
        5000,
      );

      tick(15000);
      sub.unsubscribe();
    }));

    it('cancels prior batch polling when a new job starts and on ngOnDestroy / clearActiveImageJob', fakeAsync(() => {
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeImageJob$.subscribe(item =>
        emissions.push(item),
      );

      // Start Job A
      service
        .startImagenGeneration(baseNb3Request({numberOfMedia: 2}))
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 501,
          status: JobStatus.PROCESSING,
          gcsUris: [],
          batchItems: [
            {id: 501, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 502, status: JobStatus.PROCESSING, gcsUris: []},
          ],
        });

      tick(2000);
      const jobA1 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/501`,
      );
      const jobA2 = httpMock.expectOne(
        `${environment.backendURL}/gallery/item/502`,
      );

      // Start Job B while Job A's poll requests are still in-flight
      service
        .startImagenGeneration(baseNb3Request({numberOfMedia: 2}))
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 601,
          status: JobStatus.PROCESSING,
          gcsUris: [],
          batchItems: [
            {id: 601, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 602, status: JobStatus.PROCESSING, gcsUris: []},
          ],
        });

      expect(jobA1.cancelled).toBeTrue();
      expect(jobA2.cancelled).toBeTrue();

      // Clear active job before Job B's first tick -> timer is cancelled.
      service.clearActiveImageJob();
      expect(emissions[emissions.length - 1]).toBeNull();
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/601`);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/602`);

      // Start Job C and verify ngOnDestroy cancels its timer cleanly.
      service.startImagenGeneration(baseNb3Request()).subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 701,
          status: JobStatus.PROCESSING,
          gcsUris: [],
        });

      service.ngOnDestroy();
      tick(10000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/701`);
      sub.unsubscribe();
    }));

    it('retries transient 5xx in batch polling, fails fast on 404, and fails terminal single-item polls', fakeAsync(() => {
      spyOn(console, 'error');
      const emissions: Array<MediaItem | null> = [];
      const sub = service.activeImageJob$.subscribe(item =>
        emissions.push(item),
      );

      // Batch: child 801 gets transient 503 then recovers; child 802 fails fast on 404.
      service
        .startImagenGeneration(baseNb3Request({numberOfMedia: 2}))
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 801,
          status: JobStatus.PROCESSING,
          gcsUris: [],
          batchItems: [
            {id: 801, status: JobStatus.PROCESSING, gcsUris: []},
            {id: 802, status: JobStatus.PROCESSING, gcsUris: []},
          ],
        });

      tick(2000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/801`)
        .flush('Temporary outage', {status: 503, statusText: 'Unavailable'});
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/802`)
        .flush(
          {detail: 'Item deleted'},
          {status: 404, statusText: 'Not Found'},
        );

      expect(emissions[emissions.length - 1]?.status).toBe(
        JobStatus.PROCESSING,
      );

      tick(5000);
      // 802 already failed fast on 404; only 801 is re-polled and recovers.
      httpMock.expectNone(`${environment.backendURL}/gallery/item/802`);
      httpMock.expectOne(`${environment.backendURL}/gallery/item/801`).flush({
        id: 801,
        status: JobStatus.COMPLETED,
        gcsUris: ['gs://bucket/801.png'],
        presignedUrls: ['https://signed/801.png'],
      });
      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.COMPLETED);
      expect(emissions[emissions.length - 1]?.presignedUrls).toEqual([
        'https://signed/801.png',
      ]);

      // Single-item polling: 403 fails fast and emits terminal FAILED (never hangs in PROCESSING).
      service.startImagenGeneration(baseNb3Request()).subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images`)
        .flush({
          id: 901,
          status: JobStatus.PROCESSING,
          gcsUris: [],
        });

      tick(2000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/901`)
        .flush({detail: 'Forbidden'}, {status: 403, statusText: 'Forbidden'});

      expect(emissions[emissions.length - 1]?.status).toBe(JobStatus.FAILED);
      expect(emissions[emissions.length - 1]?.errorMessage).toBe('Forbidden');
      tick(15000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/901`);
      sub.unsubscribe();
    }));

    it('stops Veo, VTO, and Audio polling cleanly when JobStatus.STOPPED is returned', fakeAsync(() => {
      service
        .startVeoGeneration({prompt: 'p', workspaceId: 1} as any)
        .subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/videos/generate-videos`)
        .flush({id: 11, status: JobStatus.PROCESSING, gcsUris: []});
      tick(5000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/11`)
        .flush({id: 11, status: JobStatus.STOPPED, gcsUris: []});
      tick(30000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/11`);

      service.startVtoGeneration({workspaceId: 1}).subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/images/generate-images-for-vto`)
        .flush({id: 12, status: JobStatus.PROCESSING, gcsUris: []});
      tick(5000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/12`)
        .flush({id: 12, status: JobStatus.STOPPED, gcsUris: []});
      tick(30000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/12`);

      service.startAudioGeneration({workspaceId: 1}).subscribe();
      httpMock
        .expectOne(`${environment.backendURL}/audios/generate`)
        .flush({id: 13, status: JobStatus.PROCESSING, gcsUris: []});
      tick(5000);
      httpMock
        .expectOne(`${environment.backendURL}/gallery/item/13`)
        .flush({id: 13, status: JobStatus.STOPPED, gcsUris: []});
      tick(30000);
      httpMock.expectNone(`${environment.backendURL}/gallery/item/13`);
    }));
  });
});
