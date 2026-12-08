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

export type GenerationType = 'IMAGE' | 'VIDEO' | 'AUDIO' | 'TEXT';

export type GenerationMode =
  | 'Text to Image'
  | 'Ingredients to Image'
  | 'Text to Video'
  | 'Frames to Video'
  | 'Ingredients to Video'
  | 'Extend Video'
  | 'Text to Audio'
  | 'Multimodal to text';

export type ResolutionTier = '1K' | '2K' | '4K' | '8K';

export const DEFAULT_IMAGE_MODEL_ID = 'gemini-3.1-flash-lite-image';
export const NANO_BANANA_3_MODEL_ID = 'gemini-nano-banana-3';
export const NANO_BANANA_3_ALIASES: ReadonlySet<string> = new Set([
  'gemini-nano-banana-3',
]);

export interface ModelCapability {
  supportedModes: GenerationMode[];
  maxReferenceImages: number; // Max images for ingredients/frames modes
  maxReferenceVideos?: number; // Max videos for ingredients mode
  maxConstrainedDuration?: number; // Max duration (s) when constrained by refs, extend, or end frame
  supportedAspectRatios: string[]; // e.g., ['16:9', '1:1']
  supportedResolutions: ResolutionTier[]; // e.g., ['1K', '2K', '4K', '8K']
  defaultResolution?: ResolutionTier;
  supportedDurations: number[];
  supportsAudio?: boolean; // For video
  supportsNegativePrompt?: boolean;
  supportsGoogleSearch?: boolean;
  supportsImageSearch?: boolean;
  supportsUrlContext?: boolean;
  supportsVoice?: boolean;
  supportsLanguage?: boolean;
  supportsSeed?: boolean;
  supportsAudioReference?: boolean;
  supportsVideoReference?: boolean;
  supportsTransparency?: boolean;
  supportsThinkingLevel?: boolean;
  supportsUltraHighRef?: boolean;
}

export interface GenerationModelConfig {
  value: string; // API value
  viewValue: string; // Display name
  type: GenerationType;
  icon?: string; // Material icon name
  imageSrc?: string; // For custom image icons (like banana)
  isSvg?: boolean; // If icon is an SVG
  isImage?: boolean; // If icon is an image
  capabilities: ModelCapability;
}

