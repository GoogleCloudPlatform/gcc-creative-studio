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
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import {provideHttpClient} from '@angular/common/http';
import {fakeAsync, TestBed, tick} from '@angular/core/testing';
import {environment} from '../../../../environments/environment';
import {
  BrandGuidelineCatalogueResponse,
  BrandGuidelineModel,
} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {BrandGuidelineService} from './brand-guideline.service';

describe('BrandGuidelineService', () => {
  const apiUrl = `${environment.backendURL}/brand-guidelines`;

  let service: BrandGuidelineService;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        BrandGuidelineService,
      ],
    });
    service = TestBed.inject(BrandGuidelineService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
  });

  it('caches catalogue items sorted deterministically, tracks server totalCount, and avoids card reordering across polls', fakeAsync(() => {
    const kitOlderProc: BrandGuidelineModel = {
      id: 10,
      name: 'Older Proc',
      workspaceId: 5,
      isDefault: false,
      status: JobStatus.PROCESSING,
      createdAt: '2026-11-30T10:00:00Z',
      colorPalette: [],
      sourcePdfGcsUris: ['gs://b/10.pdf'],
    };
    const kitNewerProc: BrandGuidelineModel = {
      id: 11,
      name: 'Newer Proc',
      workspaceId: 5,
      isDefault: false,
      status: JobStatus.PROCESSING,
      createdAt: '2026-11-30T11:00:00Z',
      colorPalette: [],
      sourcePdfGcsUris: ['gs://b/11.pdf'],
    };
    const kitDefault: BrandGuidelineModel = {
      id: 9,
      name: 'Default Kit',
      workspaceId: 5,
      isDefault: true,
      status: JobStatus.COMPLETED,
      createdAt: '2026-11-29T10:00:00Z',
      colorPalette: ['#112233'],
      sourcePdfGcsUris: ['gs://b/9.pdf'],
    };

    const response: BrandGuidelineCatalogueResponse = {
      data: [kitOlderProc, kitDefault, kitNewerProc],
      count: 142,
      page: 1,
      pageSize: 100,
      totalPages: 2,
    };

    service.listBrandGuidelinesForWorkspace(5, {limit: 100}).subscribe();
    const listReq = httpMock.expectOne(
      `${apiUrl}/workspace/5/catalogue?limit=100`,
    );
    listReq.flush(response);

    expect(service.totalCountByWorkspace()[5]).toBe(142);
    expect(service.catalogueByWorkspace()[5].map(k => k.id)).toEqual([
      9, 11, 10,
    ]);
    expect(service.activeProcessingCount()).toBe(2);

    // Poll tick fires for both processing kits; card order must remain [9, 11, 10].
    tick(15000);
    httpMock.expectOne(`${apiUrl}/10`).flush(kitOlderProc);
    httpMock.expectOne(`${apiUrl}/11`).flush(kitNewerProc);
    expect(service.catalogueByWorkspace()[5].map(k => k.id)).toEqual([
      9, 11, 10,
    ]);

    // Finish both so no timers remain pending.
    tick(15000);
    httpMock
      .expectOne(`${apiUrl}/10`)
      .flush({...kitOlderProc, status: JobStatus.COMPLETED});
    httpMock
      .expectOne(`${apiUrl}/11`)
      .flush({...kitNewerProc, status: JobStatus.COMPLETED});
    expect(service.activeProcessingCount()).toBe(0);
  }));

  it('cleans up polling state after the 20-minute cap so a later refresh can resume polling', fakeAsync(() => {
    const stuckKit: BrandGuidelineModel = {
      id: 50,
      name: 'Long Extraction',
      workspaceId: 5,
      isDefault: false,
      status: JobStatus.PROCESSING,
      createdAt: '2026-11-30T10:00:00Z',
      colorPalette: [],
      sourcePdfGcsUris: ['gs://b/50.pdf'],
    };

    service.listBrandGuidelinesForWorkspace(5).subscribe();
    httpMock.expectOne(`${apiUrl}/workspace/5/catalogue`).flush({
      data: [stuckKit],
      count: 1,
      page: 1,
      pageSize: 24,
      totalPages: 1,
    });
    expect(service.activeProcessingCount()).toBe(1);

    // Advance through all 80 poll attempts (20 minutes).
    for (let i = 0; i < 80; i++) {
      tick(15000);
      httpMock.expectOne(`${apiUrl}/50`).flush(stuckKit);
    }

    // After maxAttempts, finalize() must clear processingJobIds and pollingSubscriptions.
    expect(service.activeProcessingCount()).toBe(0);

    // Reloading the catalogue resumes polling for the still-processing kit.
    service.listBrandGuidelinesForWorkspace(5).subscribe();
    httpMock.expectOne(`${apiUrl}/workspace/5/catalogue`).flush({
      data: [stuckKit],
      count: 1,
      page: 1,
      pageSize: 24,
      totalPages: 1,
    });
    expect(service.activeProcessingCount()).toBe(1);

    // Cleanly complete on next tick.
    tick(15000);
    httpMock
      .expectOne(`${apiUrl}/50`)
      .flush({...stuckKit, status: JobStatus.COMPLETED});
    expect(service.activeProcessingCount()).toBe(0);
  }));

  it('keeps replaced kit visible until replacement completes, then swaps it out', fakeAsync(() => {
    const oldKit: BrandGuidelineModel = {
      id: 20,
      name: 'Old Core',
      workspaceId: 5,
      isDefault: true,
      status: JobStatus.COMPLETED,
      createdAt: '2026-11-29T10:00:00Z',
      colorPalette: ['#000000'],
      sourcePdfGcsUris: ['gs://b/old.pdf'],
    };
    service.catalogueByWorkspace.set({5: [oldKit]});
    service.totalCountByWorkspace.set({5: 1});

    const file = new File(['pdf'], 'new.pdf', {type: 'application/pdf'});
    service
      .createBrandGuideline(5, file, 'New Core', {
        replaceGuidelineId: 20,
        isDefault: true,
      })
      .subscribe();

    httpMock.expectOne(`${apiUrl}/generate-upload-url`).flush({
      uploadUrl: 'https://gcs/signed-put',
      gcsUri: 'gs://b/new.pdf',
    });
    httpMock.expectOne('https://gcs/signed-put').flush(null);

    const placeholder: BrandGuidelineModel = {
      id: 21,
      name: 'New Core',
      workspaceId: 5,
      isDefault: false,
      status: JobStatus.PROCESSING,
      createdAt: '2026-11-30T12:00:00Z',
      colorPalette: [],
      sourcePdfGcsUris: ['gs://b/new.pdf'],
    };
    const finReq = httpMock.expectOne(`${apiUrl}/finalize-upload`);
    expect(finReq.request.body.replace_guideline_id).toBe(20);
    expect(finReq.request.body.is_default).toBe(true);
    finReq.flush(placeholder);

    // Both old kit and processing replacement are visible while extracting.
    expect(service.catalogueByWorkspace()[5].map(k => k.id)).toEqual([20, 21]);

    // Once COMPLETED, old kit #20 is removed and total count returns to 1.
    tick(15000);
    httpMock
      .expectOne(`${apiUrl}/21`)
      .flush({...placeholder, status: JobStatus.COMPLETED, isDefault: true});

    expect(service.catalogueByWorkspace()[5].map(k => k.id)).toEqual([21]);
    expect(service.catalogueByWorkspace()[5][0].isDefault).toBeTrue();
    expect(service.totalCountByWorkspace()[5]).toBe(1);
  }));

  it('updates cache cleanly on setDefaultBrandGuideline and deleteBrandGuideline', () => {
    const kitA: BrandGuidelineModel = {
      id: 1,
      name: 'A',
      workspaceId: 5,
      isDefault: true,
      status: JobStatus.COMPLETED,
      createdAt: '2026-11-29T10:00:00Z',
      colorPalette: [],
      sourcePdfGcsUris: [],
    };
    const kitB: BrandGuidelineModel = {
      id: 2,
      name: 'B',
      workspaceId: 5,
      isDefault: false,
      status: JobStatus.COMPLETED,
      createdAt: '2026-11-30T10:00:00Z',
      colorPalette: [],
      sourcePdfGcsUris: [],
    };
    service.catalogueByWorkspace.set({5: [kitA, kitB]});
    service.totalCountByWorkspace.set({5: 2});

    service.setDefaultBrandGuideline(2).subscribe();
    httpMock
      .expectOne(`${apiUrl}/2/set-default`)
      .flush({...kitB, isDefault: true});

    expect(service.catalogueByWorkspace()[5].map(k => k.id)).toEqual([2, 1]);
    expect(service.catalogueByWorkspace()[5][0].isDefault).toBeTrue();
    expect(service.catalogueByWorkspace()[5][1].isDefault).toBeFalse();

    service.deleteBrandGuideline(1, 5).subscribe();
    httpMock.expectOne(`${apiUrl}/1`).flush(null);
    expect(service.catalogueByWorkspace()[5].map(k => k.id)).toEqual([2]);
    expect(service.totalCountByWorkspace()[5]).toBe(1);
  });

  it('creates manual brand guideline via POST /manual and updates catalogue signals', () => {
    service.catalogueByWorkspace.set({5: []});
    service.totalCountByWorkspace.set({5: 0});

    service
      .createManualBrandGuideline({
        workspaceId: 5,
        name: 'Manual Core',
        category: 'Core Brand',
        description: 'Direct palette',
        tags: ['core'],
        colorPalette: ['#1A73E8'],
        brandDonts: ['neon colors'],
        visualStyleSummary: 'Bright minimalist studio photography.',
        toneOfVoiceSummary: null,
        imageGuidance: 'Editorial studio photography.',
        videoGuidance: 'Slow cinematic dolly.',
        audioGuidance: null,
        copyGuidance: 'Short active copy.',
        isDefault: true,
      })
      .subscribe();

    const req = httpMock.expectOne(`${apiUrl}/manual`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({
      workspace_id: 5,
      name: 'Manual Core',
      category: 'Core Brand',
      description: 'Direct palette',
      tags: ['core'],
      color_palette: ['#1A73E8'],
      brand_donts: ['neon colors'],
      visual_style_summary: 'Bright minimalist studio photography.',
      tone_of_voice_summary: null,
      image_guidance: 'Editorial studio photography.',
      video_guidance: 'Slow cinematic dolly.',
      audio_guidance: null,
      copy_guidance: 'Short active copy.',
      is_default: true,
    });

    req.flush({
      id: 90,
      name: 'Manual Core',
      workspaceId: 5,
      isDefault: true,
      status: JobStatus.COMPLETED,
      colorPalette: ['#1A73E8'],
      sourcePdfGcsUris: [],
      visualStyleSummary: 'Bright minimalist studio photography.',
    } as BrandGuidelineModel);

    expect(service.catalogueByWorkspace()[5].map(k => k.id)).toEqual([90]);
    expect(service.totalCountByWorkspace()[5]).toBe(1);
  });

  it('updates brand guideline inline via PATCH /:id and updates catalogue signals in place', () => {
    const existing: BrandGuidelineModel = {
      id: 40,
      name: 'Original Name',
      workspaceId: 5,
      isDefault: true,
      status: JobStatus.COMPLETED,
      colorPalette: ['#000000'],
      sourcePdfGcsUris: ['gs://b/doc.pdf'],
      visualStyleSummary: 'Old visual',
    };
    service.catalogueByWorkspace.set({5: [existing]});

    service
      .updateBrandGuideline(40, {
        name: 'Updated Name',
        colorPalette: ['#FFFFFF'],
        brandDonts: ['clutter'],
        visualStyleSummary: 'Refined visual',
        imageGuidance: 'Refined image directive',
      })
      .subscribe();

    const req = httpMock.expectOne(`${apiUrl}/40`);
    expect(req.request.method).toBe('PATCH');
    expect(req.request.body).toEqual({
      name: 'Updated Name',
      color_palette: ['#FFFFFF'],
      brand_donts: ['clutter'],
      visual_style_summary: 'Refined visual',
      image_guidance: 'Refined image directive',
    });

    req.flush({
      ...existing,
      name: 'Updated Name',
      colorPalette: ['#FFFFFF'],
      visualStyleSummary: 'Refined visual',
    });

    expect(service.catalogueByWorkspace()[5][0].name).toBe('Updated Name');
    expect(service.catalogueByWorkspace()[5][0].colorPalette).toEqual([
      '#FFFFFF',
    ]);
  });
});
