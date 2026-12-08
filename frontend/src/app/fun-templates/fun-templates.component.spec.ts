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

import {ComponentFixture, TestBed} from '@angular/core/testing';
import {FormsModule, ReactiveFormsModule} from '@angular/forms';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatInputModule} from '@angular/material/input';
import {MatSelectModule} from '@angular/material/select';
import {MatChipsModule} from '@angular/material/chips';
import {MatIconModule} from '@angular/material/icon';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {provideHttpClient} from '@angular/common/http';
import {provideHttpClientTesting} from '@angular/common/http/testing';
import {provideRouter, Router} from '@angular/router';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {CUSTOM_ELEMENTS_SCHEMA} from '@angular/core';
import {of} from 'rxjs';

import {FunTemplatesComponent} from './fun-templates.component';
import {
  IndustryEnum,
  MediaTemplate,
  MimeTypeEnum,
} from './media-template.model';
import {MediaTemplatesService} from '../admin/media-templates-management/media-templates.service';

describe('FunTemplatesComponent', () => {
  let component: FunTemplatesComponent;
  let fixture: ComponentFixture<FunTemplatesComponent>;

  const sampleTemplates: MediaTemplate[] = [
    {
      id: 1,
      name: 'NB3 Canonical',
      description: 'Canonical NB3 template',
      mimeType: MimeTypeEnum.IMAGE,
      industry: IndustryEnum.TECHNOLOGY,
      tags: ['studio'],
      presignedUrls: ['https://example.com/1.png'],
      generationParameters: {model: 'gemini-nano-banana-3'},
    },
    {
      id: 2,
      name: 'Legacy Alias',
      description: 'Legacy alias template',
      mimeType: MimeTypeEnum.IMAGE,
      industry: IndustryEnum.TECHNOLOGY,
      tags: ['legacy'],
      presignedUrls: ['https://example.com/2.png'],
      generationParameters: {model: '  GEMINI-NANO-BANANA-3  '},
    },
    {
      id: 3,
      name: 'Veo Promo',
      description: 'Video template',
      mimeType: MimeTypeEnum.VIDEO,
      industry: IndustryEnum.ENTERTAINMENT,
      tags: ['video'],
      presignedUrls: ['https://example.com/3.mp4'],
      generationParameters: {model: 'veo-3.1-fast-generate-001'},
    },
  ];

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      declarations: [FunTemplatesComponent],
      imports: [
        FormsModule,
        ReactiveFormsModule,
        MatFormFieldModule,
        MatInputModule,
        MatSelectModule,
        MatChipsModule,
        MatIconModule,
        MatProgressSpinnerModule,
        NoopAnimationsModule,
      ],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: MediaTemplatesService,
          useValue: {
            getMediaTemplates: () => of({data: sampleTemplates}),
          },
        },
      ],
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
    }).compileComponents();

    fixture = TestBed.createComponent(FunTemplatesComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('aligns model labels and filters with MODEL_CONFIGS and normalizes NB3 casing/whitespace', () => {
    expect(component.getModelLabel('gemini-nano-banana-3')).toContain(
      'Nano Banana 3',
    );
    expect(component.getModelLabel('  GEMINI-NANO-BANANA-3  ')).toContain(
      'Nano Banana 3',
    );
    expect(
      component.modelOptions.some(o => o.value === 'gemini-nano-banana-3'),
    ).toBeTrue();

    component.templateFilter.model = 'gemini-nano-banana-3';
    component.applyFilters();
    expect(component.filteredTemplates.map(t => t.id)).toEqual([1, 2]);

    component.templateFilter.mediaType = MimeTypeEnum.VIDEO;
    component.onMediaTypeChange();
    expect(component.templateFilter.model).toBeNull();
    expect(component.filteredTemplates.map(t => t.id)).toEqual([3]);
  });

  it('normalizes mixed-case/padded gemini-nano-banana-3 model on useTemplate', () => {
    const router = TestBed.inject(Router);
    const navSpy = spyOn(router, 'navigate');
    component.useTemplate(sampleTemplates[1]);
    expect(navSpy).toHaveBeenCalledWith(['/'], {
      state: {
        templateParams: {model: 'gemini-nano-banana-3'},
        sourceAssets: undefined,
      },
    });
  });
});
