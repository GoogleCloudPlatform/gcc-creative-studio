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

import {DOWN_ARROW, END, ESCAPE, HOME} from '@angular/cdk/keycodes';
import {OverlayContainer} from '@angular/cdk/overlay';
import {ApplicationRef, computed, signal} from '@angular/core';
import {ComponentFixture, TestBed} from '@angular/core/testing';
import {MatDialog} from '@angular/material/dialog';
import {NoopAnimationsModule} from '@angular/platform-browser/animations';
import {Subject, of, throwError} from 'rxjs';
import {Project} from '../../../common/models/project.model';
import {ProjectStateService} from '../../services/project-state.service';
import {ProjectSwitcherComponent} from './project-switcher.component';

function project(id: number, name: string, isDefault = false): Project {
  return {
    id,
    workspace_id: 10,
    owner_id: 1,
    name,
    is_default: isDefault,
    created_at: '',
    updated_at: '',
    session_count: 0,
    latest_session_id: null,
    latest_timeline_id: null,
  };
}

describe('ProjectSwitcherComponent', () => {
  let fixture: ComponentFixture<ProjectSwitcherComponent>;
  let component: ProjectSwitcherComponent;
  let overlay: HTMLElement;
  let dialog: jasmine.SpyObj<MatDialog>;

  const projects = signal([
    project(1, 'Default project', true),
    project(2, 'Launch'),
  ]);
  const activeProjectId = signal<number | null>(1);
  const loading = signal(false);
  const viewOnly = signal(false);
  const readOnly = signal(false);
  const state = {
    projects,
    activeProjectId,
    activeProject: computed(
      () => projects().find(p => p.id === activeProjectId()) ?? null,
    ),
    loading,
    viewOnly,
    readOnly,
    selectProject: jasmine.createSpy('selectProject'),
    createProject: jasmine.createSpy('createProject'),
    renameProject: jasmine.createSpy('renameProject'),
    deleteProject: jasmine.createSpy('deleteProject'),
  };

  const trigger = (): HTMLButtonElement =>
    fixture.nativeElement.querySelector('#project-switcher-trigger');
  const inMenu = <T extends Element>(selector: string): T | null =>
    overlay.querySelector<T>(selector);

  function openMenu() {
    trigger().click();
    fixture.detectChanges();
  }

  function keydown(element: Element, key: string): KeyboardEvent {
    const event = new KeyboardEvent('keydown', {key, bubbles: true});
    spyOn(event, 'stopPropagation').and.callThrough();
    element.dispatchEvent(event);
    fixture.detectChanges();
    return event;
  }

  /** A key the menu's key manager reads (it goes by `keyCode`). */
  function menuKey(key: string, keyCode: number): string | undefined {
    const event = new KeyboardEvent('keydown', {key, bubbles: true});
    Object.defineProperty(event, 'keyCode', {get: () => keyCode});
    inMenu('.mat-mdc-menu-panel')!.dispatchEvent(event);
    fixture.detectChanges();
    return document.activeElement?.id;
  }

  /** Runs the `afterNextRender` hooks (focus moves) of the last change. */
  function render(): void {
    TestBed.inject(ApplicationRef).tick();
  }

  /** A menu item as the user meets it: disabled, and looking it, or not. */
  const enabledItem = {disabled: false, cursor: 'pointer'};
  const disabledItem = {disabled: true, cursor: 'default'};
  function itemState(selector: string): typeof enabledItem {
    const item = inMenu<HTMLButtonElement>(selector)!;
    return {disabled: item.disabled, cursor: getComputedStyle(item).cursor};
  }

  beforeEach(async () => {
    projects.set([project(1, 'Default project', true), project(2, 'Launch')]);
    activeProjectId.set(1);
    loading.set(false);
    viewOnly.set(false);
    readOnly.set(false);
    for (const spy of [
      state.selectProject,
      state.createProject,
      state.renameProject,
      state.deleteProject,
    ]) {
      spy.calls.reset();
      spy.and.returnValue(of(null));
    }
    dialog = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);

    await TestBed.configureTestingModule({
      imports: [ProjectSwitcherComponent, NoopAnimationsModule],
      providers: [
        {provide: ProjectStateService, useValue: state},
        {provide: MatDialog, useValue: dialog},
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(ProjectSwitcherComponent);
    component = fixture.componentInstance;
    overlay = TestBed.inject(OverlayContainer).getContainerElement();
    fixture.detectChanges();
  });

  it('shows the active project on the trigger', () => {
    expect(trigger().textContent).toContain('Default project');
  });

  it('names the trigger after the visible project name', () => {
    // WCAG 2.5.3 (Label in Name): the accessible name starts with it.
    expect(trigger().getAttribute('aria-label')).toBe(
      'Default project, switch project',
    );

    activeProjectId.set(2);
    fixture.detectChanges();
    expect(trigger().getAttribute('aria-label')).toBe('Launch, switch project');

    activeProjectId.set(null);
    fixture.detectChanges();
    expect(trigger().textContent).toContain('Projects');
    expect(trigger().getAttribute('aria-label')).toBe(
      'Projects, switch project',
    );
  });

  it('is disabled while the project state is loading', () => {
    loading.set(true);
    fixture.detectChanges();

    expect(trigger().disabled).toBeTrue();
  });

  it('lists the projects with the active one checked', () => {
    openMenu();

    const active = inMenu<HTMLElement>('#project-option-1')!;
    const other = inMenu<HTMLElement>('#project-option-2')!;
    expect(active.getAttribute('aria-checked')).toBe('true');
    expect(other.getAttribute('aria-checked')).toBe('false');
    expect(active.textContent).toContain('Default');
  });

  it('selects another project, but not the active one again', () => {
    openMenu();

    inMenu<HTMLElement>('#project-option-1')!.click();
    expect(state.selectProject).not.toHaveBeenCalled();

    inMenu<HTMLElement>('#project-option-2')!.click();
    expect(state.selectProject).toHaveBeenCalledOnceWith(2);
  });

  it('moves through the menu items with the keyboard', () => {
    openMenu();
    render();

    // The menu focuses its first item when it opens.
    expect(document.activeElement?.id).toBe('project-option-1');
    // The default row has no Delete: Rename, then the next project.
    expect(menuKey('ArrowDown', DOWN_ARROW)).toBe('project-edit-1');
    expect(menuKey('ArrowDown', DOWN_ARROW)).toBe('project-option-2');
    expect(menuKey('End', END)).toBe('project-new-button');
    expect(menuKey('Home', HOME)).toBe('project-option-1');
  });

  it('gives the focus back to the Rename item when renaming ends', () => {
    openMenu();
    inMenu<HTMLElement>('#project-edit-2')!.click();
    fixture.detectChanges();

    keydown(inMenu('#project-rename-2')!, 'Escape');
    render();

    expect(document.activeElement?.id).toBe('project-edit-2');
  });

  it('gives the focus back to New project when creating is cancelled', () => {
    openMenu();
    inMenu<HTMLElement>('#project-new-button')!.click();
    fixture.detectChanges();

    keydown(inMenu('#project-new-input')!, 'Escape');
    render();

    expect(component.isCreating()).toBeFalse();
    expect(document.activeElement?.id).toBe('project-new-button');
  });

  it('renames inline: Enter saves the trimmed name', async () => {
    openMenu();
    inMenu<HTMLElement>('#project-edit-2')!.click();
    fixture.detectChanges();
    await fixture.whenStable(); // NgModel writes the value asynchronously.

    const input = inMenu<HTMLInputElement>('#project-rename-2')!;
    expect(input.value).toBe('Launch');
    component.draftName.set('  Spring launch  ');
    const event = keydown(input, 'Enter');

    expect(state.renameProject).toHaveBeenCalledOnceWith(2, 'Spring launch');
    expect(component.editingId()).toBeNull();
    // Kept away from the menu: its typeahead would steal the focus.
    expect(event.stopPropagation).toHaveBeenCalled();
  });

  it('cancels a rename on Escape and ignores a blank name', () => {
    openMenu();
    inMenu<HTMLElement>('#project-edit-2')!.click();
    fixture.detectChanges();

    keydown(inMenu('#project-rename-2')!, 'Escape');
    expect(component.editingId()).toBeNull();

    component.startRename(new Event('click'), project(2, 'Launch'));
    component.draftName.set('   ');
    component.submitDraft();
    expect(state.renameProject).not.toHaveBeenCalled();
    expect(component.editingId()).toBeNull();
  });

  it('closes a rename without a request when the name is unchanged', () => {
    component.startRename(new Event('click'), project(2, 'Launch'));
    component.draftName.set('  Launch ');

    component.submitDraft();

    expect(state.renameProject).not.toHaveBeenCalled();
    expect(component.editingId()).toBeNull();
    // Not left saving: that would disable every later rename and create.
    expect(component.saving()).toBeFalse();
  });

  it('creates a project and closes the menu', () => {
    openMenu();
    inMenu<HTMLElement>('#project-new-button')!.click();
    fixture.detectChanges();

    const input = inMenu<HTMLInputElement>('#project-new-input')!;
    component.draftName.set('Holiday campaign');
    keydown(input, 'Enter');
    fixture.detectChanges();

    expect(state.createProject).toHaveBeenCalledOnceWith('Holiday campaign');
    expect(component.isCreating()).toBeFalse();
    expect(trigger().getAttribute('aria-expanded')).toBe('false');
  });

  it('keeps the editor open when the backend refuses the name', () => {
    spyOn(console, 'error');
    state.renameProject.and.returnValue(
      throwError(() => ({status: 422, error: {detail: 'Invalid name'}})),
    );
    component.startRename(new Event('click'), project(2, 'Launch'));
    component.draftName.set('Valid');

    component.submitDraft();

    expect(component.editingId()).toBe(2);
    expect(component.saving()).toBeFalse();
  });

  it('keeps the rename editor while the save is in flight', () => {
    const pending = new Subject<Project>();
    state.renameProject.and.returnValue(pending);
    openMenu();
    inMenu<HTMLElement>('#project-edit-2')!.click();
    fixture.detectChanges();
    component.draftName.set('Spring launch');
    keydown(inMenu('#project-rename-2')!, 'Enter');

    // The PATCH cannot be withdrawn: neither Cancel nor Escape drop it.
    const cancel = inMenu<HTMLButtonElement>('[aria-label="Cancel renaming"]')!;
    expect(cancel.disabled).toBeTrue();
    keydown(inMenu('#project-rename-2')!, 'Escape');
    expect(component.editingId()).toBe(2);

    pending.next(project(2, 'Spring launch'));
    expect(component.editingId()).toBeNull();
    expect(component.saving()).toBeFalse();
  });

  it('keeps the new-project editor while the create is in flight', () => {
    const pending = new Subject<Project | null>();
    state.createProject.and.returnValue(pending);
    openMenu();
    inMenu<HTMLElement>('#project-new-button')!.click();
    fixture.detectChanges();
    component.draftName.set('Holiday campaign');
    keydown(inMenu('#project-new-input')!, 'Enter');

    // Dropping the editor would not stop the project from being created
    // and entered once the POST answers.
    const cancel = inMenu<HTMLButtonElement>('[aria-label="Cancel"]')!;
    expect(cancel.disabled).toBeTrue();
    component.cancelDraft();
    expect(component.isCreating()).toBeTrue();

    pending.next(project(3, 'Holiday campaign'));
    fixture.detectChanges();
    expect(component.isCreating()).toBeFalse();
    expect(trigger().getAttribute('aria-expanded')).toBe('false');
  });

  it('opens no other editor while a rename is in flight', () => {
    const pending = new Subject<Project>();
    state.renameProject.and.returnValue(pending);
    openMenu();
    inMenu<HTMLElement>('#project-edit-2')!.click();
    fixture.detectChanges();
    component.draftName.set('Spring launch');
    keydown(inMenu('#project-rename-2')!, 'Enter');

    // The answer closes whichever editor is open by then.
    expect(itemState('#project-edit-1')).toEqual(disabledItem);
    expect(itemState('#project-new-button')).toEqual(disabledItem);
    component.startRename(new Event('click'), projects()[0]);
    expect(component.editingId()).toBe(2);
    component.startCreate(new Event('click'));
    expect(component.isCreating()).toBeFalse();
    expect(component.draftName()).toBe('Spring launch');

    pending.next(project(2, 'Spring launch'));
    fixture.detectChanges();
    render();
    expect(component.editingId()).toBeNull();
    expect(itemState('#project-edit-1')).toEqual(enabledItem);
    expect(itemState('#project-new-button')).toEqual(enabledItem);
    expect(document.activeElement?.id).toBe('project-edit-2');
  });

  it('opens no other editor while a create is in flight', () => {
    spyOn(console, 'error');
    const pending = new Subject<Project | null>();
    state.createProject.and.returnValue(pending);
    openMenu();
    inMenu<HTMLElement>('#project-new-button')!.click();
    fixture.detectChanges();
    component.draftName.set('Holiday campaign');
    keydown(inMenu('#project-new-input')!, 'Enter');

    expect(itemState('#project-edit-2')).toEqual(disabledItem);
    component.startRename(new Event('click'), projects()[1]);
    expect(component.editingId()).toBeNull();
    expect(component.isCreating()).toBeTrue();

    // A refused name is still there to fix.
    const refusal = {status: 422, error: {detail: 'Invalid name'}};
    pending.error(refusal);
    fixture.detectChanges();
    expect(console.error).toHaveBeenCalledWith(
      'Create project error:',
      refusal,
    );
    expect(component.isCreating()).toBeTrue();
    expect(component.draftName()).toBe('Holiday campaign');
    expect(component.saving()).toBeFalse();
    expect(itemState('#project-edit-2')).toEqual(enabledItem);
  });

  it('offers no delete while a rename or create is in flight', () => {
    dialog.open.and.returnValue({
      afterClosed: () => of(true),
    } as ReturnType<MatDialog['open']>);
    activeProjectId.set(2);
    const renamed = new Subject<Project>();
    state.renameProject.and.returnValue(renamed);
    openMenu();
    inMenu<HTMLElement>('#project-edit-1')!.click();
    fixture.detectChanges();
    component.draftName.set('Main');
    keydown(inMenu('#project-rename-1')!, 'Enter');

    // The answer would move the focus behind the confirmation dialog.
    expect(itemState('#project-delete-2')).toEqual(disabledItem);
    component.confirmDelete(new Event('click'), projects()[1]);
    expect(dialog.open).not.toHaveBeenCalled();

    renamed.next(project(1, 'Main', true));
    fixture.detectChanges();
    expect(itemState('#project-delete-2')).toEqual(enabledItem);

    const created = new Subject<Project | null>();
    state.createProject.and.returnValue(created);
    inMenu<HTMLElement>('#project-new-button')!.click();
    fixture.detectChanges();
    component.draftName.set('Holiday campaign');
    keydown(inMenu('#project-new-input')!, 'Enter');

    // Deleting the active project would race the new project's entry.
    expect(itemState('#project-delete-2')).toEqual(disabledItem);
    component.confirmDelete(new Event('click'), projects()[1]);
    expect(dialog.open).not.toHaveBeenCalled();
  });

  it('starts no other project change while a delete is in flight', () => {
    dialog.open.and.returnValue({
      afterClosed: () => of(true),
    } as ReturnType<MatDialog['open']>);
    activeProjectId.set(2);
    const deleted = new Subject<Project | null>();
    state.deleteProject.and.returnValue(deleted);
    openMenu();
    inMenu<HTMLElement>('#project-delete-2')!.click();
    fixture.detectChanges();
    expect(state.deleteProject).toHaveBeenCalledOnceWith(2);

    // Deleting the active project enters the default one when it lands: a
    // new project's entry, or a project picked meanwhile, would race it.
    for (const item of [
      '#project-option-1',
      '#project-edit-1',
      '#project-edit-2',
      '#project-delete-2',
      '#project-new-button',
    ]) {
      expect(itemState(item)).withContext(item).toEqual(disabledItem);
    }
    component.selectProject(projects()[0]);
    component.startRename(new Event('click'), projects()[0]);
    component.startCreate(new Event('click'));
    component.confirmDelete(new Event('click'), projects()[1]);
    expect(state.selectProject).not.toHaveBeenCalled();
    expect(component.editingId()).toBeNull();
    expect(component.isCreating()).toBeFalse();
    expect(dialog.open).toHaveBeenCalledTimes(1);

    deleted.next(null);
    deleted.complete();
    fixture.detectChanges();
    expect(itemState('#project-option-1')).toEqual(enabledItem);
    expect(itemState('#project-new-button')).toEqual(enabledItem);
  });

  it('keeps an open draft unsaved until a delete settles', () => {
    dialog.open.and.returnValue({
      afterClosed: () => of(true),
    } as ReturnType<MatDialog['open']>);
    activeProjectId.set(2);
    const deleted = new Subject<Project | null>();
    state.deleteProject.and.returnValue(deleted);
    openMenu();
    inMenu<HTMLElement>('#project-new-button')!.click();
    fixture.detectChanges();
    component.draftName.set('Holiday campaign');
    inMenu<HTMLElement>('#project-delete-2')!.click();
    fixture.detectChanges();

    // The new project's entry would race the default project's. The delete
    // does not own the editor, though: it can still be left.
    const save = inMenu<HTMLButtonElement>('[aria-label="Create project"]')!;
    expect(save.disabled).toBeTrue();
    expect(inMenu<HTMLButtonElement>('[aria-label="Cancel"]')!.disabled)
      .withContext('Cancel')
      .toBeFalse();
    keydown(inMenu('#project-new-input')!, 'Enter');
    expect(state.createProject).not.toHaveBeenCalled();
    expect(component.isCreating()).toBeTrue();

    deleted.next(null);
    deleted.complete();
    fixture.detectChanges();
    expect(save.disabled).toBeFalse();
    keydown(inMenu('#project-new-input')!, 'Enter');
    expect(state.createProject).toHaveBeenCalledOnceWith('Holiday campaign');
  });

  it('deletes once when a second dialog was confirmed meanwhile', () => {
    // A quick double Enter opens a second dialog before the first one takes
    // the focus.
    const first = new Subject<boolean>();
    const second = new Subject<boolean>();
    dialog.open.and.returnValues(
      {
        afterClosed: () => first.asObservable(),
      } as ReturnType<MatDialog['open']>,
      {
        afterClosed: () => second.asObservable(),
      } as ReturnType<MatDialog['open']>,
    );
    state.deleteProject.and.returnValue(new Subject<Project | null>());
    component.confirmDelete(new Event('click'), projects()[1]);
    component.confirmDelete(new Event('click'), projects()[1]);

    second.next(true);
    first.next(true);

    expect(state.deleteProject).toHaveBeenCalledOnceWith(2);
  });

  it('gives the focus back to Delete when the delete is refused', () => {
    spyOn(console, 'error');
    dialog.open.and.returnValue({
      afterClosed: () => of(true),
    } as ReturnType<MatDialog['open']>);
    const deleted = new Subject<Project | null>();
    state.deleteProject.and.returnValue(deleted);
    openMenu();
    render();
    const deleteItem = inMenu<HTMLButtonElement>('#project-delete-2')!;
    deleteItem.focus();
    expect(document.activeElement).toBe(deleteItem);
    deleteItem.click();
    fixture.detectChanges();

    // Disabled while the delete runs, the item loses the focus, though not
    // yet in Chrome 157+ (only at its next rendering update): this refusal
    // still finds it focused, and the re-render then drops the focus.
    deleted.error({
      status: 409,
      error: {detail: 'A chat in this project is still running.'},
    });
    fixture.detectChanges();
    render();

    expect(document.activeElement?.id).toBe('project-delete-2');
  });

  it('gives the focus back to Delete from the page when refused', () => {
    spyOn(console, 'error');
    dialog.open.and.returnValue({
      afterClosed: () => of(true),
    } as ReturnType<MatDialog['open']>);
    const deleted = new Subject<Project | null>();
    state.deleteProject.and.returnValue(deleted);
    openMenu();
    render();
    const deleteItem = inMenu<HTMLButtonElement>('#project-delete-2')!;
    deleteItem.focus();
    deleteItem.click();
    fixture.detectChanges();
    // A DELETE outlasts a rendering update, by which time every browser has
    // moved the focus off the disabled item (the HTML focus fixup rule).
    deleteItem.blur();
    expect(document.activeElement).toBe(document.body);

    deleted.error({
      status: 409,
      error: {detail: 'A chat in this project is still running.'},
    });
    fixture.detectChanges();
    render();

    expect(document.activeElement?.id).toBe('project-delete-2');
  });

  it('leaves the focus in an open editor when a delete is refused', () => {
    spyOn(console, 'error');
    dialog.open.and.returnValue({
      afterClosed: () => of(true),
    } as ReturnType<MatDialog['open']>);
    const deleted = new Subject<Project | null>();
    state.deleteProject.and.returnValue(deleted);
    openMenu();
    inMenu<HTMLElement>('#project-new-button')!.click();
    fixture.detectChanges();
    component.confirmDelete(new Event('click'), projects()[1]);
    fixture.detectChanges();
    const input = inMenu<HTMLInputElement>('#project-new-input')!;
    input.focus();

    deleted.error({
      status: 409,
      error: {detail: 'A chat in this project is still running.'},
    });
    fixture.detectChanges();
    render();

    expect(document.activeElement).toBe(input);
  });

  it('deletes only after confirmation', () => {
    dialog.open.and.returnValues(
      {afterClosed: () => of(false)} as ReturnType<MatDialog['open']>,
      {afterClosed: () => of(true)} as ReturnType<MatDialog['open']>,
    );
    openMenu();

    inMenu<HTMLElement>('#project-delete-2')!.click();
    expect(state.deleteProject).not.toHaveBeenCalled();

    inMenu<HTMLElement>('#project-delete-2')!.click();
    expect(state.deleteProject).toHaveBeenCalledOnceWith(2);
    expect(dialog.open.calls.mostRecent().args[1]?.data).toEqual({
      title: "Delete 'Launch'?",
      message: 'Its chats, storyboards and timelines are permanently deleted.',
    });
  });

  it('never offers to delete the default project', () => {
    openMenu();

    expect(inMenu('#project-delete-1')).toBeNull();
    expect(inMenu('#project-edit-1')).not.toBeNull();
    expect(inMenu('#project-delete-2')).not.toBeNull();

    component.confirmDelete(
      new Event('click'),
      project(1, 'Default project', true),
    );
    expect(dialog.open).not.toHaveBeenCalled();
    expect(state.deleteProject).not.toHaveBeenCalled();
  });

  it('surfaces a refused delete without throwing', () => {
    spyOn(console, 'error');
    dialog.open.and.returnValue({
      afterClosed: () => of(true),
    } as ReturnType<MatDialog['open']>);
    state.deleteProject.and.returnValue(
      throwError(() => ({
        status: 409,
        error: {detail: 'A chat in this project is still running.'},
      })),
    );

    expect(() =>
      component.confirmDelete(new Event('click'), project(2, 'Launch')),
    ).not.toThrow();
    expect(console.error).toHaveBeenCalled();
    // Not left deleting: that would lock every later project change.
    expect(component.deleting()).toBeFalse();
  });

  // A private workspace's viewer without a project of their own
  // (`ProjectStateService` rule 5): nothing to switch to or create.
  describe('in a view-only workspace', () => {
    beforeEach(() => {
      projects.set([]);
      activeProjectId.set(null);
      // The service's `readOnly` includes `viewOnly`.
      viewOnly.set(true);
      readOnly.set(true);
      fixture.detectChanges();
    });

    it('says so on the trigger', () => {
      expect(trigger().textContent).toContain('No projects');
      // WCAG 2.5.3 (Label in Name) still holds.
      expect(trigger().getAttribute('aria-label')).toBe(
        'No projects, view-only access',
      );
      expect(component.triggerTooltip()).toBe(
        'View-only access: you have no projects in this workspace',
      );
    });

    it('offers no New project, but a note that takes the focus', () => {
      openMenu();
      render();

      expect(inMenu('#project-new-button')).toBeNull();
      expect(inMenu('#project-view-only-note')?.textContent).toContain(
        "you can't create or change projects in this",
      );
      // The menu has no item: Material would leave the focus on the trigger.
      expect(document.activeElement?.id).toBe('project-view-only-note');
    });

    it('closes on Escape from the note', () => {
      openMenu();
      render();

      const escape = new KeyboardEvent('keydown', {
        key: 'Escape',
        bubbles: true,
      });
      Object.defineProperty(escape, 'keyCode', {get: () => ESCAPE});
      document.activeElement!.dispatchEvent(escape);
      fixture.detectChanges();

      expect(trigger().getAttribute('aria-expanded')).toBe('false');
    });

    it('offers New project again once the workspace is not view-only', () => {
      viewOnly.set(false);
      readOnly.set(false);
      projects.set([project(1, 'Default project', true)]);
      activeProjectId.set(1);
      fixture.detectChanges();

      openMenu();

      expect(trigger().textContent).toContain('Default project');
      expect(inMenu('#project-new-button')).not.toBeNull();
      expect(inMenu('#project-view-only-note')).toBeNull();
    });
  });

  // A private workspace's viewer who has projects there
  // (`ProjectStateService.readOnly`): they switch between them, but change
  // none.
  describe('in a read-only workspace', () => {
    beforeEach(() => {
      readOnly.set(true);
      fixture.detectChanges();
    });

    it('names the active project on the trigger, as usual', () => {
      expect(trigger().getAttribute('aria-label')).toBe(
        'Default project, switch project',
      );
    });

    it('lists and switches projects, with no Rename, Delete or New project', () => {
      openMenu();
      render();

      // The menu has items: Material focuses the first one, not the note.
      expect(document.activeElement?.id).toBe('project-option-1');
      for (const item of [
        '#project-edit-1',
        '#project-edit-2',
        '#project-delete-2',
        '#project-new-button',
      ]) {
        expect(inMenu(item)).withContext(item).toBeNull();
      }
      expect(inMenu('#project-view-only-note')).not.toBeNull();

      inMenu<HTMLElement>('#project-option-2')!.click();
      expect(state.selectProject).toHaveBeenCalledOnceWith(2);
    });

    it('starts no rename, create or delete', () => {
      component.startRename(new Event('click'), projects()[1]);
      component.startCreate(new Event('click'));
      component.confirmDelete(new Event('click'), projects()[1]);

      expect(component.editingId()).toBeNull();
      expect(component.isCreating()).toBeFalse();
      expect(dialog.open).not.toHaveBeenCalled();
    });
  });
});
