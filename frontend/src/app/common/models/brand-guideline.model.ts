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

import {JobStatus} from './media-item.model';

export const BRAND_GUIDELINE_CATEGORIES = [
  'Core Brand',
  'Campaign',
  'Sub-Brand',
  'Product',
] as const;

export type BrandInheritanceMode = 'inherit' | 'extend' | 'override';

export type BrandFieldSource = 'inherited' | 'extended' | 'overridden';

export type BrandInheritableField =
  | 'color_palette'
  | 'visual_style_summary'
  | 'tone_of_voice_summary'
  | 'image_guidance'
  | 'video_guidance'
  | 'audio_guidance'
  | 'copy_guidance';

export interface EffectiveBrandGuideline {
  colorPalette: string[];
  visualStyleSummary?: string | null;
  toneOfVoiceSummary?: string | null;
  brandDonts: string[];
  imageGuidance?: string | null;
  videoGuidance?: string | null;
  audioGuidance?: string | null;
  copyGuidance?: string | null;
  fieldSources: Record<string, BrandFieldSource>;
}

export interface BrandGuidelineModel {
  id: number;
  name: string;
  description?: string | null;
  category?: string | null;
  tags?: string[];
  isDefault?: boolean;
  createdBy?: number | null;
  createdAt?: string;
  updatedAt?: string;
  workspaceId: number;
  parentGuidelineId?: number | null;
  parentGuidelineName?: string | null;
  inheritanceModes?: Record<string, BrandInheritanceMode>;
  childCount?: number;
  effective?: EffectiveBrandGuideline | null;
  sourcePdfGcsUris: string[];
  colorPalette: string[];
  logoAssetId?: string;
  toneOfVoiceSummary?: string;
  visualStyleSummary?: string;
  brandDonts?: string[];
  imageGuidance?: string | null;
  videoGuidance?: string | null;
  audioGuidance?: string | null;
  copyGuidance?: string | null;
  presignedSourcePdfUrls?: string[];
  status: JobStatus;
  errorMessage?: string;
}

export interface BrandGuidelineCatalogueResponse {
  data: BrandGuidelineModel[];
  count: number;
  page: number;
  pageSize: number;
  totalPages: number;
}

export interface BrandGuidelineUploadOptions {
  description?: string | null;
  category?: string | null;
  tags?: string[];
  isDefault?: boolean | null;
  replaceGuidelineId?: number | null;
  parentGuidelineId?: number | null;
  inheritanceModes?: Record<string, BrandInheritanceMode>;
}

export interface CreateManualBrandGuidelinePayload {
  workspaceId: number;
  name: string;
  description?: string | null;
  category?: string | null;
  tags?: string[];
  colorPalette?: string[];
  toneOfVoiceSummary?: string | null;
  visualStyleSummary?: string | null;
  brandDonts?: string[];
  imageGuidance?: string | null;
  videoGuidance?: string | null;
  audioGuidance?: string | null;
  copyGuidance?: string | null;
  isDefault?: boolean | null;
  parentGuidelineId?: number | null;
  inheritanceModes?: Record<string, BrandInheritanceMode>;
}

export interface UpdateBrandGuidelinePayload {
  name?: string;
  description?: string | null;
  category?: string | null;
  tags?: string[];
  colorPalette?: string[];
  toneOfVoiceSummary?: string | null;
  visualStyleSummary?: string | null;
  brandDonts?: string[];
  imageGuidance?: string | null;
  videoGuidance?: string | null;
  audioGuidance?: string | null;
  copyGuidance?: string | null;
  inheritanceModes?: Record<string, BrandInheritanceMode>;
}

/**
 * DTO for the response from the generate-upload-url endpoint.
 */
export interface GenerateUploadUrlResponse {
  uploadUrl: string;
  gcsUri: string;
}
