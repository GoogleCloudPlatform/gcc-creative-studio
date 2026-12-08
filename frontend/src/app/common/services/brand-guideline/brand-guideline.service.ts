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

import {computed, Injectable, signal} from '@angular/core';
import {
  HttpClient,
  HttpErrorResponse,
  HttpHeaders,
  HttpParams,
} from '@angular/common/http';
import {
  BehaviorSubject,
  catchError,
  EMPTY,
  finalize,
  Observable,
  of,
  Subject,
  Subscription,
  switchMap,
  take,
  tap,
  timer,
} from 'rxjs';
import {environment} from '../../../../environments/environment';
import {
  BrandGuidelineCatalogueResponse,
  BrandGuidelineModel,
  BrandGuidelineUploadOptions,
  CreateManualBrandGuidelinePayload,
  GenerateUploadUrlResponse,
  UpdateBrandGuidelinePayload,
} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';

export interface BrandGuidelineCatalogueQuery {
  q?: string;
  category?: string;
  status?: JobStatus;
  limit?: number;
  offset?: number;
}

@Injectable({
  providedIn: 'root',
})
export class BrandGuidelineService {
  private apiUrl = `${environment.backendURL}/brand-guidelines`;
  private readonly pollingSubscriptions = new Map<number, Subscription>();

  private readonly activeBrandGuidelineJobSubject =
    new BehaviorSubject<BrandGuidelineModel | null>(null);
  readonly activeBrandGuidelineJob$ =
    this.activeBrandGuidelineJobSubject.asObservable();

  private readonly cachedBrandGuidelineSubject =
    new BehaviorSubject<BrandGuidelineModel | null>(null);

  private readonly jobFinishedSubject = new Subject<BrandGuidelineModel>();
  readonly jobFinished$ = this.jobFinishedSubject.asObservable();

  readonly catalogueByWorkspace = signal<Record<number, BrandGuidelineModel[]>>(
    {},
  );
  readonly totalCountByWorkspace = signal<Record<number, number>>({});
  readonly processingJobIds = signal<number[]>([]);
  readonly activeProcessingCount = computed(
    () => this.processingJobIds().length,
  );

  constructor(private http: HttpClient) {}

  private initiateUpload(
    workspaceId: number,
    filename: string,
    contentType: string,
    size: number,
  ): Observable<GenerateUploadUrlResponse> {
    return this.http.post<GenerateUploadUrlResponse>(
      `${this.apiUrl}/generate-upload-url`,
      {workspaceId, filename, contentType, size},
    );
  }

  private uploadFileToGCS(signedUrl: string, file: File): Observable<unknown> {
    const headers = new HttpHeaders({'Content-Type': file.type});
    return this.http.put(signedUrl, file, {headers, observe: 'response'});
  }

  private finalizeUpload(
    workspaceId: number,
    gcsUri: string,
    name: string,
    original_filename: string,
    options?: BrandGuidelineUploadOptions,
  ): Observable<BrandGuidelineModel> {
    const body: Record<string, unknown> = {
      workspace_id: workspaceId,
      gcs_uri: gcsUri,
      name,
      original_filename,
    };
    if (options?.description) {
      body['description'] = options.description;
    }
    if (options?.category) {
      body['category'] = options.category;
    }
    if (options?.tags?.length) {
      body['tags'] = options.tags;
    }
    if (options?.isDefault !== undefined && options?.isDefault !== null) {
      body['is_default'] = options.isDefault;
    }
    if (options?.replaceGuidelineId) {
      body['replace_guideline_id'] = options.replaceGuidelineId;
    }
    if (options?.parentGuidelineId) {
      body['parent_guideline_id'] = options.parentGuidelineId;
    }
    if (
      options?.inheritanceModes &&
      Object.keys(options.inheritanceModes).length > 0
    ) {
      body['inheritance_modes'] = options.inheritanceModes;
    }
    return this.http.post<BrandGuidelineModel>(
      `${this.apiUrl}/finalize-upload`,
      body,
    );
  }