export const MODEL_CONFIGS: GenerationModelConfig[] = [
  // --- Image Models ---
  {
    value: NANO_BANANA_3_MODEL_ID,
    viewValue: 'Nano Banana 3',
    type: 'IMAGE',
    imageSrc: 'assets/images/banana-peel.png',
    isImage: true,
    capabilities: {
      supportedModes: ['Text to Image', 'Ingredients to Image'],
      maxReferenceImages: 14,
      supportedAspectRatios: [
        'auto',
        '1:1',
        '16:9',
        '9:16',
        '3:4',
        '4:3',
        '2:3',
        '3:2',
        '4:5',
        '5:4',
        '21:9',
        '1:4',
        '4:1',
        '1:8',
        '8:1',
      ],
      defaultResolution: '2K',
      supportedResolutions: ['1K', '2K', '4K', '8K'],
      supportedDurations: [],
      supportsGoogleSearch: true,
      supportsImageSearch: true,
      // Hidden in the UI until browse grounding is generally available in production.
      supportsUrlContext: false,
      supportsVideoReference: true,
      supportsTransparency: true,
      supportsThinkingLevel: true,
      supportsUltraHighRef: true,
    },
  },
  {
    value: 'gemini-3.1-flash-image',
    viewValue: 'Nano Banana 2',
    type: 'IMAGE',
    imageSrc: 'assets/images/banana-peel.png',
    isImage: true,
    capabilities: {
      supportedModes: ['Text to Image', 'Ingredients to Image'],
      maxReferenceImages: 14,
      supportedAspectRatios: [
        'auto',
        '1:1',
        '16:9',
        '9:16',
        '3:4',
        '4:3',
        '2:3',
        '3:2',
        '4:5',
        '5:4',
        '21:9',
        '1:4',
        '4:1',
        '1:8',
        '8:1',
      ], // All
      supportedResolutions: ['1K', '2K', '4K'],
      supportedDurations: [],
      supportsGoogleSearch: true,
      supportsVideoReference: true,
    },
  },
  {
    value: 'gemini-3.1-flash-lite-image',
    viewValue: 'Nano Banana 2 Lite',
    type: 'IMAGE',
    imageSrc: 'assets/images/banana-peel.png',
    isImage: true,
    capabilities: {
      supportedModes: ['Text to Image', 'Ingredients to Image'],
      maxReferenceImages: 14,
      supportedAspectRatios: [
        'auto',
        '1:1',
        '16:9',
        '9:16',
        '3:4',
        '4:3',
        '2:3',
        '3:2',
        '4:5',
        '5:4',
        '21:9',
        '1:4',
        '4:1',
        '1:8',
        '8:1',
      ], // All
      supportedResolutions: ['1K'],
      supportedDurations: [],
      supportsGoogleSearch: true,
      supportsVideoReference: true,
    },
  },
  {
    value: 'gemini-3-pro-image',
    viewValue: 'Nano Banana Pro',
    type: 'IMAGE',
    imageSrc: 'assets/images/banana-peel.png',
    isImage: true,
    capabilities: {
      supportedModes: ['Text to Image', 'Ingredients to Image'],
      maxReferenceImages: 14,
      supportedAspectRatios: [
        'auto',
        '1:1',
        '16:9',
        '9:16',
        '3:4',
        '4:3',
        '2:3',
        '3:2',
        '4:5',
        '5:4',
        '21:9',
      ], // All
      supportedResolutions: ['1K', '2K', '4K'],
      supportedDurations: [],
      supportsGoogleSearch: true,
      supportsVideoReference: true,
    },
  },
  {
    value: 'gemini-2.5-flash-image',
    viewValue: 'Nano Banana',
    type: 'IMAGE',
    imageSrc: 'assets/images/banana-peel.png',
    isImage: true,
    capabilities: {
      supportedModes: ['Text to Image', 'Ingredients to Image'],
      maxReferenceImages: 2,
      supportedAspectRatios: [
        'auto',
        '1:1',
        '16:9',
        '9:16',
        '3:4',
        '4:3',
        '2:3',
        '3:2',
        '4:5',
        '5:4',
        '21:9',
      ],
      supportedResolutions: ['1K', '2K', '4K'],
      supportedDurations: [],
      supportsVideoReference: true,
    },
  },

  // --- Text Models ---
  {
    value: 'gemini-3-flash-preview',
    viewValue: 'Gemini 3 Flash Preview',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-3.8-flash',
    viewValue: 'Gemini 3.8 Flash',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-3.7-flash',
    viewValue: 'Gemini 3.7 Flash',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-3.6-flash',
    viewValue: 'Gemini 3.6 Flash',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-3.5-flash',
    viewValue: 'Gemini 3.5 Flash',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-3.5-flash-lite',
    viewValue: 'Gemini 3.5 Flash-Lite',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-3.1-pro-preview',
    viewValue: 'Gemini 3.1 Pro Preview',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-3.1-flash-lite',
    viewValue: 'Gemini 3.1 Flash-Lite',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-4-argon',
    viewValue: 'Gemini 4 Argon',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  {
    value: 'gemini-4-hydrogen',
    viewValue: 'Gemini 4 Hydrogen',
    type: 'TEXT',
    icon: 'gemini-spark-icon',
    isSvg: true,
    capabilities: {
      supportedModes: ['Multimodal to text'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
    },
  },
  // --- Video Models ---
  {
    value: 'gemini-omni-1.2-flash',
    viewValue: 'Gemini Omni 1.2 Flash',
    type: 'VIDEO',
    icon: 'layers',
    capabilities: {
      supportedModes: [
        'Text to Video',
        'Ingredients to Video',
        'Frames to Video',
        'Extend Video',
      ],
      maxReferenceImages: 10,
      maxReferenceVideos: 3,
      maxConstrainedDuration: 10,
      supportedAspectRatios: ['16:9', '9:16'],
      supportedResolutions: [],
      supportedDurations: [4, 6, 8, 10, 12, 15],
      supportsAudio: true,
      supportsVideoReference: true,
    },
  },
  {
    value: 'gemini-omni-1.1-flash-preview',
    viewValue: 'Gemini Omni 1.1 Flash',
    type: 'VIDEO',
    icon: 'layers',
    capabilities: {
      supportedModes: [
        'Text to Video',
        'Ingredients to Video',
        'Frames to Video',
        'Extend Video',
      ],
      maxReferenceImages: 5,
      maxReferenceVideos: 3,
      supportedAspectRatios: ['16:9', '9:16'],
      supportedResolutions: [],
      supportedDurations: [4, 6, 8, 10],
      supportsAudio: true,
      supportsVideoReference: true,
    },
  },
  {
    value: 'veo-3.1-generate-001',
    viewValue: 'Veo 3.1',
    type: 'VIDEO',
    icon: 'volume_up',
    capabilities: {
      supportedModes: [
        'Text to Video',
        'Ingredients to Video',
        'Frames to Video',
        'Extend Video',
      ], // Assuming ingredients = image-to-video
      maxReferenceImages: 3,
      maxReferenceVideos: 0,
      supportedAspectRatios: ['16:9', '9:16'],
      supportedResolutions: ['1K', '2K', '4K'],
      supportedDurations: [4, 6, 8],
      supportsAudio: true,
    },
  },
  {
    value: 'veo-3.1-lite-generate-001',
    viewValue: 'Veo 3.1 Lite',
    type: 'VIDEO',
    icon: 'volume_up',
    capabilities: {
      supportedModes: [
        'Text to Video',
        'Ingredients to Video',
        'Frames to Video',
        'Extend Video',
      ],
      maxReferenceImages: 3,
      maxReferenceVideos: 0,
      supportedAspectRatios: ['16:9', '9:16'],
      supportedResolutions: ['1K', '2K'],
      supportedDurations: [4, 6, 8],
      supportsAudio: true,
    },
  },
  {
    value: 'veo-3.1-lite-generate-preview',
    viewValue: 'Veo 3.1 Lite (Preview)',
    type: 'VIDEO',
    icon: 'volume_up',
    capabilities: {
      supportedModes: [
        'Text to Video',
        'Ingredients to Video',
        'Frames to Video',
        'Extend Video',
      ],
      maxReferenceImages: 3,
      maxReferenceVideos: 0,
      supportedAspectRatios: ['16:9', '9:16'],
      supportedResolutions: ['1K', '2K'],
      supportedDurations: [4, 6, 8],
      supportsAudio: true,
    },
  },
  {
    value: 'veo-3.1-fast-generate-001',
    viewValue: 'Veo 3.1 Fast',
    type: 'VIDEO',
    icon: 'volume_up',
    capabilities: {
      supportedModes: [
        'Text to Video',
        'Ingredients to Video',
        'Frames to Video',
        'Extend Video',
      ],
      maxReferenceImages: 3,
      maxReferenceVideos: 0,
      supportedAspectRatios: ['16:9', '9:16'],
      supportedResolutions: ['1K', '2K', '4K'],
      supportedDurations: [4, 6, 8],
      supportsAudio: true,
    },
  },

  // --- Audio Models ---
  {
    value: 'lyria-002',
    viewValue: 'Lyria 2',
    type: 'AUDIO',
    icon: 'music_note',
    capabilities: {
      supportedModes: ['Text to Audio'],
      maxReferenceImages: 0,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
      supportsAudioReference: true,
      supportsSeed: true,
      supportsNegativePrompt: true,
      supportsVoice: false,
      supportsLanguage: false,
    },
  },
  {
    value: 'lyria-3-clip-preview',
    viewValue: 'Lyria 3 Clip Preview',
    type: 'AUDIO',
    icon: 'music_note',
    capabilities: {
      supportedModes: ['Text to Audio'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
      supportsAudioReference: true,
      supportsSeed: false,
      supportsNegativePrompt: true,
      supportsVoice: false,
      supportsLanguage: false,
    },
  },
  {
    value: 'lyria-3-pro-preview',
    viewValue: 'Lyria 3 Pro Preview',
    type: 'AUDIO',
    icon: 'music_note',
    capabilities: {
      supportedModes: ['Text to Audio'],
      maxReferenceImages: 10,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
      supportsAudioReference: true,
      supportsSeed: false,
      supportsNegativePrompt: true,
      supportsVoice: false,
      supportsLanguage: false,
    },
  },
  {
    value: 'gemini-2.5-flash-tts',
    viewValue: 'Gemini 2.5 Flash TTS',
    type: 'AUDIO',
    icon: 'record_voice_over',
    capabilities: {
      supportedModes: ['Text to Audio'],
      maxReferenceImages: 0,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
      supportsVoice: true,
      supportsLanguage: true,
      supportsSeed: false,
      supportsNegativePrompt: false,
    },
  },
  {
    value: 'gemini-3.1-flash-tts-preview',
    viewValue: 'Gemini 3.1 Flash TTS Preview',
    type: 'AUDIO',
    icon: 'record_voice_over',
    capabilities: {
      supportedModes: ['Text to Audio'],
      maxReferenceImages: 0,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
      supportsVoice: true,
      supportsLanguage: true,
      supportsSeed: false,
      supportsNegativePrompt: false,
    },
  },
  {
    value: 'chirp_3',
    viewValue: 'Chirp',
    type: 'AUDIO',
    icon: 'music_note',
    capabilities: {
      supportedModes: ['Text to Audio'],
      maxReferenceImages: 0,
      supportedAspectRatios: [],
      supportedResolutions: [],
      supportedDurations: [],
      supportsVoice: true,
      supportsLanguage: true,
      supportsSeed: false,
      supportsNegativePrompt: false,
    },
  },
];

export const ASPECT_RATIO_AUTO = 'auto';
export const ASPECT_RATIO_SQUARE = '1:1';

export const ASPECT_RATIO_LABELS: Record<string, string> = {
  [ASPECT_RATIO_AUTO]: 'Auto (Dynamic)',
  [ASPECT_RATIO_SQUARE]: '1:1 (Square)',
  '16:9': '16:9 (Landscape)',
  '9:16': '9:16 (Portrait)',
  '4:3': '4:3 (Standard)',
  '3:4': '3:4 (Portrait)',
  '2:3': '2:3 (Classic)',
  '3:2': '3:2 (Classic Landscape)',
  '4:5': '4:5 (Social Portrait)',
  '5:4': '5:4 (Social Landscape)',
  '21:9': '21:9 (Cinematic)',
  '1:4': '1:4 (Skyscraper)',
  '4:1': '4:1 (Banner)',
  '1:8': '1:8 (Tall Ribbon)',
  '8:1': '8:1 (Wide Ribbon)',
};

/**
 * Checks whether a given model identifier or display name corresponds to Gemini Omni.
 */
export function isGeminiOmniModel(modelValue?: string | null): boolean {
  if (!modelValue) return false;
  const config = MODEL_CONFIGS.find(
    m => m.value === modelValue || m.viewValue === modelValue,
  );
  const val = (config?.value ?? modelValue).toLowerCase();
  return (
    val === 'gemini-omni-flash-preview' ||
    val === 'gemini-omni-1.1-flash-preview' ||
    val === 'gemini-omni-1.2-flash' ||
    val === 'gemini-omni-generate-preview' ||
    val === 'gemini-omni' ||
    val.includes('gemini-omni') ||
    val.includes('gemini omni')
  );
}

/**
 * Computes valid clip durations for a video model given the active mode,
 * resolution, and whether an end frame is populated.
 */
export function getSupportedModelDurations(
  model: GenerationModelConfig | undefined,
  mode: string,
  resolution: ResolutionTier = '1K',
  hasEndFrame = false,
): number[] {
  const baseDurations = model?.capabilities?.supportedDurations ?? [];
  if (baseDurations.length === 0) {
    return [];
  }

  const isOmni = isGeminiOmniModel(model?.value);
  if ((!isOmni && mode !== 'Text to Video') || resolution !== '1K') {
    const longest = baseDurations.at(-1);
    return longest ? [longest] : [];
  }

  const constrainedMax = model?.capabilities?.maxConstrainedDuration;
  if (
    constrainedMax !== undefined &&
    (mode === 'Ingredients to Video' ||
      mode === 'Extend Video' ||
      (mode === 'Frames to Video' && hasEndFrame))
  ) {
    return baseDurations.filter(d => d <= constrainedMax);
  }

  return [...baseDurations];
}

export function isNanoBanana3Model(model?: string | null): boolean {
  if (!model) {
    return false;
  }
  const normalized = model.trim().toLowerCase();
  return (
    NANO_BANANA_3_ALIASES.has(normalized) || normalized === 'nano banana 3'
  );
}

export function normalizeImageModelId(model?: string | null): string {
  const trimmed = (model ?? '').trim();
  if (!trimmed) {
    return '';
  }
  if (isNanoBanana3Model(trimmed)) {
    return NANO_BANANA_3_MODEL_ID;
  }
  return trimmed;
}

export const RETIRED_TEXT_MODEL_MAP: Record<string, string> = {
  'gemini-2.5-pro': 'gemini-4-argon',
  'gemini-2.5-flash': 'gemini-4-hydrogen',
};

export function normalizeTextModelId(
  modelValue?: string | null,
): string | null | undefined {
  if (!modelValue) {
    return modelValue;
  }
  return RETIRED_TEXT_MODEL_MAP[modelValue] ?? modelValue;
}
