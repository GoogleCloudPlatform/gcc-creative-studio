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

import {HttpClient} from '@angular/common/http';
import {Injectable, OnDestroy} from '@angular/core';
import {MatSnackBar} from '@angular/material/snack-bar';
import {
  BehaviorSubject,
  catchError,
  EMPTY,
  forkJoin,
  map,
  Observable,
  of,
  Subscription,
  switchMap,
  tap,
  timer,
} from 'rxjs';
import {environment} from '../../../environments/environment';
import {
  isNanoBanana3Model,
  MODEL_CONFIGS,
  NANO_BANANA_3_MODEL_ID,
} from '../../common/config/model-config';
import {JobStatus, MediaItem} from '../../common/models/media-item.model';
import {
  CleanUpscaleRequest,
  CleanUpscaleResponse,
  ImagenRequest,
  VeoRequest,
} from '../../common/models/search.model';
import {clampResolutionForModel} from '../image-state.service';
import {
  handleErrorSnackbar,
  handleSuccessSnackbar,
} from '../../utils/handleMessageSnackbar';

export interface ConcatenationInput {
  id: number;
  type: 'media_item' | 'source_asset';
}
export interface ConcatenateVideosDto {
  workspaceId: number;
  parentMediaItemId?: number | null;
  name: string;
  inputs: ConcatenationInput[];
  aspectRatio: string;
}

const NB3_ONLY_IMAGEN_FIELDS: ReadonlyArray<keyof ImagenRequest> = [
  'background',
  'outputFormat',
  'thinkingLevel',
  'imageSearch',
  'urlContext',
  'ultraHighReferenceDetail',
];

@Injectable({
  providedIn: 'root',
})
export class SearchService implements OnDestroy {
  private activeVideoJob = new BehaviorSubject<MediaItem | null>(null);
  public activeVideoJob$ = this.activeVideoJob.asObservable();
  private videoPollingSubscription: Subscription | null = null;

  private activeImageJob = new BehaviorSubject<MediaItem | null>(null);
  public activeImageJob$ = this.activeImageJob.asObservable();
  private imagePollingSubscription: Subscription | null = null;

  private activeAudioJob = new BehaviorSubject<MediaItem | null>(null);
  public activeAudioJob$ = this.activeAudioJob.asObservable();
  private audioPollingSubscription: Subscription | null = null;

  // Persisted prompts
  imagePrompt = '';
  videoPrompt = '';

  private activeVtoJob = new BehaviorSubject<MediaItem | null>(null);
  public activeVtoJob$ = this.activeVtoJob.asObservable();
  private vtoPollingSubscription: Subscription | null = null;

  private activeCleanUpscaleJob = new BehaviorSubject<MediaItem | null>(null);
  public activeCleanUpscaleJob$ = this.activeCleanUpscaleJob.asObservable();
  private cleanUpscalePollingSubscription: Subscription | null = null;

  constructor(
    private http: HttpClient,
    private _snackBar: MatSnackBar,
  ) {}

  ngOnDestroy(): void {
    this.stopImagenPolling();
    this.stopVeoPolling();
    this.stopVtoPolling();
    this.stopAudioPolling();
    this.stopCleanUpscalePolling();
  }

  sanitizeImagenRequest(searchRequest: ImagenRequest): ImagenRequest {
    const cleaned: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(searchRequest)) {
      if (value !== undefined) {
        cleaned[key] = value;
      }
    }
    const payload = cleaned as ImagenRequest;
    if (payload.negativePrompt === null) {
      payload.negativePrompt = '';
    }
    if (!payload.sourceAssetIds?.length) {
      delete payload.sourceAssetIds;
    }
    if (!payload.sourceMediaItems?.length) {
      delete payload.sourceMediaItems;
    }
    if (payload.folderId === null) {
      delete payload.folderId;
    }
    if (payload.parentMediaItemId === null) {
      delete payload.parentMediaItemId;
    }

