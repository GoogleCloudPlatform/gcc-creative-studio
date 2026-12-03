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

import {
  ComponentFixture,
  TestBed,
  discardPeriodicTasks,
  fakeAsync,
  flush,
  tick,
} from '@angular/core/testing';
import {WorkbenchComponent} from './workbench.component';
import {HttpClient} from '@angular/common/http';
import {HttpClientTestingModule} from '@angular/common/http/testing';
import {RouterTestingModule} from '@angular/router/testing';
import {MatDialog, MatDialogModule} from '@angular/material/dialog';
import {MatSnackBar} from '@angular/material/snack-bar';
import {signal, CUSTOM_ELEMENTS_SCHEMA, WritableSignal} from '@angular/core';
import {ActivatedRoute, Router} from '@angular/router';
import {NEVER, Observable, Subject, of} from 'rxjs';
import {AgentChatService} from './services/agent-chat.service';
import {TimelineStateService} from './services/timeline-state.service';
import {PlayheadSyncService} from './services/playhead-sync.service';

import {
  TimelineDTO,
  MediaAsset,
  TimelineClip,
  TransitionType,
} from '../common/models/workbench.model';
import {MediaItemSelection} from '../common/components/image-selector/image-selector.component';
import {StoryboardService} from '../services/storyboard/storyboard.service';
import {WorkbenchService} from './workbench.service';
import {SourceAssetService} from '../common/services/source-asset.service';
import {GalleryService} from '../gallery/gallery.service';
import {ProjectStateService} from './services/project-state.service';
import {WorkspaceStateService} from '../services/workspace/workspace-state.service';
import {NotificationService} from '../common/services/notification.service';
import {useTestBedAppInjector} from '../testing/app-injector.testing';

/** The parts of `ProjectStateService` the Workbench uses. */
interface ProjectStateStub {
  init: jasmine.Spy;
  registerBeforeLeave: jasmine.Spy;
  activeProjectId: WritableSignal<number | null>;
  activeProjectWorkspaceId: WritableSignal<number | null>;
  readOnly: WritableSignal<boolean>;
}

