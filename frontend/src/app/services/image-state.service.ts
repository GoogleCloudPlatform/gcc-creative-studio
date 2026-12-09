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
import {BehaviorSubject, Observable} from 'rxjs';
import {MODEL_CONFIGS} from '../common/config/model-config';
import {ReferenceVideo} from '../common/models/search.model';

const STORAGE_KEY = 'image_state';

export type ImageResolution = '1K' | '2K' | '4K';

export function clampResolutionForModel(
  modelValue: string,
  resolution?: string,
): ImageResolution {
  const modelConfig = MODEL_CONFIGS.find(
    m => m.type === 'IMAGE' && m.value === modelValue,
  );
  const supported = modelConfig?.capabilities?.supportedResolutions ?? [];
  if (
    resolution &&
    (resolution === '1K' || resolution === '2K' || resolution === '4K') &&
    (supported.length === 0 || supported.includes(resolution))
  ) {
    return resolution;
  }
  return supported[0] ?? '1K';
}

export interface ImageState {
  prompt: string;
  negativePrompt: string;
  aspectRatio: string;
  model: string;
  lighting: string | null;
  watermark: boolean;
  googleSearch: boolean;
  resolution: string;
  style: string | null;
  colorAndTone: string | null;
  numberOfMedia: number;
  composition: string | null;
  useBrandGuidelines: boolean;
  brandGuidelineId: number | null;
  applyBrandStyleOnEdit: boolean;
  includeBrandReferenceAssets?: boolean;
  brandAssetIds?: number[] | null;
  enhancePrompt: boolean;
  mode: string;
  referenceVideo: ReferenceVideo | null;
  externalUrl: string | null;
}

@Injectable({
  providedIn: 'root',
})
export class ImageStateService {
  private initialState: ImageState;
  private state: BehaviorSubject<ImageState>;
  state$: Observable<ImageState>;

  constructor() {
    this.initialState = {
      prompt: '',
      negativePrompt: '',
      aspectRatio: '1:1',
      model: 'gemini-3.1-flash-lite-image',
      lighting: '',
      watermark: false,
      googleSearch: false,
      resolution: '1K',
      style: null,
      colorAndTone: null,
      numberOfMedia: 1,
      composition: null,
      useBrandGuidelines: false,
      brandGuidelineId: null,
      applyBrandStyleOnEdit: false,
      includeBrandReferenceAssets: false,
      brandAssetIds: null,
      enhancePrompt: false,
      mode: 'Text to Image',
      referenceVideo: null,
      externalUrl: null,
    };

    let savedState: ImageState | null = null;
    if (typeof localStorage !== 'undefined') {
      try {
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved) {
          const parsed = JSON.parse(saved);
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            let loadedModel = parsed.model ?? this.initialState.model;

            const isValidImageModel = MODEL_CONFIGS.some(
              m => m.type === 'IMAGE' && m.value === loadedModel,
            );

            if (!isValidImageModel) {
              loadedModel = this.initialState.model;
            }

            const clampedResolution = clampResolutionForModel(
              loadedModel,
              parsed.resolution ?? this.initialState.resolution,
            );

            savedState = {
              ...this.initialState,
              ...parsed,
              model: loadedModel,
              resolution: clampedResolution,
              referenceVideo: null,
              externalUrl: null,
            };

            if (
              parsed.resolution !== clampedResolution ||
              parsed.model !== loadedModel
            ) {
              try {
                const persisted: Partial<ImageState> = {...savedState};
                delete persisted.referenceVideo;
                delete persisted.externalUrl;
                localStorage.setItem(STORAGE_KEY, JSON.stringify(persisted));
              } catch {
                // Ignore storage write-back failures on restricted browsers.
              }
            }
          }
        }
      } catch (e) {
        console.error('Failed to load saved image state from localStorage', e);
      }
    }
    if (savedState) {
      this.state = new BehaviorSubject<ImageState>(savedState);
    } else {
      this.state = new BehaviorSubject<ImageState>({...this.initialState});
    }
    this.state$ = this.state.asObservable();
  }

  updateState(newState: Partial<ImageState>) {
    const merged = {...this.state.value, ...newState};
    const updated: ImageState = {
      ...merged,
      resolution: clampResolutionForModel(merged.model, merged.resolution),
    };
    this.state.next(updated);
    if (typeof localStorage !== 'undefined') {
      try {
        // Don't save reference files to localStorage
        const partialState: Partial<ImageState> = {...updated};
        delete partialState.referenceVideo;
        delete partialState.externalUrl;
        localStorage.setItem(STORAGE_KEY, JSON.stringify(partialState));
      } catch (e) {
        console.error('Failed to save image state to localStorage', e);
      }
    }
  }

  getState(): ImageState {
    return this.state.value;
  }

  resetState() {
    this.state.next({...this.initialState});
    if (typeof localStorage !== 'undefined') {
      try {
        localStorage.removeItem(STORAGE_KEY);
      } catch (e) {
        console.error('Failed to remove image state from localStorage', e);
      }
    }
  }
}