  createBrandGuideline(
    workspaceId: number,
    file: File,
    name: string,
    options?: BrandGuidelineUploadOptions,
  ): Observable<BrandGuidelineModel> {
    this.clearCache();
    return this.initiateUpload(
      workspaceId,
      file.name,
      file.type,
      file.size,
    ).pipe(
      switchMap(({uploadUrl, gcsUri}) => {
        return this.uploadFileToGCS(uploadUrl, file).pipe(
          switchMap(() =>
            this.finalizeUpload(workspaceId, gcsUri, name, file.name, options),
          ),
        );
      }),
      tap(initialJob => {
        // Keep any replaced kit visible until the replacement completes in the worker.
        this.upsertCatalogueItem(workspaceId, initialJob);
        this.totalCountByWorkspace.update(current => ({
          ...current,
          [workspaceId]: (current[workspaceId] ?? 0) + 1,
        }));
        this.activeBrandGuidelineJobSubject.next(initialJob);
        if (initialJob.status === JobStatus.PROCESSING && initialJob.id) {
          this.pollBrandGuidelineJob(
            initialJob.id,
            workspaceId,
            options?.replaceGuidelineId ?? undefined,
          );
        }
      }),
    );
  }

  listBrandGuidelinesForWorkspace(
    workspaceId: number,
    query?: BrandGuidelineCatalogueQuery,
  ): Observable<BrandGuidelineCatalogueResponse> {
    let params = new HttpParams();
    if (query?.q) {
      params = params.set('q', query.q);
    }
    if (query?.category) {
      params = params.set('category', query.category);
    }
    if (query?.status) {
      params = params.set('status', query.status);
    }
    if (query?.limit !== undefined) {
      params = params.set('limit', String(query.limit));
    }
    if (query?.offset !== undefined) {
      params = params.set('offset', String(query.offset));
    }

    const isUnfilteredFirstPage =
      !query?.q &&
      !query?.category &&
      !query?.status &&
      (!query?.offset || query.offset === 0);

    return this.http
      .get<BrandGuidelineCatalogueResponse>(
        `${this.apiUrl}/workspace/${workspaceId}/catalogue`,
        {params},
      )
      .pipe(
        tap(response => {
          const items = response.data ?? [];
          if (isUnfilteredFirstPage) {
            this.catalogueByWorkspace.update(current => ({
              ...current,
              [workspaceId]: this.sortCatalogueItems(items),
            }));
            this.totalCountByWorkspace.update(current => ({
              ...current,
              [workspaceId]: response.count,
            }));
          }
          // Resume polling for any in-flight processing items returned by the server.
          for (const item of items) {
            if (
              item.status === JobStatus.PROCESSING &&
              item.id &&
              !this.pollingSubscriptions.has(item.id)
            ) {
              this.pollBrandGuidelineJob(item.id, workspaceId);
            }
          }
        }),
      );
  }

  getCachedCatalogueForWorkspace(workspaceId: number): BrandGuidelineModel[] {
    return this.catalogueByWorkspace()[workspaceId] ?? [];
  }

  getBrandGuidelineById(id: number): Observable<BrandGuidelineModel> {
    return this.http.get<BrandGuidelineModel>(`${this.apiUrl}/${id}`).pipe(
      tap(guideline => {
        if (guideline.workspaceId) {
          this.upsertCatalogueItem(guideline.workspaceId, guideline);
        }
      }),
    );
  }

  /**
   * Fetches the default (or latest) brand guideline for a specific workspace.
   */
  getBrandGuidelineForWorkspace(
    workspaceId: number,
  ): Observable<BrandGuidelineModel | null> {
    const cachedGuideline = this.cachedBrandGuidelineSubject.getValue();
    if (cachedGuideline && cachedGuideline.workspaceId === workspaceId) {
      return of(cachedGuideline);
    }

    return this.http
      .get<BrandGuidelineModel>(`${this.apiUrl}/workspace/${workspaceId}`)
      .pipe(
        tap(guideline => this.cachedBrandGuidelineSubject.next(guideline)),
        catchError(() => of(null)),
      );
  }

