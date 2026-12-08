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

import {ClipboardModule} from '@angular/cdk/clipboard';
import {NO_ERRORS_SCHEMA, signal} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {FormsModule} from '@angular/forms';
import {MatButtonModule} from '@angular/material/button';
import {MatDialog, MatDialogRef} from '@angular/material/dialog';
import {MatIconModule} from '@angular/material/icon';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {MatSnackBar} from '@angular/material/snack-bar';
import {MatTooltipModule} from '@angular/material/tooltip';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {Router} from '@angular/router';
import {of, Subject} from 'rxjs';
import {
  BrandGuidelineCatalogueResponse,
  BrandGuidelineModel,
} from '../common/models/brand-guideline.model';
import {JobStatus} from '../common/models/media-item.model';
import {UserModel, UserRolesEnum} from '../common/models/user.model';
import {WorkspaceRole} from '../common/models/workspace-member.model';
import {Workspace, WorkspaceScope} from '../common/models/workspace.model';
import {BrandGuidelineService} from '../common/services/brand-guideline/brand-guideline.service';
import {NotificationService} from '../common/services/notification.service';
import {UserService} from '../common/services/user.service';
import {ImageStateService} from '../services/image-state.service';
import {VideoStateService} from '../services/video-state.service';
import {AudioStateService} from '../services/audio-state.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {useTestBedAppInjector} from '../testing/app-injector.testing';
import {BrandGuidelinesCatalogueComponent} from './brand-guidelines-catalogue.component';

