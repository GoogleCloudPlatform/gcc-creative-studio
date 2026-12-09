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
  clampAspectRatio,
  computeLightboxFallbackDimensions,
  formatCssAspectRatio,
  MAX_UPSCALE_ASPECT_RATIO,
  MIN_UPSCALE_ASPECT_RATIO,
  parseAspectRatio,
  resolveComparisonAspectRatio,
} from './upscale.utils';

describe('upscale.utils', () => {
  it('parses valid W:H ratios and rejects "other", "auto", and invalid strings', () => {
    expect(parseAspectRatio('16:9')).toBeCloseTo(16 / 9, 4);
    expect(parseAspectRatio(' 3 : 4 ')).toBeCloseTo(0.75, 4);
    expect(parseAspectRatio('other')).toBeNull();
    expect(parseAspectRatio('auto')).toBeNull();
    expect(parseAspectRatio('')).toBeNull();
    expect(parseAspectRatio(null)).toBeNull();
    expect(parseAspectRatio('1:0')).toBeNull();
    expect(parseAspectRatio('0:4')).toBeNull();
    expect(parseAspectRatio('16:9:1')).toBeNull();
  });

  it('prefers measured natural ratio over metadata and clamps extreme ratios', () => {
    expect(resolveComparisonAspectRatio(1.5, 'other')).toBeCloseTo(1.5, 4);
    expect(resolveComparisonAspectRatio(null, '16:9')).toBeCloseTo(16 / 9, 4);
    expect(resolveComparisonAspectRatio(null, 'other')).toBe(1);
    expect(resolveComparisonAspectRatio(20, '1:1')).toBe(
      MAX_UPSCALE_ASPECT_RATIO,
    );
    expect(resolveComparisonAspectRatio(0.01, '1:1')).toBe(
      MIN_UPSCALE_ASPECT_RATIO,
    );
    expect(clampAspectRatio(Number.NaN)).toBe(1);
  });

  it('formats valid CSS aspect-ratio strings and aspect-matched fallback dimensions', () => {
    expect(formatCssAspectRatio(1)).toBe('1 / 1');
    expect(formatCssAspectRatio(16 / 9)).toBe('1.7778 / 1');
    expect(computeLightboxFallbackDimensions(16 / 9)).toEqual({
      width: 1920,
      height: 1080,
    });
    expect(computeLightboxFallbackDimensions(0.5)).toEqual({
      width: 1920,
      height: 3840,
    });
  });
});
