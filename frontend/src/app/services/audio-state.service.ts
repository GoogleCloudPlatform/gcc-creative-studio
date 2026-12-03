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
import {normalizeVoice, VoiceEnum} from '../audio/audio.constants';
import {MODEL_CONFIGS} from '../common/config/model-config';

export interface AudioState {
  model: string;
  /** Concrete Lyria model ID used when `model === 'lyria'`. */
  lyriaModel: string;
  /** Concrete TTS model ID used when `model !== 'lyria'`. */
  ttsModel?: string;
  prompt: string;
  negativePrompt: string;
  enhancePrompt?: boolean;
  seed?: number;
  sampleCount: number;
  selectedLanguage: string;
  selectedVoice: VoiceEnum;
  useBrandGuidelines: boolean;
  brandGuidelineId?: number | null;
}

export const DEFAULT_LYRIA_MODEL = 'lyria-3-clip-preview';
export const DEFAULT_TTS_MODEL = 'gemini-2.5-flash-tts';

@Injectable({
  providedIn: 'root',
})
export class AudioStateService {
  private readonly STORAGE_KEY = 'audio_generation_state';

  private defaultState: AudioState = {
    model: 'lyria',
    lyriaModel: DEFAULT_LYRIA_MODEL,
    ttsModel: DEFAULT_TTS_MODEL,
    prompt: '',
    negativePrompt: '',
    enhancePrompt: false,
    seed: undefined,
    sampleCount: 1,
    selectedLanguage: 'en-US',
    selectedVoice: VoiceEnum.PUCK,
    useBrandGuidelines: false,
    brandGuidelineId: null,
  };

  getState(): AudioState {
    const saved = localStorage.getItem(this.STORAGE_KEY);
    if (saved) {
      try {
        const parsedState = JSON.parse(saved);

        let loadedModel = parsedState.model ?? this.defaultState.model;
        const isValidUiFamily = ['lyria', 'chirp', 'gemini-tts'].includes(
          loadedModel,
        );
        const isValidAudioModel = MODEL_CONFIGS.some(
          m => m.type === 'AUDIO' && m.value === loadedModel,
        );

        if (!isValidUiFamily) {
          if (isValidAudioModel) {
            if (loadedModel.startsWith('lyria')) {
              parsedState.lyriaModel ??= loadedModel;
              loadedModel = 'lyria';
            } else if (loadedModel === 'chirp_3') {
              parsedState.ttsModel = 'chirp_3';
              loadedModel = 'chirp';
            } else {
              parsedState.ttsModel ??= loadedModel;
              loadedModel = 'gemini-tts';
            }
          } else {
            loadedModel = this.defaultState.model;
          }
        }

        parsedState.model = loadedModel;

        const loadedLyriaModel =
          parsedState.lyriaModel ?? this.defaultState.lyriaModel;
        const isValidLyriaModel = MODEL_CONFIGS.some(
          m =>
            m.type === 'AUDIO' &&
            m.value === loadedLyriaModel &&
            m.value.startsWith('lyria'),
        );
        parsedState.lyriaModel = isValidLyriaModel
          ? loadedLyriaModel
          : this.defaultState.lyriaModel;

        const loadedTtsModel =
          parsedState.ttsModel ?? this.defaultState.ttsModel;
        const isValidTtsModel = MODEL_CONFIGS.some(
          m =>
            m.type === 'AUDIO' &&
            m.value === loadedTtsModel &&
            !m.value.startsWith('lyria'),
        );
        parsedState.ttsModel = isValidTtsModel
          ? loadedTtsModel
          : this.defaultState.ttsModel;

        const normalizedVoice = normalizeVoice(parsedState.selectedVoice);
        const voiceWasSanitized = parsedState.selectedVoice !== normalizedVoice;
        parsedState.selectedVoice = normalizedVoice;

        const resolvedState = {...this.defaultState, ...parsedState};
        if (voiceWasSanitized) {
          try {
            localStorage.setItem(
              this.STORAGE_KEY,
              JSON.stringify(resolvedState),
            );
          } catch {
            // Ignore storage write-back failures on restricted browsers.
          }
        }

        return resolvedState;
      } catch (e) {
        console.error('Failed to parse audio state', e);
        return this.defaultState;
      }
    }
    return this.defaultState;
  }

  updateState(partialState: Partial<AudioState>) {
    const currentState = this.getState();
    const merged = {...currentState, ...partialState};
    const newState: AudioState = {
      ...merged,
      selectedVoice: normalizeVoice(merged.selectedVoice),
    };
    localStorage.setItem(this.STORAGE_KEY, JSON.stringify(newState));
  }

  clearState() {
    localStorage.removeItem(this.STORAGE_KEY);
  }
}
