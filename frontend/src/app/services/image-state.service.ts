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
import {
  DEFAULT_IMAGE_MODEL_ID,
  MODEL_CONFIGS,
  normalizeImageModelId,
  ResolutionTier,
} from '../common/config/model-config';
import {
  ImagenBackgroundMode,
  ImagenOutputFormat,
  ImagenThinkingLevel,
  ReferenceVideo,
} from '../common/models/search.model';

const STORAGE_KEY = 'image_state';
const NB3_DEFAULT_MIGRATION_KEY = 'image_state_nb3_default_migrated_v1';
const PREVIOUS_DEFAULT_IMAGE_MODEL_ID = 'gemini-3.1-flash-lite-image';

export type ImageResolution = ResolutionTier;

const VALID_RESOLUTIONS: ReadonlySet<string> = new Set<ResolutionTier>([
  '1K',
  '2K',
  '4K',
  '8K',
]);
const VALID_BACKGROUNDS: ReadonlySet<string> = new Set<ImagenBackgroundMode>([
  'AUTO',
  'OPAQUE',
  'TRANSPARENT',
]);
const VALID_THINKING_LEVELS: ReadonlySet<string> = new Set<ImagenThinkingLevel>(
  ['MINIMAL', 'LOW', 'MEDIUM', 'HIGH'],
);

function normalizeBackground(raw: unknown): ImagenBackgroundMode {
  if (typeof raw === 'string') {
    const upper = raw.trim().toUpperCase();
    if (VALID_BACKGROUNDS.has(upper)) {
      return upper as ImagenBackgroundMode;
    }
  }
  return 'AUTO';
}

function normalizeOutputFormat(
  raw: unknown,
  background: ImagenBackgroundMode,
): ImagenOutputFormat {
  if (background === 'TRANSPARENT') {
    return 'PNG';
  }
  if (typeof raw === 'string') {
    const upper = raw.trim().toUpperCase();
    if (upper === 'PNG' || upper === 'IMAGE/PNG') {
      return 'PNG';
    }
    if (upper === 'JPEG' || upper === 'JPG' || upper === 'IMAGE/JPEG') {
      return 'JPEG';
    }
    if (upper === 'AUTO') {
      return 'AUTO';
    }
  }
  return 'AUTO';
}

function normalizeThinkingLevel(raw: unknown): ImagenThinkingLevel | null {
  if (typeof raw === 'string') {
    const upper = raw.trim().toUpperCase();
    if (VALID_THINKING_LEVELS.has(upper)) {
      return upper as ImagenThinkingLevel;
    }
  }
  return null;
}

export function clampResolutionForModel(
  modelValue: string,
  resolution?: string,
): ImageResolution {
  const normalizedModel = normalizeImageModelId(modelValue);
  const modelConfig = MODEL_CONFIGS.find(
    m => m.type === 'IMAGE' && m.value === normalizedModel,
  );
  const supported = modelConfig?.capabilities?.supportedResolutions ?? [];
  if (
    resolution &&
    VALID_RESOLUTIONS.has(resolution) &&
    (supported.length === 0 || supported.includes(resolution as ResolutionTier))
  ) {
    return resolution as ImageResolution;
  }
  return modelConfig?.capabilities?.defaultResolution ?? supported[0] ?? '1K';
}

