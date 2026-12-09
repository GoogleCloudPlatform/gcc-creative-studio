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
  DEFAULT_IMAGE_MODEL_ID,
  getSupportedModelDurations,
  isNanoBanana3Model,
  MODEL_CONFIGS,
  NANO_BANANA_3_ALIASES,
  NANO_BANANA_3_MODEL_ID,
  normalizeImageModelId,
} from './model-config';

describe('model-config Nano Banana 3 registry', () => {
  it('registers Nano Banana 3 with active NB3 capabilities and sets it as the default image model', () => {
    const nb3 = MODEL_CONFIGS.find(
      m => m.type === 'IMAGE' && m.value === NANO_BANANA_3_MODEL_ID,
    );
    expect(nb3).toBeDefined();
    expect(nb3!.viewValue).toBe('Nano Banana 3');

    const caps = nb3!.capabilities;
    expect(caps.defaultResolution).toBe('2K');
    expect(caps.supportedResolutions).toEqual(['1K', '2K', '4K', '8K']);
    expect(caps.maxReferenceImages).toBe(14);
    expect(caps.supportedAspectRatios.length).toBe(15); // auto + 14 ratios
    expect(caps.supportedAspectRatios[0]).toBe('auto');
    expect(caps.supportsGoogleSearch).toBeTrue();
    expect(caps.supportsImageSearch).toBeTrue();
    expect(caps.supportsUrlContext).toBeFalse();
    expect(caps.supportsTransparency).toBeTrue();
    expect(caps.supportsThinkingLevel).toBeTrue();
    expect(caps.supportsUltraHighRef).toBeTrue();
    expect(caps.supportsVideoReference).toBeTrue();

    const defaultModel = MODEL_CONFIGS.find(
      m => m.type === 'IMAGE' && m.value === DEFAULT_IMAGE_MODEL_ID,
    );
    expect(defaultModel).toBeDefined();
    expect(DEFAULT_IMAGE_MODEL_ID).toBe('gemini-nano-banana-3');
    expect(defaultModel!.capabilities.supportedResolutions).toEqual([
      '1K',
      '2K',
      '4K',
      '8K',
    ]);
  });

  it('includes gemini-nano-banana-3 in NANO_BANANA_3_ALIASES', () => {
    expect(NANO_BANANA_3_ALIASES.has('gemini-nano-banana-3')).toBeTrue();
    expect(NANO_BANANA_3_ALIASES.size).toBe(1);
  });

  it('recognizes NB3 IDs and display name in isNanoBanana3Model', () => {
    expect(isNanoBanana3Model('gemini-nano-banana-3')).toBeTrue();
    expect(isNanoBanana3Model('  GEMINI-NANO-BANANA-3  ')).toBeTrue();
    expect(isNanoBanana3Model('Nano Banana 3')).toBeTrue();
    expect(isNanoBanana3Model('nano banana 3')).toBeTrue();
    expect(isNanoBanana3Model('gemini-3.1-flash-image')).toBeFalse();
    expect(isNanoBanana3Model('gemini-3.1-flash-lite-image')).toBeFalse();
    expect(isNanoBanana3Model(null)).toBeFalse();
    expect(isNanoBanana3Model(undefined)).toBeFalse();
    expect(isNanoBanana3Model('')).toBeFalse();
  });

  it('normalizes NB3 casing/display name while preserving other image model IDs and empty strings', () => {
    expect(normalizeImageModelId('gemini-nano-banana-3')).toBe(
      NANO_BANANA_3_MODEL_ID,
    );
    expect(normalizeImageModelId('  GEMINI-NANO-BANANA-3  ')).toBe(
      NANO_BANANA_3_MODEL_ID,
    );
    expect(normalizeImageModelId('Nano Banana 3')).toBe(NANO_BANANA_3_MODEL_ID);
    expect(normalizeImageModelId('gemini-3.1-flash-image')).toBe(
      'gemini-3.1-flash-image',
    );
    expect(normalizeImageModelId('  gemini-3.1-flash-lite-image  ')).toBe(
      'gemini-3.1-flash-lite-image',
    );
    expect(normalizeImageModelId(null)).toBe('');
    expect(normalizeImageModelId(undefined)).toBe('');
    expect(normalizeImageModelId('   ')).toBe('');
  });

  it('accepts 8K ResolutionTier in getSupportedModelDurations', () => {
    const veo = MODEL_CONFIGS.find(m => m.value === 'veo-3.1-generate-001');
    expect(getSupportedModelDurations(veo, 'Text to Video', '8K')).toEqual([8]);
  });
});
