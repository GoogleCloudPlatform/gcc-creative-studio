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

import {HttpErrorResponse} from '@angular/common/http';
import {TestBed, fakeAsync, tick} from '@angular/core/testing';
import {MatSnackBar} from '@angular/material/snack-bar';
import {ActivatedRoute, Params, Router} from '@angular/router';
import {
  BehaviorSubject,
  EMPTY,
  NEVER,
  Observable,
  Subject,
  of,
  throwError,
} from 'rxjs';
import {Project} from '../../common/models/project.model';
import {WorkspaceRole} from '../../common/models/workspace-member.model';
import {Workspace, WorkspaceScope} from '../../common/models/workspace.model';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {AgentChatService} from './agent-chat.service';
import {ProjectService} from './project/project.service';
import {
  BEFORE_LEAVE_TIMEOUT_MS,
  LAST_PROJECT_STORAGE_KEY,
  ProjectStateService,
  parseId,
} from './project-state.service';
import {TimelineStateService} from './timeline-state.service';

function project(id: number, overrides: Partial<Project> = {}): Project {
  return {
    id,
    workspace_id: 10,
    owner_id: 1,
    name: `Project ${id}`,
    is_default: false,
    created_at: '',
    updated_at: '',
    session_count: 0,
    latest_session_id: null,
    latest_timeline_id: null,
    ...overrides,
  };
}

const DEFAULT = project(1, {name: 'Default project', is_default: true});
const LAUNCH = project(2, {name: 'Launch', latest_session_id: 'sess-2'});
const MANUAL = project(3, {name: 'Manual edit', latest_timeline_id: 42});
const FAR_DEFAULT = project(30, {
  workspace_id: 20,
  name: 'Default project',
  is_default: true,
});

/** A workspace as the list reports it, with the caller's effective role. */
function workspace(
  id: number,
  scope: WorkspaceScope,
  currentUserRole?: WorkspaceRole,
): Workspace {
  return {
    id,
    name: `Workspace ${id}`,
    ownerId: '1',
    scope,
    members: [],
    memberIds: [],
    currentUserRole,
  };
}

