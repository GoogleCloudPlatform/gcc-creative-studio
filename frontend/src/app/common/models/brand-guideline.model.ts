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

export type BrandAssetRole = 'logo' | 'product' | 'style_reference';

export type BrandAssetOrigin = 'upload' | 'gallery_import' | 'pdf_extracted';

export const MAX_BRAND_ASSETS_PER_KIT = 100;
export const MAX_PINNED_BRAND_ASSETS = 5;

export interface BrandGuidelineAssetModel {
  id: number;
  guidelineId: number;
  originalFilename: string;
  mimeType: string;
  role: BrandAssetRole;
  isPrimaryLogo: boolean;
  isPinned?: boolean;
  displayOrder: number;
  notes?: string | null;
  origin: BrandAssetOrigin;
  presignedUrl: string;
  presignedThumbnailUrl?: string | null;
  inheritedFromParent?: boolean;
}

export interface BrandGuidelineAssetListResponse {
  data: BrandGuidelineAssetModel[];
  total: number;
  countsByRole: Record<string, number>;
  limit: number;
  offset: number;
}

export interface ImportBrandAssetPayload {
  sourceType: 'source_asset' | 'media_item';
  sourceId: number;
  mediaIndex?: number;
  role?: BrandAssetRole;
  isPrimaryLogo?: boolean;
  isPinned?: boolean;
  notes?: string | null;
}

export interface UpdateBrandAssetPayload {
  role?: BrandAssetRole;
  isPrimaryLogo?: boolean;
  isPinned?: boolean;
  displayOrder?: number;
  notes?: string | null;
}

export interface BulkUpdateBrandAssetsPayload {
  assetIds: number[];
  role?: BrandAssetRole;
  isPinned?: boolean;
}

export interface ExtractBrandAssetsFromPdfResponse {
  addedAssets: BrandGuidelineAssetModel[];
  extractedCount: number;
  skippedDueToLimit: number;
}

export type BrandInheritableField =
  | 'color_palette'
  | 'visual_assets'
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
  visualAssets?: BrandGuidelineAssetModel[];
  visualAssetCount?: number;
  primaryLogo?: BrandGuidelineAssetModel | null;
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
  visualAssets?: BrandGuidelineAssetModel[];
  visualAssetCount?: number;
  primaryLogo?: BrandGuidelineAssetModel | null;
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

export function getEffectiveBrandVisualAssets(
  kit: BrandGuidelineModel | null | undefined,
): BrandGuidelineAssetModel[] {
  if (!kit) return [];
  return kit.effective?.visualAssets ?? kit.visualAssets ?? [];
}

export function getEffectiveBrandVisualAssetCount(
  kit: BrandGuidelineModel | null | undefined,
): number {
  if (!kit) return 0;
  if (kit.effective) {
    return (
      kit.effective.visualAssetCount ?? kit.effective.visualAssets?.length ?? 0
    );
  }
  return kit.visualAssetCount ?? kit.visualAssets?.length ?? 0;
}

export function getEffectiveBrandPrimaryLogo(
  kit: BrandGuidelineModel | null | undefined,
): BrandGuidelineAssetModel | null {
  if (!kit) return null;
  if (kit.effective) {
    return (
      kit.effective.primaryLogo ??
      kit.effective.visualAssets?.find(a => a.isPrimaryLogo) ??
      null
    );
  }
  return (
    kit.primaryLogo ?? kit.visualAssets?.find(a => a.isPrimaryLogo) ?? null
  );
}

export function getBrandAssetRoleLabel(
  role: BrandAssetRole,
  short = false,
): string {
  switch (role) {
    case 'logo':
      return 'Logo';
    case 'product':
      return 'Product';
    default:
      return short ? 'Style' : 'Style Ref';
  }
}

export function sortBrandVisualAssets(
  assets: BrandGuidelineAssetModel[],
): BrandGuidelineAssetModel[] {
  return [...assets].sort((a, b) => {
    const primaryDiff =
      Number(Boolean(b.isPrimaryLogo)) - Number(Boolean(a.isPrimaryLogo));
    if (primaryDiff !== 0) return primaryDiff;
    const pinnedDiff =
      Number(Boolean(b.isPinned)) - Number(Boolean(a.isPinned));
    if (pinnedDiff !== 0) return pinnedDiff;
    const orderDiff = (a.displayOrder ?? 0) - (b.displayOrder ?? 0);
    if (orderDiff !== 0) return orderDiff;
    return a.id - b.id;
  });
}

export function resolveActiveBrandGuideline(
  kits: BrandGuidelineModel[],
  useBrandGuidelines: boolean | undefined,
  brandGuidelineId: number | null | undefined,
): BrandGuidelineModel | null {
  if (!useBrandGuidelines) {
    return null;
  }
  const completed = kits.filter(g => g.status === JobStatus.COMPLETED);
  if (!completed.length) {
    return null;
  }
  return brandGuidelineId
    ? (completed.find(g => g.id === brandGuidelineId) ?? null)
    : (completed.find(g => g.isDefault) ?? completed[0] ?? null);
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
