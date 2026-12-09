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

function stubMediaAssetsMiddleware() {
  return function (req, res, next) {
    const pathname = (req.url || '').split('?')[0];
    if (/^\/(?:base\/)?assets\/videos\//.test(pathname)) {
      res.statusCode = 204;
      res.end();
      return;
    }
    next();
  };
}

module.exports = function (config) {
  config.set({
    basePath: '',
    frameworks: ['jasmine', '@angular-devkit/build-angular'],
    plugins: [
      require('karma-jasmine'),
      require('karma-chrome-launcher'),
      require('karma-jasmine-html-reporter'),
      require('karma-coverage'),
      require('@angular-devkit/build-angular/plugins/karma'),
      {'middleware:stub-media-assets': ['factory', stubMediaAssetsMiddleware]},
    ],
    // Short-circuit decorative hero MP4 assets in Karma so headless tests do
    // not spin up concurrent software video decoders across component specs.
    beforeMiddleware: ['stub-media-assets'],
    client: {
      jasmine: {
        // you can add configuration options for Jasmine here
      },
      clearContext: false, // leave Jasmine Spec Runner output visible in browser
    },
    jasmineHtmlReporter: {
      suppressAll: true, // removes the duplicated traces
    },
    coverageReporter: {
      dir: require('path').join(__dirname, './coverage/creative-studio'),
      subdir: '.',
      reporters: [{type: 'html'}, {type: 'text-summary'}],
    },
    reporters: ['progress', 'kjhtml'],
    port: 9876,
    colors: true,
    logLevel: config.LOG_INFO,
    autoWatch: true,
    browsers: ['ChromeHeadlessCI'],
    customLaunchers: {
      ChromeHeadlessCI: {
        base: 'ChromeHeadless',
        // Fixed desktop viewport so specs that measure rendered layout
        // (e.g. header menu geometry behind `@media (min-width: 768px)`)
        // behave the same everywhere. Headless Chrome defaults to 800x600.
        flags: [
          '--no-sandbox',
          '--disable-gpu',
          '--disable-dev-shm-usage',
          '--disable-extensions',
          '--mute-audio',
          '--remote-debugging-port=0',
          '--window-size=1366,900',
        ],
      },
    },
    singleRun: false,
    restartOnFileChange: true,
    // Tolerate transient Linux CI GC pauses and Chrome Headless disconnects
    pingTimeout: 30000,
    browserSocketTimeout: 30000,
    browserDisconnectTimeout: 10000,
    browserDisconnectTolerance: 2,
    browserNoActivityTimeout: 40000,
    captureTimeout: 60000,
  });
};