describe('ProjectStateService', () => {
  let service: ProjectStateService;
  let queryParams$: BehaviorSubject<Params>;
  let workspaceState: WorkspaceStateService;
  let projectService: jasmine.SpyObj<ProjectService>;
  let agentChat: jasmine.SpyObj<AgentChatService>;
  let timelineState: jasmine.SpyObj<TimelineStateService>;
  let navigate: jasmine.Spy;
  let route: {queryParams: Observable<Params>};

  /** What every entry navigation writes. */
  const entry = (
    projectId: number,
    sessionId: string | null = null,
    timelineId: number | null = null,
  ) => ({
    relativeTo: route,
    queryParamsHandling: 'merge',
    queryParams: {projectId, sessionId, storyboardId: null, timelineId},
  });

  const adoption = (projectId: number) => ({
    relativeTo: route,
    queryParamsHandling: 'merge',
    queryParams: {projectId},
  });

  function start(params: Params = {}, workspaceId: number | null = 10) {
    queryParams$.next(params);
    service.init();
    workspaceState.setActiveWorkspaceId(workspaceId);
  }

  beforeEach(() => {
    localStorage.removeItem(LAST_PROJECT_STORAGE_KEY);
    queryParams$ = new BehaviorSubject<Params>({});
    route = {queryParams: queryParams$.asObservable()};
    navigate = jasmine.createSpy('navigate').and.resolveTo(true);
    projectService = jasmine.createSpyObj<ProjectService>('ProjectService', [
      'list',
      'ensureDefault',
      'get',
      'create',
      'rename',
      'delete',
      'resolve',
    ]);
    projectService.list.and.callFake(workspaceId =>
      of(workspaceId === 20 ? [FAR_DEFAULT] : [DEFAULT, LAUNCH, MANUAL]),
    );
    projectService.get.and.callFake(id =>
      of([DEFAULT, LAUNCH, MANUAL, FAR_DEFAULT].find(p => p.id === id)!),
    );
    agentChat = jasmine.createSpyObj<AgentChatService>('AgentChatService', [
      'resetConversation',
    ]);
    timelineState = jasmine.createSpyObj<TimelineStateService>(
      'TimelineStateService',
      ['resetForProjectSwitch'],
    );

    TestBed.configureTestingModule({
      providers: [
        ProjectStateService,
        {provide: Router, useValue: {navigate}},
        {provide: ActivatedRoute, useValue: route},
        {provide: ProjectService, useValue: projectService},
        {provide: AgentChatService, useValue: agentChat},
        {provide: TimelineStateService, useValue: timelineState},
        {provide: MatSnackBar, useValue: {open: jasmine.createSpy('open')}},
      ],
    });
    workspaceState = TestBed.inject(WorkspaceStateService);
    service = TestBed.inject(ProjectStateService);
  });

  afterEach(() => localStorage.removeItem(LAST_PROJECT_STORAGE_KEY));

  describe('entering a workspace', () => {
    it('enters the default project with ONE navigation', () => {
      start();

      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
      expect(agentChat.resetConversation).toHaveBeenCalledTimes(1);
      expect(timelineState.resetForProjectSwitch).toHaveBeenCalledTimes(1);
      expect(service.activeProjectId()).toBe(1);
      expect(service.activeProject()?.name).toBe('Default project');
      expect(service.isReadyFor(10, 1)).toBeTrue();
    });

    it('enters the last project of the workspace and restores its chat', () => {
      localStorage.setItem(LAST_PROJECT_STORAGE_KEY, JSON.stringify({10: 2}));

      start();

      expect(navigate).toHaveBeenCalledOnceWith([], entry(2, 'sess-2'));
    });

    it('restores the latest manual timeline when there is no chat', () => {
      localStorage.setItem(LAST_PROJECT_STORAGE_KEY, JSON.stringify({10: 3}));

      start();

      expect(navigate).toHaveBeenCalledOnceWith([], entry(3, null, 42));
    });

    it('creates the default project of a workspace without projects', () => {
      projectService.list.and.returnValue(of([]));
      projectService.ensureDefault.and.returnValue(of(DEFAULT));

      start();

      expect(projectService.ensureDefault).toHaveBeenCalledWith(10);
      expect(service.projects()).toEqual([DEFAULT]);
      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
    });

    it('replaces a stale or foreign projectId', () => {
      start({projectId: '999'});

      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
    });

    it('remembers the project entered in each workspace', () => {
      start();

      expect(
        JSON.parse(localStorage.getItem(LAST_PROJECT_STORAGE_KEY)!),
      ).toEqual({10: 1});
    });

    it('ignores a stored array and rewrites it as a record', () => {
      // `typeof [] === 'object'`: slot 10 must not pass for workspace 10.
      const stale: number[] = [];
      stale[10] = 2;
      localStorage.setItem(LAST_PROJECT_STORAGE_KEY, JSON.stringify(stale));

      start();

      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
      expect(
        JSON.parse(localStorage.getItem(LAST_PROJECT_STORAGE_KEY)!),
      ).toEqual({10: 1});
    });

    it('waits for a workspace', () => {
      start({}, null);

      expect(projectService.list).not.toHaveBeenCalled();
      expect(service.isReadyFor(10, 1)).toBeFalse();
    });
  });

  describe('steady state and history', () => {
    beforeEach(() => {
      start();
      queryParams$.next({projectId: '1'}); // The echo of the entry.
      navigate.calls.reset();
      agentChat.resetConversation.calls.reset();
    });

    it('ignores the echo of its own and of the chat navigations', () => {
      queryParams$.next({projectId: '1', sessionId: 'chat-picked'});

      expect(navigate).not.toHaveBeenCalled();
      expect(projectService.list).toHaveBeenCalledTimes(1);
    });

    it('adopts a known project from Back/Forward without resetting', () => {
      queryParams$.next({projectId: '2', sessionId: 'sess-2'});

      expect(service.activeProjectId()).toBe(2);
      expect(navigate).not.toHaveBeenCalled();
      expect(agentChat.resetConversation).not.toHaveBeenCalled();
      expect(projectService.resolve).not.toHaveBeenCalled();
    });

    it('flushes the project it leaves on Back/Forward, before adopting', () => {
      const leaving: Array<number | null> = [];
      service.registerBeforeLeave(() => {
        leaving.push(service.activeProjectId());
        return of(null);
      });

      queryParams$.next({projectId: '2', sessionId: 'sess-2'});

      // Once, while the project being left was still the active one.
      expect(leaving).toEqual([1]);
      expect(service.activeProjectId()).toBe(2);
    });

    it('does not wait for the Back/Forward flush', fakeAsync(() => {
      service.registerBeforeLeave(() => NEVER);

      queryParams$.next({projectId: '2'});

      expect(service.activeProjectId()).toBe(2);
      expect(service.loading()).toBeFalse();
      tick(BEFORE_LEAVE_TIMEOUT_MS); // The flush gives up on its own.
    }));

    it('does not flush on a deep link: it is adopted after the editor reacted', () => {
      const flush = jasmine.createSpy('beforeLeave').and.returnValue(of(null));
      service.registerBeforeLeave(flush);
      projectService.resolve.and.returnValue(of(LAUNCH));

      queryParams$.next({sessionId: 'sess-2'});

      expect(service.activeProjectId()).toBe(2);
      expect(flush).not.toHaveBeenCalled();
    });
  });

  describe('deep links', () => {
    it('adopts the chat project and keeps the child params', () => {
      projectService.resolve.and.returnValue(of(LAUNCH));

      start({sessionId: 'sess-2'});

      expect(projectService.resolve).toHaveBeenCalledWith({
        session_id: 'sess-2',
      });
      expect(navigate).toHaveBeenCalledOnceWith([], adoption(2));
      expect(agentChat.resetConversation).not.toHaveBeenCalled();
      expect(service.isReadyFor(10, 2)).toBeTrue();
    });

    it('lets the child win over a conflicting projectId', () => {
      projectService.resolve.and.returnValue(of(LAUNCH));

      start({projectId: '1', storyboardId: '14'});

      expect(projectService.resolve).toHaveBeenCalledWith({storyboard_id: 14});
      expect(navigate).toHaveBeenCalledOnceWith([], adoption(2));
    });

    it('does not navigate when a reload already names the right project', () => {
      projectService.resolve.and.returnValue(of(LAUNCH));

      start({projectId: '2', sessionId: 'sess-2'});

      expect(navigate).not.toHaveBeenCalled();
      expect(service.isReadyFor(10, 2)).toBeTrue();
    });

    it('resolves a timeline-only link', () => {
      projectService.resolve.and.returnValue(of(MANUAL));

      start({timelineId: '42'});

      expect(projectService.resolve).toHaveBeenCalledWith({timeline_id: 42});
      expect(navigate).toHaveBeenCalledOnceWith([], adoption(3));
    });

    it('switches to the workspace of a cross-workspace link, then adopts', () => {
      projectService.resolve.and.returnValue(of(FAR_DEFAULT));

      start({sessionId: 'far-chat'});

      expect(workspaceState.getActiveWorkspaceId()).toBe(20);
      expect(service.isReadyFor(20, 30)).toBeTrue();
      expect(navigate).toHaveBeenCalledOnceWith([], adoption(30));
    });

    it('falls back to the default project when the child cannot be resolved', () => {
      projectService.resolve.and.returnValue(throwError(() => ({status: 404})));

      start({sessionId: 'deleted-chat'});

      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
    });

    it('forgets a cross-workspace adoption once another project is entered', () => {
      projectService.resolve.and.returnValue(of(FAR_DEFAULT));
      const farProjects = new Subject<Project[]>();
      projectService.list.and.callFake(workspaceId =>
        workspaceId === 20 ? farProjects : of([DEFAULT, LAUNCH, MANUAL]),
      );
      start({sessionId: 'far-chat'}); // Waits for workspace 20's projects.

      service.selectProject(2).subscribe(); // A newer entry...
      queryParams$.next({projectId: '2', sessionId: 'sess-2'}); // ...its URL.
      navigate.calls.reset();
      farProjects.next([FAR_DEFAULT]);

      // Entered by the rules, not adopted from the stale deep link.
      expect(navigate).toHaveBeenCalledOnceWith([], entry(30));
    });
  });

  it('enters the new workspace on a workspace switch, never bouncing back', () => {
    projectService.resolve.and.returnValue(of(LAUNCH));
    start({projectId: '2', sessionId: 'sess-2'});
    projectService.resolve.calls.reset();
    navigate.calls.reset();

    workspaceState.setActiveWorkspaceId(20);

    expect(projectService.resolve).not.toHaveBeenCalled();
    expect(workspaceState.getActiveWorkspaceId()).toBe(20);
    expect(navigate).toHaveBeenCalledOnceWith([], entry(30));
    expect(service.projects()).toEqual([FAR_DEFAULT]);
  });

  it('reports the left project workspace while a workspace switch flushes', () => {
    // The Workbench flush pairs the project with this workspace: the
    // switcher has already moved on when the hook runs.
    start({projectId: '2'});
    let atFlush: unknown;
    service.registerBeforeLeave(() => {
      atFlush = [
        workspaceState.getActiveWorkspaceId(),
        service.activeProjectId(),
        service.activeProjectWorkspaceId(),
      ];
      return of(null);
    });

    workspaceState.setActiveWorkspaceId(20);

    expect(atFlush).toEqual([20, 2, 10]);
    expect(service.activeProjectId()).toBe(30);
    expect(service.activeProjectWorkspaceId()).toBe(20);
  });

  it('survives an error and recovers on the next emission', () => {
    spyOn(console, 'error');
    projectService.list.and.returnValue(
      throwError(() => ({status: 500, error: {detail: 'Database down'}})),
    );
    start();
    expect(navigate).not.toHaveBeenCalled();
    expect(service.loading()).toBeFalse();

    projectService.list.and.returnValue(of([DEFAULT]));
    queryParams$.next({});

    expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
  });

  it('reports loading while a list is in flight', () => {
    const pending = new Subject<Project[]>();
    projectService.list.and.returnValue(pending);

    start();
    expect(service.loading()).toBeTrue();

    pending.next([DEFAULT]);
    pending.complete();
    expect(service.loading()).toBeFalse();
  });

  describe('switching projects', () => {
    beforeEach(() => {
      start();
      queryParams$.next({projectId: '1'});
      navigate.calls.reset();
      agentChat.resetConversation.calls.reset();
    });

    it('flushes before resetting, then navigates once', () => {
      const order: string[] = [];
      service.registerBeforeLeave(() => {
        order.push('flush');
        return of(null);
      });
      agentChat.resetConversation.and.callFake(() => order.push('reset'));
      navigate.and.callFake(() => {
        order.push('navigate');
        return Promise.resolve(true);
      });

      service.selectProject(2).subscribe();

      expect(order).toEqual(['flush', 'reset', 'navigate']);
      expect(navigate).toHaveBeenCalledOnceWith([], entry(2, 'sess-2'));
      expect(service.activeProjectId()).toBe(2);
    });

    it('is not blocked by a failed flush', () => {
      service.registerBeforeLeave(() =>
        throwError(() => new Error('Save failed')),
      );

      service.selectProject(2).subscribe();

      expect(navigate).toHaveBeenCalledOnceWith([], entry(2, 'sess-2'));
    });

    it('is not blocked by a flush that completes without a value', () => {
      service.registerBeforeLeave(() => EMPTY);

      service.selectProject(2).subscribe();

      expect(navigate).toHaveBeenCalledOnceWith([], entry(2, 'sess-2'));
    });

    it('stops waiting for a flush that never settles', fakeAsync(() => {
      // E.g. the Workbench save was cancelled by a newer one.
      service.registerBeforeLeave(() => NEVER);

      service.selectProject(2).subscribe();
      tick(BEFORE_LEAVE_TIMEOUT_MS - 1);
      expect(navigate).not.toHaveBeenCalled();
      expect(service.loading()).toBeTrue();

      tick(1);
      expect(navigate).toHaveBeenCalledOnceWith([], entry(2, 'sess-2'));
      expect(service.loading()).toBeFalse();
    }));

    it('lets the latest click win', () => {
      const launch = new Subject<Project>();
      const manual = new Subject<Project>();
      projectService.get.and.callFake(id => (id === 2 ? launch : manual));
      const results: Array<Project | null> = [];

      service.selectProject(2).subscribe(p => results.push(p));
      service.selectProject(3).subscribe(p => results.push(p));
      manual.next(MANUAL);
      launch.next(LAUNCH);

      expect(navigate).toHaveBeenCalledOnceWith([], entry(3, null, 42));
      expect(service.activeProjectId()).toBe(3);
      expect(results).toEqual([MANUAL, null]);
    });

    it('ignores an unknown project', () => {
      service.selectProject(404).subscribe();

      expect(navigate).not.toHaveBeenCalled();
    });

    it('creates a project, keeps the list sorted and enters it', () => {
      const alpha = project(4, {name: 'Alpha'});
      projectService.create.and.returnValue(of(alpha));
      projectService.get.and.returnValue(of(alpha));

      service.createProject('Alpha').subscribe();

      expect(projectService.create).toHaveBeenCalledWith(10, 'Alpha');
      expect(service.projects().map(p => p.name)).toEqual([
        'Default project',
        'Alpha',
        'Launch',
        'Manual edit',
      ]);
      expect(navigate).toHaveBeenCalledOnceWith([], entry(4));
    });

    it('renames a project in place', () => {
      projectService.rename.and.returnValue(of({...LAUNCH, name: 'Zeta'}));

      service.renameProject(2, 'Zeta').subscribe();

      expect(service.projects().map(p => p.name)).toEqual([
        'Default project',
        'Manual edit',
        'Zeta',
      ]);
      expect(navigate).not.toHaveBeenCalled();
    });

    it('deletes an inactive project without navigating', () => {
      projectService.delete.and.returnValue(of(undefined));

      service.deleteProject(2).subscribe();

      expect(service.projects().map(p => p.id)).toEqual([1, 3]);
      expect(navigate).not.toHaveBeenCalled();
    });

    it('enters the default project after deleting the active one, without flushing into it', () => {
      service.selectProject(2).subscribe();
      navigate.calls.reset();
      const flush = jasmine.createSpy('beforeLeave').and.returnValue(of(null));
      service.registerBeforeLeave(flush);
      projectService.delete.and.returnValue(of(undefined));

      service.deleteProject(2).subscribe();

      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
      // The pending edits belong to a timeline that was just deleted.
      expect(flush).not.toHaveBeenCalled();
    });

    it('recreates the default project after deleting the last one', () => {
      const fresh = project(5, {name: 'Default project', is_default: true});
      service.projects.set([DEFAULT]);
      projectService.delete.and.returnValue(of(undefined));
      projectService.ensureDefault.and.returnValue(of(fresh));
      projectService.get.and.returnValue(of(fresh));

      service.deleteProject(1).subscribe();

      expect(projectService.ensureDefault).toHaveBeenCalledWith(10);
      expect(service.projects()).toEqual([fresh]);
      expect(navigate).toHaveBeenCalledOnceWith([], entry(5));
    });

    it('keeps everything when the backend refuses the delete', () => {
      const busy = {status: 409, error: {detail: 'A chat is still running.'}};
      projectService.delete.and.returnValue(throwError(() => busy));
      let error: unknown;

      service.deleteProject(1).subscribe({error: e => (error = e)});

      expect(error).toBe(busy);
      expect(service.projects().length).toBe(3);
      expect(service.activeProjectId()).toBe(1);
      expect(service.loading()).toBeFalse();
    });
  });

  // `POST /api/projects/default` needs write access: a private workspace's
  // VIEWER without a project of their own is answered 403.
  describe('a workspace the caller may only view (rule 5)', () => {
    const VIEW_ONLY = 40;

    /** The ONE navigation that settles a workspace as view-only. */
    const viewOnlyEntry = () => ({
      relativeTo: route,
      queryParamsHandling: 'merge',
      queryParams: {
        projectId: null,
        sessionId: null,
        storyboardId: null,
        timelineId: null,
      },
    });

    beforeEach(() => {
      projectService.list.and.callFake(workspaceId =>
        of(
          workspaceId === VIEW_ONLY
            ? []
            : workspaceId === 20
              ? [FAR_DEFAULT]
              : [DEFAULT, LAUNCH, MANUAL],
        ),
      );
      projectService.ensureDefault.and.returnValue(
        throwError(
          () =>
            new HttpErrorResponse({
              status: 403,
              error: {detail: 'Insufficient workspace permissions.'},
            }),
        ),
      );
    });

    it('settles with no project, in ONE navigation and without an error', () => {
      spyOn(console, 'error');

      start({}, VIEW_ONLY);

      expect(projectService.ensureDefault).toHaveBeenCalledOnceWith(VIEW_ONLY);
      expect(service.viewOnly()).toBeTrue();
      expect(service.projects()).toEqual([]);
      expect(service.activeProjectId()).toBeNull();
      expect(service.activeProjectWorkspaceId()).toBeNull();
      expect(service.loading()).toBeFalse();
      expect(navigate).toHaveBeenCalledOnceWith([], viewOnlyEntry());
      expect(agentChat.resetConversation).toHaveBeenCalledTimes(1);
      expect(timelineState.resetForProjectSwitch).toHaveBeenCalledTimes(1);
      // No "Load projects" error toast (it logs before it shows).
      expect(console.error).not.toHaveBeenCalled();
    });

    it('ignores the echo of its own navigation', () => {
      start({}, VIEW_ONLY);
      navigate.calls.reset();

      queryParams$.next({});

      expect(navigate).not.toHaveBeenCalled();
      expect(projectService.list).toHaveBeenCalledTimes(1);
      expect(service.viewOnly()).toBeTrue();
    });

    it('flushes the project it leaves and clears its chat from the URL', () => {
      projectService.resolve.and.returnValue(of(LAUNCH));
      start({projectId: '2', sessionId: 'sess-2'});
      const leaving: Array<number | null> = [];
      service.registerBeforeLeave(() => {
        leaving.push(service.activeProjectId());
        return of(null);
      });
      navigate.calls.reset();

      workspaceState.setActiveWorkspaceId(VIEW_ONLY);

      expect(leaving).toEqual([2]);
      expect(navigate).toHaveBeenCalledOnceWith([], viewOnlyEntry());
      expect(service.activeProjectId()).toBeNull();
      expect(service.viewOnly()).toBeTrue();
    });

    it('wins over an entry still flushing the project it leaves', () => {
      start();
      queryParams$.next({projectId: '1'});
      const flush = new Subject<null>();
      service.registerBeforeLeave(() => flush);
      service.selectProject(2).subscribe(); // Waits for the flush...
      navigate.calls.reset();

      workspaceState.setActiveWorkspaceId(VIEW_ONLY); // ...and so does this.
      flush.next(null);

      expect(navigate).toHaveBeenCalledOnceWith([], viewOnlyEntry());
      expect(service.activeProjectId()).toBeNull();
      expect(service.viewOnly()).toBeTrue();
    });

    it('holds for that workspace only', () => {
      const pending = new Subject<Project[]>();
      projectService.list.and.callFake(workspaceId =>
        workspaceId === VIEW_ONLY ? of([]) : pending,
      );
      start({}, VIEW_ONLY);

      workspaceState.setActiveWorkspaceId(10);

      // Not while workspace 10's projects load, before any is entered.
      expect(service.viewOnly()).toBeFalse();
    });

    it('enters a project again on a switch to a workspace with projects', () => {
      start({}, VIEW_ONLY);
      queryParams$.next({}); // The echo.
      navigate.calls.reset();

      workspaceState.setActiveWorkspaceId(10);

      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
      expect(service.isReadyFor(10, 1)).toBeTrue();
      expect(service.viewOnly()).toBeFalse();
    });

    it('still follows a deep link to another workspace', () => {
      start({}, VIEW_ONLY);
      queryParams$.next({}); // The echo.
      navigate.calls.reset();
      projectService.resolve.and.returnValue(of(FAR_DEFAULT));

      queryParams$.next({sessionId: 'far-chat'});

      expect(workspaceState.getActiveWorkspaceId()).toBe(20);
      expect(service.isReadyFor(20, 30)).toBeTrue();
      expect(navigate).toHaveBeenCalledOnceWith([], adoption(30));
      expect(service.viewOnly()).toBeFalse();
    });

    it('clears a deep link to a chat the caller cannot open', () => {
      start({}, VIEW_ONLY);
      queryParams$.next({}); // The echo.
      navigate.calls.reset();
      projectService.resolve.and.returnValue(
        throwError(() => new HttpErrorResponse({status: 404})),
      );

      queryParams$.next({sessionId: 'someone-elses-chat'});

      expect(navigate).toHaveBeenCalledOnceWith([], viewOnlyEntry());
      expect(service.viewOnly()).toBeTrue();
    });

    it('does not keep the empty list: a caller now allowed gets in', () => {
      const own = project(41, {workspace_id: VIEW_ONLY, is_default: true});
      start({}, VIEW_ONLY);
      queryParams$.next({}); // The echo.
      workspaceState.setActiveWorkspaceId(10);
      // E.g. promoted to editor meanwhile.
      projectService.ensureDefault.and.returnValue(of(own));
      projectService.get.and.returnValue(of(own));
      navigate.calls.reset();

      workspaceState.setActiveWorkspaceId(VIEW_ONLY);

      expect(navigate).toHaveBeenCalledOnceWith([], entry(41));
      expect(service.isReadyFor(VIEW_ONLY, 41)).toBeTrue();
      expect(service.viewOnly()).toBeFalse();
    });

    it('still reports any other failure to create the default project', () => {
      spyOn(console, 'error');
      projectService.ensureDefault.and.returnValue(
        throwError(() => new HttpErrorResponse({status: 500})),
      );

      start({}, VIEW_ONLY);

      expect(service.viewOnly()).toBeFalse();
      expect(navigate).not.toHaveBeenCalled();
      expect(console.error).toHaveBeenCalledWith(
        'Load projects error:',
        jasmine.any(HttpErrorResponse),
      );
    });

    it('opens the personal workspace as the way out', () => {
      workspaceState.setWorkspaces([
        workspace(10, WorkspaceScope.PERSONAL, WorkspaceRole.OWNER),
        workspace(VIEW_ONLY, WorkspaceScope.PRIVATE, WorkspaceRole.VIEWER),
      ]);
      start({}, VIEW_ONLY);
      expect(service.canOpenPersonalWorkspace()).toBeTrue();
      navigate.calls.reset();

      service.openPersonalWorkspace();

      expect(workspaceState.getActiveWorkspaceId()).toBe(10);
      expect(navigate).toHaveBeenCalledOnceWith([], entry(1));
      expect(service.viewOnly()).toBeFalse();
      expect(service.canOpenPersonalWorkspace()).toBeFalse();
    });

    it('offers no way out without a personal workspace', () => {
      start({}, VIEW_ONLY);

      expect(service.canOpenPersonalWorkspace()).toBeFalse();
      service.openPersonalWorkspace();
      expect(workspaceState.getActiveWorkspaceId()).toBe(VIEW_ONLY);
    });

    it('sends no default-project POST that the role already refuses', () => {
      workspaceState.setWorkspaces([
        workspace(VIEW_ONLY, WorkspaceScope.PRIVATE, WorkspaceRole.VIEWER),
      ]);

      start({}, VIEW_ONLY);

      expect(projectService.ensureDefault).not.toHaveBeenCalled();
      expect(service.viewOnly()).toBeTrue();
      expect(navigate).toHaveBeenCalledOnceWith([], viewOnlyEntry());
    });
  });

  // A private workspace's VIEWER may not write (the backend's
  // `authorize_write`): the Workbench only reads there.
  describe('read-only workspaces', () => {
    it('follows the role the workspace list reports', () => {
      const cases: Array<[WorkspaceScope, WorkspaceRole, boolean]> = [
        [WorkspaceScope.PRIVATE, WorkspaceRole.VIEWER, true],
        [WorkspaceScope.PRIVATE, WorkspaceRole.EDITOR, false],
        [WorkspaceScope.PRIVATE, WorkspaceRole.ADMIN, false],
        [WorkspaceScope.PRIVATE, WorkspaceRole.OWNER, false],
        [WorkspaceScope.PUBLIC, WorkspaceRole.EDITOR, false],
        [WorkspaceScope.PERSONAL, WorkspaceRole.OWNER, false],
      ];
      workspaceState.setActiveWorkspaceId(10);

      for (const [scope, role, readOnly] of cases) {
        workspaceState.setWorkspaces([workspace(10, scope, role)]);
        expect(service.readOnly())
          .withContext(`${scope} ${role}`)
          .toBe(readOnly);
      }
    });

    it('is not read-only before the workspace list is known', () => {
      start();

      expect(service.readOnly()).toBeFalse();
    });

    it('still enters and switches the projects of a read-only workspace', () => {
      workspaceState.setWorkspaces([
        workspace(10, WorkspaceScope.PRIVATE, WorkspaceRole.EDITOR),
        workspace(20, WorkspaceScope.PRIVATE, WorkspaceRole.VIEWER),
      ]);
      start();
      expect(service.readOnly()).toBeFalse();
      navigate.calls.reset();

      workspaceState.setActiveWorkspaceId(20);

      expect(service.readOnly()).toBeTrue();
      expect(service.viewOnly()).toBeFalse();
      expect(navigate).toHaveBeenCalledOnceWith([], entry(30));
      expect(service.isReadyFor(20, 30)).toBeTrue();
    });

    it('is read-only in the view-only state too', () => {
      projectService.list.and.returnValue(of([]));
      projectService.ensureDefault.and.returnValue(
        throwError(() => new HttpErrorResponse({status: 403})),
      );

      start();

      expect(service.viewOnly()).toBeTrue();
      expect(service.readOnly()).toBeTrue();
    });
  });
});

describe('parseId', () => {
  it('accepts positive integers only', () => {
    expect(parseId('7')).toBe(7);
    expect(parseId(7)).toBe(7);
    expect(parseId('0')).toBeNull();
    expect(parseId('-3')).toBeNull();
    expect(parseId('1.5')).toBeNull();
    expect(parseId('abc')).toBeNull();
    expect(parseId(undefined)).toBeNull();
    expect(parseId(['1'])).toBeNull();
  });
});