  setDefaultBrandGuideline(id: number): Observable<BrandGuidelineModel> {
    this.clearCache();
    return this.http
      .post<BrandGuidelineModel>(`${this.apiUrl}/${id}/set-default`, {})
      .pipe(
        tap(updated => {
          if (updated.workspaceId) {
            this.catalogueByWorkspace.update(current => {
              const list = current[updated.workspaceId] ?? [];
              const nextList = this.sortCatalogueItems(
                list.map(item =>
                  item.id === updated.id
                    ? {...item, ...updated, isDefault: true}
                    : {...item, isDefault: false},
                ),
              );
              return {...current, [updated.workspaceId]: nextList};
            });
          }
          this.cachedBrandGuidelineSubject.next(updated);
        }),
      );
  }

  createManualBrandGuideline(
    payload: CreateManualBrandGuidelinePayload,
  ): Observable<BrandGuidelineModel> {
    const body: Record<string, unknown> = {
      workspace_id: payload.workspaceId,
      name: payload.name,
    };
    if (payload.description !== undefined) {
      body['description'] = payload.description;
    }
    if (payload.category !== undefined) {
      body['category'] = payload.category;
    }
    if (payload.tags !== undefined) {
      body['tags'] = payload.tags;
    }
    if (payload.colorPalette !== undefined) {
      body['color_palette'] = payload.colorPalette;
    }
    if (payload.toneOfVoiceSummary !== undefined) {
      body['tone_of_voice_summary'] = payload.toneOfVoiceSummary;
    }
    if (payload.visualStyleSummary !== undefined) {
      body['visual_style_summary'] = payload.visualStyleSummary;
    }
    if (payload.brandDonts !== undefined) {
      body['brand_donts'] = payload.brandDonts;
    }
    if (payload.imageGuidance !== undefined) {
      body['image_guidance'] = payload.imageGuidance;
    }
    if (payload.videoGuidance !== undefined) {
      body['video_guidance'] = payload.videoGuidance;
    }
    if (payload.audioGuidance !== undefined) {
      body['audio_guidance'] = payload.audioGuidance;
    }
    if (payload.copyGuidance !== undefined) {
      body['copy_guidance'] = payload.copyGuidance;
    }
    if (payload.isDefault !== undefined && payload.isDefault !== null) {
      body['is_default'] = payload.isDefault;
    }
    if (payload.parentGuidelineId) {
      body['parent_guideline_id'] = payload.parentGuidelineId;
    }
    if (
      payload.inheritanceModes &&
      Object.keys(payload.inheritanceModes).length > 0
    ) {
      body['inheritance_modes'] = payload.inheritanceModes;
    }

    return this.http
      .post<BrandGuidelineModel>(`${this.apiUrl}/manual`, body)
      .pipe(
        tap(created => {
          const wsId = created.workspaceId ?? payload.workspaceId;
          this.upsertCatalogueItem(wsId, created);
          if (created.parentGuidelineId) {
            this.adjustParentChildCount(wsId, created.parentGuidelineId, 1);
          }
          this.totalCountByWorkspace.update(current => ({
            ...current,
            [wsId]: (current[wsId] ?? 0) + 1,
          }));
          if (created.isDefault) {
            this.cachedBrandGuidelineSubject.next(created);
          }
        }),
      );
  }

