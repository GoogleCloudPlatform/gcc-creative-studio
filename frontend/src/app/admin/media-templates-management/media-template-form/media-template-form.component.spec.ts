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
import {ReactiveFormsModule} from '@angular/forms';
import {MAT_DIALOG_DATA, MatDialogRef} from '@angular/material/dialog';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatInputModule} from '@angular/material/input';
import {MatSelectModule} from '@angular/material/select';
import {MatChipsModule} from '@angular/material/chips';
import {MatIconModule} from '@angular/material/icon';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {NANO_BANANA_3_MODEL_ID} from '../../../common/config/model-config';
import {
  IndustryEnum,
  MediaTemplate,
  MimeTypeEnum,
} from '../../../fun-templates/media-template.model';
import {MediaTemplateFormComponent} from './media-template-form.component';

describe('MediaTemplateFormComponent', () => {
  const createComponent = async (template: Partial<MediaTemplate>) => {
    await TestBed.configureTestingModule({
      declarations: [MediaTemplateFormComponent],
      imports: [
        ReactiveFormsModule,
        MatFormFieldModule,
        MatInputModule,
        MatSelectModule,
        MatChipsModule,
        MatIconModule,
        NoopAnimationsModule,
      ],
      providers: [
        {provide: MatDialogRef, useValue: {close: jasmine.createSpy('close')}},
        {provide: MAT_DIALOG_DATA, useValue: {template}},
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(MediaTemplateFormComponent);
    const component = fixture.componentInstance;
    fixture.detectChanges();
    return {fixture, component};
  };

  it('includes Nano Banana 3 in imageModels and normalizes mixed-case/padded gemini-nano-banana-3', async () => {
    const {component} = await createComponent({
      id: 1,
      name: 'NB3 Template',
      description: 'Test',
      mimeType: MimeTypeEnum.IMAGE,
      industry: IndustryEnum.TECHNOLOGY,
      tags: [],
      gcsUris: ['gs://bucket/1.png'],
      presignedUrls: [],
      generationParameters: {
        prompt: 'Studio product shot',
        model: '  GEMINI-NANO-BANANA-3  ',
      },
    });

    expect(
      component.imageModels.some(
        m => m.value === NANO_BANANA_3_MODEL_ID && m.label === 'Nano Banana 3',
      ),
    ).toBeTrue();
    expect(component.form.get('generationParameters.model')?.value).toBe(
      NANO_BANANA_3_MODEL_ID,
    );
    expect(
      component.filteredGenerationModels.some(
        m => m.value === NANO_BANANA_3_MODEL_ID,
      ),
    ).toBeTrue();
  });

  it('preserves unknown legacy models with a Legacy label in updateFilteredModels', async () => {
    const {component} = await createComponent({
      id: 2,
      name: 'Legacy Template',
      description: 'Test',
      mimeType: MimeTypeEnum.IMAGE,
      industry: IndustryEnum.TECHNOLOGY,
      tags: [],
      gcsUris: ['gs://bucket/2.png'],
      presignedUrls: [],
      generationParameters: {
        prompt: 'Old shot',
        model: 'imagen-3.0-legacy-001',
      },
    });

    expect(
      component.filteredGenerationModels.some(
        m =>
          m.value === 'imagen-3.0-legacy-001' &&
          m.label === 'imagen-3.0-legacy-001 (Legacy)',
      ),
    ).toBeTrue();
  });
});