export interface ImageState {
  prompt: string;
  negativePrompt: string;
  aspectRatio: string;
  model: string;
  lighting: string | null;
  watermark: boolean;
  googleSearch: boolean;
  resolution: ResolutionTier;
  style: string | null;
  colorAndTone: string | null;
  numberOfMedia: number;
  composition: string | null;
  useBrandGuidelines: boolean;
  enhancePrompt: boolean;
  mode: string;
  referenceVideo: ReferenceVideo | null;
  externalUrl: string | null;
  imageSearch: boolean;
  urlContext: boolean;
  background: ImagenBackgroundMode;
  outputFormat: ImagenOutputFormat;
  thinkingLevel: ImagenThinkingLevel | null;
  ultraHighReferenceDetail: boolean;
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
      model: DEFAULT_IMAGE_MODEL_ID,
      lighting: null,
      watermark: false,
      googleSearch: false,
      resolution: '1K',
      style: null,
      colorAndTone: null,
      numberOfMedia: 1,
      composition: null,
      useBrandGuidelines: false,
      enhancePrompt: false,
      mode: 'Text to Image',
      referenceVideo: null,
      externalUrl: null,
      imageSearch: false,
      urlContext: false,
      background: 'AUTO',
      outputFormat: 'AUTO',
      thinkingLevel: null,
      ultraHighReferenceDetail: false,
    };

    let savedState: ImageState | null = null;
    if (typeof localStorage !== 'undefined') {
      let storageReadable = true;
      let hasMigrated = false;
      let saved: string | null = null;
      let didMigrate = false;
      let migrationPersisted = true;

      try {
        hasMigrated = localStorage.getItem(NB3_DEFAULT_MIGRATION_KEY) === '1';
        saved = localStorage.getItem(STORAGE_KEY);
      } catch (e) {
        storageReadable = false;
        console.error('Failed to load saved image state from localStorage', e);
      }

      if (saved) {
        try {
          const parsed = JSON.parse(saved);
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            didMigrate =
              !hasMigrated &&
              normalizeImageModelId(parsed.model) ===
                PREVIOUS_DEFAULT_IMAGE_MODEL_ID;
            savedState = this.normalizeState({
              ...this.initialState,
              ...parsed,
              model: didMigrate ? DEFAULT_IMAGE_MODEL_ID : parsed.model,
              referenceVideo: null,
              externalUrl: null,
            });

            if (
              parsed.resolution !== savedState.resolution ||
              parsed.model !== savedState.model ||
              parsed.background !== savedState.background ||
              parsed.outputFormat !== savedState.outputFormat ||
              parsed.thinkingLevel !== savedState.thinkingLevel ||
              parsed.numberOfMedia !== savedState.numberOfMedia ||
              parsed.style !== savedState.style ||
              parsed.colorAndTone !== savedState.colorAndTone ||
              parsed.lighting !== savedState.lighting ||
              parsed.composition !== savedState.composition ||
              parsed.negativePrompt !== savedState.negativePrompt ||
              parsed.watermark !== savedState.watermark
            ) {
              try {
                const persisted: Partial<ImageState> = {...savedState};
                delete persisted.referenceVideo;
                delete persisted.externalUrl;
                localStorage.setItem(STORAGE_KEY, JSON.stringify(persisted));
              } catch {
                // Ignore storage write-back failures on restricted browsers.
                if (didMigrate) {
                  migrationPersisted = false;
                }
              }
            }
          }
        } catch (e) {
          console.error(
            'Failed to load saved image state from localStorage',
            e,
          );
        }
      }

      if (
        !hasMigrated &&
        storageReadable &&
        (!didMigrate || migrationPersisted)
      ) {
        try {
          localStorage.setItem(NB3_DEFAULT_MIGRATION_KEY, '1');
        } catch {
          // Ignore storage write failures on restricted browsers.
        }
      }
    }
    if (savedState) {
      this.state = new BehaviorSubject<ImageState>(savedState);
    } else {
      this.state = new BehaviorSubject<ImageState>({...this.initialState});
    }
    this.state$ = this.state.asObservable();
  }

  private normalizeState(candidate: ImageState): ImageState {
    let normalizedModel =
      normalizeImageModelId(candidate.model) || this.initialState.model;
    const isValidImageModel = MODEL_CONFIGS.some(
      m => m.type === 'IMAGE' && m.value === normalizedModel,
    );
    if (!isValidImageModel) {
      normalizedModel = this.initialState.model;
    }

    const clampedResolution = clampResolutionForModel(
      normalizedModel,
      candidate.resolution,
    );
    const background = normalizeBackground(candidate.background);
    const outputFormat = normalizeOutputFormat(
      candidate.outputFormat,
      background,
    );
    const thinkingLevel = normalizeThinkingLevel(candidate.thinkingLevel);
    const numberOfMedia =
      clampedResolution === '8K' && candidate.numberOfMedia > 1
        ? 1
        : candidate.numberOfMedia;

    return {
      ...candidate,
      model: normalizedModel,
      resolution: clampedResolution,
      numberOfMedia,
      style: null,
      colorAndTone: null,
      lighting: null,
      composition: null,
      negativePrompt: '',
      watermark: false,
      imageSearch: Boolean(candidate.imageSearch),
      urlContext: Boolean(candidate.urlContext),
      background,
      outputFormat,
      thinkingLevel,
      ultraHighReferenceDetail: Boolean(candidate.ultraHighReferenceDetail),
    };
  }

  updateState(newState: Partial<ImageState>) {
    const merged = {...this.state.value, ...newState};
    const updated = this.normalizeState(merged);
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