  updateBrandGuideline(
    id: number,
    payload: UpdateBrandGuidelinePayload,
  ): Observable<BrandGuidelineModel> {
    const body: Record<string, unknown> = {};
    if (payload.name !== undefined) {
      body['name'] = payload.name;
    }
    if (payload.description !== undefined) {
      body['description'] = payload.description;
    }
    if (payload.category !== undefined) {
      body['category'] = payload.category;
    }
    if (payload.tags !== undefined) {
      body['tags'] = payload.tags;
    }
    if (payload.colorPalette !== undefined) {
      body['color_palette'] = payload.colorPalette;
    }
    if (payload.toneOfVoiceSummary !== undefined) {
      body['tone_of_voice_summary'] = payload.toneOfVoiceSummary;
    }
    if (payload.visualStyleSummary !== undefined) {
      body['visual_style_summary'] = payload.visualStyleSummary;
    }
    if (payload.brandDonts !== undefined) {
      body['brand_donts'] = payload.brandDonts;
    }
    if (payload.imageGuidance !== undefined) {
      body['image_guidance'] = payload.imageGuidance;
    }
    if (payload.videoGuidance !== undefined) {
      body['video_guidance'] = payload.videoGuidance;
    }
    if (payload.audioGuidance !== undefined) {
      body['audio_guidance'] = payload.audioGuidance;
    }
    if (payload.copyGuidance !== undefined) {
      body['copy_guidance'] = payload.copyGuidance;
    }
    if (payload.inheritanceModes !== undefined) {
      body['inheritance_modes'] = payload.inheritanceModes;
    }

    return this.http
      .patch<BrandGuidelineModel>(`${this.apiUrl}/${id}`, body)
      .pipe(
        tap(updated => {
          if (updated.workspaceId) {
            this.upsertCatalogueItem(updated.workspaceId, updated);
          }
          const cached = this.cachedBrandGuidelineSubject.getValue();
          if (cached?.id === updated.id || updated.isDefault) {
            this.cachedBrandGuidelineSubject.next(updated);
          }
        }),
      );
  }

  detachBrandGuideline(
    id: number,
    previousParentId?: number | null,
  ): Observable<BrandGuidelineModel> {
    this.clearCache();
    return this.http
      .post<BrandGuidelineModel>(`${this.apiUrl}/${id}/detach`, {})
      .pipe(
        tap(detached => {
          if (detached.workspaceId) {
            this.upsertCatalogueItem(detached.workspaceId, detached);
            if (previousParentId) {
              this.adjustParentChildCount(
                detached.workspaceId,
                previousParentId,
                -1,
              );
            }
          }
          const cached = this.cachedBrandGuidelineSubject.getValue();
          if (cached?.id === detached.id || detached.isDefault) {
            this.cachedBrandGuidelineSubject.next(detached);
          }
        }),
      );
  }

  /**
   * Deletes a brand guideline by its ID.
   */
  deleteBrandGuideline(id: number, workspaceId?: number): Observable<void> {
    this.clearCache();
    this.stopPollingJob(id);
    return this.http.delete<void>(`${this.apiUrl}/${id}`).pipe(
      tap(() => {
        if (workspaceId !== undefined) {
          const before = this.catalogueByWorkspace()[workspaceId] ?? [];
          const removed = before.find(item => item.id === id);
          const after = before.filter(item => item.id !== id);
          this.catalogueByWorkspace.update(current => ({
            ...current,
            [workspaceId]: after,
          }));
          if (removed?.parentGuidelineId) {
            this.adjustParentChildCount(
              workspaceId,
              removed.parentGuidelineId,
              -1,
            );
          }
          if (after.length < before.length) {
            this.totalCountByWorkspace.update(current => ({
              ...current,
              [workspaceId]: Math.max(0, (current[workspaceId] ?? 1) - 1),
            }));
          }
        } else {
          this.catalogueByWorkspace.update(current => {
            const next: Record<number, BrandGuidelineModel[]> = {};
            for (const [wsKey, list] of Object.entries(current)) {
              next[Number(wsKey)] = list.filter(item => item.id !== id);
            }
            return next;
          });
        }
      }),
    );
  }

  private sortCatalogueItems(
    items: BrandGuidelineModel[],
  ): BrandGuidelineModel[] {
    return [...items].sort((a, b) => {
      const defDiff = Number(!!b.isDefault) - Number(!!a.isDefault);
      if (defDiff !== 0) {
        return defDiff;
      }
      const timeA = a.createdAt ? Date.parse(a.createdAt) : 0;
      const timeB = b.createdAt ? Date.parse(b.createdAt) : 0;
      if (!Number.isNaN(timeA) && !Number.isNaN(timeB) && timeB !== timeA) {
        return timeB - timeA;
      }
      return (b.id ?? 0) - (a.id ?? 0);
    });
  }

  private adjustParentChildCount(
    workspaceId: number,
    parentId: number,
    delta: number,
  ): void {
    this.catalogueByWorkspace.update(current => {
      const list = current[workspaceId];
      if (!list) {
        return current;
      }
      return {
        ...current,
        [workspaceId]: list.map(item =>
          item.id === parentId
            ? {...item, childCount: Math.max(0, (item.childCount ?? 0) + delta)}
            : item,
        ),
      };
    });
  }

