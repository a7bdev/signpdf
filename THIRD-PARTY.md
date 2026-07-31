# Third-party notices

signpdf bundles the following libraries in `vendor/` (offline-vendored so the
app works with no internet access). They remain under their own licenses:

| Library | Version | License | Files | Homepage |
|---|---|---|---|---|
| **pdf-lib** | 1.17.1 | MIT | `vendor/pdf-lib.min.js` | https://github.com/Hopding/pdf-lib |
| **PDF.js** (pdfjs-dist) | 3.11.174 | Apache-2.0 | `vendor/pdf.min.js`, `vendor/pdf.worker.min.js` | https://github.com/mozilla/pdf.js |

## pdf-lib — MIT License

Copyright (c) 2019 Andrew Dillon

Licensed under the MIT License. Full text:
https://github.com/Hopding/pdf-lib/blob/master/LICENSE.md

## PDF.js — Apache License 2.0

Copyright Mozilla Foundation and contributors.

Licensed under the Apache License, Version 2.0 (the "License"); you may not
use these files except in compliance with the License. You may obtain a copy
of the License at:

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
License for the specific language governing permissions and limitations
under the License.

## Runtime dependencies (not bundled)

The optional conversion service (`convert.py`) uses system-installed
**LibreOffice** (MPL-2.0) and **Flask** (BSD-3-Clause); neither is
distributed with this repository.
