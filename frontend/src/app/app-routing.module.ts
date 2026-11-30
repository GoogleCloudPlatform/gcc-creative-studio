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

import {NgModule} from '@angular/core';
import {RouterModule, Routes} from '@angular/router';
import {AdminAuthGuard} from './admin/admin-auth.guard';
import {AudioComponent} from './audio/audio.component';
import {BrandGuidelinesCatalogueComponent} from './brand-guidelines/brand-guidelines-catalogue.component';
import {AuthGuardService} from './common/services/auth.guard.service';
import {FunTemplatesComponent} from './fun-templates/fun-templates.component';
import {MediaDetailComponent} from './gallery/media-detail/media-detail.component';
import {MediaGalleryComponent} from './gallery/media-gallery/media-gallery.component';
import {HomeComponent} from './home/home.component';
import {LoginComponent} from './login/login.component';
import {VideoComponent} from './video/video.component';
import {VtoComponent} from './vto/vto.component';
import {ExecutionHistoryComponent} from './workflows/execution-history/execution-history.component';
import {WorkflowEditorComponent} from './workflows/workflow-editor/workflow-editor.component';
import {WorkflowListComponent} from './workflows/workflow-list/workflow-list.component';
import {WorkbenchComponent} from './workbench/workbench.component';
import {UpscaleComponent} from './upscale/upscale.component';

const routes: Routes = [
  {path: 'login', component: LoginComponent},
  {path: '', component: HomeComponent, canActivate: [AuthGuardService]},
  {
    path: 'fun-templates',
    component: FunTemplatesComponent,
    canActivate: [AuthGuardService],
  },
  {path: 'video', component: VideoComponent, canActivate: [AuthGuardService]},
  {path: 'vto', component: VtoComponent, canActivate: [AuthGuardService]},
  {path: 'audio', component: AudioComponent, canActivate: [AuthGuardService]},
  {
    path: 'workbench',
    component: WorkbenchComponent,
    canActivate: [AuthGuardService],
  },
  {
    path: 'projects',
    redirectTo: '/workbench',
    pathMatch: 'full',
  },
  // When a user goes to '/gallery', show the main feed.
  {
    path: 'gallery',
    component: MediaGalleryComponent,
    canActivate: [AuthGuardService],
  },
  // When a user navigates to a folder in the gallery.
  {
    path: 'folders/:folderId',
    component: MediaGalleryComponent,
    canActivate: [AuthGuardService],
  },
  // When a user goes to '/gallery/some-unique-id', show the detail page.
  // The ':id' is a placeholder for the media item's ID.
  {
    path: 'gallery/:id',
    component: MediaDetailComponent,
    canActivate: [AuthGuardService],
  },
  {
    path: 'asset-detail/:id',
    component: MediaDetailComponent,
    canActivate: [AuthGuardService],
  },
  // Optional: Redirect the base URL to the gallery
  {
    path: '',
    redirectTo: '/gallery',
    pathMatch: 'full',
  },
  {
    path: 'admin',
    loadChildren: () => import('./admin/admin.module').then(m => m.AdminModule),
    canActivate: [AdminAuthGuard],
  },
  {
    path: 'workflows',
    canActivate: [AuthGuardService],
    children: [
      {path: '', component: WorkflowListComponent, pathMatch: 'full'},
      {
        path: 'new',
        component: WorkflowEditorComponent,
        canActivate: [AuthGuardService],
      },
      // Match the parameter names used in your WorkflowEditorComponent
      {
        path: 'edit/:workflowId',
        component: WorkflowEditorComponent,
        canActivate: [AuthGuardService],
      },
      {path: ':id/executions', component: ExecutionHistoryComponent},
    ],
  },
  {
    path: 'imagen-upscale',
    component: UpscaleComponent,
    canActivate: [AuthGuardService],
  },
  {
    path: 'brand-guidelines',
    component: BrandGuidelinesCatalogueComponent,
    canActivate: [AuthGuardService],
  },
];

@NgModule({
  imports: [RouterModule.forRoot(routes)],
  exports: [RouterModule],
})
export class AppRoutingModule {}
