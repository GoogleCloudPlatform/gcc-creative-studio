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

import {ResolutionTier} from '../config/model-config';
import {MediaItem} from './media-item.model';

export interface CleanUpscaleRequest {
  workspaceId: number;
  targetResolution: '2K' | '4K' | '8K';
  mediaItemIds?: number[];
  sourceMediaItems?: SourceMediaItemLink[];
  sourceAssetIds?: number[];
  inlineImagesBase64?: string[];
  folderId?: number | null;
  parentMediaItemId?: number | null;
}

export interface CleanUpscaleResponse {
  batchId: string;
  items: MediaItem[];
}

export type ImagenBackgroundMode = 'AUTO' | 'OPAQUE' | 'TRANSPARENT';
export type ImagenOutputFormat = 'AUTO' | 'PNG' | 'JPEG';
export type ImagenThinkingLevel = 'MINIMAL' | 'LOW' | 'MEDIUM' | 'HIGH';

export type ImagenRequest = {
  prompt: string;
  generationModel: string;
  aspectRatio: string;
  numberOfMedia: number;
  style?: string | null;
  negativePrompt: string | null;
  colorAndTone?: string | null;
  lighting?: string | null;
  composition?: string | null;
  addWatermark: boolean;
  upscaleFactor?: '' | 'x2' | 'x3' | 'x4';
  sourceAssetIds?: number[];
  sourceMediaItems?: SourceMediaItemLink[];
  workspaceId?: number;
  contextWorkspaceId?: number;
  parentMediaItemId?: number | null;
  useBrandGuidelines: boolean;
  enhancePrompt?: boolean;
  googleSearch?: boolean;
  resolution?: ResolutionTier;
  referenceVideo?: AssetReferenceDto | null;
  externalUrl?: string | null;
  folderId?: number | null;
  background?: ImagenBackgroundMode | null;
  outputFormat?: ImagenOutputFormat | null;
  thinkingLevel?: ImagenThinkingLevel | null;
  imageSearch?: boolean;
  urlContext?: boolean;
  ultraHighReferenceDetail?: boolean;
};

export type SourceMediaItemLink = {
  mediaItemId: number;
  mediaIndex: number;
  role: string;
};

export interface ReferenceImage {
  previewUrl: string;
  sourceAssetId?: number;
  sourceMediaItem?: SourceMediaItemLink;
  isNew?: boolean;
}

export interface ReferenceImageDto {
  assetId: number;
  referenceType: 'ASSET' | 'STYLE';
}

export interface AssetReferenceDto {
  id: number;
  type: 'source_asset' | 'media_item';
  index?: number;
}

export type VeoRequest = {
  prompt: string;
  generationModel: string;
  aspectRatio: string;
  numberOfMedia?: number;
  style?: string | null;
  lighting?: string | null;
  colorAndTone?: string | null;
  composition?: string | null;
  negativePrompt: string;
  generateAudio: boolean;
  durationSeconds: number;
  startImageAssetId?: AssetReferenceDto;
  endImageAssetId?: AssetReferenceDto;
  sourceVideoAssetId?: AssetReferenceDto;
  sourceMediaItems?: SourceMediaItemLink[];
  workspaceId?: number;
  contextWorkspaceId?: number;
  useBrandGuidelines: boolean;
  enhancePrompt?: boolean;
  referenceImages?: ReferenceImageDto[];
  referenceVideos?: AssetReferenceDto[];
  parentMediaItemId?: number | null;
  parentMediaIndex?: number;
  resolution?: '1K' | '2K' | '4K';
};

export type SearchResponse = {
  summary: any;
  results: SearchResult[];
  totalSize: number;
};

export type SearchResult = {
  document: Document;
};

export type Document = {
  derivedStructData: DocumentData;
};

export type DocumentData = {
  title: string;
  link: string;
  snippets: Snippet[];
  pagemap: PageMap;
};

export type Snippet = {
  snippet: string;
};

export type PageMap = {
  cse_image: ImagesData[];
};

export type ImagesData = {
  src: string;
};

export interface GallerySearchDto {
  limit: number;
  offset?: number;
  startAfter?: string;
  userEmail?: string;
  mimeType?: string;
  model?: string;
  status?: string;
  workspaceId?: number;
  includeDeleted?: boolean;
  includeExternal?: boolean;
  startDate?: string;
  endDate?: string;
  itemType?: string;
  query?: string;
  tags?: string[];
  folderId?: number;
  isRoot?: boolean;
}

export interface GalleryFiltersState {
  query: string;
  startDate: Date | null;
  endDate: Date | null;
  mimeType: string;
  model: string;
  itemType: string;
  tags: string[];
  onlyMyMedia: boolean;
}

export interface ReferenceVideo {
  id: number;
  type: 'source_asset' | 'media_item';
  previewUrl: string;
  index?: number;
}