    const isNb3 = isNanoBanana3Model(payload.generationModel);
    if (!isNb3) {
      for (const field of NB3_ONLY_IMAGEN_FIELDS) {
        delete payload[field];
      }
      const cfg = MODEL_CONFIGS.find(
        m => m.type === 'IMAGE' && m.value === payload.generationModel,
      );
      if (cfg && !cfg.capabilities.supportsGoogleSearch) {
        delete payload.googleSearch;
      }
      if (payload.resolution !== undefined) {
        payload.resolution = clampResolutionForModel(
          payload.generationModel,
          payload.resolution,
        );
      }
      return payload;
    }

    payload.generationModel = NANO_BANANA_3_MODEL_ID;
    delete payload.externalUrl;

    if (typeof payload.background === 'string') {
      const bg = payload.background.trim().toUpperCase();
      if (bg === 'AUTO' || bg === 'OPAQUE' || bg === 'TRANSPARENT') {
        payload.background = bg;
      } else if (!bg) {
        delete payload.background;
      }
    } else if (payload.background === null) {
      delete payload.background;
    }

    const rawFormat =
      typeof payload.outputFormat === 'string'
        ? payload.outputFormat.trim().toUpperCase()
        : '';
    if (rawFormat === 'PNG' || rawFormat === 'IMAGE/PNG') {
      payload.outputFormat = 'PNG';
    } else if (
      rawFormat === 'JPEG' ||
      rawFormat === 'JPG' ||
      rawFormat === 'IMAGE/JPEG'
    ) {
      payload.outputFormat = 'JPEG';
    } else if (!rawFormat || rawFormat === 'AUTO') {
      delete payload.outputFormat;
    }

    if (payload.background === 'TRANSPARENT') {
      payload.outputFormat = 'PNG';
    }

    if (typeof payload.thinkingLevel === 'string') {
      const tl = payload.thinkingLevel.trim().toUpperCase();
      if (
        tl === 'MINIMAL' ||
        tl === 'LOW' ||
        tl === 'MEDIUM' ||
        tl === 'HIGH'
      ) {
        payload.thinkingLevel = tl;
      } else {
        delete payload.thinkingLevel;
      }
    } else if (payload.thinkingLevel === null) {
      delete payload.thinkingLevel;
    }

    if (payload.resolution === '8K' && (payload.numberOfMedia ?? 1) > 1) {
      payload.numberOfMedia = 1;
    }