  private upsertCatalogueItem(
    workspaceId: number,
    item: BrandGuidelineModel,
    replacedId?: number,
  ): void {
    this.catalogueByWorkspace.update(current => {
      const existing = (current[workspaceId] ?? []).filter(
        g => g.id !== item.id && g.id !== replacedId,
      );
      const normalized = item.isDefault
        ? existing.map(g => ({...g, isDefault: false}))
        : existing;
      const next = this.sortCatalogueItems([item, ...normalized]);
      return {...current, [workspaceId]: next};
    });
  }

  private addProcessingId(jobId: number): void {
    this.processingJobIds.update(ids =>
      ids.includes(jobId) ? ids : [...ids, jobId],
    );
  }

  private removeProcessingId(jobId: number): void {
    this.processingJobIds.update(ids => ids.filter(id => id !== jobId));
  }

  private pollBrandGuidelineJob(
    jobId: number,
    workspaceId: number,
    replacedGuidelineId?: number,
  ) {
    const pollInterval = 15000; // Poll every 15 seconds
    const maxAttempts = 80; // Poll for up to 20 minutes

    this.stopPollingJob(jobId);
    this.addProcessingId(jobId);

    const sub = timer(pollInterval, pollInterval)
      .pipe(
        take(maxAttempts),
        switchMap(() =>
          this.http.get<BrandGuidelineModel>(`${this.apiUrl}/${jobId}`),
        ),
        tap(job => {
          const shouldRemoveReplaced =
            job.status === JobStatus.COMPLETED
              ? replacedGuidelineId
              : undefined;
          this.upsertCatalogueItem(workspaceId, job, shouldRemoveReplaced);
          if (shouldRemoveReplaced !== undefined) {
            this.totalCountByWorkspace.update(current => ({
              ...current,
              [workspaceId]: Math.max(0, (current[workspaceId] ?? 1) - 1),
            }));
          }
          this.activeBrandGuidelineJobSubject.next(job);
          if (
            job.status === JobStatus.COMPLETED ||
            job.status === JobStatus.FAILED
          ) {
            if (job.isDefault) {
              this.cachedBrandGuidelineSubject.next(job);
            }
            this.stopPollingJob(jobId);
            this.jobFinishedSubject.next(job);
          }
        }),
        catchError((error: HttpErrorResponse) => {
          const failedJob = {
            id: jobId,
            workspaceId,
            status: JobStatus.FAILED,
            errorMessage: error.error?.detail || 'Polling failed unexpectedly.',
          } as BrandGuidelineModel;
          this.activeBrandGuidelineJobSubject.next(failedJob);
          this.stopPollingJob(jobId);
          this.jobFinishedSubject.next(failedJob);
          return EMPTY;
        }),
        finalize(() => {
          this.pollingSubscriptions.delete(jobId);
          this.removeProcessingId(jobId);
        }),
      )
      .subscribe();

    if (!sub.closed) {
      this.pollingSubscriptions.set(jobId, sub);
    }
  }

  private stopPollingJob(jobId: number) {
    const existing = this.pollingSubscriptions.get(jobId);
    if (existing) {
      existing.unsubscribe();
      this.pollingSubscriptions.delete(jobId);
    }
    this.removeProcessingId(jobId);
  }

  clearActiveJob() {
    this.activeBrandGuidelineJobSubject.next(null);
  }

  /**
   * Manually pushes a temporary "processing" state to the job subject.
   */
  setProcessingState() {
    this.activeBrandGuidelineJobSubject.next({
      status: JobStatus.PROCESSING,
    } as BrandGuidelineModel);
  }

  /**
   * Clears the in-memory cache for the brand guideline.
   */
  clearCache(workspaceId?: number) {
    this.cachedBrandGuidelineSubject.next(null);
    if (workspaceId !== undefined) {
      this.catalogueByWorkspace.update(current => {
        const next = {...current};
        delete next[workspaceId];
        return next;
      });
    }
  }
}
