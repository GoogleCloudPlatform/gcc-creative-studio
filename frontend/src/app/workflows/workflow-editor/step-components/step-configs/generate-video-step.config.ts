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

import {MODEL_CONFIGS} from '../../../../common/config/model-config';
import {NodeTypes} from '../../../workflow.models';
import {StepConfig} from '../generic-step/step.model';
import {LOOP_ENDING_OUTPUT} from './loop-step.config';
import {OUTPUT_FOLDER_INPUT} from './output-folder-setting';

const model_options = MODEL_CONFIGS.filter(model => model.type === 'VIDEO').map(
  model => ({
    value: model.value,
    label: model.viewValue,
  }),
);

export const GENERATE_VIDEO_STEP_CONFIG: StepConfig = {
  type: NodeTypes.GENERATE_VIDEO,
  title: 'Video',
  icon: 'movie',
  inputs: [
    {
      name: 'prompt',
      label: 'Prompt',
      type: 'textarea',
      required: true,
    },
    {
      name: 'input_images',
      label: 'Input Images (Reference)',
      type: 'image',
      required: false,
    },
    {
      name: 'input_video',
      label: 'Video (Reference)',
      type: 'video',
      required: false,
      hidden: true,
    },
    {
      name: 'source_video',
      label: 'Source Video',
      type: 'video',
      required: false,
      hidden: true,
    },
    {
      name: 'start_frame',
      label: 'Start Frame',
      type: 'image',
      required: false,
      hidden: true,
    },
    {
      name: 'end_frame',
      label: 'End Frame',
      type: 'image',
      required: false,
      hidden: true,
    },
    OUTPUT_FOLDER_INPUT,
  ],
  settings: [
    {
      name: 'model',
      label: 'Model',
      type: 'select',
      options: model_options,
      defaultValue: 'veo-3.1-generate-001',
    },
    {
      name: 'input_mode',
      label: 'Generation Mode',
      type: 'select',
      options: [],
      defaultValue: 'Text to Video',
    },
    {
      name: 'aspect_ratio',
      label: 'Aspect Ratio',
      type: 'select',
      options: [],
      defaultValue: '16:9',
    },
    {
      name: 'resolution',
      label: 'Resolution',
      type: 'select',
      options: [],
      defaultValue: '1K',
    },
    {
      name: 'duration_seconds',
      label: 'Duration',
      type: 'select',
      options: [
        {value: 4, label: '4s'},
        {value: 6, label: '6s'},
        {value: 8, label: '8s'},
      ],
      defaultValue: 8,
    },
    {
      name: 'generate_audio',
      label: 'Generate audio',
      type: 'checkbox',
      defaultValue: false,
    },
    {
      name: 'brand_guidelines',
      label: 'Use Brand Guidelines',
      type: 'checkbox',
      defaultValue: false,
    },
  ],
  outputs: [
    {
      name: 'generated_video',
      label: 'generated_video',
      type: 'video',
    },
    LOOP_ENDING_OUTPUT,
  ],
};