describe('BrandGuidelinesCatalogueComponent', () => {
  const personalWs: Workspace = {
    id: 1,
    name: 'My Workspace',
    ownerId: '10',
    scope: WorkspaceScope.PERSONAL,
    members: [],
    memberIds: [],
    currentUserRole: WorkspaceRole.OWNER,
  };
  const adminTeamWs: Workspace = {
    id: 10,
    name: 'Acme Marketing',
    ownerId: '99',
    scope: WorkspaceScope.PRIVATE,
    members: [],
    memberIds: [],
    currentUserRole: WorkspaceRole.ADMIN,
  };
  const editorTeamWs: Workspace = {
    id: 11,
    name: 'Read Only Team',
    ownerId: '99',
    scope: WorkspaceScope.PRIVATE,
    members: [],
    memberIds: [],
    currentUserRole: WorkspaceRole.EDITOR,
  };

  const kits: BrandGuidelineModel[] = [
    {
      id: 101,
      name: 'Acme Core',
      category: 'Core Brand',
      description: 'Master brand guide',
      tags: ['core'],
      isDefault: true,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      colorPalette: ['#1A73E8'],
      sourcePdfGcsUris: ['gs://b/core.pdf'],
    },
    {
      id: 102,
      name: 'Holiday Campaign',
      category: 'Campaign',
      description: 'Seasonal Q4 visuals',
      tags: ['holiday'],
      isDefault: false,
      workspaceId: 10,
      status: JobStatus.COMPLETED,
      colorPalette: ['#991B1B'],
      sourcePdfGcsUris: ['gs://b/holiday.pdf'],
    },
  ];

  let fixture: ComponentFixture<BrandGuidelinesCatalogueComponent>;
  let component: BrandGuidelinesCatalogueComponent;
  let workspaceStateService: WorkspaceStateService;
  let imageStateService: ImageStateService;
  let videoStateService: VideoStateService;
  let catalogueSignal: ReturnType<
    typeof signal<Record<number, BrandGuidelineModel[]>>
  >;
  let totalCountSignal: ReturnType<typeof signal<Record<number, number>>>;
  let brandServiceSpy: jasmine.SpyObj<BrandGuidelineService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let routerSpy: jasmine.SpyObj<Router>;

  const user: UserModel = {
    id: 10,
    email: 'admin@example.com',
    roles: [UserRolesEnum.USER],
  };

  beforeEach(async () => {
    catalogueSignal = signal<Record<number, BrandGuidelineModel[]>>({
      10: kits,
      11: [{...kits[0], workspaceId: 11}],
    });
    totalCountSignal = signal<Record<number, number>>({10: 2, 11: 1});
    const jobFinished$ = new Subject<BrandGuidelineModel>();

    brandServiceSpy = jasmine.createSpyObj<BrandGuidelineService>(
      'BrandGuidelineService',
      [
        'listBrandGuidelinesForWorkspace',
        'getBrandGuidelineById',
        'createBrandGuideline',
        'createManualBrandGuideline',
        'updateBrandGuideline',
        'setDefaultBrandGuideline',
        'detachBrandGuideline',
        'deleteBrandGuideline',
      ],
      {
        catalogueByWorkspace: catalogueSignal,
        totalCountByWorkspace: totalCountSignal,
        jobFinished$: jobFinished$.asObservable(),
      },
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
    brandServiceSpy.setDefaultBrandGuideline.and.returnValue(
      of({...kits[1], isDefault: true}),
    );
    brandServiceSpy.createManualBrandGuideline.and.returnValue(
      of({
        id: 201,
        name: 'Manual Kit',
        workspaceId: 10,
        status: JobStatus.COMPLETED,
        colorPalette: ['#1A73E8'],
        sourcePdfGcsUris: [],
      } as BrandGuidelineModel),
    );
    brandServiceSpy.updateBrandGuideline.and.returnValue(
      of({...kits[0], name: 'Acme Core Updated'}),
    );
    brandServiceSpy.detachBrandGuideline.and.returnValue(
      of({...kits[1], parentGuidelineId: null, parentGuidelineName: null}),
    );
    brandServiceSpy.deleteBrandGuideline.and.returnValue(of(void 0));

    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
    routerSpy = jasmine.createSpyObj<Router>('Router', ['navigate']);
    routerSpy.navigate.and.returnValue(Promise.resolve(true));

    await TestBed.configureTestingModule({
      declarations: [BrandGuidelinesCatalogueComponent],
      imports: [
        ClipboardModule,
        FormsModule,
        NoopAnimationsModule,
        MatButtonModule,
        MatIconModule,
        MatProgressSpinnerModule,
        MatTooltipModule,
      ],
      providers: [
        WorkspaceStateService,
        ImageStateService,
        VideoStateService,
        {provide: BrandGuidelineService, useValue: brandServiceSpy},
        {provide: UserService, useValue: {getUserDetails: () => user}},
        {provide: MatDialog, useValue: dialogSpy},
        {
          provide: MatSnackBar,
          useValue: jasmine.createSpyObj('MatSnackBar', ['open']),
        },
        {
          provide: NotificationService,
          useValue: jasmine.createSpyObj('NotificationService', ['show']),
        },
        {provide: Router, useValue: routerSpy},
      ],
      schemas: [NO_ERRORS_SCHEMA],
    }).compileComponents();

    useTestBedAppInjector();
    workspaceStateService = TestBed.inject(WorkspaceStateService);
    imageStateService = TestBed.inject(ImageStateService);
    videoStateService = TestBed.inject(VideoStateService);
    workspaceStateService.setWorkspaces([
      personalWs,
      adminTeamWs,
      editorTeamWs,
    ]);
    workspaceStateService.setActiveWorkspaceId(personalWs.id);

    fixture = TestBed.createComponent(BrandGuidelinesCatalogueComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('shows Personal Workspace guard with shared workspace jump buttons (Option A)', () => {
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Brand Guidelines belong to Shared Workspaces');
    expect(component.sharedWorkspaces().map(w => w.id)).toEqual([10, 11]);

    component.switchToWorkspace(adminTeamWs.id);
    fixture.detectChanges();
    expect(component.isPersonalWorkspace()).toBeFalse();
    expect(
      brandServiceSpy.listBrandGuidelinesForWorkspace,
    ).toHaveBeenCalledWith(10, {limit: 100});
  });

  it('filters catalogue by search query and category and gates management by workspace role', () => {
    workspaceStateService.setActiveWorkspaceId(adminTeamWs.id);
    fixture.detectChanges();
    expect(component.canManage()).toBeTrue();
    expect(component.filteredGuidelines().length).toBe(2);

    component.selectCategory('Campaign');
    expect(component.filteredGuidelines().map(g => g.id)).toEqual([102]);

    component.selectCategory('All');
    component.onSearchInput('core');
    expect(component.filteredGuidelines().map(g => g.id)).toEqual([101]);

    // Switching to EDITOR workspace disables management mutations.
    workspaceStateService.setActiveWorkspaceId(editorTeamWs.id);
    fixture.detectChanges();
    expect(component.canManage()).toBeFalse();
    component.openAddDialog();
    component.setDefault(kits[1]);
    expect(dialogSpy.open).not.toHaveBeenCalled();
    expect(brandServiceSpy.setDefaultBrandGuideline).not.toHaveBeenCalled();
  });

  it('reserves badge-row height so default and non-default card titles align vertically', () => {
    const defaultNoCategory: BrandGuidelineModel = {
      ...kits[0],
      category: undefined,
      isDefault: true,
    };
    const plainKit: BrandGuidelineModel = {
      ...kits[1],
      category: undefined,
      isDefault: false,
    };
    brandServiceSpy.listBrandGuidelinesForWorkspace.and.returnValue(
      of({
        data: [defaultNoCategory, plainKit],
        count: 2,
        page: 1,
        pageSize: 100,
        totalPages: 1,
      }),
    );

    workspaceStateService.setActiveWorkspaceId(adminTeamWs.id);
    fixture.detectChanges();

    const cards = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll(
        '.guideline-card',
      ),
    );
    expect(cards.length).toBe(2);

    const badgeRows = cards.map(card => card.querySelector('.card-badges-row'));
    expect(badgeRows[0]).toBeTruthy();
    expect(badgeRows[1]).toBeTruthy();
    expect(getComputedStyle(badgeRows[1]!).minHeight).toBe('24px');

    const offsets = cards.map(card => {
      const title = card.querySelector('h3')!;
      return (
        title.getBoundingClientRect().top - card.getBoundingClientRect().top
      );
    });
    expect(offsets[0]).toBeCloseTo(offsets[1], 0);
  });

  it('sets default, deletes after confirmation, and launches Image/Video Gen with selected kit', () => {
    workspaceStateService.setActiveWorkspaceId(adminTeamWs.id);
    fixture.detectChanges();

    component.setDefault(kits[1]);
    expect(brandServiceSpy.setDefaultBrandGuideline).toHaveBeenCalledWith(102);

    dialogSpy.open.and.returnValue({
      afterClosed: () => of(true),
    } as MatDialogRef<unknown>);
    component.confirmDelete(kits[1]);
    expect(brandServiceSpy.deleteBrandGuideline).toHaveBeenCalledWith(102, 10);

    component.useInStudio(kits[1], 'image');
    expect(imageStateService.getState().useBrandGuidelines).toBeTrue();
    expect(imageStateService.getState().brandGuidelineId).toBe(102);
    expect(routerSpy.navigate).toHaveBeenCalledWith(['/']);

    component.useInStudio(kits[0], 'video');
    expect(videoStateService.getState().useBrandGuidelines).toBeTrue();
    expect(videoStateService.getState().brandGuidelineId).toBe(101);
    expect(routerSpy.navigate).toHaveBeenCalledWith(['/video']);

    const audioStateService = TestBed.inject(AudioStateService);
    component.useInStudio(kits[1], 'audio');
    expect(audioStateService.getState().useBrandGuidelines).toBeTrue();
    expect(audioStateService.getState().brandGuidelineId).toBe(102);
    expect(routerSpy.navigate).toHaveBeenCalledWith(['/audio']);
  });

  it('handles manual creation from Add dialog and inline editing from card Edit action', () => {
    workspaceStateService.setActiveWorkspaceId(adminTeamWs.id);
    fixture.detectChanges();

    const manualPayload = {
      workspaceId: 10,
      name: 'Manual Kit',
      colorPalette: ['#1A73E8'],
      visualStyleSummary: 'Bright studio.',
    };
    dialogSpy.open.and.returnValue({
      afterClosed: () => of({manualCreate: manualPayload}),
    } as MatDialogRef<unknown>);

    component.openAddDialog();
    expect(brandServiceSpy.createManualBrandGuideline).toHaveBeenCalledWith(
      manualPayload,
    );

    const editPayload = {name: 'Acme Core Updated'};
    dialogSpy.open.and.returnValue({
      afterClosed: () => of({inlineEdit: editPayload}),
    } as MatDialogRef<unknown>);

    component.openEditDialog(kits[0]);
    expect(brandServiceSpy.updateBrandGuideline).toHaveBeenCalledWith(
      101,
      editPayload,
    );
  });

  it('groups parent and sub-kits into a family container, sorts deterministically, blocks parent delete, and detaches sub-kits', () => {
    const parentKit: BrandGuidelineModel = {
      ...kits[0],
      childCount: 1,
    };
    const subKit: BrandGuidelineModel = {
      ...kits[1],
      parentGuidelineId: 101,
      parentGuidelineName: 'Acme Core',
      effective: {
        colorPalette: ['#991B1B', '#1A73E8'],
        brandDonts: ['neon'],
        fieldSources: {color_palette: 'extended'},
      },
    };
    const standaloneKit: BrandGuidelineModel = {
      ...kits[0],
      id: 103,
      name: 'Pepsi',
      isDefault: false,
      childCount: 0,
    };
    catalogueSignal.set({10: [standaloneKit, subKit, parentKit]});
    workspaceStateService.setActiveWorkspaceId(adminTeamWs.id);
    fixture.detectChanges();

    const sections = component.catalogueSections();
    expect(sections.families.length).toBe(1);
    expect(sections.families[0].parent.id).toBe(101);
    expect(sections.families[0].children.map(c => c.id)).toEqual([102]);
    expect(sections.standalone.map(s => s.id)).toEqual([103]);

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('.family-card').length).toBe(1);
    expect(el.querySelectorAll('.sub-kit-card').length).toBe(1);
    expect(el.textContent).toContain('1 sub-kit');
    expect(el.textContent).toContain('Palette Extended');
    expect(el.textContent).toContain('Standalone Brand Kits');

    // Filtering by a sub-kit-only category surfaces the sub-kit cleanly with its parent badge
    component.selectCategory('Campaign');
    fixture.detectChanges();
    expect(component.catalogueSections().families.length).toBe(0);
    expect(component.catalogueSections().standalone.map(s => s.id)).toEqual([
      102,
    ]);
    expect(el.textContent).toContain('Acme Core');
    component.selectCategory('All');
    fixture.detectChanges();

    // Delete parent with active children is blocked before opening confirmation
    dialogSpy.open.calls.reset();
    component.confirmDelete(parentKit);
    expect(dialogSpy.open).not.toHaveBeenCalled();
    expect(brandServiceSpy.deleteBrandGuideline).not.toHaveBeenCalled();

    // Create sub-guideline opens dialog with parentGuideline pre-populated
    dialogSpy.open.and.returnValue({
      afterClosed: () => of(undefined),
    } as MatDialogRef<unknown>);
    component.openCreateSubGuidelineDialog(parentKit);
    expect(dialogSpy.open).toHaveBeenCalled();
    const openConfig = dialogSpy.open.calls.mostRecent().args[1] as {
      data: {parentGuideline?: BrandGuidelineModel; initialMode?: string};
    };
    expect(openConfig.data.parentGuideline?.id).toBe(101);
    expect(openConfig.data.initialMode).toBe('manual');

    // Detach confirms and invokes service
    dialogSpy.open.and.returnValue({
      afterClosed: () => of(true),
    } as MatDialogRef<unknown>);
    component.confirmDetach(subKit);
    expect(brandServiceSpy.detachBrandGuideline).toHaveBeenCalledWith(102, 101);
  });

  it('strips raw markdown syntax from card preview summaries', () => {
    const kit: BrandGuidelineModel = {
      ...kits[0],
      id: 200,
      description: null,
      visualStyleSummary:
        '### Core Identity\nBuilt on **Democratic Design** and *warm* `minimalism`.',
    };

    expect(component.getCardPreviewText(kit)).toBe(
      'Core Identity Built on Democratic Design and warm minimalism.',
    );
  });
});