describe('WorkbenchComponent', () => {
  let component: WorkbenchComponent;
  let fixture: ComponentFixture<WorkbenchComponent>;
  let projectState: ProjectStateStub;
  let mockQueryParams: Subject<any>;

  beforeEach(async () => {
    const mockAgentChatService = {
      currentStoryboard: signal<any>(null),
      selectedSessionId: signal<any>(null),
      chatMessages: signal<any[]>([]),
      resetConversation: jasmine.createSpy('resetConversation'),
    };

    const mockMatSnackBar = {
      open: jasmine.createSpy('open').and.returnValue({
        onAction: () => of(),
      }),
    };

    mockQueryParams = new Subject<any>();
    const mockActivatedRoute = {
      queryParams: mockQueryParams.asObservable(),
      snapshot: {
        queryParams: {},
      },
    };

    projectState = {
      init: jasmine.createSpy('init'),
      registerBeforeLeave: jasmine.createSpy('registerBeforeLeave'),
      activeProjectId: signal<number | null>(null),
      activeProjectWorkspaceId: signal<number | null>(null),
      readOnly: signal(false),
    };
    let activeWorkspaceId: number | null = 1;
    const mockWorkspaceStateService = {
      getActiveWorkspaceId: jasmine
        .createSpy('getActiveWorkspaceId')
        .and.callFake(() => activeWorkspaceId),
      setActiveWorkspaceId: jasmine
        .createSpy('setActiveWorkspaceId')
        .and.callFake((id: number | null) => {
          activeWorkspaceId = id;
        }),
      personalWorkspaceId: jasmine
        .createSpy('personalWorkspaceId')
        .and.returnValue(1),
    };

    await TestBed.configureTestingModule({
      declarations: [WorkbenchComponent],
      imports: [HttpClientTestingModule, RouterTestingModule, MatDialogModule],
      providers: [
        {provide: AgentChatService, useValue: mockAgentChatService},
        {provide: MatSnackBar, useValue: mockMatSnackBar},
        {provide: ActivatedRoute, useValue: mockActivatedRoute},
        {provide: WorkspaceStateService, useValue: mockWorkspaceStateService},
      ],
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
    })
      // `ProjectStateService` is provided by the component itself.
      .overrideComponent(WorkbenchComponent, {
        set: {
          providers: [{provide: ProjectStateService, useValue: projectState}],
        },
      })
      .compileComponents();

    fixture = TestBed.createComponent(WorkbenchComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should select a clip', () => {
    const stateService = TestBed.inject(TimelineStateService);
    component.selectClip('clip1', new MouseEvent('click'));
    expect(stateService.selectedClipId()).toBe('clip1');
  });

  it('should add asset to timeline', () => {
    const stateService = TestBed.inject(TimelineStateService);
    const asset: MediaAsset = {
      id: 'a1',
      name: 'Test',
      type: 'video',
      url: 'test.mp4',
      safeUrl: '',
      duration: 10,
    };

    component.addToTimeline(asset);

    const clips = stateService.timelineClips();
    expect(clips.length).toBeGreaterThan(0);
    expect(clips[0].assetId).toBe('a1');
  });

  it('should delete selected clip', () => {
    spyOn(console, 'warn');
    const stateService = TestBed.inject(TimelineStateService);
    const clip = {
      id: 'clip1',
      assetId: 'a1',
      startTime: 0,
      duration: 10,
      offset: 0,
      trackIndex: 0,
      color: 'red',
    };
    stateService.timelineClips.set([clip]);
    stateService.selectedClipId.set('clip1');

    component.deleteSelectedClip();

    expect(stateService.timelineClips()).toEqual([]);
    expect(stateService.selectedClipId()).toBeNull();

    // Leaving the Workbench flushes the autosave the deletion queued: with
    // nothing left to save, it stops at the empty-editor guard.
    fixture.destroy();
    expect(console.warn).toHaveBeenCalledWith(
      'Cannot auto-save timeline: no timeline ID and no clips to save',
    );
  });

  describe('Video track layout (transitions never shift clips)', () => {
    let stateService: TimelineStateService;

    // Three 5 s clips joined by 1 s fades. Clips sit back-to-back: the render
    // centres each cross-fade on the cut with frozen-frame handles, so a
    // transition never moves the next clip nor shortens the timeline.
    const makeVideoClip = (
      id: string,
      startTime: number,
      transitionDuration: number | null,
    ): TimelineClip => ({
      id,
      assetId: `asset-${id}`,
      startTime,
      duration: 5,
      offset: 0,
      trackIndex: 0,
      color: 'blue',
      transition_to_next_type:
        transitionDuration === null ? TransitionType.NONE : TransitionType.FADE,
      transition_to_next_duration: transitionDuration,
    });

    const voiceover: TimelineClip = {
      id: 'vo',
      assetId: 'asset-vo',
      startTime: 11.5,
      duration: 2,
      offset: 0,
      trackIndex: 1,
      color: 'green',
    };

    beforeEach(() => {
      stateService = TestBed.inject(TimelineStateService);
      spyOn(component, 'triggerAutoSave');
      stateService.timelineClips.set([
        makeVideoClip('v1', 0, 1),
        makeVideoClip('v2', 5, 1),
        makeVideoClip('v3', 10, null),
        voiceover,
      ]);
    });

    it('keeps the video track in place when an audio clip is deleted (regression: moved voiceover rendered at old spot)', () => {
      stateService.selectedClipId.set('vo');
      component.deleteSelectedClip();

      const vClips = stateService
        .timelineClips()
        .filter(c => c.trackIndex === 0)
        .sort((a, b) => a.startTime - b.startTime);
      expect(vClips.map(c => c.startTime)).toEqual([0, 5, 10]);
      expect(component.getLastVideoClipEndTime()).toBe(15);
    });

    it('closes the gap when a middle video clip is deleted and leaves audio untouched', () => {
      stateService.selectedClipId.set('v2');
      component.deleteSelectedClip();

      const clips = stateService.timelineClips();
      const vClips = clips
        .filter(c => c.trackIndex === 0)
        .sort((a, b) => a.startTime - b.startTime);
      // v1 keeps its 1 s fade, which does not pull v3 earlier.
      expect(vClips.map(c => c.id)).toEqual(['v1', 'v3']);
      expect(vClips.map(c => c.startTime)).toEqual([0, 5]);

      const audio = clips.find(c => c.id === 'vo');
      expect(audio?.startTime).toBe(11.5);
    });

    it('produces the same layout from a drag relayout as from a delete relayout', () => {
      // Simulate the user dragging v3 slightly out of place, then dropping.
      stateService.timelineClips.update(clips =>
        clips.map(c => (c.id === 'v3' ? {...c, startTime: 10.7} : c)),
      );
      component['resolveOverlaps']('v3');

      const vClips = stateService
        .timelineClips()
        .filter(c => c.trackIndex === 0)
        .sort((a, b) => a.startTime - b.startTime);
      expect(vClips.map(c => c.startTime)).toEqual([0, 5, 10]);
      expect(component.triggerAutoSave).toHaveBeenCalled();
    });

    it('lays butt-joined clips identically with and without transitions', () => {
      stateService.timelineClips.set([
        makeVideoClip('v1', 0, null),
        makeVideoClip('v2', 5, null),
        {...makeVideoClip('v3', 10, null), transition_to_next_type: undefined},
      ]);

      component.refreshTimelineLayout();

      const vClips = stateService
        .timelineClips()
        .sort((a, b) => a.startTime - b.startTime);
      expect(vClips.map(c => c.startTime)).toEqual([0, 5, 10]);
    });

    it('adding transitions keeps every clip, the total duration and the voiceover where they are (regression: 20 s cut rendered as 18 s and clipped the last voiceover)', () => {
      const lastVoiceover: TimelineClip = {
        id: 'vo-last',
        assetId: 'asset-vo-last',
        startTime: 15,
        duration: 5,
        offset: 0,
        trackIndex: 1,
        color: 'green',
      };
      stateService.timelineClips.set([
        makeVideoClip('v1', 0, null),
        makeVideoClip('v2', 5, null),
        makeVideoClip('v3', 10, null),
        makeVideoClip('v4', 15, null),
        lastVoiceover,
      ]);

      component['applyMiddleTransitionToClips'](1, TransitionType.FADE, 1);
      component['applyMiddleTransitionToClips'](2, TransitionType.FADE, 1);

      const clips = stateService.timelineClips();
      const vClips = clips
        .filter(c => c.trackIndex === 0)
        .sort((a, b) => a.startTime - b.startTime);
      expect(vClips.map(c => c.startTime)).toEqual([0, 5, 10, 15]);
      expect(vClips[1].transition_to_next_type).toBe(TransitionType.FADE);
      expect(vClips[1].transition_to_next_duration).toBe(1);
      expect(vClips[2].transition_to_next_type).toBe(TransitionType.FADE);
      expect(component.getLastVideoClipEndTime()).toBe(20);
      expect(clips.find(c => c.id === 'vo-last')?.startTime).toBe(15);
    });
  });

  it('should split selected clip', () => {
    const stateService = TestBed.inject(TimelineStateService);
    const clip = {
      id: 'clip1',
      assetId: 'a1',
      startTime: 0,
      duration: 10,
      offset: 0,
      trackIndex: 0,
      color: 'red',
    };
    stateService.timelineClips.set([clip]);
    stateService.selectedClipId.set('clip1');
    stateService.currentTime.set(5);

    component.splitSelectedClip();

    const clips = stateService.timelineClips();
    expect(clips.length).toBe(2);

    const c1 = clips.find(c => c.id === 'clip1');
    expect(c1?.duration).toBe(5);

    const c2 = clips.find(c => c.id !== 'clip1');
    expect(c2?.duration).toBe(5);
    expect(c2?.startTime).toBe(5);
  });

  it('should handle file selection', () => {
    const stateService = TestBed.inject(TimelineStateService);
    spyOn(window.URL, 'createObjectURL').and.returnValue('blob:test');

    const file = new File([''], 'test.mp4', {type: 'video/mp4'});
    const event = {target: {files: [file]}} as unknown as Event;

    component.onFileSelected(event);

    const assets = stateService.assets();
    expect(assets.length).toBe(1);
    expect(assets[0].name).toBe('test.mp4');
  });

  it('should open media selector dialog', () => {
    const mockDialogRef = jasmine.createSpyObj('MatDialogRef', ['afterClosed']);
    mockDialogRef.afterClosed.and.returnValue(of(null));
    spyOn(component['dialog'], 'open').and.returnValue(mockDialogRef);

    component.openMediaSelector();

    expect(component['dialog'].open).toHaveBeenCalled();
  });

  it('should process cloud media result', () => {
    const stateService = TestBed.inject(TimelineStateService);
    const mockResult: MediaItemSelection = {
      mediaItem: {
        id: 1,
        prompt: 'Cloud Media',
        mimeType: 'video/mp4',
        presignedUrls: ['test.mp4'],
        presignedThumbnailUrls: ['thumb.jpg'],
        gcsUris: [],
      },
      selectedIndex: 0,
    };

    component['processCloudMediaResult'](mockResult as MediaItemSelection);

    const assets = stateService.assets();
    expect(assets.length).toBe(1);
    expect(assets[0].name).toBe('Cloud Media');
  });

  it('should process generated data and position audio using video_clip_index', () => {
    const stateService = TestBed.inject(TimelineStateService);
    const mockData: TimelineDTO = {
      timeline_id: 2,
      workspace_id: 1,
      title: 'Timeline',
      video_clips: [
        {
          asset_ref: {id: 1, type: 'media_item'},
          trim: {offset_seconds: 0, duration_seconds: 5},
          presigned_url: 'video1.mp4',
          volume: 1.0,
          speed: 1.0,
        },
        {
          asset_ref: {id: 3, type: 'media_item'},
          trim: {offset_seconds: 0, duration_seconds: 10},
          presigned_url: 'video2.mp4',
          volume: 1.0,
          speed: 1.0,
        },
      ],
      audio_clips: [
        {
          asset_ref: {id: 2, type: 'media_item'},
          start_at: {video_clip_index: 1, offset_seconds: 2},
          trim: {offset_seconds: 0, duration_seconds: 10},
          presigned_url: 'audio1.mp3',
          volume: 1.0,
        },
      ],
    };

    component.processGeneratedData(mockData);

    const assets = stateService.assets();
    expect(assets.length).toBe(3);

    const clips = stateService.timelineClips();
    expect(clips.length).toBe(3);
    // Since refreshTimelineLayout is called at the end of processGeneratedData,
    // it will re-order/layout video clips sequentially.
    // video clip 0 starts at 0.
    // video clip 1 starts at 5.
    const vClips = clips.filter(c => c.trackIndex === 0);
    expect(vClips[0].startTime).toBe(0);
    expect(vClips[1].startTime).toBe(5);

    const aClips = clips.filter(c => c.trackIndex > 0);
    expect(aClips[0].startTime).toBe(7); // video_clip_index 1 starts at 5s + offset 2s = 7s
  });

  describe('Metadata Extraction', () => {
    let stateService: TimelineStateService;
    let mockVideo: any;
    let mockAudio: any;
    let mockCanvas: any;

    beforeEach(() => {
      stateService = TestBed.inject(TimelineStateService);

      mockVideo = {
        preload: '',
        crossOrigin: '',
        src: '',
        onloadedmetadata: null,
        onseeked: null,
        duration: 20,
        currentTime: 0,
      };
      mockAudio = {
        crossOrigin: '',
        muted: false,
        volume: 1,
        autoplay: true,
        src: '',
        onloadedmetadata: null,
        onerror: null,
        duration: 15,
      };
      mockCanvas = {
        width: 0,
        height: 0,
        getContext: jasmine
          .createSpy('getContext')
          .and.returnValue({drawImage: jasmine.createSpy('drawImage')}),
        toDataURL: jasmine
          .createSpy('toDataURL')
          .and.returnValue('data:image/jpeg;base64,test'),
      };

      spyOn(document, 'createElement').and.callFake((tagName: string) => {
        if (tagName === 'video') return mockVideo;
        if (tagName === 'audio') return mockAudio;
        if (tagName === 'canvas') return mockCanvas;
        return document.createElement(tagName);
      });
    });

    it('should update duration on video loadedmetadata', () => {
      const asset: MediaAsset = {
        id: 'a1',
        name: 'Test',
        type: 'video',
        url: 'test.mp4',
        safeUrl: '',
        duration: 0,
      };
      stateService.assets.set([asset]);

      component['extractVideoMetadataFromUrl'](asset);
      mockVideo.onloadedmetadata();

      const updatedAsset = stateService.assets().find(a => a.id === 'a1');
      expect(updatedAsset?.duration).toBe(20);
    });

    it('should update thumbnail on video seeked', () => {
      const asset: MediaAsset = {
        id: 'a1',
        name: 'Test',
        type: 'video',
        url: 'test.mp4',
        safeUrl: '',
        duration: 20,
      };
      stateService.assets.set([asset]);

      component['extractVideoMetadataFromUrl'](asset);
      mockVideo.onseeked();

      const updatedAsset = stateService.assets().find(a => a.id === 'a1');
      expect(updatedAsset?.thumbnail).toBe('data:image/jpeg;base64,test');
    });

    it('should update duration on audio loadedmetadata', () => {
      const asset: MediaAsset = {
        id: 'a1',
        name: 'Test',
        type: 'audio',
        url: 'test.mp3',
        safeUrl: '',
        duration: 0,
      };
      stateService.assets.set([asset]);

      component['extractAudioMetadataFromUrl'](asset);
      mockAudio.onloadedmetadata();

      const updatedAsset = stateService.assets().find(a => a.id === 'a1');
      expect(updatedAsset?.duration).toBe(15);
    });

    it('should fallback duration on audio error but keep it flagged as an estimate', () => {
      const asset: MediaAsset = {
        id: 'a1',
        name: 'Test',
        type: 'audio',
        url: 'test.mp3',
        safeUrl: '',
        duration: 0,
      };
      stateService.assets.set([asset]);
      stateService.timelineClips.set([
        {
          id: 'c1',
          assetId: 'a1',
          startTime: 0,
          duration: 5,
          offset: 0,
          trackIndex: 1,
          color: 'green',
          isDurationPlaceholder: true,
        },
      ]);

      component['extractAudioMetadataFromUrl'](asset);
      mockAudio.onerror({});

      const updatedAsset = stateService.assets().find(a => a.id === 'a1');
      expect(updatedAsset?.duration).toBe(10);
      expect(updatedAsset?.isDurationPlaceholder).toBeTrue();
      const clip = stateService.timelineClips().find(c => c.id === 'c1')!;
      expect(clip.duration).toBe(10);
      expect(clip.isDurationPlaceholder).toBeTrue();
    });

    it('should never let an error fallback shrink a length that is already known', () => {
      const asset: MediaAsset = {
        id: 'music',
        name: 'Music',
        type: 'audio',
        url: 'music.mp3',
        safeUrl: '',
        duration: 18.533,
      };
      stateService.assets.set([asset]);

      component.updateAssetDuration('music', 10, false);

      const updatedAsset = stateService.assets().find(a => a.id === 'music');
      expect(updatedAsset?.duration).toBe(18.533);
      expect(updatedAsset?.isDurationPlaceholder).toBeUndefined();
    });

    it('should extract video metadata', () => {
      const asset: MediaAsset = {
        id: 'a1',
        name: 'Test',
        type: 'video',
        url: 'test.mp4',
        safeUrl: '',
        duration: 0,
      };
      stateService.assets.set([asset]);

      component.extractVideoMetadata(asset, new File([''], 'test.mp4'));

      expect(mockVideo.src).toBe('test.mp4');

      mockVideo.onloadedmetadata();
      let updatedAsset = stateService.assets().find(a => a.id === 'a1');
      expect(updatedAsset?.duration).toBe(20);

      mockVideo.onseeked();
      updatedAsset = stateService.assets().find(a => a.id === 'a1');
      expect(updatedAsset?.thumbnail).toBe('data:image/jpeg;base64,test');
    });

    it('should extract audio metadata', () => {
      const asset: MediaAsset = {
        id: 'a1',
        name: 'Test',
        type: 'audio',
        url: 'test.mp3',
        safeUrl: '',
        duration: 0,
      };
      stateService.assets.set([asset]);

      component.extractAudioMetadata(asset);

      expect(mockAudio.src).toBe('test.mp3');

      mockAudio.onloadedmetadata();
      const updatedAsset = stateService.assets().find(a => a.id === 'a1');
      expect(updatedAsset?.duration).toBe(15);
    });
  });

  describe('Auto-Save Logic', () => {
    let storyboardService: StoryboardService;
    let agentChatService: AgentChatService;
    let stateService: TimelineStateService;
    let workbenchService: WorkbenchService;

    beforeEach(() => {
      storyboardService = TestBed.inject(StoryboardService);
      agentChatService = TestBed.inject(AgentChatService);
      stateService = TestBed.inject(TimelineStateService);
      workbenchService = TestBed.inject(WorkbenchService);
    });

    it('should set status to Saving... in triggerAutoSave', () => {
      spyOn(console, 'warn');
      component.triggerAutoSave();
      expect(component.lastSavedText()).toBe('Saving...');
      expect(component['hasPendingSave']).toBeTrue();

      // Leaving the Workbench flushes the pending save: with nothing to save,
      // it stops at the empty-editor guard.
      fixture.destroy();
      expect(console.warn).toHaveBeenCalledWith(
        'Cannot auto-save timeline: no timeline ID and no clips to save',
      );
    });

    it('should cancel previous in-flight save request when a new save is triggered', () => {
      const mockStoryboard = {id: 1, timeline_id: 2};
      agentChatService.currentStoryboard.set(mockStoryboard as any);
      stateService.timelineClips.set([]);

      spyOn(workbenchService, 'updateTimeline').and.returnValue(
        new Subject<any>(),
      );

      component.saveTimeline();

      const firstSubscription = component['activeSaveSubscription'];
      expect(firstSubscription).toBeDefined();
      spyOn(firstSubscription!, 'unsubscribe').and.callThrough();

      component.saveTimeline();

      expect(firstSubscription!.unsubscribe).toHaveBeenCalled();
    });

    it('should trigger saveTimeline on ngOnDestroy if hasPendingSave is true', () => {
      spyOn(component, 'saveTimeline');
      component['hasPendingSave'] = true;

      component.ngOnDestroy();

      expect(component.saveTimeline).toHaveBeenCalled();
    });

    it('should not trigger saveTimeline on ngOnDestroy if hasPendingSave is false', () => {
      spyOn(component, 'saveTimeline');
      component['hasPendingSave'] = false;

      component.ngOnDestroy();

      expect(component.saveTimeline).not.toHaveBeenCalled();
    });

    it('should call updateTimeline and update lastSavedText on saveTimeline success', () => {
      const mockStoryboard = {id: 1, timeline_id: 2};
      agentChatService.currentStoryboard.set(mockStoryboard as any);
      stateService.timelineClips.set([
        {
          id: 'c1',
          assetId: 'a1',
          startTime: 0,
          duration: 5,
          offset: 0,
          trackIndex: 0,
          color: 'blue',
          mediaItemId: 1219,
        },
      ]);

      const mockResponse = {
        timeline_id: 2,
        title: 'Timeline Updated',
        video_clips: [
          {
            id: 1,
            asset_ref: {id: 1219, type: 'media_item'},
            trim: {offset_seconds: 0, duration_seconds: 5},
          },
        ],
        audio_clips: [],
      };
      spyOn(workbenchService, 'updateTimeline').and.returnValue(
        of(mockResponse as any),
      );

      component.saveTimeline();

      expect(workbenchService.updateTimeline).toHaveBeenCalledWith(2, {
        timeline_id: 2,
        storyboard_id: 1,
        session_id: undefined,
        workspace_id: 1,
        title: 'Timeline',
        video_clips: [
          {
            asset_ref: {id: 1219, type: 'media_item'},
            trim: {offset_seconds: 0, duration_seconds: 5},
            first_frame_asset_ref: null,
            last_frame_asset_ref: null,
            placeholder: null,
            volume: 1.0,
            speed: 1.0,
          },
        ],
        audio_clips: [],
        transitions: [],
        transition_in: undefined,
        transition_out: undefined,
      });
      expect(component.lastSavedText()).toBe('Saved');
    });

    it('handles a failed debounced autosave instead of rethrowing it', fakeAsync(() => {
      const response = new Subject<TimelineDTO>();
      spyOn(workbenchService, 'createTimeline').and.returnValue(response);
      spyOn(console, 'error');
      stateService.timelineClips.set([
        {
          id: 'c1',
          assetId: 'a1',
          startTime: 0,
          duration: 5,
          offset: 0,
          trackIndex: 0,
        } as TimelineClip,
      ]);

      component.triggerAutoSave();
      tick(10000);
      response.error(new Error('Network down'));

      // RxJS rethrows an error no subscriber handles from a timer.
      expect(() => flush()).not.toThrow();
      expect(console.error).toHaveBeenCalledWith(
        'Error saving timeline',
        jasmine.any(Error),
      );
      expect(component.lastSavedText()).toBe('Failed to save changes');
    }));
  });

  describe('Audio clip gain & fades', () => {
    let agentChatService: AgentChatService;
    let stateService: TimelineStateService;
    let workbenchService: WorkbenchService;

    const audioClip = (overrides: Partial<TimelineClip> = {}): TimelineClip =>
      ({
        id: 'music',
        assetId: 'asset-music',
        startTime: 0,
        duration: 10,
        offset: 0,
        trackIndex: 1,
        color: 'green',
        mediaItemId: 77,
        volume: 0.2,
        fadeIn: 0.5,
        fadeOut: 1,
        ...overrides,
      }) as TimelineClip;

    beforeEach(() => {
      agentChatService = TestBed.inject(AgentChatService);
      stateService = TestBed.inject(TimelineStateService);
      workbenchService = TestBed.inject(WorkbenchService);
    });

    it('round-trips volume and fades on save (regression: music bed reset to 1.0)', () => {
      agentChatService.currentStoryboard.set({id: 1, timeline_id: 2} as any);
      stateService.timelineClips.set([audioClip()]);
      const updateSpy = spyOn(
        workbenchService,
        'updateTimeline',
      ).and.returnValue(
        of({timeline_id: 2, video_clips: [], audio_clips: []} as any),
      );

      component.saveTimeline();

      const payload = updateSpy.calls.mostRecent().args[1] as any;
      expect(payload.audio_clips.length).toBe(1);
      expect(payload.audio_clips[0]).toEqual(
        jasmine.objectContaining({
          volume: 0.2,
          fade_in_duration_seconds: 0.5,
          fade_out_duration_seconds: 1,
        }),
      );
    });

    it('defaults volume to 1 and fades to 0 when the clip has none', () => {
      agentChatService.currentStoryboard.set({id: 1, timeline_id: 2} as any);
      stateService.timelineClips.set([
        audioClip({volume: undefined, fadeIn: undefined, fadeOut: undefined}),
      ]);
      const updateSpy = spyOn(
        workbenchService,
        'updateTimeline',
      ).and.returnValue(
        of({timeline_id: 2, video_clips: [], audio_clips: []} as any),
      );

      component.saveTimeline();

      const payload = updateSpy.calls.mostRecent().args[1] as any;
      expect(payload.audio_clips[0]).toEqual(
        jasmine.objectContaining({
          volume: 1,
          fade_in_duration_seconds: 0,
          fade_out_duration_seconds: 0,
        }),
      );
    });

    it('maps fade_in/fade_out from the API into the timeline clip on load', () => {
      component.processGeneratedData({
        timeline_id: 2,
        workspace_id: 1,
        title: 'Timeline',
        video_clips: [
          {
            asset_ref: {id: 1, type: 'media_item'},
            trim: {offset_seconds: 0, duration_seconds: 5},
            presigned_url: 'video1.mp4',
            volume: 1.0,
            speed: 1.0,
          },
        ],
        audio_clips: [
          {
            asset_ref: {id: 2, type: 'media_item'},
            start_at: {video_clip_index: -1, offset_seconds: 0},
            trim: {offset_seconds: 0, duration_seconds: 5},
            presigned_url: 'music.mp3',
            volume: 0.2,
            fade_in_duration_seconds: 0.5,
            fade_out_duration_seconds: 1.5,
          },
        ],
      } as TimelineDTO);

      const loaded = stateService.timelineClips().find(c => c.trackIndex > 0)!;
      expect(loaded.volume).toBe(0.2);
      expect(loaded.fadeIn).toBe(0.5);
      expect(loaded.fadeOut).toBe(1.5);
    });

    it('exposes the selected clip only when it is on an audio track', () => {
      const video = audioClip({id: 'v', trackIndex: 0});
      stateService.timelineClips.set([video, audioClip()]);

      stateService.selectedClipId.set('v');
      expect(component.selectedAudioClip()).toBeNull();

      stateService.selectedClipId.set('music');
      expect(component.selectedAudioClip()?.id).toBe('music');

      component.clearClipSelection();
      expect(stateService.selectedClipId()).toBeNull();
      expect(component.selectedAudioClip()).toBeNull();
    });

    it('applies inspector deltas with clamping and autosaves', () => {
      stateService.timelineClips.set([audioClip({duration: 4})]);
      spyOn(component, 'triggerAutoSave');

      component.onAudioClipAdjust('music', {volume: 5});
      component.onAudioClipAdjust('music', {fadeIn: 9});
      component.onAudioClipAdjust('music', {fadeOut: -1});

      const clip = stateService.timelineClips()[0];
      expect(clip.volume).toBe(2);
      expect(clip.fadeIn).toBe(2); // half of the 4 s clip
      expect(clip.fadeOut).toBe(0);
      expect(component.triggerAutoSave).toHaveBeenCalledTimes(3);
    });

    it('ignores adjustments aimed at video clips or unknown ids', () => {
      const video = audioClip({id: 'v', trackIndex: 0, volume: 1});
      stateService.timelineClips.set([video]);
      spyOn(component, 'triggerAutoSave');

      component.onAudioClipAdjust('v', {volume: 0.3});
      component.onAudioClipAdjust('nope', {volume: 0.3});

      expect(stateService.timelineClips()[0].volume).toBe(1);
      expect(component.triggerAutoSave).not.toHaveBeenCalled();
    });

    it('scales the waveform bars with the gain and labels the badge', () => {
      spyOn(component, 'getRandomHeight').and.returnValue(80);
      expect(component.getAudioBarHeight(audioClip({volume: 0.5}), 0)).toBe(40);
      // Boosted clips stay capped at the full bar height.
      expect(component.getAudioBarHeight(audioClip({volume: 2}), 0)).toBe(80);
      // Muted clips keep a visible floor.
      expect(component.getAudioBarHeight(audioClip({volume: 0}), 0)).toBe(6);
      expect(component.getAudioVolumeLabel(audioClip({volume: 0.2}))).toBe(
        '20%',
      );
    });

    it('sizes fade ramps on the timeline scale and caps them to the clip', () => {
      stateService.pixelsPerSecond.set(20);
      const clip = audioClip({duration: 10, fadeIn: 0.5, fadeOut: 0});
      expect(component.getFadeOverlayWidth(clip, 'in')).toBe(10);
      expect(component.getFadeOverlayWidth(clip, 'out')).toBe(0);
      // 50 s fade on a 10 s clip cannot exceed the clip width (200 − 4 px).
      expect(
        component.getFadeOverlayWidth(
          audioClip({duration: 10, fadeOut: 50}),
          'out',
        ),
      ).toBe(196);
    });
  });

  describe('Audio trims are never invented from placeholder durations', () => {
    // Regression for timeline 12 / storyboard 16: the agent sends voiceovers
    // without a trim (play the whole file). The Workbench sized them with the
    // 5 s load placeholder / 10 s metadata-error fallback and the next
    // autosave persisted that guess as trim.duration_seconds (10 for a
    // 10.64 s voiceover, 5 for a 5.32 s one). The renderer then honoured the
    // trim with atrim and cut the last word, and every later save repeated it.
    let agentChatService: AgentChatService;
    let stateService: TimelineStateService;
    let workbenchService: WorkbenchService;
    let audioEls: any[];
    let updateSpy: jasmine.Spy;

    const realCreateElement = document.createElement.bind(document);

    const agentTimeline = (): TimelineDTO =>
      ({
        timeline_id: 12,
        workspace_id: 1,
        title: 'Timeline',
        video_clips: [484, 483, 486, 485].map(id => ({
          asset_ref: {id, type: 'media_item'},
          trim: {offset_seconds: 0, duration_seconds: 5},
          presigned_url: `video${id}.mp4`,
          volume: 1.0,
          speed: 1.0,
        })),
        audio_clips: [
          {
            asset_ref: {id: 479, type: 'media_item'},
            start_at: {video_clip_index: 0, offset_seconds: 0},
            trim: null,
            presigned_url: 'vo479.wav',
            volume: 1.0,
          },
          {
            asset_ref: {id: 471, type: 'media_item'},
            start_at: {video_clip_index: 0, offset_seconds: 0},
            trim: {offset_seconds: 0, duration_seconds: 18.533},
            presigned_url: 'music471.mp3',
            volume: 0.2,
            fade_out_duration_seconds: 1.5,
          },
          {
            asset_ref: {id: 472, type: 'media_item'},
            start_at: {video_clip_index: 2, offset_seconds: 0},
            trim: null,
            presigned_url: 'vo472.wav',
            volume: 1.0,
          },
        ],
        transitions: [],
      }) as TimelineDTO;

    const savedAudio = (mediaItemId: number) => {
      component.saveTimeline();
      const payload = updateSpy.calls.mostRecent().args[1] as TimelineDTO;
      return payload.audio_clips.find(
        c => Number(c.asset_ref?.id) === mediaItemId,
      )!;
    };

    const audioElFor = (src: string) => audioEls.find(a => a.src === src);

    beforeEach(() => {
      agentChatService = TestBed.inject(AgentChatService);
      stateService = TestBed.inject(TimelineStateService);
      workbenchService = TestBed.inject(WorkbenchService);
      agentChatService.currentStoryboard.set({id: 16, timeline_id: 12} as any);
      updateSpy = spyOn(workbenchService, 'updateTimeline').and.returnValue(
        of({timeline_id: 12, video_clips: [], audio_clips: []} as any),
      );
      audioEls = [];
      spyOn(document, 'createElement').and.callFake((tagName: string) => {
        if (tagName === 'audio') {
          const el: any = {
            crossOrigin: '',
            muted: false,
            volume: 1,
            autoplay: true,
            src: '',
            onloadedmetadata: null,
            onerror: null,
            duration: 0,
          };
          audioEls.push(el);
          return el;
        }
        return realCreateElement(tagName);
      });
    });

    it('persists no trim for a voiceover whose length is still the 5 s placeholder', () => {
      component.processGeneratedData(agentTimeline());

      const vo = stateService.timelineClips().find(c => c.mediaItemId === 479)!;
      expect(vo.duration).toBe(5);
      expect(vo.isDurationPlaceholder).toBeTrue();

      expect(savedAudio(479).trim?.duration_seconds).toBeNull();
      expect(savedAudio(472).trim?.duration_seconds).toBeNull();
      // An explicit trim (the agent's music bed) is still round-tripped.
      expect(savedAudio(471).trim?.duration_seconds).toBe(18.533);
    });

    it('persists no trim when metadata fails and the 10 s fallback is shown', () => {
      component.processGeneratedData(agentTimeline());
      audioElFor('vo479.wav').onerror({});

      const vo = stateService.timelineClips().find(c => c.mediaItemId === 479)!;
      expect(vo.duration).toBe(10);
      expect(vo.isDurationPlaceholder).toBeTrue();
      expect(savedAudio(479).trim?.duration_seconds).toBeNull();
    });

    it('persists the real length once metadata resolves', () => {
      component.processGeneratedData(agentTimeline());
      const el = audioElFor('vo479.wav');
      el.duration = 10.64;
      el.onloadedmetadata();

      const vo = stateService.timelineClips().find(c => c.mediaItemId === 479)!;
      expect(vo.duration).toBe(10.64);
      expect(vo.isDurationPlaceholder).toBeUndefined();
      expect(savedAudio(479).trim?.duration_seconds).toBe(10.64);
    });

    it('learns the real file length of a trimmed clip without touching its trim', () => {
      component.processGeneratedData(agentTimeline());
      const el = audioElFor('music471.mp3');
      expect(el).toBeDefined();
      el.duration = 28.525;
      el.onloadedmetadata();

      const music = stateService
        .timelineClips()
        .find(c => c.mediaItemId === 471)!;
      expect(music.duration).toBe(18.533);
      const asset = stateService.assets().find(a => a.id === music.assetId)!;
      // The trim handle is capped at asset.duration: it can now extend the
      // music back up to the full file instead of being stuck at the trim.
      expect(asset.duration).toBe(28.525);
      expect(savedAudio(471).trim?.duration_seconds).toBe(18.533);
    });

    it('keeps clips added from an estimated asset as placeholders', () => {
      const asset: MediaAsset = {
        id: 'guess',
        name: 'Voiceover',
        type: 'audio',
        url: 'vo.wav',
        safeUrl: '',
        duration: 10,
        isDurationPlaceholder: true,
        mediaItemId: 900,
      };
      stateService.assets.set([asset]);

      component.addToTimeline(asset);

      const clip = stateService
        .timelineClips()
        .find(c => c.mediaItemId === 900)!;
      expect(clip.isDurationPlaceholder).toBeTrue();
      expect(savedAudio(900).trim?.duration_seconds).toBeNull();
    });
  });

  describe('downloadVideo', () => {
    let agentChatService: AgentChatService;
    let workbenchService: WorkbenchService;
    let sourceAssetService: SourceAssetService;
    let http: HttpClient;
    let showNotification: jasmine.Spy<NotificationService['show']>;

    beforeEach(() => {
      agentChatService = TestBed.inject(AgentChatService);
      workbenchService = TestBed.inject(WorkbenchService);
      sourceAssetService = TestBed.inject(SourceAssetService);
      http = TestBed.inject(HttpClient);
      // The snackbar helpers resolve NotificationService through the global
      // AppInjector: point it at this TestBed and spy on the real service.
      useTestBedAppInjector();
      showNotification = spyOn(TestBed.inject(NotificationService), 'show');
    });

    it('should not call renderVideo if storyboard is null', () => {
      spyOn(console, 'warn');
      agentChatService.currentStoryboard.set(null);
      spyOn(workbenchService, 'renderVideo');

      component.downloadVideo();

      expect(workbenchService.renderVideo).not.toHaveBeenCalled();
      expect(console.warn).toHaveBeenCalledWith(
        'Cannot download: missing timeline ID and no clips present',
      );
    });

    it('should not call renderVideo if storyboard.timeline_id is null', () => {
      spyOn(console, 'warn');
      agentChatService.currentStoryboard.set({id: 1} as any);
      spyOn(workbenchService, 'renderVideo');

      component.downloadVideo();

      expect(workbenchService.renderVideo).not.toHaveBeenCalled();
      expect(console.warn).toHaveBeenCalledWith(
        'Cannot download: missing timeline ID and no clips present',
      );
    });

    it('should call renderVideo and then getAsset to trigger file download', fakeAsync(() => {
      const stateService = TestBed.inject(TimelineStateService);
      stateService.loadedTimelineId.set(2);

      const mockStoryboard = {id: 1, timeline_id: 2};
      agentChatService.currentStoryboard.set(mockStoryboard as any);

      const renderResponse: any = {
        id: 10,
      };

      const mediaResponse: any = {
        id: 10,
        status: 'COMPLETED',
        presignedUrls: ['http://example.com/download-video.mp4'],
      };

      spyOn(workbenchService, 'renderVideo').and.returnValue(
        of(renderResponse),
      );

      const galleryService = TestBed.inject(GalleryService);
      spyOn(galleryService, 'getMedia').and.returnValue(of(mediaResponse));

      const mockBlob = new Blob(['mock binary'], {type: 'video/mp4'});
      spyOn(http, 'get').and.returnValue(of(mockBlob));
      spyOn(window.URL, 'createObjectURL').and.returnValue('blob:mock-url');
      spyOn(window.URL, 'revokeObjectURL');

      const mockAnchor = jasmine.createSpyObj('HTMLAnchorElement', ['click']);
      spyOn(document, 'createElement').and.returnValue(mockAnchor);
      spyOn(document.body, 'appendChild');
      spyOn(document.body, 'removeChild');

      component.downloadVideo();
      tick(2000); // Advance time for the interval

      expect(workbenchService.renderVideo).toHaveBeenCalledWith({
        timeline_id: 2,
      });
      expect(galleryService.getMedia).toHaveBeenCalledWith(10);
      expect(http.get).toHaveBeenCalledWith(
        'http://example.com/download-video.mp4',
        {responseType: 'blob'} as any,
      );
      expect(document.createElement).toHaveBeenCalledWith('a');
      expect(mockAnchor.href).toBe('blob:mock-url');
      // expect(mockAnchor.download).toBe('video_rendered.mp4'); // Filename is dynamic now
      expect(mockAnchor.click).toHaveBeenCalled();
      expect(component.isDownloading()).toBeFalse();
      // The finished render is announced with a link to its gallery item.
      expect(showNotification).toHaveBeenCalledOnceWith(
        jasmine.stringContaining(`href="${window.location.origin}/gallery/10"`),
        'success',
        undefined,
        'check_small',
        20000,
      );
      flush();
      discardPeriodicTasks();
    }));

    it('should call saveTimeline first if hasPendingSave is true before rendering', fakeAsync(() => {
      const stateService = TestBed.inject(TimelineStateService);
      stateService.loadedTimelineId.set(2);

      const mockStoryboard = {id: 1, timeline_id: 2};
      agentChatService.currentStoryboard.set(mockStoryboard as any);

      component['hasPendingSave'] = true;

      const renderResponse: any = {
        id: 10,
      };

      const mediaResponse: any = {
        id: 10,
        status: 'COMPLETED',
        presignedUrls: ['http://example.com/download-video.mp4'],
      };

      spyOn(component, 'saveTimeline').and.returnValue(of({} as any));
      spyOn(workbenchService, 'renderVideo').and.returnValue(
        of(renderResponse),
      );

      const galleryService = TestBed.inject(GalleryService);
      spyOn(galleryService, 'getMedia').and.returnValue(of(mediaResponse));

      const mockBlob = new Blob(['mock binary'], {type: 'video/mp4'});
      spyOn(http, 'get').and.returnValue(of(mockBlob));
      spyOn(window.URL, 'createObjectURL').and.returnValue('blob:mock-url2');
      spyOn(window.URL, 'revokeObjectURL');

      const mockAnchor = jasmine.createSpyObj('HTMLAnchorElement', ['click']);
      spyOn(document, 'createElement').and.returnValue(mockAnchor);
      spyOn(document.body, 'appendChild');
      spyOn(document.body, 'removeChild');

      component.downloadVideo();
      tick(2000); // Advance time for the interval

      expect(component.saveTimeline).toHaveBeenCalled();
      expect(workbenchService.renderVideo).toHaveBeenCalledWith({
        timeline_id: 2,
      });
      expect(galleryService.getMedia).toHaveBeenCalledWith(10);
      expect(http.get).toHaveBeenCalledWith(
        'http://example.com/download-video.mp4',
        {responseType: 'blob'} as any,
      );
      expect(document.createElement).toHaveBeenCalledWith('a');
      expect(mockAnchor.href).toBe('blob:mock-url2');
      // expect(mockAnchor.download).toBe('video_rendered.mp4');
      expect(mockAnchor.click).toHaveBeenCalled();
      expect(component.isDownloading()).toBeFalse();
      // The finished render is announced with a link to its gallery item.
      expect(showNotification).toHaveBeenCalledOnceWith(
        jasmine.stringContaining(`href="${window.location.origin}/gallery/10"`),
        'success',
        undefined,
        'check_small',
        20000,
      );
      flush();
      discardPeriodicTasks();
    }));
  });

  describe('togglePlay', () => {
    let stateService: TimelineStateService;
    let playbackService: PlayheadSyncService;

    beforeEach(() => {
      stateService = TestBed.inject(TimelineStateService);
      playbackService = TestBed.inject(PlayheadSyncService);
      spyOn(playbackService, 'runGameLoop');
      spyOn(playbackService, 'stopLoop');
    });

    it('should pause playback if currently playing', () => {
      stateService.isPlaying.set(true);

      component.togglePlay();

      expect(stateService.isPlaying()).toBeFalse();
      expect(playbackService.stopLoop).toHaveBeenCalled();
    });

    it('should start playback if currently paused', () => {
      stateService.isPlaying.set(false);

      component.togglePlay();

      expect(stateService.isPlaying()).toBeTrue();
      expect(playbackService.runGameLoop).toHaveBeenCalled();
    });

    it('should set activeToolButton to null when starting play and agent view is active with timeline content', () => {
      stateService.isPlaying.set(false);
      component.activeToolButton.set('agent');
      stateService.timelineClips.set([{id: 'clip1'} as any]);

      component.togglePlay();

      expect(component.activeToolButton()).toBeNull();
      expect(stateService.isPlaying()).toBeTrue();
    });

    it('should keep activeToolButton as agent when starting play and agent view is active but timeline is empty', () => {
      stateService.isPlaying.set(false);
      component.activeToolButton.set('agent');
      stateService.timelineClips.set([]);

      component.togglePlay();

      expect(component.activeToolButton()).toBe('agent');
      expect(stateService.isPlaying()).toBeTrue();
    });
  });

  describe('Storyboard Loading Effect', () => {
    let agentChatService: AgentChatService;
    let stateService: TimelineStateService;
    let workbenchService: WorkbenchService;

    beforeEach(() => {
      agentChatService = TestBed.inject(AgentChatService);
      stateService = TestBed.inject(TimelineStateService);
      workbenchService = TestBed.inject(WorkbenchService);
    });

    it('should fetch timeline when currentStoryboard is updated with a new timeline_id', fakeAsync(() => {
      const mockTimeline: TimelineDTO = {
        timeline_id: 42,
        storyboard_id: 1,
        workspace_id: 1,
        title: 'Mock Timeline',
        video_clips: [],
        audio_clips: [],
      };

      spyOn(workbenchService, 'getTimeline').and.returnValue(of(mockTimeline));
      spyOn(component, 'processGeneratedData').and.callThrough();

      stateService.loadedTimelineId.set(undefined);

      agentChatService.currentStoryboard.set({
        id: 1,
        timeline_id: 42,
        scenes: [],
      } as any);

      // Trigger effect execution
      fixture.detectChanges();
      tick();

      expect(workbenchService.getTimeline).toHaveBeenCalledWith(42);
      expect(component.processGeneratedData).toHaveBeenCalledWith(mockTimeline);
      expect(stateService.loadedTimelineId()).toBe(42);
      expect(component.lastSavedText()).toBe('Saved');
    }));

    it('should not fetch timeline if loadedTimelineId already matches storyboard.timeline_id', fakeAsync(() => {
      spyOn(workbenchService, 'getTimeline').and.callThrough();

      stateService.loadedTimelineId.set(42);
      fixture.detectChanges();
      tick();

      (workbenchService.getTimeline as jasmine.Spy).calls.reset();

      agentChatService.currentStoryboard.set({
        id: 1,
        timeline_id: 42,
        scenes: [],
      } as any);

      fixture.detectChanges();
      tick();

      expect(workbenchService.getTimeline).not.toHaveBeenCalled();
    }));

    it('should clear timeline state if storyboard is null', fakeAsync(() => {
      agentChatService.currentStoryboard.set({id: 1, timeline_id: 42} as any);
      fixture.detectChanges();
      tick();

      stateService.timelineClips.set([{id: 'c1'} as any]);
      expect(stateService.timelineClips().length).toBe(1);

      agentChatService.currentStoryboard.set(null);
      fixture.detectChanges();
      tick();

      expect(stateService.timelineClips()).toEqual([]);
      expect(stateService.loadedTimelineId()).toBeUndefined();
    }));

    it('must NOT write sessionId/storyboardId into the URL when a timeline loads', fakeAsync(() => {
      // The chat (`loadChatMessages`) is the single owner of those query
      // params. Navigating from here re-triggered every queryParams
      // subscriber and ping-ponged the session (see GEMINI.md).
      const router = TestBed.inject(Router);
      const navigateSpy = spyOn(router, 'navigate').and.returnValue(
        Promise.resolve(true),
      );
      spyOn(workbenchService, 'getTimeline').and.returnValue(
        of({
          timeline_id: 42,
          storyboard_id: 7,
          session_id: 'session-from-timeline',
          workspace_id: 1,
          title: 'T',
          video_clips: [],
          audio_clips: [],
        } as TimelineDTO),
      );

      stateService.loadedTimelineId.set(undefined);
      agentChatService.currentStoryboard.set({id: 7, timeline_id: 42} as any);
      fixture.detectChanges();
      tick();

      expect(navigateSpy).not.toHaveBeenCalled();
      expect(component.activeToolButton()).toBe('agent');
    }));

    it('publishes isLoadingTimeline while the fetch is in flight', fakeAsync(() => {
      const pending = new Subject<TimelineDTO>();
      spyOn(workbenchService, 'getTimeline').and.returnValue(pending);

      stateService.loadedTimelineId.set(undefined);
      fixture.detectChanges();
      tick();
      expect(stateService.isLoadingTimeline()).toBeFalse();

      stateService.loadedTimelineId.set(42);
      fixture.detectChanges();
      tick();
      expect(stateService.isLoadingTimeline()).toBeTrue();

      pending.next({
        timeline_id: 42,
        workspace_id: 1,
        title: 'T',
        video_clips: [],
        audio_clips: [],
      } as TimelineDTO);
      expect(stateService.isLoadingTimeline()).toBeFalse();
    }));

    it('keeps isLoadingTimeline true until the LATEST fetch settles', fakeAsync(() => {
      const first = new Subject<TimelineDTO>();
      const second = new Subject<TimelineDTO>();
      spyOn(workbenchService, 'getTimeline').and.returnValues(first, second);
      const dto = (id: number) =>
        ({
          timeline_id: id,
          workspace_id: 1,
          title: 'T',
          video_clips: [],
          audio_clips: [],
        }) as TimelineDTO;

      stateService.loadedTimelineId.set(undefined);
      fixture.detectChanges();
      tick();

      stateService.loadedTimelineId.set(1);
      fixture.detectChanges();
      tick();
      stateService.loadedTimelineId.set(2);
      fixture.detectChanges();
      tick();
      expect(stateService.isLoadingTimeline()).toBeTrue();

      // The superseded response must not unlock the chat.
      first.next(dto(1));
      expect(stateService.isLoadingTimeline()).toBeTrue();

      second.next(dto(2));
      expect(stateService.isLoadingTimeline()).toBeFalse();
    }));

    it('never applies a superseded timeline response', fakeAsync(() => {
      const first = new Subject<TimelineDTO>();
      const second = new Subject<TimelineDTO>();
      spyOn(workbenchService, 'getTimeline').and.returnValues(first, second);
      const apply = spyOn(component, 'processGeneratedData');
      spyOn(console, 'error');
      const dto = (id: number) =>
        ({
          timeline_id: id,
          workspace_id: 1,
          title: 'T',
          video_clips: [],
          audio_clips: [],
        }) as TimelineDTO;

      stateService.loadedTimelineId.set(1);
      fixture.detectChanges();
      tick();
      stateService.loadedTimelineId.set(2);
      fixture.detectChanges();
      tick();

      first.error(new Error('stale'));
      expect(component.lastSavedText()).not.toBe('Failed to load timeline');

      second.next(dto(2));
      expect(apply).toHaveBeenCalledOnceWith(dto(2));
    }));

    it('drops the in-flight timeline once a project entry reset the editor', fakeAsync(() => {
      const pending = new Subject<TimelineDTO>();
      spyOn(workbenchService, 'getTimeline').and.returnValue(pending);
      const apply = spyOn(component, 'processGeneratedData');

      stateService.loadedTimelineId.set(1);
      fixture.detectChanges();
      tick();
      // `resetForProjectSwitch()` while the previous project's fetch runs.
      stateService.loadedTimelineId.set(undefined);
      fixture.detectChanges();
      tick();

      pending.next({
        timeline_id: 1,
        session_id: 'left-project-chat',
        workspace_id: 1,
        title: 'T',
        video_clips: [],
        audio_clips: [],
      } as TimelineDTO);

      expect(apply).not.toHaveBeenCalled();
      expect(component.activeToolButton()).toBeNull();
      expect(component.lastSavedText()).toBe('');
    }));

    it('clears isLoadingTimeline on fetch error and when the timeline is unset', fakeAsync(() => {
      const failing = new Subject<TimelineDTO>();
      const hanging = new Subject<TimelineDTO>();
      spyOn(workbenchService, 'getTimeline').and.returnValues(failing, hanging);
      spyOn(console, 'error');

      stateService.loadedTimelineId.set(undefined);
      fixture.detectChanges();
      tick();

      stateService.loadedTimelineId.set(1);
      fixture.detectChanges();
      tick();
      failing.error(new Error('boom'));
      expect(stateService.isLoadingTimeline()).toBeFalse();
      expect(component.lastSavedText()).toBe('Failed to load timeline');

      stateService.loadedTimelineId.set(2);
      fixture.detectChanges();
      tick();
      expect(stateService.isLoadingTimeline()).toBeTrue();

      stateService.loadedTimelineId.set(undefined);
      fixture.detectChanges();
      tick();
      expect(stateService.isLoadingTimeline()).toBeFalse();
    }));
  });

  it('should pause timeline and stop loop when activeToolButton is set to agent', () => {
    const stateService = TestBed.inject(TimelineStateService);
    const playbackService = TestBed.inject(PlayheadSyncService);
    spyOn(playbackService, 'stopLoop').and.callThrough();

    stateService.isPlaying.set(true);
    component.activeToolButton.set(null);
    fixture.detectChanges();

    component.activeToolButton.set('agent');
    fixture.detectChanges();

    expect(stateService.isPlaying()).toBeFalse();
    expect(playbackService.stopLoop).toHaveBeenCalled();
  });

  describe('Projects', () => {
    const clip = {
      id: 'c1',
      assetId: 'a1',
      startTime: 0,
      duration: 5,
      offset: 0,
      trackIndex: 0,
    } as TimelineClip;
    const saved = {
      timeline_id: 99,
      workspace_id: 1,
      title: 'Timeline',
      video_clips: [],
    } as unknown as TimelineDTO;

    const beforeLeave = (): (() => Observable<unknown>) =>
      projectState.registerBeforeLeave.calls.mostRecent().args[0];

    it('initializes the project state and registers the autosave flush', () => {
      expect(projectState.init).toHaveBeenCalledTimes(1);
      expect(projectState.registerBeforeLeave).toHaveBeenCalledWith(
        jasmine.any(Function),
      );
    });

    it('flushes a pending autosave before a project is left', () => {
      const save = spyOn(component, 'saveTimeline').and.returnValue(of(saved));

      beforeLeave()().subscribe();
      expect(save).not.toHaveBeenCalled();

      component['hasPendingSave'] = true;
      const emitted: unknown[] = [];
      beforeLeave()().subscribe(value => emitted.push(value));
      expect(save).toHaveBeenCalledTimes(1);
      expect(emitted).toEqual([null]);
    });

    it('never blocks a project switch on a failed flush', () => {
      const failed = new Subject<TimelineDTO | null>();
      spyOn(component, 'saveTimeline').and.returnValue(failed);
      component['hasPendingSave'] = true;
      const emitted: unknown[] = [];

      beforeLeave()().subscribe(value => emitted.push(value));
      failed.error(new Error('Network down'));

      expect(emitted).toEqual([null]);
    });

    it('never flushes edits queued in another project', () => {
      // E.g. a deleted project, or one a deep link left without a flush:
      // the editor now shows another project's timeline.
      const save = spyOn(component, 'saveTimeline').and.returnValue(of(saved));
      component['hasPendingSave'] = true;
      component['pendingSaveProjectId'] = 7;
      projectState.activeProjectId.set(8);
      const emitted: unknown[] = [];

      beforeLeave()().subscribe(value => emitted.push(value));

      expect(save).not.toHaveBeenCalled();
      expect(emitted).toEqual([null]);
    });

    it('sends the active project with a save', () => {
      const create = spyOn(
        TestBed.inject(WorkbenchService),
        'createTimeline',
      ).and.returnValue(new Subject<TimelineDTO>());
      projectState.activeProjectId.set(7);
      TestBed.inject(TimelineStateService).timelineClips.set([clip]);

      component.saveTimeline();

      expect(create.calls.mostRecent().args[0].project_id).toBe(7);
    });

    it('sends the workspace of the active project, not of the switcher', () => {
      // A workspace switch flushes the pending autosave after the switcher
      // moved on: the backend answers 400 to a project of another workspace.
      const create = spyOn(
        TestBed.inject(WorkbenchService),
        'createTimeline',
      ).and.returnValue(new Subject<TimelineDTO>());
      TestBed.inject(WorkspaceStateService).setActiveWorkspaceId(20);
      projectState.activeProjectId.set(7);
      projectState.activeProjectWorkspaceId.set(10);
      TestBed.inject(TimelineStateService).timelineClips.set([clip]);

      component.saveTimeline();

      expect(create.calls.mostRecent().args[0]).toEqual(
        jasmine.objectContaining({project_id: 7, workspace_id: 10}),
      );
    });

    it('falls back to the switcher workspace while no project or personal workspace is active', () => {
      const create = spyOn(
        TestBed.inject(WorkbenchService),
        'createTimeline',
      ).and.returnValue(new Subject<TimelineDTO>());
      const ws = TestBed.inject(WorkspaceStateService) as any;
      ws.personalWorkspaceId.and.returnValue(null);
      ws.setActiveWorkspaceId(20);
      TestBed.inject(TimelineStateService).timelineClips.set([clip]);

      component.saveTimeline();

      expect(create.calls.mostRecent().args[0].workspace_id).toBe(20);
    });

    it('ignores a save that lands after a project switch', () => {
      const response = new Subject<TimelineDTO>();
      spyOn(TestBed.inject(WorkbenchService), 'createTimeline').and.returnValue(
        response,
      );
      const navigate = spyOn(
        TestBed.inject(Router),
        'navigate',
      ).and.returnValue(Promise.resolve(true));
      const state = TestBed.inject(TimelineStateService);
      projectState.activeProjectId.set(7);
      state.timelineClips.set([clip]);

      component.saveTimeline();
      projectState.activeProjectId.set(8);
      response.next(saved);

      expect(state.loadedTimelineId()).toBeUndefined();
      expect(navigate).not.toHaveBeenCalled();
    });

    it('loads the saved timeline when the project did not change', () => {
      const response = new Subject<TimelineDTO>();
      spyOn(TestBed.inject(WorkbenchService), 'createTimeline').and.returnValue(
        response,
      );
      spyOn(TestBed.inject(WorkbenchService), 'getTimeline').and.returnValue(
        new Subject<TimelineDTO>(),
      );
      const navigate = spyOn(
        TestBed.inject(Router),
        'navigate',
      ).and.returnValue(Promise.resolve(true));
      const state = TestBed.inject(TimelineStateService);
      projectState.activeProjectId.set(7);
      state.timelineClips.set([clip]);

      component.saveTimeline();
      response.next(saved);

      expect(state.loadedTimelineId()).toBe(99);
      expect(navigate).toHaveBeenCalledWith(
        [],
        jasmine.objectContaining({
          queryParams: {timelineId: 99, sessionId: null, storyboardId: null},
        }),
      );
    });

    it('skips a stale debounced autosave once the save was flushed', fakeAsync(() => {
      const save = spyOn(component, 'saveTimeline').and.callFake(() => {
        component['hasPendingSave'] = false;
        return of(null);
      });

      component.triggerAutoSave();
      component.saveTimeline(); // The flush before a project switch.
      tick(10000);
      expect(save).toHaveBeenCalledTimes(1);

      component.triggerAutoSave();
      tick(10000);
      expect(save).toHaveBeenCalledTimes(2);
    }));

    describe('while a save is in flight', () => {
      let getTimeline: jasmine.Spy;
      let update: jasmine.Spy;
      let saveResponse: Subject<TimelineDTO>;
      let state: TimelineStateService;

      beforeEach(() => {
        const service = TestBed.inject(WorkbenchService);
        saveResponse = new Subject<TimelineDTO>(); // Open until a test answers.
        update = spyOn(service, 'updateTimeline').and.returnValue(saveResponse);
        getTimeline = spyOn(service, 'getTimeline').and.returnValue(
          new Subject<TimelineDTO>(),
        );
        state = TestBed.inject(TimelineStateService);
        state.loadedTimelineId.set(41);
        TestBed.flushEffects();
        state.timelineClips.set([clip]);
        component.saveTimeline();
        getTimeline.calls.reset();
      });

      it('still loads another timeline (a project switch)', () => {
        state.loadedTimelineId.set(42);
        TestBed.flushEffects();

        expect(getTimeline).toHaveBeenCalledOnceWith(42);
      });

      it('does not reload the timeline being saved', () => {
        // Same timeline, as the storyboard refresh reports it (a number
        // where the URL gave a string): reloading would drop newer edits.
        state.loadedTimelineId.set('41');
        TestBed.flushEffects();

        expect(getTimeline).not.toHaveBeenCalled();
      });

      it('keeps the editor through a chat reload of the timeline being saved', () => {
        // The chat reloads a storyboard by unsetting its timeline right
        // before setting it again, and the effect runs for both values.
        // Clearing the editor on the first would leave it empty (the second
        // is skipped: the timeline being saved), and the next autosave would
        // write that empty editor over timeline 41.
        const agentChat = TestBed.inject(AgentChatService) as unknown as {
          currentStoryboard: WritableSignal<any>;
        };
        state.loadedTimelineId.set(undefined);
        agentChat.currentStoryboard.set({id: 7, timeline_id: 41});
        TestBed.flushEffects();

        expect(getTimeline).not.toHaveBeenCalled();
        expect(state.timelineClips()).toEqual([clip]);

        saveResponse.next({...saved, timeline_id: 41, session_id: 's1'});
        TestBed.flushEffects();
        expect(state.timelineClips()).toEqual([clip]);

        component.saveTimeline(); // The next autosave.
        const [timelineId, body] = update.calls.mostRecent().args;
        expect(timelineId).toBe(41);
        expect((body as TimelineDTO).video_clips.length).toBe(1);
      });

      it('clears the editor once the save lands if its timeline was left', () => {
        // E.g. a project without a timeline was entered during the save.
        projectState.activeProjectId.set(8);
        state.selectedClipId.set('c1');
        state.loadedTimelineId.set(undefined);
        TestBed.flushEffects();
        // Kept while the save runs: it may still be a chat reload.
        expect(state.timelineClips()).toEqual([clip]);

        saveResponse.next(saved);

        expect(state.loadedTimelineId()).toBeUndefined();
        expect(state.timelineClips()).toEqual([]);
        expect(state.selectedClipId()).toBeNull();
        expect(component.lastSavedText()).toBe('');
      });

      it('also clears it when that save fails', () => {
        spyOn(console, 'error');
        projectState.activeProjectId.set(8);
        state.loadedTimelineId.set(undefined);
        TestBed.flushEffects();

        saveResponse.error(new Error('Network down'));

        expect(state.timelineClips()).toEqual([]);
      });

      it('never clears a timeline set after the leave', () => {
        projectState.activeProjectId.set(8);
        state.loadedTimelineId.set(undefined);
        TestBed.flushEffects();
        state.loadedTimelineId.set(42);
        TestBed.flushEffects();
        state.timelineClips.set([clip]); // As if timeline 42 had loaded.

        saveResponse.next({...saved, timeline_id: 41, session_id: 's1'});
        TestBed.flushEffects();

        expect(getTimeline).toHaveBeenCalledOnceWith(42);
        expect(state.timelineClips()).toEqual([clip]);
      });

      it('drops a fetch still in flight once the timeline is unset', () => {
        const pending = new Subject<TimelineDTO>();
        getTimeline.and.returnValue(pending);
        const apply = spyOn(component, 'processGeneratedData');
        state.loadedTimelineId.set(42);
        TestBed.flushEffects();
        state.loadedTimelineId.set(undefined);
        TestBed.flushEffects();
        expect(state.isLoadingTimeline()).toBeFalse();

        pending.next({...saved, timeline_id: 42});

        expect(apply).not.toHaveBeenCalled();
      });
    });

    it('drops an autosave queued in a project that was left', fakeAsync(() => {
      spyOn(console, 'warn');
      const save = spyOn(component, 'saveTimeline').and.returnValue(of(null));
      projectState.activeProjectId.set(7);
      component.triggerAutoSave();

      projectState.activeProjectId.set(8); // A deep link: no flush.
      tick(10000);

      expect(save).not.toHaveBeenCalled();
      expect(console.warn).toHaveBeenCalledWith(
        'Dropped the autosave of a project that was left',
      );
    }));

    it('still autosaves the edits of the active project', fakeAsync(() => {
      const save = spyOn(component, 'saveTimeline').and.returnValue(of(null));
      projectState.activeProjectId.set(7);
      component.triggerAutoSave();

      tick(10000);

      expect(save).toHaveBeenCalledTimes(1);
    }));
  });

  describe('Entering the Workbench', () => {
    it('starts every visit from a clean slate, before its effects first run', () => {
      // The root services still hold the previous visit's state.
      const agentChat = TestBed.inject(AgentChatService) as unknown as {
        currentStoryboard: WritableSignal<any>;
        resetConversation: jasmine.Spy;
      };
      const state = TestBed.inject(TimelineStateService);
      const getTimeline = spyOn(
        TestBed.inject(WorkbenchService),
        'getTimeline',
      ).and.returnValue(new Subject<TimelineDTO>());
      agentChat.resetConversation.and.callFake(() =>
        agentChat.currentStoryboard.set(null),
      );
      agentChat.resetConversation.calls.reset();
      agentChat.currentStoryboard.set({id: 7, timeline_id: 42});
      state.loadedTimelineId.set(42);
      state.timelineClips.set([{id: 'stale'} as TimelineClip]);

      TestBed.createComponent(WorkbenchComponent);
      // Like the router: the effects run in a microtask, i.e. before the
      // first change detection (`ngOnInit`).
      TestBed.flushEffects();

      expect(agentChat.resetConversation).toHaveBeenCalledTimes(1);
      expect(state.loadedTimelineId()).toBeUndefined();
      expect(state.timelineClips()).toEqual([]);
      expect(getTimeline).not.toHaveBeenCalled();
    });

    it('opens the agent panel for a URL session without pre-selecting it', () => {
      mockQueryParams.next({projectId: '1', sessionId: 's1'});

      expect(component.activeToolButton()).toBe('agent');
      // A chat panel created after this point takes `selectedSessionId` as
      // "already loaded": pre-selecting it left the chat empty on entry.
      expect(TestBed.inject(AgentChatService).selectedSessionId()).toBeNull();
    });
  });

  it('should align saveTimeline workspace_id with activeProjectWorkspaceId in a shared workspace', () => {
    const workspaceStateService = TestBed.inject(WorkspaceStateService) as any;
    const workbenchService = TestBed.inject(WorkbenchService);
    const stateService = TestBed.inject(TimelineStateService);
    projectState.activeProjectId.set(77);
    projectState.activeProjectWorkspaceId.set(22);
    workspaceStateService.personalWorkspaceId.and.returnValue(11);
    workspaceStateService.getActiveWorkspaceId.and.returnValue(22);
    stateService.loadedTimelineId.set(undefined);
    stateService.timelineClips.set([
      {
        id: 'c1',
        assetId: 'a1',
        startTime: 0,
        duration: 5,
        offset: 0,
        trackIndex: 0,
        color: 'blue',
        mediaItemId: 101,
      },
    ]);
    const createSpy = spyOn(workbenchService, 'createTimeline').and.returnValue(
      of({timeline_id: 99, workspace_id: 22, project_id: 77} as any),
    );

    component.saveTimeline();

    expect(createSpy).toHaveBeenCalled();
    const sent = createSpy.calls.mostRecent().args[0];
    expect(sent.project_id).toBe(77);
    expect(sent.workspace_id).toBe(22);
  });

  it('should route new manual timeline saves without an active project to personal workspace while shared is active', () => {
    const workspaceStateService = TestBed.inject(WorkspaceStateService) as any;
    const workbenchService = TestBed.inject(WorkbenchService);
    const stateService = TestBed.inject(TimelineStateService);
    projectState.activeProjectId.set(null);
    projectState.activeProjectWorkspaceId.set(null);
    workspaceStateService.personalWorkspaceId.and.returnValue(11);
    workspaceStateService.getActiveWorkspaceId.and.returnValue(22);
    stateService.loadedTimelineId.set(undefined);
    stateService.timelineClips.set([
      {
        id: 'c1',
        assetId: 'a1',
        startTime: 0,
        duration: 5,
        offset: 0,
        trackIndex: 0,
        color: 'blue',
        mediaItemId: 101,
      },
    ]);
    const createSpy = spyOn(workbenchService, 'createTimeline').and.returnValue(
      of({timeline_id: 99, workspace_id: 11} as any),
    );

    component.saveTimeline();

    expect(createSpy).toHaveBeenCalled();
    expect(createSpy.calls.mostRecent().args[0].workspace_id).toBe(11);
  });

  it('should preserve loaded shared timeline workspace_id across saves and omit context_workspace_id on render', () => {
    const workspaceStateService = TestBed.inject(WorkspaceStateService) as any;
    const workbenchService = TestBed.inject(WorkbenchService);
    const stateService = TestBed.inject(TimelineStateService);
    workspaceStateService.personalWorkspaceId.and.returnValue(11);
    workspaceStateService.getActiveWorkspaceId.and.returnValue(22);
    component.processGeneratedData({
      timeline_id: 55,
      workspace_id: 22,
      title: 'Shared Timeline',
      video_clips: [],
      audio_clips: [],
    });
    stateService.loadedTimelineId.set(55);
    const updateSpy = spyOn(workbenchService, 'updateTimeline').and.returnValue(
      of({timeline_id: 55, workspace_id: 22} as any),
    );
    const renderSpy = spyOn(workbenchService, 'renderVideo').and.returnValue(
      of({id: 300, status: 'completed', presignedUrls: []} as any),
    );

    component.saveTimeline();
    expect(updateSpy.calls.mostRecent().args[1].workspace_id).toBe(22);

    component.downloadVideo();
    expect(renderSpy).toHaveBeenCalledOnceWith({timeline_id: 55});
  });

  it('should fail closed when no workspace is available on saveTimeline', () => {
    const workspaceStateService = TestBed.inject(WorkspaceStateService) as any;
    const workbenchService = TestBed.inject(WorkbenchService);
    const stateService = TestBed.inject(TimelineStateService);
    projectState.activeProjectWorkspaceId.set(null);
    stateService.timelineClips.set([
      {
        id: 'c1',
        assetId: 'a1',
        startTime: 0,
        duration: 5,
        offset: 0,
        trackIndex: 0,
        color: 'blue',
        mediaItemId: 101,
      },
    ]);
    workspaceStateService.personalWorkspaceId.and.returnValue(null);
    workspaceStateService.getActiveWorkspaceId.and.returnValue(null);
    const createSpy = spyOn(workbenchService, 'createTimeline');

    component.saveTimeline();

    expect(component.lastSavedText()).toBe('Workspace required');
    expect(createSpy).not.toHaveBeenCalled();
  });

  it('reuses audio track DOM rows when timelineClips updates so sound-sensing-icon is not torn down mid-XHR', () => {
    const stateService = TestBed.inject(TimelineStateService);
    fixture.detectChanges();

    const host = fixture.nativeElement as HTMLElement;
    const iconBefore = host.querySelector(
      'mat-icon[svgIcon="sound-sensing-icon"], mat-icon[ng-reflect-svg-icon="sound-sensing-icon"]',
    );
    const laneBefore = host.querySelector('.h-14.mt-2.relative.w-full');
    expect(iconBefore).not.toBeNull();
    expect(laneBefore).not.toBeNull();

    // Updating video clips triggers audioTracks() computed recomputation returning a fresh [[]] reference.
    stateService.timelineClips.set([
      {
        id: 'v1',
        assetId: 'a1',
        startTime: 0,
        duration: 5,
        offset: 0,
        trackIndex: 0,
        color: 'blue',
        mediaItemId: 101,
      },
    ]);
    fixture.detectChanges();

    const iconAfter = host.querySelector(
      'mat-icon[svgIcon="sound-sensing-icon"], mat-icon[ng-reflect-svg-icon="sound-sensing-icon"]',
    );
    const laneAfter = host.querySelector('.h-14.mt-2.relative.w-full');
    expect(iconAfter).toBe(iconBefore);
    expect(laneAfter).toBe(laneBefore);
  });

  // A private workspace's viewer (`ProjectStateService.readOnly`): the
  // timeline plays and exports, but nothing in it changes or is saved.
  describe('in a read-only workspace', () => {
    let stateService: TimelineStateService;
    const asset: MediaAsset = {
      id: 'a1',
      name: 'Test',
      type: 'video',
      url: 'test.mp4',
      safeUrl: '',
      duration: 10,
    };
    const videoClip: TimelineClip = {
      id: 'clip1',
      assetId: 'a1',
      startTime: 0,
      duration: 10,
      offset: 0,
      trackIndex: 0,
      color: 'red',
    };
    const audioClip: TimelineClip = {
      ...videoClip,
      id: 'clip2',
      trackIndex: 1,
      volume: 1,
    };

    beforeEach(() => {
      stateService = TestBed.inject(TimelineStateService);
      projectState.readOnly.set(true);
      stateService.assets.set([asset]);
      stateService.timelineClips.set([videoClip, audioClip]);
      stateService.selectedClipId.set('clip1');
      stateService.currentTime.set(5);
    });

    it('makes no edit and saves nothing', () => {
      const save = spyOn(component, 'saveTimeline').and.callThrough();
      const dialogOpen = spyOn(TestBed.inject(MatDialog), 'open');
      const press = () => new MouseEvent('mousedown');

      component.openMediaSelector();
      component.addToTimeline(asset);
      component.deleteAsset(asset, new MouseEvent('click'));
      component.splitSelectedClip();
      component.deleteSelectedClip();
      component.startDrag(press(), videoClip);
      component.startTrim(press(), videoClip, 'end');
      component.onAudioClipAdjust('clip2', {volume: 0.2});
      component.onTransitionChange({
        role: 'in',
        type: TransitionType.FADE,
        duration_seconds: 1,
      });
      component.triggerAutoSave();

      expect(stateService.timelineClips()).toEqual([videoClip, audioClip]);
      expect(stateService.assets()).toEqual([asset]);
      expect(stateService.transitionIn()).toBeNull();
      expect(component.canSplit()).toBeFalse();
      expect(component['hasPendingSave']).toBeFalse();
      // Neither gesture starts: a later mouse move would apply it.
      expect(component.dragState).toBeNull();
      expect(component.trimState).toBeNull();
      expect(save).not.toHaveBeenCalled();
      expect(dialogOpen).not.toHaveBeenCalled();
    });

    it('shows "View only" and no editing control', () => {
      component.activeToolButton.set('gallery');
      component.lastSavedText.set('Saved');
      fixture.detectChanges();
      const el: HTMLElement = fixture.nativeElement;

      expect(
        el.querySelector('[data-testid="workbench-view-only"]'),
      ).not.toBeNull();
      // Nothing is saved, but load and render statuses still show.
      expect(component.saveStatus()).toBe('');
      component.lastSavedText.set('Rendering video...');
      expect(component.saveStatus()).toBe('Rendering video...');
      expect(el.textContent).not.toContain('Add from Cloud');
      expect(el.querySelector('[title="Delete Asset"]')).toBeNull();
      expect(el.querySelector('.cursor-ew-resize')).toBeNull();
    });

    it('exports the saved timeline without saving it first', () => {
      const workbenchService = TestBed.inject(WorkbenchService);
      const render = spyOn(workbenchService, 'renderVideo').and.returnValue(
        NEVER,
      );
      const save = spyOn(component, 'saveTimeline');
      stateService.loadedTimelineId.set(42);
      component['hasPendingSave'] = true;

      component.downloadVideo();

      expect(save).not.toHaveBeenCalled();
      expect(render).toHaveBeenCalledOnceWith({timeline_id: 42});
    });
  });
});
