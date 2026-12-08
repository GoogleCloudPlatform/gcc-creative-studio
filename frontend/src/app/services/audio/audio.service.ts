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
import {Injectable} from '@angular/core';
import {Observable} from 'rxjs';
import {environment} from '../../../environments/environment';
import {LanguageEnum, VoiceEnum} from '../../audio/audio.constants';
import {MediaItem} from '../../common/models/media-item.model';
import {
  AssetReferenceDto,
  SourceMediaItemLink,
} from '../../common/models/search.model';

// 1. Define the Enum to match Backend exactly
export enum GenerationModelEnum {
  // Music
  LYRIA_002 = 'lyria-002',
  LYRIA_3_CLIP_PREVIEW = 'lyria-3-clip-preview',
  LYRIA_3_PRO_PREVIEW = 'lyria-3-pro-preview',

  // Speech
  CHIRP_3 = 'chirp_3',
  GEMINI_2_5_FLASH_TTS = 'gemini-2.5-flash-tts',
  GEMINI_2_5_FLASH_LITE_PREVIEW_TTS = 'gemini-2.5-flash-lite-preview-tts',
  GEMINI_2_5_PRO_TTS = 'gemini-2.5-pro-tts',
  GEMINI_3_1_FLASH_TTS_PREVIEW = 'gemini-3.1-flash-tts-preview',
}

// 2. Define the Generic Request DTO
export interface CreateAudioDto {
  model: GenerationModelEnum;
  prompt: string;
  workspaceId: number;
  contextWorkspaceId?: number;
  useBrandGuidelines?: boolean;
  brandGuidelineId?: number | null;

  // Lyria Specific
  enhancePrompt?: boolean;
  negativePrompt?: string;
  sampleCount?: number;
  seed?: number;
  sourceAssetIds?: number[];
  sourceMediaItems?: SourceMediaItemLink[];
  referenceAudio?: AssetReferenceDto | null;
  parentMediaItemId?: number | null;

  // TTS Specific
  languageCode?: LanguageEnum;
  voiceName?: VoiceEnum;
}

@Injectable({
  providedIn: 'root',
})
export class AudioService {
  // Updated endpoint to the generic one
  private apiUrl = `${environment.backendURL}/audios/generate`;

  constructor(private http: HttpClient) {}

  generateAudio(request: CreateAudioDto): Observable<MediaItem> {
    return this.http.post<MediaItem>(this.apiUrl, request);
  }
}
