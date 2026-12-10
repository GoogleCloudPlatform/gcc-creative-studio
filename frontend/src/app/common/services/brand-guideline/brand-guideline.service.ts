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

import {Injectable} from '@angular/core';
import {HttpClient, HttpErrorResponse, HttpHeaders} from '@angular/common/http';
import {
  BehaviorSubject,
  catchError,
  EMPTY,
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
  BrandGuidelineModel,
  GenerateUploadUrlResponse,
} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {IdentityUser} from '../../../services/workspace/workspace-state.service';

const USER_DETAILS_STORAGE_KEY = 'USER_DETAILS';

@Injectable({
  providedIn: 'root',
})
export class BrandGuidelineService {
  private apiUrl = `${environment.backendURL}/brand-guidelines`;
  private pollingSubscription?: Subscription;

  private readonly activeBrandGuidelineJobSubject =
    new BehaviorSubject<BrandGuidelineModel | null>(null);
  readonly activeBrandGuidelineJob$ =
    this.activeBrandGuidelineJobSubject.asObservable();

  private readonly cachedBrandGuidelineSubject =
    new BehaviorSubject<BrandGuidelineModel | null>(null);
  private readonly workspaceGuidelineCache = new Map<
    number,
    BrandGuidelineModel | null
  >();
  private cacheEpoch = 0;
  private boundUserKey: string | null = null;
  private lastRawStorageUser: string | null = null;
  private readonly cacheClearedSubject = new Subject<void>();
  readonly cacheCleared$ = this.cacheClearedSubject.asObservable();

  constructor(private http: HttpClient) {
    this.lastRawStorageUser = this.readRawStorageUser();
    if (this.lastRawStorageUser) {
      this.boundUserKey = this.parseUserKey(this.lastRawStorageUser);
    }
  }

  private readRawStorageUser(): string | null {
    if (typeof localStorage === 'undefined') {
      return null;
    }
    try {
      return localStorage.getItem(USER_DETAILS_STORAGE_KEY);
    } catch {
      return null;
    }
  }

  private extractUserKey(user: IdentityUser): string | null {
    if (!user) {
      return null;
    }
    if (user.id !== undefined && user.id !== null) {
      return String(user.id);
    }
    const email = user.email?.trim().toLowerCase();
    return email || null;
  }

  private parseUserKey(raw: string | null): string | null {
    if (!raw) {
      return null;
    }
    try {
      return this.extractUserKey(JSON.parse(raw) as IdentityUser);
    } catch {
      return null;
    }
  }

  private transitionBoundUser(nextKey: string | null): void {
    if (nextKey === this.boundUserKey) {
      return;
    }
    this.boundUserKey = nextKey;
    this.stopPolling();
    this.clearActiveJob();
    this.clearCache();
  }

  private reconcileStorageUser(): void {
    const raw = this.readRawStorageUser();
    if (raw === this.lastRawStorageUser) {
      return;
    }
    this.lastRawStorageUser = raw;
    this.transitionBoundUser(this.parseUserKey(raw));
  }

  syncUser(user: IdentityUser): void {
    this.reconcileStorageUser();
    this.transitionBoundUser(this.extractUserKey(user));
  }

