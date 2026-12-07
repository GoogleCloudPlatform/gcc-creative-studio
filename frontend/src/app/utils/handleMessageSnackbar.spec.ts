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
import {MatSnackBar} from '@angular/material/snack-bar';
import {NotificationService} from '../common/services/notification.service';
import {useTestBedAppInjector} from '../testing/app-injector.testing';
import {handleErrorSnackbar} from './handleMessageSnackbar';

describe('handleErrorSnackbar', () => {
  let notificationSpy: jasmine.SpyObj<NotificationService>;

  beforeEach(() => {
    notificationSpy = jasmine.createSpyObj('NotificationService', ['show']);
    TestBed.configureTestingModule({
      providers: [{provide: NotificationService, useValue: notificationSpy}],
    });
    useTestBedAppInjector();
    spyOn(console, 'error');
  });

  it('normalizes multi-line raw Vertex publisher 404 errors into exact guidance', () => {
    const rawVertexError =
      "404 NOT_FOUND.\n{'error': {'code': 404, 'message': " +
      "'Publisher Model `projects/secret-proj/locations/europe-west1/" +
      'publishers/google/models/gemini-3-pro-image` was not found or your ' +
      "project does not have access to it.', 'status': 'NOT_FOUND'}}";

    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: rawVertexError},
      'Image generation',
    );

    const displayed = notificationSpy.show.calls.mostRecent().args[0] as string;
    expect(displayed).toBe(
      "Model 'gemini-3-pro-image' is not available in this project or region " +
        '(europe-west1). Ask an admin to enable access to this model in ' +
        'Vertex AI Model Garden or verify the deployment region, or choose ' +
        'another model.',
    );
  });

  it('does not capture trailing sentence periods into the model ID', () => {
    const rawVertexError =
      '404 NOT_FOUND: Publisher Model projects/secret-proj/locations/global/' +
      'publishers/google/models/gemini-3-pro-image. Not found.';

    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: rawVertexError},
      'Image generation',
    );

    const displayed = notificationSpy.show.calls.mostRecent().args[0] as string;
    expect(displayed).toBe(
      "Model 'gemini-3-pro-image' is not available in this project or region " +
        '(global). Ask an admin to enable access to this model in Vertex AI ' +
        'Model Garden or verify the deployment region, or choose another model.',
    );
  });

  it('normalizes raw Vertex permission denied and access denied errors', () => {
    const rawPermissionError =
      '403 PERMISSION_DENIED: Access denied on resource ' +
      'projects/secret-proj/locations/global/publishers/google/models/gemini-3.1-flash-tts-preview';

    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: rawPermissionError},
      'Audio generation',
    );

    const displayed = notificationSpy.show.calls.mostRecent().args[0] as string;
    expect(displayed).toBe(
      "Access to Model 'gemini-3.1-flash-tts-preview' was denied (global). " +
        'Ask an admin to enable Vertex AI access and required IAM permissions ' +
        'for this model, or choose another model.',
    );
  });

  it('gives explicit HTTP status codes precedence over not-found text markers', () => {
    const raw400Error =
      '400 INVALID_ARGUMENT: Requested entity was not found in payload for ' +
      'projects/p/locations/global/publishers/google/models/gemini-3-pro-image';
    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: raw400Error},
      'Image generation',
    );
    const displayed400 = notificationSpy.show.calls.mostRecent()
      .args[0] as string;
    expect(displayed400).toBe(raw400Error);
    expect(displayed400).not.toContain('is not available');

    const raw503Error =
      'Vertex AI call failed with 503 UNAVAILABLE: backend shard not found ' +
      'for projects/p/locations/global/publishers/google/models/gemini-3-pro-image';
    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: raw503Error},
      'Image generation',
    );
    const displayed503 = notificationSpy.show.calls.mostRecent()
      .args[0] as string;
    expect(displayed503).toBe(raw503Error);
    expect(displayed503).not.toContain('is not available');

    const raw403WithNotFoundText =
      '403 PERMISSION_DENIED: Resource ' +
      'projects/p/locations/global/publishers/google/models/gemini-3-pro-image ' +
      'was not found or caller lacks permission';
    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: raw403WithNotFoundText},
      'Image generation',
    );
    const displayed403 = notificationSpy.show.calls.mostRecent()
      .args[0] as string;
    expect(displayed403).toBe(
      "Access to Model 'gemini-3-pro-image' was denied (global). Ask an " +
        'admin to enable Vertex AI access and required IAM permissions for ' +
        'this model, or choose another model.',
    );
    expect(displayed403).not.toContain('is not available');
  });

  it('handles prefixed status codes, Title-Case SDK errors, separators, and embedded dicts', () => {
    const modelPath =
      'projects/p/locations/global/publishers/google/models/gemini-3-pro-image';
    const expected403 =
      "Access to Model 'gemini-3-pro-image' was denied (global). Ask an " +
      'admin to enable Vertex AI access and required IAM permissions for ' +
      'this model, or choose another model.';
    const expected404 =
      "Model 'gemini-3-pro-image' is not available in this project or region " +
      '(global). Ask an admin to enable access to this model in Vertex AI ' +
      'Model Garden or verify the deployment region, or choose another model.';

    const assertDisplayed = (rawMessage: string, expected: string) => {
      handleErrorSnackbar(
        {} as MatSnackBar,
        {message: rawMessage},
        'Image generation',
      );
      expect(notificationSpy.show.calls.mostRecent().args[0]).toBe(expected);
    };

    const raw400WithInnerError404 = `Request failed: 400 INVALID_ARGUMENT: inner error 404 for ${modelPath}`;
    assertDisplayed(raw400WithInnerError404, raw400WithInnerError404);
    assertDisplayed(
      `Request failed: 403 PERMISSION_DENIED: inner error 404 for ${modelPath}`,
      expected403,
    );

    assertDisplayed(
      `ClientError: 403 Forbidden. Resource ${modelPath} was not found`,
      expected403,
    );
    const raw503TitleCase = `ServerError: 503 Service Unavailable. Resource ${modelPath} not found`;
    assertDisplayed(raw503TitleCase, raw503TitleCase);

    const rawColon400 = `Backend error: 400 Parameter not found for ${modelPath}`;
    assertDisplayed(rawColon400, rawColon400);
    assertDisplayed(
      `Backend error: 403 Resource ${modelPath} was not found`,
      expected403,
    );
    const rawEquals400 = `Vertex request failed (status=400): item not found for ${modelPath}`;
    assertDisplayed(rawEquals400, rawEquals400);

    const rawDict400 =
      "{'error': {'code': 400, 'message': 'Publisher Model " +
      `${modelPath} was not found'}}`;
    assertDisplayed(rawDict400, rawDict400);
    assertDisplayed(
      "500 Internal Server Error: {'error': {'code': 404, 'message': " +
        `'Publisher Model ${modelPath} was not found'}}`,
      expected404,
    );
  });

  it('leaves non-Vertex 404/403 errors and GCS/generic models paths untouched', () => {
    const gcsError = 'Source asset gs://bucket/models/jacket.png was not found';
    handleErrorSnackbar({} as MatSnackBar, {message: gcsError}, 'Upload');
    expect(notificationSpy.show.calls.mostRecent().args[0]).toBe(gcsError);

    const apiPathError = 'GET /api/models/123 404 Not Found';
    handleErrorSnackbar({} as MatSnackBar, {message: apiPathError}, 'API');
    expect(notificationSpy.show.calls.mostRecent().args[0]).toBe(apiPathError);

    const quotaError = 'Vertex AI quota exceeded\nRetry after 60s';
    handleErrorSnackbar({} as MatSnackBar, {message: quotaError}, 'Quota');
    expect(notificationSpy.show.calls.mostRecent().args[0]).toBe(
      'Vertex AI quota exceeded',
    );

    const alreadyFormatted =
      "Model 'gemini-3-pro-image' is not available in this project or region " +
      '(global). Ask an admin to enable access to this model in Vertex AI ' +
      'Model Garden or verify the deployment region, or choose another model.';
    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: alreadyFormatted},
      'Image generation',
    );
    expect(notificationSpy.show.calls.mostRecent().args[0]).toBe(
      alreadyFormatted,
    );

    const alreadyFormatted403 =
      "Access to Model 'gemini-3-pro-image' was denied (global). Ask an " +
      'admin to enable Vertex AI access and required IAM permissions for ' +
      'this model, or choose another model.';
    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: alreadyFormatted403},
      'Image generation',
    );
    expect(notificationSpy.show.calls.mostRecent().args[0]).toBe(
      alreadyFormatted403,
    );
  });
});
