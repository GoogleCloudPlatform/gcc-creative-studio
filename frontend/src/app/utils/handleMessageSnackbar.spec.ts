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

import {Injector} from '@angular/core';
import {MatSnackBar} from '@angular/material/snack-bar';
import {AppInjector, setAppInjector} from '../app-injector';
import {NotificationService} from '../common/services/notification.service';
import {handleErrorSnackbar} from './handleMessageSnackbar';

describe('handleErrorSnackbar', () => {
  let notificationSpy: jasmine.SpyObj<NotificationService>;

  beforeEach(() => {
    notificationSpy = jasmine.createSpyObj('NotificationService', ['show']);
    if (!AppInjector) {
      const injector = Injector.create({
        providers: [{provide: NotificationService, useValue: notificationSpy}],
      });
      setAppInjector(injector);
    }
    spyOn(AppInjector, 'get').and.returnValue(notificationSpy);
    spyOn(console, 'error');
  });

  it('normalizes multi-line raw Vertex publisher 404 errors into actionable guidance', () => {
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

    expect(notificationSpy.show).toHaveBeenCalled();
    const displayed = notificationSpy.show.calls.mostRecent().args[0] as string;
    expect(displayed).toContain('gemini-3-pro-image');
    expect(displayed).toContain('europe-west1');
    expect(displayed).toContain('Vertex AI');
    expect(displayed).not.toContain('secret-proj');
    expect(displayed).not.toContain('404 NOT_FOUND.');
  });

  it('normalizes raw Vertex permission denied errors into actionable guidance', () => {
    const rawPermissionError =
      '403 PERMISSION_DENIED: Permission denied on resource ' +
      'projects/secret-proj/locations/global/publishers/google/models/gemini-3.1-flash-tts-preview';

    handleErrorSnackbar(
      {} as MatSnackBar,
      {message: rawPermissionError},
      'Audio generation',
    );

    const displayed = notificationSpy.show.calls.mostRecent().args[0] as string;
    expect(displayed).toContain('gemini-3.1-flash-tts-preview');
    expect(displayed).toContain('Vertex AI');
    expect(displayed).not.toContain('secret-proj');
  });
});
