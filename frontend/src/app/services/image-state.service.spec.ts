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

import {TestBed} from '@angular/core/testing';
import {
  DEFAULT_IMAGE_MODEL_ID,
  NANO_BANANA_3_MODEL_ID,
} from '../common/config/model-config';
import {
  clampResolutionForModel,
  ImageState,
  ImageStateService,
} from './image-state.service';

describe('ImageStateService', () => {
  let service: ImageStateService;

  beforeEach(() => {
    try {
      localStorage.removeItem('image_state');
      localStorage.removeItem('image_state_nb3_default_migrated_v1');
    } catch (e) {
      /* ignore */
    }
    TestBed.configureTestingModule({});
  });

  afterEach(() => {
    try {
      localStorage.removeItem('image_state');
      localStorage.removeItem('image_state_nb3_default_migrated_v1');
    } catch (e) {
      /* ignore */
    }
  });

  it('should be created', () => {
    service = TestBed.inject(ImageStateService);
    expect(service).toBeTruthy();
  });

  it('should use default initial state if localStorage is empty', () => {
    service = TestBed.inject(ImageStateService);
    const state = service.getState();
    expect(state.prompt).toBe('');
    expect(state.aspectRatio).toBe('1:1');
    expect(state.model).toBe('gemini-nano-banana-3');
    expect(state.numberOfMedia).toBe(1);
  });

  it('should load initial state from localStorage if present', () => {
    const savedState: Partial<ImageState> = {
      prompt: 'a futuristic city',
      aspectRatio: '16:9',
      model: 'gemini-3.1-flash-image',
    };
    localStorage.setItem('image_state', JSON.stringify(savedState));

    service = TestBed.inject(ImageStateService);
    const state = service.getState();
    expect(state.prompt).toBe('a futuristic city');
    expect(state.aspectRatio).toBe('16:9');
    expect(state.model).toBe('gemini-3.1-flash-image');
  });

  it('should update state and save to localStorage when updateState is called', () => {
    service = TestBed.inject(ImageStateService);

    service.updateState({prompt: 'new prompt', aspectRatio: '4:3'});

    const state = service.getState();
    expect(state.prompt).toBe('new prompt');
    expect(state.aspectRatio).toBe('4:3');

    const saved = localStorage.getItem('image_state');
    expect(saved).toBeTruthy();
    if (saved) {
      const parsed = JSON.parse(saved);
      expect(parsed.prompt).toBe('new prompt');
      expect(parsed.aspectRatio).toBe('4:3');
    }
  });

  it('should reset state and remove from localStorage when resetState is called', () => {
    service = TestBed.inject(ImageStateService);

    service.updateState({prompt: 'temporary prompt'});
    expect(localStorage.getItem('image_state')).toBeTruthy();

    service.resetState();
    expect(service.getState().prompt).toBe('');
    expect(localStorage.getItem('image_state')).toBeNull();
  });

  it('should fallback to default state and not crash if localStorage contains invalid JSON', () => {
    localStorage.setItem('image_state', 'invalid { json');
    const consoleSpy = spyOn(console, 'error');
    service = TestBed.inject(ImageStateService);
    const state = service.getState();
    expect(state.prompt).toBe('');
    expect(state.aspectRatio).toBe('1:1');
    expect(consoleSpy).toHaveBeenCalled();
  });

  it('should not crash if localStorage.getItem throws an error during initialization', () => {
    spyOn(localStorage, 'getItem').and.throwError('SecurityError');
    const setItemSpy = spyOn(localStorage, 'setItem');
    const consoleSpy = spyOn(console, 'error');
    service = TestBed.inject(ImageStateService);
    expect(service.getState().prompt).toBe('');
    expect(service.getState().model).toBe('gemini-nano-banana-3');
    expect(setItemSpy).not.toHaveBeenCalled();
    expect(consoleSpy).toHaveBeenCalledWith(
      'Failed to load saved image state from localStorage',
      jasmine.any(Error),
    );
  });

  it('should not crash if localStorage.setItem throws an error during updateState', () => {
    service = TestBed.inject(ImageStateService);
    spyOn(localStorage, 'setItem').and.throwError('QuotaExceededError');
    const consoleSpy = spyOn(console, 'error');
    expect(() => {
      service.updateState({prompt: 'prompt exceeding quota'});
    }).not.toThrow();
    expect(service.getState().prompt).toBe('prompt exceeding quota');
    expect(consoleSpy).toHaveBeenCalledWith(
      'Failed to save image state to localStorage',
      jasmine.any(Error),
    );
  });

  it('should not crash if localStorage.removeItem throws an error during resetState', () => {
    service = TestBed.inject(ImageStateService);
    const removeSpy = spyOn(localStorage, 'removeItem').and.throwError(
      'SecurityError',
    );
    const consoleSpy = spyOn(console, 'error');
    expect(() => {
      service.resetState();
    }).not.toThrow();
    expect(service.getState().prompt).toBe('');
    expect(consoleSpy).toHaveBeenCalledWith(
      'Failed to remove image state from localStorage',
      jasmine.any(Error),
    );
    removeSpy.and.stub();
  });

  it('should clamp unsupported saved 2K/4K resolution to 1K for 1K-only models', () => {
    localStorage.setItem('image_state_nb3_default_migrated_v1', '1');
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        model: 'gemini-3.1-flash-lite-image',
        resolution: '4K',
      }),
    );

    service = TestBed.inject(ImageStateService);
    expect(service.getState().resolution).toBe('1K');

    const persisted = JSON.parse(localStorage.getItem('image_state') || '{}');
    expect(persisted.resolution).toBe('1K');

    service.updateState({resolution: '2K'});
    expect(service.getState().resolution).toBe('1K');
  });

  it('should initialize NB3 toggle defaults while preserving default image model and 1K resolution', () => {
    service = TestBed.inject(ImageStateService);
    const state = service.getState();
    expect(state.model).toBe(DEFAULT_IMAGE_MODEL_ID);
    expect(state.resolution).toBe('1K');
    expect(state.imageSearch).toBeFalse();
    expect(state.urlContext).toBeFalse();
    expect(state.background).toBe('AUTO');
    expect(state.outputFormat).toBe('AUTO');
    expect(state.thinkingLevel).toBeNull();
    expect(state.ultraHighReferenceDetail).toBeFalse();
  });

  it('should clamp ResolutionTier across NB3 (1K-8K) and legacy models', () => {
    expect(clampResolutionForModel(NANO_BANANA_3_MODEL_ID, '8K')).toBe('8K');
    expect(clampResolutionForModel('  GEMINI-NANO-BANANA-3  ', '8K')).toBe(
      '8K',
    );
    expect(clampResolutionForModel(NANO_BANANA_3_MODEL_ID, 'invalid')).toBe(
      '2K',
    );
    expect(clampResolutionForModel('gemini-3.1-flash-image', '8K')).toBe('1K');
    expect(clampResolutionForModel('gemini-3.1-flash-image', '4K')).toBe('4K');
    expect(clampResolutionForModel('gemini-3.1-flash-lite-image', '8K')).toBe(
      '1K',
    );
  });

  it('should normalize gemini-nano-banana-3 casing and whitespace from localStorage and updateState with 8K support', () => {
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        model: '  GEMINI-NANO-BANANA-3  ',
        resolution: '8K',
        numberOfMedia: 4,
      }),
    );

    service = TestBed.inject(ImageStateService);
    expect(service.getState().model).toBe(NANO_BANANA_3_MODEL_ID);
    expect(service.getState().resolution).toBe('8K');
    expect(service.getState().numberOfMedia).toBe(1);

    const persisted = JSON.parse(localStorage.getItem('image_state') || '{}');
    expect(persisted.model).toBe(NANO_BANANA_3_MODEL_ID);
    expect(persisted.resolution).toBe('8K');
    expect(persisted.numberOfMedia).toBe(1);

    service.updateState({model: 'gemini-3.1-flash-image'});
    expect(service.getState().resolution).toBe('1K');

    service.updateState({
      model: '  GEMINI-NANO-BANANA-3  ',
      resolution: '8K',
      numberOfMedia: 3,
    });
    expect(service.getState().model).toBe(NANO_BANANA_3_MODEL_ID);
    expect(service.getState().resolution).toBe('8K');
    expect(service.getState().numberOfMedia).toBe(1);
  });

  it('should persist NB3 toggle state and force PNG when background is TRANSPARENT', () => {
    service = TestBed.inject(ImageStateService);

    service.updateState({
      model: NANO_BANANA_3_MODEL_ID,
      imageSearch: true,
      urlContext: true,
      background: 'OPAQUE',
      outputFormat: 'JPEG',
      thinkingLevel: 'HIGH',
      ultraHighReferenceDetail: true,
    });

    let state = service.getState();
    expect(state.imageSearch).toBeTrue();
    expect(state.urlContext).toBeTrue();
    expect(state.background).toBe('OPAQUE');
    expect(state.outputFormat).toBe('JPEG');
    expect(state.thinkingLevel).toBe('HIGH');
    expect(state.ultraHighReferenceDetail).toBeTrue();

    // Enabling TRANSPARENT background forces PNG even when JPEG was selected.
    service.updateState({background: 'TRANSPARENT'});
    state = service.getState();
    expect(state.background).toBe('TRANSPARENT');
    expect(state.outputFormat).toBe('PNG');

    // Attempting to switch back to JPEG while TRANSPARENT stays coerced to PNG.
    service.updateState({outputFormat: 'JPEG'});
    expect(service.getState().outputFormat).toBe('PNG');

    const persisted = JSON.parse(localStorage.getItem('image_state') || '{}');
    expect(persisted.imageSearch).toBeTrue();
    expect(persisted.urlContext).toBeTrue();
    expect(persisted.background).toBe('TRANSPARENT');
    expect(persisted.outputFormat).toBe('PNG');
    expect(persisted.thinkingLevel).toBe('HIGH');
    expect(persisted.ultraHighReferenceDetail).toBeTrue();
  });

  it('should sanitize invalid NB3 toggles and coerce TRANSPARENT+JPEG on localStorage load', () => {
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        model: NANO_BANANA_3_MODEL_ID,
        background: 'TRANSPARENT',
        outputFormat: 'JPEG',
        thinkingLevel: 'INVALID_LEVEL',
      }),
    );

    service = TestBed.inject(ImageStateService);
    const state = service.getState();
    expect(state.background).toBe('TRANSPARENT');
    expect(state.outputFormat).toBe('PNG');
    expect(state.thinkingLevel).toBeNull();

    const persisted = JSON.parse(localStorage.getItem('image_state') || '{}');
    expect(persisted.outputFormat).toBe('PNG');
    expect(persisted.thinkingLevel).toBeNull();
  });

  it('should scrub legacy removed Home prompt-modifier fields on localStorage load and updateState', () => {
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        model: NANO_BANANA_3_MODEL_ID,
        style: 'Cinematic',
        colorAndTone: 'Warm',
        lighting: 'Golden Hour',
        composition: 'Wide angle',
        negativePrompt: 'blurry, text',
        watermark: true,
      }),
    );

    service = TestBed.inject(ImageStateService);
    const loaded = service.getState();
    expect(loaded.style).toBeNull();
    expect(loaded.colorAndTone).toBeNull();
    expect(loaded.lighting).toBeNull();
    expect(loaded.composition).toBeNull();
    expect(loaded.negativePrompt).toBe('');
    expect(loaded.watermark).toBeFalse();

    const persisted = JSON.parse(localStorage.getItem('image_state') || '{}');
    expect(persisted.style).toBeNull();
    expect(persisted.colorAndTone).toBeNull();
    expect(persisted.lighting).toBeNull();
    expect(persisted.composition).toBeNull();
    expect(persisted.negativePrompt).toBe('');
    expect(persisted.watermark).toBeFalse();

    service.updateState({
      style: 'Vintage',
      colorAndTone: 'Pastel',
      lighting: 'Studio',
      composition: 'Closeup',
      negativePrompt: 'watermark',
      watermark: true,
    });
    const updated = service.getState();
    expect(updated.style).toBeNull();
    expect(updated.colorAndTone).toBeNull();
    expect(updated.lighting).toBeNull();
    expect(updated.composition).toBeNull();
    expect(updated.negativePrompt).toBe('');
    expect(updated.watermark).toBeFalse();
  });

  it('should migrate saved gemini-3.1-flash-lite-image once to gemini-nano-banana-3 and set migration flag', () => {
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        prompt: 'existing prompt',
        model: 'gemini-3.1-flash-lite-image',
        resolution: '1K',
      }),
    );

    service = TestBed.inject(ImageStateService);
    expect(service.getState().model).toBe('gemini-nano-banana-3');
    expect(service.getState().resolution).toBe('1K');
    expect(service.getState().prompt).toBe('existing prompt');

    const persisted = JSON.parse(localStorage.getItem('image_state') || '{}');
    expect(persisted.model).toBe('gemini-nano-banana-3');
    expect(persisted.resolution).toBe('1K');
    expect(localStorage.getItem('image_state_nb3_default_migrated_v1')).toBe(
      '1',
    );
  });

  it('should preserve saved non-default model on first load and set migration flag', () => {
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        model: 'gemini-3-pro-image',
        resolution: '2K',
      }),
    );

    service = TestBed.inject(ImageStateService);
    expect(service.getState().model).toBe('gemini-3-pro-image');
    expect(localStorage.getItem('image_state_nb3_default_migrated_v1')).toBe(
      '1',
    );
  });

  it('should preserve gemini-3.1-flash-lite-image when migration flag is already set', () => {
    localStorage.setItem('image_state_nb3_default_migrated_v1', '1');
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        model: 'gemini-3.1-flash-lite-image',
        resolution: '1K',
      }),
    );

    service = TestBed.inject(ImageStateService);
    expect(service.getState().model).toBe('gemini-3.1-flash-lite-image');
  });

  it('should start brand-new users on gemini-nano-banana-3, set migration flag, and keep explicit switch to Flash Lite across reloads', () => {
    service = TestBed.inject(ImageStateService);
    expect(service.getState().model).toBe('gemini-nano-banana-3');
    expect(localStorage.getItem('image_state_nb3_default_migrated_v1')).toBe(
      '1',
    );

    service.updateState({model: 'gemini-3.1-flash-lite-image'});
    const reloaded = new ImageStateService();
    expect(reloaded.getState().model).toBe('gemini-3.1-flash-lite-image');
  });

  it('should handle partial-write failure during migration without throwing or setting migration flag', () => {
    localStorage.setItem(
      'image_state',
      JSON.stringify({
        model: 'gemini-3.1-flash-lite-image',
        resolution: '1K',
      }),
    );
    const setItemSpy = spyOn(localStorage, 'setItem').and.callFake(
      (key: string) => {
        if (key === 'image_state') {
          throw new Error('QuotaExceededError');
        }
      },
    );

    expect(() => {
      service = new ImageStateService();
    }).not.toThrow();
    expect(service.getState().model).toBe('gemini-nano-banana-3');
    expect(
      localStorage.getItem('image_state_nb3_default_migrated_v1'),
    ).toBeNull();
    expect(setItemSpy).toHaveBeenCalledTimes(1);
    expect(setItemSpy).toHaveBeenCalledWith('image_state', jasmine.any(String));
  });

  it('should fall back to gemini-nano-banana-3 on corrupt JSON, set migration flag, and keep later Flash Lite selection across reloads', () => {
    localStorage.setItem('image_state', 'invalid { json');
    spyOn(console, 'error');

    service = TestBed.inject(ImageStateService);
    expect(service.getState().model).toBe('gemini-nano-banana-3');
    expect(localStorage.getItem('image_state_nb3_default_migrated_v1')).toBe(
      '1',
    );

    service.updateState({model: 'gemini-3.1-flash-lite-image'});
    const reloaded = new ImageStateService();
    expect(reloaded.getState().model).toBe('gemini-3.1-flash-lite-image');
  });
});
