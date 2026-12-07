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

import {MatSnackBar} from '@angular/material/snack-bar';
import {AppInjector} from '../app-injector';
import {isSessionHandledError} from '../common/services/auth-token.utils';
import {NotificationService} from '../common/services/notification.service';

const VERTEX_MODEL_PATH_RE =
  /(?:publishers\/google\/)?models\/([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)/;
const VERTEX_RESOURCE_MODEL_RE =
  /(?:locations\/[A-Za-z0-9-]+\/|publishers\/google\/)models\/([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)/;
const VERTEX_LOCATION_PATH_RE = /locations\/([A-Za-z0-9-]+)/;
const NON_MODEL_RESOURCE_MARKERS = [
  'gs://',
  'storage.googleapis.com',
  'storage.objects.',
  'texttospeech.googleapis.com',
  'youtube.com',
  'youtu.be',
];

const EXPLICIT_HTTP_STATUS_PATTERNS = [
  /['"](?:code|status_?code)['"]\s*:\s*([45]\d{2})\b/i,
  /^\s*(?:http(?:\/[\d.]+)?\s+|error(?:\s*[:=]\s*|\s+))?([45]\d{2})\b/i,
  /\b([45]\d{2})\s+(?:INVALID_ARGUMENT|FAILED_PRECONDITION|OUT_OF_RANGE|UNAUTHENTICATED|PERMISSION[\s_]DENIED|NOT[\s_]FOUND|ALREADY_EXISTS|RESOURCE_EXHAUSTED|ABORTED|INTERNAL|UNAVAILABLE|DEADLINE_EXCEEDED|BAD[\s_]REQUEST|UNAUTHORIZED|FORBIDDEN|TOO[\s_]MANY[\s_]REQUESTS|INTERNAL[\s_]SERVER[\s_]ERROR|BAD[\s_]GATEWAY|SERVICE[\s_]UNAVAILABLE|GATEWAY[\s_]TIMEOUT)\b/i,
  /\b(?:http(?:\/[\d.]+)?|status(?:_?code)?|error)(?:\s*[:=]\s*|\s+)([45]\d{2})\b/i,
];

function extractExplicitHttpStatus(message: string): number | null {
  for (const pattern of EXPLICIT_HTTP_STATUS_PATTERNS) {
    const match = message.match(pattern);
    if (match && match[1]) {
      return Number(match[1]);
    }
  }
  return null;
}

function formatVertexPublisherError(message: string): string | null {
  const explicitCode = extractExplicitHttpStatus(message);
  if (explicitCode !== null && explicitCode !== 404 && explicitCode !== 403) {
    return null;
  }

  const lower = message.toLowerCase();
  if (NON_MODEL_RESOURCE_MARKERS.some(marker => lower.includes(marker))) {
    return null;
  }

  const vertexModelMatch = message.match(VERTEX_RESOURCE_MODEL_RE);
  const modelMatch = vertexModelMatch || message.match(VERTEX_MODEL_PATH_RE);
  const locationMatch = message.match(VERTEX_LOCATION_PATH_RE);
  const hasVertexContext =
    Boolean(vertexModelMatch) ||
    lower.includes('publisher model') ||
    lower.includes('publishers/google/models/') ||
    lower.includes('aiplatform') ||
    lower.includes('vertex');

  if (!hasVertexContext) {
    return null;
  }

  let isNotFound = false;
  let isPermissionDenied = false;
  if (explicitCode === 404) {
    isNotFound = true;
  } else if (explicitCode === 403) {
    isPermissionDenied = true;
  } else {
    isNotFound =
      lower.includes('not_found') ||
      lower.includes('was not found') ||
      lower.includes('not found') ||
      /\b404\b/.test(lower);
    isPermissionDenied =
      lower.includes('permission_denied') ||
      lower.includes('permission denied') ||
      lower.includes('does not have access') ||
      lower.includes('has not been enabled') ||
      lower.includes('access denied') ||
      /\b403\b/.test(lower);
  }

  if (!isNotFound && !isPermissionDenied) {
    return null;
  }

  const subject = modelMatch
    ? `Model '${modelMatch[1]}'`
    : 'The selected model';
  const locSuffix = locationMatch ? ` (${locationMatch[1]})` : '';

  if (isNotFound) {
    return (
      `${subject} is not available in this project or region${locSuffix}. ` +
      'Ask an admin to enable access to this model in Vertex AI Model Garden ' +
      'or verify the deployment region, or choose another model.'
    );
  }

  return (
    `Access to ${subject} was denied${locSuffix}. Ask an admin to enable ` +
    'Vertex AI access and required IAM permissions for this model, or choose ' +
    'another model.'
  );
}

function cleanErrorMessage(message: string): string {
  if (!message || typeof message !== 'string') {
    return (message as any) || 'Something went wrong';
  }

  const vertexFriendly = formatVertexPublisherError(message);
  if (vertexFriendly) {
    return vertexFriendly;
  }

  let cleanMsg = message;

  const descMatch = message.match(/['"]description['"]:\s*['"]([^'"]+)['"]/);
  if (descMatch && descMatch[1]) {
    cleanMsg = descMatch[1];
  }

  const lines = cleanMsg.split(/\r?\n|\\n/);
  if (lines.length > 0) {
    cleanMsg = lines[0].trim();
  }

  return cleanMsg;
}

export const handleErrorSnackbar: (
  snackBar: MatSnackBar,
  error: any,
  context: string,
  duration?: number,
) => void = (
  snackBar: MatSnackBar,
  error: any,
  context: string,
  duration = 5000,
) => {
  if (isSessionHandledError(error)) {
    return;
  }
  console.error(`${context} error:`, error);
  let rawMessage =
    error?.error?.detail?.[0]?.msg ||
    error?.error?.detail ||
    error?.message ||
    'Something went wrong';

  if (typeof rawMessage !== 'string' && rawMessage) {
    try {
      rawMessage = JSON.stringify(rawMessage);
    } catch (e) {
      // Keep as-is
    }
  }

  const errorMessage = cleanErrorMessage(rawMessage);

  try {
    const notificationService = AppInjector.get(NotificationService);
    notificationService.show(
      errorMessage,
      'error',
      'cross-in-circle-white',
      undefined,
      duration,
    );
  } catch (e) {
    console.error('NotificationService not available', e);
  }
};

export const handleSuccessSnackbar: (
  snackBar: MatSnackBar,
  msg: any,
  duration?: number,
) => void = (snackBar: MatSnackBar, msg: any, duration = 5000) => {
  try {
    const notificationService = AppInjector.get(NotificationService);
    notificationService.show(
      msg,
      'success',
      undefined,
      'check_small',
      duration,
    );
  } catch (e) {
    console.error('NotificationService not available', e);
  }
};

export const handleInfoSnackbar: (
  snackBar: MatSnackBar,
  msg: any,
  duration?: number,
) => void = (snackBar: MatSnackBar, msg: any, duration = 5000) => {
  try {
    const notificationService = AppInjector.get(NotificationService);
    notificationService.show(msg, 'info', undefined, 'info', duration);
  } catch (e) {
    console.error('NotificationService not available', e);
  }
};
