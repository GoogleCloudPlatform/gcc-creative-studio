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

import {
  DEFAULT_IMAGE_MODEL_ID,
  MODEL_CONFIGS,
} from '../../../../common/config/model-config';
import {NodeTypes} from '../../../workflow.models';
import {StepConfig} from '../generic-step/step.model';
import {LOOP_ENDING_OUTPUT} from './loop-step.config';
import {
  OUTPUT_FOLDER_INPUT,
  OUTPUT_FOLDER_INPUT_NAME,
} from './output-folder-setting';

export const IMAGE_MODE_OPTIONS = [
  {value: 'generate_image', label: 'Text to Image'},
  {value: 'edit_image', label: 'Edit Image / Inpainting'},
  {value: 'upscale_image', label: 'Image Upscaler'},
  {value: 'virtual_try_on', label: 'Virtual Try-On'},
];

export const IMAGE_MODE_ALLOWED_INPUTS: Record<string, string[]> = {
  generate_image: ['prompt', OUTPUT_FOLDER_INPUT_NAME],
  edit_image: ['prompt', 'input_images', OUTPUT_FOLDER_INPUT_NAME],
  upscale_image: ['input_image', OUTPUT_FOLDER_INPUT_NAME],
  virtual_try_on: [
    'model_image',
    'top_image',
    'bottom_image',
    'dress_image',
    'shoes_image',
    OUTPUT_FOLDER_INPUT_NAME,
  ],
};

const model_options = MODEL_CONFIGS.filter(model => model.type === 'IMAGE').map(
  model => ({
    value: model.value,
    label: model.viewValue,
  }),
);

const kv = (spec: string): Array<{value: string | null; label: string}> =>
  spec.split(',').map(p => {
    const [v, l] = p.split(':');
    return {value: v === 'NULL' ? null : v, label: l || v};
  });
const selOpt = (
  name: string,
  label: string,
  spec: string,
  defaultValue: string | null,
  hidden = true,
) => ({
  name,
  label,
  type: 'select' as const,
  options: kv(spec),
  defaultValue,
  hidden,
});
const chkOpt = (name: string, label: string, hidden = true) => ({
  name,
  label,
  type: 'checkbox' as const,
  defaultValue: false,
  hidden,
});

export const IMAGE_STEP_CONFIG: StepConfig = {
  type: NodeTypes.IMAGE,
  title: 'Image',
  icon: 'image',
  inputs: [
    // --- Mode: Text to Image & Edit Image ---
    {
      name: 'prompt',
      label: 'Prompt',
      type: 'textarea',
      required: true,
    },
    // --- Mode: Edit Image ---
    {
      name: 'input_images',
      label: 'Input Image',
      type: 'image',
      required: false,
      hidden: true,
    },
    // --- Mode: Image Upscaler ---
    {
      name: 'input_image',
      label: 'Input Image',
      type: 'image',
      required: false,
      hidden: true,
    },
    // --- Mode: Virtual Try-On ---
    {
      name: 'model_image',
      label: 'Model Image',
      type: 'image',
      required: false,
      hidden: true,
    },
    {
      name: 'top_image',
      label: 'Top Image',
      type: 'image',
      required: false,
      hidden: true,
    },
    {
      name: 'bottom_image',
      label: 'Bottom Image',
      type: 'image',
      required: false,
      hidden: true,
    },
    {
      name: 'dress_image',
      label: 'Dress Image',
      type: 'image',
      required: false,
      hidden: true,
    },
    {
      name: 'shoes_image',
      label: 'Shoes Image',
      type: 'image',
      required: false,
      hidden: true,
    },
    OUTPUT_FOLDER_INPUT,
  ],
  settings: [
    {
      name: 'mode',
      label: 'Mode',
      type: 'select',
      options: IMAGE_MODE_OPTIONS,
      defaultValue: 'generate_image',
    },
    {
      name: 'model',
      label: 'Model',
      type: 'select',
      options: model_options,
      defaultValue: DEFAULT_IMAGE_MODEL_ID,
    },
    {
      name: 'aspect_ratio',
      label: 'Aspect Ratio',
      type: 'select',
      options: [],
      defaultValue: '1:1',
    },
    selOpt('resolution', 'Resolution', '1K,2K,4K,8K', '1K', false),
    selOpt(
      'background',
      'Background',
      'NULL:Default,AUTO:Auto,OPAQUE:Opaque,TRANSPARENT:Transparent (PNG)',
      null,
    ),
    selOpt(
      'output_format',
      'Output Format',
      'NULL:Default,AUTO:Auto,PNG,JPEG',
      null,
    ),
    selOpt(
      'thinking_level',
      'Thinking Level',
      'NULL:Default,MINIMAL:Minimal,LOW:Low,MEDIUM:Medium,HIGH:High',
      null,
    ),
    ...(
      [
        ['ultra_high_reference_detail', 'Ultra-High Reference Detail'],
        ['google_search', 'Google Search Grounding'],
        ['image_search', 'Image Search Grounding'],
        ['url_context', 'URL Context Grounding'],
      ] as const
    ).map(([n, l]) => chkOpt(n, l)),
    chkOpt('brand_guidelines', 'Use Brand Guidelines', false),
    selOpt(
      'upscale_resolution',
      'Target Resolution (Clean Upscale)',
      'NULL:Keep Legacy Relative Factor,2K:2K (Native Clean Upscale),4K:4K (Native Clean Upscale),8K:8K (Native Clean Upscale)',
      null,
    ),
    selOpt(
      'upscale_factor',
      'Upscale Factor',
      'x2:2x (Double Resolution),x3:3x (Triple Resolution),x4:4x (Quadruple Resolution)',
      'x2',
    ),
    {
      name: 'enhance_input_image',
      label: 'Enhance Input Image',
      type: 'checkbox',
      defaultValue: false,
      hidden: true,
    },
    {
      name: 'image_preservation_factor',
      label: 'Image Preservation Factor',
      type: 'slider',
      defaultValue: null,
      min: 0,
      max: 1,
      step: 0.05,
      hidden: true,
    },
  ],
  outputs: [
    {
      name: 'generated_image',
      label: 'generated_image',
      type: 'image',
    },
    LOOP_ENDING_OUTPUT,
  ],
};
