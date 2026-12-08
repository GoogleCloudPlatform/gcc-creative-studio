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

import {signal} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {MatButtonModule} from '@angular/material/button';
import {MatDividerModule} from '@angular/material/divider';
import {MatIconModule} from '@angular/material/icon';
import {MatMenuModule} from '@angular/material/menu';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {MatTooltipModule} from '@angular/material/tooltip';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {Router} from '@angular/router';
import {of} from 'rxjs';
import {
  BrandGuidelineCatalogueResponse,
  BrandGuidelineModel,
} from '../../models/brand-guideline.model';
import {JobStatus} from '../../models/media-item.model';
import {WorkspaceRole} from '../../models/workspace-member.model';
import {Workspace, WorkspaceScope} from '../../models/workspace.model';
import {BrandGuidelineService} from '../../services/brand-guideline/brand-guideline.service';
import {WorkspaceStateService} from '../../../services/workspace/workspace-state.service';
import {
  BrandGuidelinePickerComponent,
  BrandGuidelineSelectionChange,
} from './brand-guideline-picker.component';

describe('BrandGuidelinePickerComponent', () => {
  const personalWs: Workspace = {
    id: 1,
    name: 'My Workspace',
    ownerId: '10',
    scope: WorkspaceScope.PERSONAL,
    members: [],
    memberIds: [],
    currentUserRole: WorkspaceRole.OWNER,
  };
  const sharedWsA: Workspace = {
    id: 10,
    name: 'Brand Team A',
    ownerId: '99',
    scope: WorkspaceScope.PRIVATE,
    members: [],
    memberIds: [],
    currentUserRole: WorkspaceRole.EDITOR,
  };
  const sharedWsB: Workspace = {
    id: 20,
    name: 'Brand Team B',
    ownerId: '99',
    scope: WorkspaceScope.PUBLIC,
    members: [],
    memberIds: [],
    currentUserRole: null,
  };

  const kitA1: BrandGuidelineModel = {
    id: 101,
    name: 'Core Brand',
    workspaceId: 10,
    isDefault: true,
    status: JobStatus.COMPLETED,
    colorPalette: ['#1A73E8', '#34A853'],
    sourcePdfGcsUris: ['gs://b/a1.pdf'],
  };
  const kitA2: BrandGuidelineModel = {
    id: 102,
    name: 'Holiday Kit',
    workspaceId: 10,
    isDefault: false,
    status: JobStatus.COMPLETED,
    colorPalette: ['#991B1B'],
    sourcePdfGcsUris: ['gs://b/a2.pdf'],
  };
  const kitAProcessing: BrandGuidelineModel = {
    id: 103,
    name: 'Extracting Kit',
    workspaceId: 10,
    isDefault: false,
    status: JobStatus.PROCESSING,
    colorPalette: [],
    sourcePdfGcsUris: ['gs://b/a3.pdf'],
  };

  let fixture: ComponentFixture<BrandGuidelinePickerComponent>;
  let component: BrandGuidelinePickerComponent;
  let workspaceStateService: WorkspaceStateService;
  let catalogueSignal: ReturnType<
    typeof signal<Record<number, BrandGuidelineModel[]>>
  >;
  let brandServiceSpy: jasmine.SpyObj<BrandGuidelineService>;
  let routerSpy: jasmine.SpyObj<Router>;

  beforeEach(async () => {
    catalogueSignal = signal<Record<number, BrandGuidelineModel[]>>({
      10: [kitA1, kitA2, kitAProcessing],
      20: [],
    });

    brandServiceSpy = jasmine.createSpyObj<BrandGuidelineService>(
      'BrandGuidelineService',
      ['listBrandGuidelinesForWorkspace'],
      {catalogueByWorkspace: catalogueSignal},
    );
    brandServiceSpy.listBrandGuidelinesForWorkspace.and.callFake(wsId =>
      of({
        data: catalogueSignal()[wsId] ?? [],
        count: (catalogueSignal()[wsId] ?? []).length,
        page: 1,
        pageSize: 100,
        totalPages: 1,
      } as BrandGuidelineCatalogueResponse),
    );

    routerSpy = jasmine.createSpyObj<Router>('Router', ['navigate']);
    routerSpy.navigate.and.returnValue(Promise.resolve(true));

    await TestBed.configureTestingModule({
      declarations: [BrandGuidelinePickerComponent],
      imports: [
        NoopAnimationsModule,
        MatButtonModule,
        MatDividerModule,
        MatIconModule,
        MatMenuModule,
        MatProgressSpinnerModule,
        MatTooltipModule,
      ],
      providers: [
        WorkspaceStateService,
        {provide: BrandGuidelineService, useValue: brandServiceSpy},
        {provide: Router, useValue: routerSpy},
      ],
    }).compileComponents();

    workspaceStateService = TestBed.inject(WorkspaceStateService);
    workspaceStateService.setWorkspaces([personalWs, sharedWsA, sharedWsB]);
    workspaceStateService.setActiveWorkspaceId(personalWs.id);

    fixture = TestBed.createComponent(BrandGuidelinePickerComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('disables picker and clears selection when PERSONAL workspace is active (Option A)', () => {
    const emitted: BrandGuidelineSelectionChange[] = [];
    component.selectionChange.subscribe(v => emitted.push(v));

    expect(component.isPersonalWorkspace()).toBeTrue();
    const button = fixture.nativeElement.querySelector(
      'button.brand-picker-trigger',
    ) as HTMLButtonElement;
    expect(button.disabled).toBeTrue();

    // Switching from shared with active kit back to personal resets selection.
    workspaceStateService.setActiveWorkspaceId(sharedWsA.id);
    fixture.detectChanges();
    component.selectGuideline(kitA2);
    expect(component.selectedGuideline()?.id).toBe(102);

    workspaceStateService.setActiveWorkspaceId(personalWs.id);
    fixture.detectChanges();
    expect(emitted[emitted.length - 1]).toEqual({
      useBrandGuidelines: false,
      brandGuidelineId: null,
    });
  });

  it('loads shared workspace completed kits, emits selection changes, and clears stale selection on workspace switch', () => {
    const emitted: BrandGuidelineSelectionChange[] = [];
    component.selectionChange.subscribe(v => emitted.push(v));

    workspaceStateService.setActiveWorkspaceId(sharedWsA.id);
    fixture.detectChanges();

    expect(
      brandServiceSpy.listBrandGuidelinesForWorkspace,
    ).toHaveBeenCalledWith(10, {limit: 100});
    expect(component.completedGuidelines().map(k => k.id)).toEqual([101, 102]);

    component.selectGuideline(kitA2);
    expect(emitted[emitted.length - 1]).toEqual({
      useBrandGuidelines: true,
      brandGuidelineId: 102,
    });

    // Switch to sharedWsB where kit 102 does not exist -> auto-clears.
    workspaceStateService.setActiveWorkspaceId(sharedWsB.id);
    fixture.detectChanges();
    expect(emitted[emitted.length - 1]).toEqual({
      useBrandGuidelines: false,
      brandGuidelineId: null,
    });
  });

  it('navigates to /brand-guidelines when clicking Manage Catalogue', () => {
    component.openCatalogue();
    expect(routerSpy.navigate).toHaveBeenCalledWith(['/brand-guidelines']);
  });

  it('preserves restored selection while activeWorkspace is null (still loading) and resolves cleanly once loaded', () => {
    // Reset workspaces to unloaded state BEFORE mounting a fresh picker.
    workspaceStateService.setWorkspaces([]);
    workspaceStateService.setActiveWorkspaceId(null);

    const freshFixture = TestBed.createComponent(BrandGuidelinePickerComponent);
    const freshComponent = freshFixture.componentInstance;
    const emitted: BrandGuidelineSelectionChange[] = [];
    freshComponent.selectionChange.subscribe(v => emitted.push(v));

    // Simulate Home/Video restoring persisted selection from localStorage before workspaces load.
    freshComponent.useBrandGuidelines = true;
    freshComponent.selectedGuidelineId = 102;
    freshFixture.detectChanges();

    // Button is disabled while loading, and NO selectionChange(false, null) was emitted!
    expect(freshComponent.isDisabled()).toBeTrue();
    expect(emitted.length).toBe(0);

    // Workspaces finish loading and resolve to sharedWsA where kit 102 exists.
    workspaceStateService.setWorkspaces([personalWs, sharedWsA, sharedWsB]);
    workspaceStateService.setActiveWorkspaceId(sharedWsA.id);
    freshFixture.detectChanges();

    expect(freshComponent.isDisabled()).toBeFalse();
    expect(freshComponent.selectedGuideline()?.id).toBe(102);
    expect(emitted.length).toBe(0);
  });

  it('uses effective palette swatches for sub-guidelines in the picker trigger', () => {
    const subKit: BrandGuidelineModel = {
      id: 104,
      name: 'Q4 Holiday',
      workspaceId: 10,
      parentGuidelineId: 101,
      parentGuidelineName: 'Acme Core',
      status: JobStatus.COMPLETED,
      colorPalette: [],
      sourcePdfGcsUris: [],
      effective: {
        colorPalette: ['#1A73E8', '#B91C1C'],
        brandDonts: [],
        fieldSources: {color_palette: 'inherited'},
      },
    };
    catalogueSignal.set({10: [kitA1, subKit]});
    workspaceStateService.setActiveWorkspaceId(sharedWsA.id);
    fixture.detectChanges();

    component.selectGuideline(subKit);
    fixture.detectChanges();

    const swatches = fixture.nativeElement.querySelectorAll('.swatch-mini');
    expect(swatches.length).toBe(2);
  });
});