  private initiateUpload(
    workspaceId: number,
    filename: string,
    contentType: string,
    size: number,
  ): Observable<GenerateUploadUrlResponse> {
    return this.http.post<GenerateUploadUrlResponse>(
      `${this.apiUrl}/generate-upload-url`,
      {workspaceId, filename, contentType, size}, // 'filename' matches backend DTO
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
  ): Observable<BrandGuidelineModel> {
    return this.http.post<BrandGuidelineModel>(
      `${this.apiUrl}/finalize-upload`,
      {
        workspace_id: workspaceId,
        gcs_uri: gcsUri,
        name,
        original_filename,
      },
    );
  }

  createBrandGuideline(
    workspaceId: number,
    file: File,
    name: string,
  ): Observable<BrandGuidelineModel> {
    this.reconcileStorageUser();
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
            this.finalizeUpload(workspaceId, gcsUri, name, file.name),
          ),
        );
      }),
      tap(initialJob => {
        this.activeBrandGuidelineJobSubject.next(initialJob);
        if (initialJob.status === JobStatus.PROCESSING) {
          this.pollBrandGuidelineJob(initialJob.id.toString());
        }
      }),
    );
  }

  hasCachedWorkspaceGuideline(workspaceId: number): boolean {
    this.reconcileStorageUser();
    return this.workspaceGuidelineCache.has(workspaceId);
  }

  getCachedWorkspaceGuideline(
    workspaceId: number,
  ): BrandGuidelineModel | null | undefined {
    this.reconcileStorageUser();
    return this.workspaceGuidelineCache.get(workspaceId);
  }

  /**
   * Fetches the brand guideline for a specific workspace.
   * @param workspaceId The ID of the workspace.
   * @returns An observable of the brand guideline or null if not found.
   */
  getBrandGuidelineForWorkspace(
    workspaceId: number,
  ): Observable<BrandGuidelineModel | null> {
    this.reconcileStorageUser();
    if (this.workspaceGuidelineCache.has(workspaceId)) {
      return of(this.workspaceGuidelineCache.get(workspaceId) ?? null);
    }

    const requestEpoch = this.cacheEpoch;
    return this.http
      .get<BrandGuidelineModel>(`${this.apiUrl}/workspace/${workspaceId}`)
      .pipe(
        tap(guideline => {
          this.reconcileStorageUser();
          if (
            requestEpoch === this.cacheEpoch &&
            guideline?.status !== JobStatus.PROCESSING
          ) {
            this.workspaceGuidelineCache.set(workspaceId, guideline);
            this.cachedBrandGuidelineSubject.next(guideline);
          }
        }),
        catchError((error: HttpErrorResponse) => {
          this.reconcileStorageUser();
          if (
            requestEpoch === this.cacheEpoch &&
            (error?.status === 404 || error?.status === 400)
          ) {
            this.workspaceGuidelineCache.set(workspaceId, null);
          }
          return of(null);
        }),
      );
  }

  /**
   * Deletes a brand guideline by its ID.
   * @param id The ID of the brand guideline to delete.
   */
  deleteBrandGuideline(id: number): Observable<void> {
    this.reconcileStorageUser();
    // Invalidate cache before and after deletion to close concurrent GET races.
    this.clearCache();
    return this.http
      .delete<void>(`${this.apiUrl}/${id}`)
      .pipe(tap(() => this.clearCache()));
  }

  private pollBrandGuidelineJob(jobId: string) {
    const pollInterval = 30000; // Poll every 30 seconds
    const maxAttempts = 120; // Poll for up to 10 minutes

    this.stopPolling();
    const pollEpoch = this.cacheEpoch;

    this.pollingSubscription = timer(0, pollInterval)
      .pipe(
        take(maxAttempts),
        switchMap(() =>
          this.http.get<BrandGuidelineModel>(
            `${environment.backendURL}/brand-guidelines/${jobId}`,
          ),
        ),
        tap(job => {
          this.reconcileStorageUser();
          if (pollEpoch !== this.cacheEpoch) {
            this.stopPolling();
            return;
          }
          this.activeBrandGuidelineJobSubject.next(job);
          if (
            job.status === JobStatus.COMPLETED ||
            job.status === JobStatus.FAILED
          ) {
            // When the job is done, update or clear cached entry and notify subscribers.
            this.cacheEpoch++;
            if (
              job.status === JobStatus.COMPLETED &&
              typeof job.workspaceId === 'number'
            ) {
              this.workspaceGuidelineCache.set(job.workspaceId, job);
              this.cacheClearedSubject.next();
            } else if (
              job.status === JobStatus.FAILED &&
              typeof job.workspaceId === 'number'
            ) {
              this.workspaceGuidelineCache.delete(job.workspaceId);
              this.cacheClearedSubject.next();
            }
            this.cachedBrandGuidelineSubject.next(job);
            this.stopPolling();
          }
        }),
        catchError((error: HttpErrorResponse) => {
          this.reconcileStorageUser();
          if (pollEpoch !== this.cacheEpoch) {
            this.stopPolling();
            return EMPTY;
          }
          const currentJob = this.activeBrandGuidelineJobSubject.getValue();
          if (currentJob) {
            this.activeBrandGuidelineJobSubject.next({
              ...currentJob,
              status: JobStatus.FAILED,
              errorMessage:
                error.error?.detail || 'Polling failed unexpectedly.',
            });
          }
          this.stopPolling();
          return EMPTY;
        }),
      )
      .subscribe();
  }

  private stopPolling() {
    this.pollingSubscription?.unsubscribe();
  }

  clearActiveJob() {
    this.activeBrandGuidelineJobSubject.next(null);
  }

  /**
   * Manually pushes a temporary "processing" state to the job subject.
   * This is used to provide immediate UI feedback before the backend responds.
   */
  setProcessingState() {
    this.activeBrandGuidelineJobSubject.next({
      status: JobStatus.PROCESSING,
      // Cast to BrandGuidelineModel to satisfy the type checker for the temporary state
    } as BrandGuidelineModel);
  }

  /**
   * Clears the in-memory cache for the brand guideline.
   */
  clearCache() {
    this.cacheEpoch++;
    this.workspaceGuidelineCache.clear();
    this.cachedBrandGuidelineSubject.next(null);
    this.cacheClearedSubject.next();
  }
}