    return payload;
  }

  searchImagen(searchRequest: ImagenRequest) {
    const searchURL = `${environment.backendURL}/images/generate-images`;
    return this.http
      .post(searchURL, this.sanitizeImagenRequest(searchRequest))
      .pipe(map(response => response as MediaItem));
  }

  startCleanUpscale(
    req: CleanUpscaleRequest,
  ): Observable<CleanUpscaleResponse> {
    const body: CleanUpscaleRequest = {
      workspaceId: req.workspaceId,
      targetResolution: req.targetResolution,
      ...(req.mediaItemIds?.length ? {mediaItemIds: req.mediaItemIds} : {}),
      ...(req.sourceMediaItems?.length
        ? {sourceMediaItems: req.sourceMediaItems}
        : {}),
      ...(req.sourceAssetIds?.length
        ? {sourceAssetIds: req.sourceAssetIds}
        : {}),
      ...(req.inlineImagesBase64?.length
        ? {inlineImagesBase64: req.inlineImagesBase64}
        : {}),
      ...(req.folderId !== undefined && req.folderId !== null
        ? {folderId: req.folderId}
        : {}),
      ...(req.parentMediaItemId !== undefined && req.parentMediaItemId !== null
        ? {parentMediaItemId: req.parentMediaItemId}
        : {}),
    };
    return this.http.post<CleanUpscaleResponse>(
      `${environment.backendURL}/images/clean-upscale`,
      body,
    );
  }

  startCleanUpscaleJob(
    req: CleanUpscaleRequest,
  ): Observable<CleanUpscaleResponse> {
    return this.startCleanUpscale(req).pipe(
      tap(response => {
        const initialItem = response.items?.[0];
        if (!initialItem) {
          this.stopCleanUpscalePolling();
          const msg = 'Upscale job started without an output item.';
          const failedItem = {
            id: 0,
            gcsUris: [],
            status: JobStatus.FAILED,
            errorMessage: msg,
            error_message: msg,
          } as MediaItem;
          this.activeCleanUpscaleJob.next(failedItem);
          this.notifyCleanUpscaleCompletion(failedItem);
          return;
        }
        this.activeCleanUpscaleJob.next(initialItem);
        this.startCleanUpscalePolling(initialItem);
      }),
    );
  }

  clearActiveCleanUpscaleJob(): void {
    this.stopCleanUpscalePolling();
    this.activeCleanUpscaleJob.next(null);
  }

  private notifyCleanUpscaleCompletion(item: MediaItem): void {
    if (item.status === JobStatus.COMPLETED) {
      handleSuccessSnackbar(this._snackBar, 'Your upscaled image is ready!');
    } else if (item.status === JobStatus.FAILED) {
      const errorMsg =
        item.errorMessage || item.error_message || 'Upscale failed';
      handleErrorSnackbar(
        this._snackBar,
        {message: errorMsg},
        `Upscale failed: ${errorMsg}`,
      );
    } else if (item.status === JobStatus.STOPPED) {
      const stopMsg =
        item.errorMessage || item.error_message || 'Upscale job was stopped.';
      handleErrorSnackbar(this._snackBar, {message: stopMsg}, stopMsg);
    }
  }

  private startCleanUpscalePolling(initialItem: MediaItem): void {
    this.stopCleanUpscalePolling();

    if (this.isTerminalJobStatus(initialItem.status)) {
      this.notifyCleanUpscaleCompletion(initialItem);
      return;
    }

    let consecutiveErrors = 0;
    this.cleanUpscalePollingSubscription = timer(2000, 5000)
      .pipe(
        switchMap(() =>
          this.getImagenMediaItem(initialItem.id).pipe(
            tap(() => {
              consecutiveErrors = 0;
            }),
            catchError(err => {
              console.error('Clean upscale polling failed', err);
              consecutiveErrors += 1;
              if (
                this.isRetryablePollError(err) &&
                consecutiveErrors < SearchService.MAX_TRANSIENT_POLL_ERRORS
              ) {
                return EMPTY;
              }
              const fallbackMsg = this.extractPollingErrorMessage(err);
              const latest = this.activeCleanUpscaleJob.value ?? initialItem;
              const failedSnapshot: MediaItem = {
                ...latest,
                id: initialItem.id,
                status: JobStatus.FAILED,
                errorMessage: fallbackMsg,
                error_message: fallbackMsg,
              };
              return of(failedSnapshot);
            }),
          ),
        ),
        tap(latestItem => {
          this.activeCleanUpscaleJob.next(latestItem);
          if (this.isTerminalJobStatus(latestItem.status)) {
            this.stopCleanUpscalePolling();
            this.notifyCleanUpscaleCompletion(latestItem);
          }
        }),
        catchError(err => {
          console.error('Clean upscale polling failed', err);
          this.stopCleanUpscalePolling();
          return EMPTY;
        }),
      )
      .subscribe();
  }

  private stopCleanUpscalePolling(): void {
    this.cleanUpscalePollingSubscription?.unsubscribe();
    this.cleanUpscalePollingSubscription = null;
  }

  /**
   * Starts the image generation job by POSTing to the backend.
   */
  startImagenGeneration(searchRequest: ImagenRequest): Observable<MediaItem> {
    const searchURL = `${environment.backendURL}/images/generate-images`;
    return this.http
      .post<MediaItem>(searchURL, this.sanitizeImagenRequest(searchRequest))
      .pipe(
        tap(initialItem => {
          this.activeImageJob.next(initialItem);
          this.startImagenPolling(initialItem);
        }),
      );
  }

  clearActiveImageJob() {
    this.stopImagenPolling();
    this.activeImageJob.next(null);
  }

  private isTerminalJobStatus(status?: JobStatus | string | null): boolean {
    return (
      status === JobStatus.COMPLETED ||
      status === JobStatus.FAILED ||
      status === JobStatus.STOPPED
    );
  }

  private extractPollingErrorMessage(err: unknown): string {
    const e = err as {
      error?: {detail?: unknown; message?: string};
      message?: string;
      statusText?: string;
    } | null;
    const detail = e?.error?.detail;
    if (typeof detail === 'string' && detail.trim()) {
      return detail.trim();
    }
    if (typeof e?.error?.message === 'string' && e.error.message.trim()) {
      return e.error.message.trim();
    }
    if (typeof e?.message === 'string' && e.message.trim()) {
      return e.message.trim();
    }
    if (typeof e?.statusText === 'string' && e.statusText.trim()) {
      return e.statusText.trim();
    }
    return 'Polling failed';
  }

  private notifySingleImagenCompletion(item: MediaItem): void {
    if (item.status === JobStatus.COMPLETED) {
      handleSuccessSnackbar(this._snackBar, 'Your images are ready!');
    } else if (item.status === JobStatus.FAILED) {
      const errorMsg = item.errorMessage || item.error_message;
      handleErrorSnackbar(
        this._snackBar,
        {message: errorMsg},
        `Image generation failed: ${errorMsg}`,
      );
    }
  }

  private notifyBatchImagenCompletion(
    mergedItem: MediaItem,
    latestItems: MediaItem[],
  ): void {
    const completedCount = latestItems.filter(
      item => item.status === JobStatus.COMPLETED,
    ).length;
    const failedCount = latestItems.filter(
      item => item.status === JobStatus.FAILED,
    ).length;

    if (completedCount > 0 && failedCount === 0) {
      handleSuccessSnackbar(this._snackBar, 'Your images are ready!');
      return;
    }
    if (completedCount > 0 && failedCount > 0) {
      const partialMessage = `${completedCount} of ${latestItems.length} images ready (${failedCount} failed): ${mergedItem.errorMessage}`;
      handleErrorSnackbar(
        this._snackBar,
        {message: partialMessage},
        partialMessage,
      );
      return;
    }
    if (failedCount > 0) {
      handleErrorSnackbar(
        this._snackBar,
        {message: mergedItem.errorMessage},
        `Image generation failed: ${mergedItem.errorMessage}`,
      );
    }
  }

  private mergeBatchMediaItems(
    initialItem: MediaItem,
    latestItems: MediaItem[],
  ): MediaItem {
    const completedItems = latestItems.filter(
      item => item.status === JobStatus.COMPLETED,
    );
    const failedItems = latestItems.filter(
      item => item.status === JobStatus.FAILED,
    );
    const stoppedItems = latestItems.filter(
      item => item.status === JobStatus.STOPPED,
    );
    const hasPending = latestItems.some(
      item => !this.isTerminalJobStatus(item.status),
    );

    let aggregateStatus: JobStatus;
    if (hasPending) {
      aggregateStatus = JobStatus.PROCESSING;
    } else if (completedItems.length > 0) {
      aggregateStatus = JobStatus.COMPLETED;
    } else if (failedItems.length > 0) {
      aggregateStatus = JobStatus.FAILED;
    } else if (stoppedItems.length > 0) {
      aggregateStatus = JobStatus.STOPPED;
    } else {
      aggregateStatus =
        latestItems[0]?.status ?? initialItem.status ?? JobStatus.PROCESSING;
    }

    const gcsUris: string[] = [];
    const presignedUrls: string[] = [];
    const originalPresignedUrls: string[] = [];
    const presignedThumbnailUrls: string[] = [];
    const titles: string[] = [];
    const descriptions: string[] = [];

    for (const item of completedItems) {
      if (item.gcsUris?.length) {
        gcsUris.push(...item.gcsUris);
      }
      if (item.presignedUrls?.length) {
        presignedUrls.push(...item.presignedUrls);
      }
      if (item.originalPresignedUrls?.length) {
        originalPresignedUrls.push(...item.originalPresignedUrls);
      }
      if (item.presignedThumbnailUrls?.length) {
        presignedThumbnailUrls.push(...item.presignedThumbnailUrls);
      }
      if (item.titles?.length) {
        titles.push(...item.titles);
      }
      if (item.descriptions?.length) {
        descriptions.push(...item.descriptions);
      }
    }

    const errorMessages = Array.from(
      new Set(
        failedItems
          .map(item => (item.errorMessage || item.error_message || '').trim())
          .filter(Boolean),
      ),
    );
    const combinedError =
      errorMessages.length > 0
        ? errorMessages.join(' | ')
        : failedItems.length > 0
          ? `${failedItems.length} of ${latestItems.length} images failed.`
          : undefined;

    const primary = completedItems[0] ?? latestItems[0] ?? initialItem;
    const groundingItem = latestItems.find(
      item =>
        item.groundingMetadata !== undefined && item.groundingMetadata !== null,
    );

    return {
      ...initialItem,
      ...primary,
      id: primary.id,
      status: aggregateStatus,
      gcsUris,
      presignedUrls,
      ...(originalPresignedUrls.length > 0 ? {originalPresignedUrls} : {}),
      presignedThumbnailUrls,
      ...(titles.length > 0 ? {titles} : {}),
      ...(descriptions.length > 0 ? {descriptions} : {}),
      numMedia: presignedUrls.length || gcsUris.length || latestItems.length,
      batchId: initialItem.batchId ?? primary.batchId ?? null,
      batchItems: latestItems,
      hasAlpha:
        completedItems.some(item => Boolean(item.hasAlpha)) ||
        Boolean(primary.hasAlpha),
      ...(groundingItem?.groundingMetadata !== undefined
        ? {groundingMetadata: groundingItem.groundingMetadata}
        : {}),
      errorMessage: combinedError,
      error_message: combinedError,
    };
  }

  private startImagenPolling(initialItem: MediaItem): void {
    this.stopImagenPolling();

    const batchItems = initialItem.batchItems ?? [];
    const seenIds = new Set<number>();
    const initialById = new Map<number, MediaItem>();
    const childIds: number[] = [];
    for (const child of batchItems) {
      if (
        typeof child.id === 'number' &&
        Number.isFinite(child.id) &&
        !seenIds.has(child.id)
      ) {
        seenIds.add(child.id);
        childIds.push(child.id);
        initialById.set(child.id, child);
      }
    }

    if (childIds.length > 1) {
      this.startBatchImagenPolling(initialItem, childIds, initialById);
      return;
    }

    if (this.isTerminalJobStatus(initialItem.status)) {
      this.notifySingleImagenCompletion(initialItem);
      return;
    }

    let consecutiveErrors = 0;
    this.imagePollingSubscription = timer(2000, 5000) // Start after 2s, then every 5s
      .pipe(
        switchMap(() =>
          this.getImagenMediaItem(initialItem.id).pipe(
            tap(() => {
              consecutiveErrors = 0;
            }),
            catchError(err => {
              console.error('Polling failed', err);
              consecutiveErrors += 1;
              if (
                this.isRetryablePollError(err) &&
                consecutiveErrors < SearchService.MAX_TRANSIENT_POLL_ERRORS
              ) {
                return EMPTY;
              }
              const fallbackMsg = this.extractPollingErrorMessage(err);
              const latest = this.activeImageJob.value ?? initialItem;
              const failedSnapshot: MediaItem = {
                ...latest,
                id: initialItem.id,
                status: JobStatus.FAILED,
                errorMessage: fallbackMsg,
                error_message: fallbackMsg,
              };
              return of(failedSnapshot);
            }),
          ),
        ),
        tap(latestItem => {
          this.activeImageJob.next(latestItem);
          if (this.isTerminalJobStatus(latestItem.status)) {
            this.stopImagenPolling();
            this.notifySingleImagenCompletion(latestItem);
          }
        }),
        catchError(err => {
          console.error('Polling failed', err);
          this.stopImagenPolling();
          return EMPTY;
        }),
      )
      .subscribe();
  }

  private static readonly MAX_TRANSIENT_POLL_ERRORS = 3;

  private isRetryablePollError(err: unknown): boolean {
    if (err && typeof err === 'object' && 'status' in err) {
      const status = Number((err as {status?: unknown}).status);
      if (Number.isFinite(status)) {
        return status === 0 || status === 429 || status >= 500;
      }
    }
    return true;
  }

  private startBatchImagenPolling(
    initialItem: MediaItem,
    childIds: number[],
    initialById: Map<number, MediaItem>,
  ): void {
    const latestById = new Map<number, MediaItem>(initialById);
    const consecutiveErrorsById = new Map<number, number>();
    const initialSnapshot = childIds.map(id => latestById.get(id)!);
    if (initialSnapshot.every(item => this.isTerminalJobStatus(item.status))) {
      const merged = this.mergeBatchMediaItems(initialItem, initialSnapshot);
      this.activeImageJob.next(merged);
      this.notifyBatchImagenCompletion(merged, initialSnapshot);
      return;
    }

    this.imagePollingSubscription = timer(2000, 5000) // Start after 2s, then every 5s
      .pipe(
        switchMap(() =>
          forkJoin(
            childIds.map(id => {
              const cached = latestById.get(id);
              if (cached && this.isTerminalJobStatus(cached.status)) {
                return of(cached);
              }
              return this.getImagenMediaItem(id).pipe(
                tap(() => {
                  consecutiveErrorsById.set(id, 0);
                }),
                catchError(err => {
                  console.error(
                    `Polling failed for batch media item ${id}`,
                    err,
                  );
                  const errCount = (consecutiveErrorsById.get(id) ?? 0) + 1;
                  consecutiveErrorsById.set(id, errCount);
                  if (
                    this.isRetryablePollError(err) &&
                    errCount < SearchService.MAX_TRANSIENT_POLL_ERRORS
                  ) {
                    return of(
                      cached ?? {
                        id,
                        gcsUris: [],
                        status: JobStatus.PROCESSING,
                      },
                    );
                  }
                  const fallbackMsg = this.extractPollingErrorMessage(err);
                  const failedSnapshot: MediaItem = {
                    ...(cached ?? {id, gcsUris: []}),
                    id,
                    status: JobStatus.FAILED,
                    errorMessage: fallbackMsg,
                    error_message: fallbackMsg,
                  };
                  return of(failedSnapshot);
                }),
              );
            }),
          ),
        ),
        tap(latestItems => {
          for (const item of latestItems) {
            latestById.set(item.id, item);
          }
          const mergedItem = this.mergeBatchMediaItems(
            initialItem,
            latestItems,
          );
          this.activeImageJob.next(mergedItem);

          if (
            latestItems.every(item => this.isTerminalJobStatus(item.status))
          ) {
            this.stopImagenPolling();
            this.notifyBatchImagenCompletion(mergedItem, latestItems);
          }
        }),
        catchError(err => {
          console.error('Batch polling failed', err);
          this.stopImagenPolling();
          return EMPTY;
        }),
      )
      .subscribe();
  }

  private stopImagenPolling(): void {
    this.imagePollingSubscription?.unsubscribe();
    this.imagePollingSubscription = null;
  }

  getImagenMediaItem(mediaId: number): Observable<MediaItem> {
    // Note: We need to add this endpoint to the backend or use a generic one.
    // For now, assuming we'll add /images/{mediaId} or use a common gallery endpoint.
    // Given the current backend structure, we might need to add this.
    // Let's assume we'll add it.
    const getURL = `${environment.backendURL}/gallery/item/${mediaId}`;
    return this.http.get<MediaItem>(getURL);
  }

  /**
   * Starts the video generation job by POSTing to the backend.
   * It returns an Observable of the initial MediaItem.
   */
  startVeoGeneration(searchRequest: VeoRequest): Observable<MediaItem> {
    const searchURL = `${environment.backendURL}/videos/generate-videos`;

    return this.http.post<MediaItem>(searchURL, searchRequest).pipe(
      // The 'tap' operator lets us perform a side-effect (like starting polling)
      // without affecting the value passed to the component's subscription.
      tap(initialItem => {
        // 1. Push the initial "processing" item into the BehaviorSubject
        this.activeVideoJob.next(initialItem);
        // 2. Start polling in the background
        this.startVeoPolling(initialItem.id);
      }),
    );
  }

  concatenateVideos(payload: ConcatenateVideosDto): Observable<MediaItem> {
    const url = `${environment.backendURL}/videos/concatenate`;
    return this.http.post<MediaItem>(url, payload).pipe(
      tap(initialResponse => {
        this.activeVideoJob.next(initialResponse);
        this.startVeoPolling(initialResponse.id);
      }),
    );
  }

  clearActiveVideoJob() {
    this.activeVideoJob.next(null);
  }

  /**
   * Private method to poll the status of a media item.
   * @param mediaId The ID of the job to poll.
   */
  private startVeoPolling(mediaId: number): void {
    this.stopVeoPolling(); // Ensure no other polls are running

    this.videoPollingSubscription = timer(5000, 15000) // Start after 5s, then every 15s
      .pipe(
        switchMap(() => this.getVeoMediaItem(mediaId)),
        tap(latestItem => {
          // Push the latest status to all subscribers
          this.activeVideoJob.next(latestItem);

          // If the job is finished, stop polling
          if (this.isTerminalJobStatus(latestItem.status)) {
            this.stopVeoPolling();
            if (latestItem.status === JobStatus.COMPLETED) {
              handleSuccessSnackbar(this._snackBar, 'Your video is ready!');
            } else if (latestItem.status === JobStatus.FAILED) {
              handleErrorSnackbar(
                this._snackBar,
                {message: latestItem.errorMessage || latestItem.error_message},
                `Video generation failed: ${latestItem.errorMessage || latestItem.error_message}`,
              );
            }
          }
        }),
        catchError(err => {
          console.error('Polling failed', err);
          this.stopVeoPolling();
          // You could update the item with an error status here
          return EMPTY;
        }),
      )
      .subscribe();
  }

  private stopVeoPolling(): void {
    this.videoPollingSubscription?.unsubscribe();
    this.videoPollingSubscription = null;
  }

  /**
   * Fetches the current state of a media item by its ID.
   * @param mediaId The unique ID of the media item to check.
   * @returns An Observable of the MediaItem.
   */
  getVeoMediaItem(mediaId: number): Observable<MediaItem> {
    const getURL = `${environment.backendURL}/gallery/item/${mediaId}`;
    return this.http.get<MediaItem>(getURL);
  }

  getRandomPrompt(payload: {
    target_type: 'image' | 'video' | 'audio';
  }): Observable<{prompt: string}> {
    return this.http.post<{prompt: string}>(
      `${environment.backendURL}/gemini/random-prompt`,
      payload,
    );
  }

  /**
   * Starts the VTO generation job by POSTing to the backend.
   * Returns an Observable of the initial MediaItem.
   */
  startVtoGeneration(vtoRequest: any): Observable<MediaItem> {
    const url = `${environment.backendURL}/images/generate-images-for-vto`;

    return this.http.post<MediaItem>(url, vtoRequest).pipe(
      tap(initialItem => {
        this.activeVtoJob.next(initialItem);
        this.startVtoPolling(initialItem.id);
      }),
    );
  }

  /**
   * Private method to poll the status of a VTO job.
   * @param mediaId The ID of the job to poll.
   */
  private startVtoPolling(mediaId: number): void {
    this.stopVtoPolling();

    this.vtoPollingSubscription = timer(5000, 15000) // Start after 5s, then every 15s
      .pipe(
        switchMap(() => this.getVtoMediaItem(mediaId)),
        tap(latestItem => {
          this.activeVtoJob.next(latestItem);

          if (this.isTerminalJobStatus(latestItem.status)) {
            this.stopVtoPolling();
            if (latestItem.status === JobStatus.COMPLETED) {
              handleSuccessSnackbar(
                this._snackBar,
                'Your VTO result is ready!',
              );
            } else if (latestItem.status === JobStatus.FAILED) {
              handleErrorSnackbar(
                this._snackBar,
                {message: latestItem.errorMessage || latestItem.error_message},
                `VTO generation failed: ${latestItem.errorMessage || latestItem.error_message}`,
              );
            }
          }
        }),
        catchError(err => {
          console.error('VTO polling failed', err);
          this.stopVtoPolling();
          return EMPTY;
        }),
      )
      .subscribe();
  }

  private stopVtoPolling(): void {
    this.vtoPollingSubscription?.unsubscribe();
    this.vtoPollingSubscription = null;
  }

  /**
   * Fetches the current state of a VTO media item by its ID.
   * @param mediaId The unique ID of the media item to check.
   * @returns An Observable of the MediaItem.
   */
  getVtoMediaItem(mediaId: number): Observable<MediaItem> {
    const url = `${environment.backendURL}/gallery/item/${mediaId}`;
    return this.http.get<MediaItem>(url);
  }

  clearActiveVtoJob() {
    this.activeVtoJob.next(null);
    this.stopVtoPolling();
  }

  /**
   * Starts the Audio generation job by POSTing to the backend.
   * Returns an Observable of the initial MediaItem.
   */
  startAudioGeneration(audioRequest: any): Observable<MediaItem> {
    const searchURL = `${environment.backendURL}/audios/generate`;

    return this.http.post<MediaItem>(searchURL, audioRequest).pipe(
      tap(initialItem => {
        this.activeAudioJob.next(initialItem);
        this.startAudioPolling(initialItem.id);
      }),
    );
  }

  clearActiveAudioJob() {
    this.activeAudioJob.next(null);
  }

  /**
   * Private method to poll the status of an audio item.
   * @param mediaId The ID of the job to poll.
   */
  private startAudioPolling(mediaId: number): void {
    this.stopAudioPolling();

    this.audioPollingSubscription = timer(5000, 15000)
      .pipe(
        switchMap(() => this.getAudioMediaItem(mediaId)),
        tap(latestItem => {
          this.activeAudioJob.next(latestItem);

          if (this.isTerminalJobStatus(latestItem.status)) {
            this.stopAudioPolling();
            if (latestItem.status === JobStatus.COMPLETED) {
              handleSuccessSnackbar(this._snackBar, 'Your audio is ready!');
            } else if (latestItem.status === JobStatus.FAILED) {
              handleErrorSnackbar(
                this._snackBar,
                {message: latestItem.errorMessage || latestItem.error_message},
                `Audio generation failed: ${latestItem.errorMessage || latestItem.error_message}`,
              );
            }
          }
        }),
        catchError(err => {
          console.error('Polling failed', err);
          this.stopAudioPolling();
          return EMPTY;
        }),
      )
      .subscribe();
  }

  private stopAudioPolling(): void {
    this.audioPollingSubscription?.unsubscribe();
    this.audioPollingSubscription = null;
  }

  /**
   * Fetches the current state of a media item by its ID.
   * @param mediaId The unique ID of the media item to check.
   * @returns An Observable of the MediaItem.
   */
  getAudioMediaItem(mediaId: number): Observable<MediaItem> {
    const getURL = `${environment.backendURL}/gallery/item/${mediaId}`;
    return this.http.get<MediaItem>(getURL);
  }
}
