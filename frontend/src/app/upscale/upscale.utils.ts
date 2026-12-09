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

export const MIN_UPSCALE_ASPECT_RATIO = 0.125; // 1:8
export const MAX_UPSCALE_ASPECT_RATIO = 8; // 8:1
const DEFAULT_LIGHTBOX_WIDTH = 1920;

const ASPECT_RATIO_PATTERN = /^\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*$/;

export interface ImageDimensions {
  width: number;
  height: number;
}

/**
 * Parses a strict numeric "W:H" aspect ratio string into a positive finite
 * number. Returns null for non-numeric values such as "other" or "auto".
 */
export function parseAspectRatio(raw?: string | null): number | null {
  if (!raw) {
    return null;
  }
  const match = ASPECT_RATIO_PATTERN.exec(raw);
  if (!match) {
    return null;
  }
  const width = Number.parseFloat(match[1]);
  const height = Number.parseFloat(match[2]);
  if (
    !Number.isFinite(width) ||
    !Number.isFinite(height) ||
    width <= 0 ||
    height <= 0
  ) {
    return null;
  }
  const ratio = width / height;
  return Number.isFinite(ratio) && ratio > 0 ? ratio : null;
}

export function clampAspectRatio(ratio: number): number {
  if (!Number.isFinite(ratio) || ratio <= 0) {
    return 1;
  }
  return Math.min(
    MAX_UPSCALE_ASPECT_RATIO,
    Math.max(MIN_UPSCALE_ASPECT_RATIO, ratio),
  );
}

/**
 * Resolves a guaranteed valid numeric aspect ratio for the comparison viewer.
 * Prefers natural loaded dimensions, then parses metadata, then defaults to 1.
 */
export function resolveComparisonAspectRatio(
  measuredRatio: number | null,
  metadataRatio?: string | null,
): number {
  if (
    measuredRatio !== null &&
    Number.isFinite(measuredRatio) &&
    measuredRatio > 0
  ) {
    return clampAspectRatio(measuredRatio);
  }
  const parsed = parseAspectRatio(metadataRatio);
  if (parsed !== null) {
    return clampAspectRatio(parsed);
  }
  return 1;
}

/** Formats a positive aspect ratio as a valid CSS aspect-ratio value. */
export function formatCssAspectRatio(ratio: number): string {
  const safe = clampAspectRatio(ratio);
  return `${Number(safe.toFixed(4))} / 1`;
}

/** Computes aspect-matched fallback dimensions for PhotoSwipe zoom. */
export function computeLightboxFallbackDimensions(
  ratio: number,
): ImageDimensions {
  const safe = clampAspectRatio(ratio);
  return {
    width: DEFAULT_LIGHTBOX_WIDTH,
    height: Math.max(1, Math.round(DEFAULT_LIGHTBOX_WIDTH / safe)),
  };
}
