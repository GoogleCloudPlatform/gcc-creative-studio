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

import {fakeAsync, TestBed, tick} from '@angular/core/testing';
import {
  HttpClientTestingModule,
  HttpTestingController,
} from '@angular/common/http/testing';
import {environment} from '../../../../environments/environment';
import {BrandGuidelineModel} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {BrandGuidelineService} from './brand-guideline.service';

describe('BrandGuidelineService', () => {
  let service: BrandGuidelineService;
  let httpMock: HttpTestingController;
  const baseUrl = `${environment.backendURL}/brand-guidelines`;

  beforeEach(() => {
    localStorage.removeItem('USER_DETAILS');
    TestBed.configureTestingModule({
      imports: [HttpClientTestingModule],
      providers: [BrandGuidelineService],
    });
    service = TestBed.inject(BrandGuidelineService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
    localStorage.removeItem('USER_DETAILS');
  });

  it('fetches and caches workspace brand guidelines per workspaceId', () => {
    const guideline: BrandGuidelineModel = {
      id: 7,
      name: 'Acme Brand',
      workspaceId: 10,
      sourcePdfGcsUris: ['gs://bucket/acme.pdf'],
      colorPalette: ['#1A73E8', '#34A853'],
      status: JobStatus.COMPLETED,
    };

    let firstResult: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(10).subscribe(res => {
      firstResult = res;
    });
    const req = httpMock.expectOne(`${baseUrl}/workspace/10`);
    expect(req.request.method).toBe('GET');
    req.flush(guideline);
    expect(firstResult).toEqual(guideline);

    // Repeat call for same workspace hits cache without issuing another HTTP GET.
    let secondResult: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(10).subscribe(res => {
      secondResult = res;
    });
    httpMock.expectNone(`${baseUrl}/workspace/10`);
    expect(secondResult).toEqual(guideline);
  });

  it('caches null results on 404 per workspaceId and does not cache 500 errors', () => {
    let notFoundResult: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(20).subscribe(res => {
      notFoundResult = res;
    });
    httpMock
      .expectOne(`${baseUrl}/workspace/20`)
      .flush('Not found', {status: 404, statusText: 'Not Found'});
    expect(notFoundResult).toBeNull();

    // Repeat call for 404 workspace returns cached null with zero extra network calls.
    let cachedNull: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(20).subscribe(res => {
      cachedNull = res;
    });
    httpMock.expectNone(`${baseUrl}/workspace/20`);
    expect(cachedNull).toBeNull();

    // HTTP 400 (personal workspace unsupported) caches null per workspaceId so re-opens emit zero duplicate GETs.
    let personalResult: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(25).subscribe(res => {
      personalResult = res;
    });
    httpMock
      .expectOne(`${baseUrl}/workspace/25`)
      .flush(
        {detail: 'Brand guidelines are only available in shared workspaces.'},
        {status: 400, statusText: 'Bad Request'},
      );
    expect(personalResult).toBeNull();
    expect(service.hasCachedWorkspaceGuideline(25)).toBeTrue();

    let cachedPersonalNull: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(25).subscribe(res => {
      cachedPersonalNull = res;
    });
    httpMock.expectNone(`${baseUrl}/workspace/25`);
    expect(cachedPersonalNull).toBeNull();

    // Transient 500 error returns null but is not cached so retry fetches again.
    let serverErrResult: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(30).subscribe(res => {
      serverErrResult = res;
    });
    httpMock.expectOne(`${baseUrl}/workspace/30`).flush('Server error', {
      status: 500,
      statusText: 'Internal Server Error',
    });
    expect(serverErrResult).toBeNull();

    service.getBrandGuidelineForWorkspace(30).subscribe();
    httpMock
      .expectOne(`${baseUrl}/workspace/30`)
      .flush('Not found', {status: 404, statusText: 'Not Found'});
  });

  it('invalidates cached entries and notifies listeners on clearCache', () => {
    let clearedCount = 0;
    service.cacheCleared$.subscribe(() => {
      clearedCount++;
    });

    service.getBrandGuidelineForWorkspace(11).subscribe();
    httpMock
      .expectOne(`${baseUrl}/workspace/11`)
      .flush('Not found', {status: 404, statusText: 'Not Found'});

    service.clearCache();
    expect(clearedCount).toBe(1);

    service.getBrandGuidelineForWorkspace(11).subscribe();
    httpMock
      .expectOne(`${baseUrl}/workspace/11`)
      .flush('Not found', {status: 404, statusText: 'Not Found'});
  });

  it('prevents stale in-flight GET responses from repopulating cache after clearCache and skips caching PROCESSING placeholders', () => {
    // 1. In-flight GET raced with clearCache does not repopulate cache.
    let lateResult: BrandGuidelineModel | null | undefined;
    service.getBrandGuidelineForWorkspace(40).subscribe(res => {
      lateResult = res;
    });
    const inFlightReq = httpMock.expectOne(`${baseUrl}/workspace/40`);

    service.clearCache();
    inFlightReq.flush({
      id: 40,
      name: 'Deleted Guideline',
      workspaceId: 40,
      sourcePdfGcsUris: [],
      colorPalette: ['#111111'],
      status: JobStatus.COMPLETED,
    });
    expect(lateResult?.id).toBe(40);
    expect(service.hasCachedWorkspaceGuideline(40)).toBeFalse();

    // 2. PROCESSING placeholder is not cached so subsequent opens re-fetch.
    service.getBrandGuidelineForWorkspace(41).subscribe();
    httpMock.expectOne(`${baseUrl}/workspace/41`).flush({
      id: 41,
      name: 'Processing Guideline',
      workspaceId: 41,
      sourcePdfGcsUris: [],
      colorPalette: [],
      status: JobStatus.PROCESSING,
    });
    expect(service.hasCachedWorkspaceGuideline(41)).toBeFalse();

    service.getBrandGuidelineForWorkspace(41).subscribe();
    httpMock.expectOne(`${baseUrl}/workspace/41`).flush({
      id: 41,
      name: 'Completed Guideline',
      workspaceId: 41,
      sourcePdfGcsUris: [],
      colorPalette: ['#ABCDEF'],
      status: JobStatus.COMPLETED,
    });
    expect(service.hasCachedWorkspaceGuideline(41)).toBeTrue();
    expect(service.getCachedWorkspaceGuideline(41)?.colorPalette).toEqual([
      '#ABCDEF',
    ]);
  });

  it('updates cache on poll COMPLETED and removes stale entry on poll FAILED', fakeAsync(() => {
    let clearedCount = 0;
    service.cacheCleared$.subscribe(() => {
      clearedCount++;
    });

    // Seed workspace 50 in cache, then simulate failed poll job for workspace 50.
    service.getBrandGuidelineForWorkspace(50).subscribe();
    httpMock.expectOne(`${baseUrl}/workspace/50`).flush({
      id: 50,
      name: 'Old Brand',
      workspaceId: 50,
      sourcePdfGcsUris: [],
      colorPalette: ['#000000'],
      status: JobStatus.COMPLETED,
    });
    expect(service.hasCachedWorkspaceGuideline(50)).toBeTrue();

    (
      service as unknown as {pollBrandGuidelineJob: (id: string) => void}
    ).pollBrandGuidelineJob('500');
    tick(0);
    httpMock.expectOne(`${baseUrl}/500`).flush({
      id: 500,
      name: 'Failed Brand',
      workspaceId: 50,
      sourcePdfGcsUris: [],
      colorPalette: [],
      status: JobStatus.FAILED,
    });
    expect(service.hasCachedWorkspaceGuideline(50)).toBeFalse();
    expect(clearedCount).toBe(1);

    // Completed poll job updates cache and emits cacheCleared$.
    (
      service as unknown as {pollBrandGuidelineJob: (id: string) => void}
    ).pollBrandGuidelineJob('501');
    tick(0);
    httpMock.expectOne(`${baseUrl}/501`).flush({
      id: 501,
      name: 'Ready Brand',
      workspaceId: 50,
      sourcePdfGcsUris: [],
      colorPalette: ['#123456'],
      status: JobStatus.COMPLETED,
    });
    expect(service.hasCachedWorkspaceGuideline(50)).toBeTrue();
    expect(service.getCachedWorkspaceGuideline(50)?.colorPalette).toEqual([
      '#123456',
    ]);
    expect(clearedCount).toBe(2);
  }));

  it('ignores stale poll responses after clearCache, ignores nullable workspaceId, and clears cache on delete completion', fakeAsync(() => {
    const activeJobs: Array<BrandGuidelineModel | null> = [];
    service.activeBrandGuidelineJob$.subscribe(j => activeJobs.push(j));

    // Start poll, then clearCache before the poll response arrives.
    (
      service as unknown as {pollBrandGuidelineJob: (id: string) => void}
    ).pollBrandGuidelineJob('600');
    tick(0);
    const pollReq = httpMock.expectOne(`${baseUrl}/600`);
    service.clearCache();

    pollReq.flush({
      id: 600,
      name: 'Stale Poll Result',
      workspaceId: 60,
      sourcePdfGcsUris: [],
      colorPalette: ['#999999'],
      status: JobStatus.COMPLETED,
    });
    expect(service.hasCachedWorkspaceGuideline(60)).toBeFalse();
    expect(activeJobs.at(-1)).toBeNull();

    // Poll result with null workspaceId does not insert null key into cache.
    (
      service as unknown as {pollBrandGuidelineJob: (id: string) => void}
    ).pollBrandGuidelineJob('601');
    tick(0);
    httpMock.expectOne(`${baseUrl}/601`).flush({
      id: 601,
      name: 'Global Guideline',
      workspaceId: null as unknown as number,
      sourcePdfGcsUris: [],
      colorPalette: ['#ABCDEF'],
      status: JobStatus.COMPLETED,
    });
    expect(
      service.hasCachedWorkspaceGuideline(null as unknown as number),
    ).toBeFalse();

    // deleteBrandGuideline invalidates cache both before and after HTTP completion.
    service.deleteBrandGuideline(70).subscribe();
    const delReq = httpMock.expectOne(`${baseUrl}/70`);
    expect(delReq.request.method).toBe('DELETE');
    // Simulate a concurrent GET completing before DELETE finishes.
    service.getBrandGuidelineForWorkspace(70).subscribe();
    httpMock.expectOne(`${baseUrl}/workspace/70`).flush({
      id: 70,
      name: 'Concurrent Read',
      workspaceId: 70,
      sourcePdfGcsUris: [],
      colorPalette: ['#112233'],
      status: JobStatus.COMPLETED,
    });
    expect(service.hasCachedWorkspaceGuideline(70)).toBeTrue();

    delReq.flush(null);
    expect(service.hasCachedWorkspaceGuideline(70)).toBeFalse();
  }));

  it('clears cached guidelines and stops active polling across user logout and User B login', fakeAsync(() => {
    localStorage.setItem(
      'USER_DETAILS',
      JSON.stringify({id: 10, email: 'usera@example.com'}),
    );
    service.syncUser({id: 10, email: 'usera@example.com'});

    service.getBrandGuidelineForWorkspace(1).subscribe();
    httpMock.expectOne(`${baseUrl}/workspace/1`).flush({
      id: 1,
      name: 'User A Brand',
      workspaceId: 1,
      sourcePdfGcsUris: [],
      colorPalette: ['#1A73E8'],
      status: JobStatus.COMPLETED,
    });
    expect(service.hasCachedWorkspaceGuideline(1)).toBeTrue();

    // Start an in-flight poll for User A, then simulate SPA logout -> User B login.
    (
      service as unknown as {pollBrandGuidelineJob: (id: string) => void}
    ).pollBrandGuidelineJob('700');
    tick(0);
    const userAPoll = httpMock.expectOne(`${baseUrl}/700`);

    localStorage.removeItem('USER_DETAILS');
    localStorage.setItem(
      'USER_DETAILS',
      JSON.stringify({id: 20, email: 'userb@example.com'}),
    );

    // Even direct reads (without WorkspaceSwitcherComponent) detect the storage user change.
    expect(service.hasCachedWorkspaceGuideline(1)).toBeFalse();
    expect(userAPoll.cancelled).toBeTrue();

    // Explicit syncUser for User B stays clean and caches User B separately.
    service.syncUser({id: 20, email: 'userb@example.com'});
    service.getBrandGuidelineForWorkspace(1).subscribe();
    httpMock
      .expectOne(`${baseUrl}/workspace/1`)
      .flush('Not found', {status: 404, statusText: 'Not Found'});
    expect(service.hasCachedWorkspaceGuideline(1)).toBeTrue();
    expect(service.getCachedWorkspaceGuideline(1)).toBeNull();
  }));
});
