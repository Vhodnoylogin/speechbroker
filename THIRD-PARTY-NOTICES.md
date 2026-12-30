# Third-party notices

The original Speech Broker source is MIT licensed under `LICENSE`. The three
SKSE DLLs in the SE 1.7.104 / VR 1.4.15 preview statically link CommonLibSSE
NG 9.1.0. The combined binaries are distributed under GPL-3.0-or-later with
the upstream exceptions, included as `COPYING.txt` and `EXCEPTIONS.md`.
The native source archive on the same mod page contains the matching source,
build configuration and dependency sources. The older MIT-only attribution
for CommonLibSSE applies to the historical SDK, not to 9.1.0.

| Project | Used by | Licence |
|---|---|---|
| [CommonLibSSE NG](https://github.com/alandtse/CommonLibSSE-NG) | three SKSE plugins | GPL-3.0-or-later with upstream exceptions |
| [OpenVR](https://github.com/ValveSoftware/openvr) | CommonLibSSE NG | BSD-3-Clause |
| [DirectXMath](https://github.com/microsoft/DirectXMath), [DirectXTK](https://github.com/microsoft/DirectXTK) | CommonLibSSE NG | MIT |
| [fmt](https://github.com/fmtlib/fmt) | three SKSE plugins | MIT |
| [spdlog](https://github.com/gabime/spdlog) | three SKSE plugins | MIT |
| [nlohmann/json](https://github.com/nlohmann/json) | three SKSE plugins | MIT |
| [cpp-httplib](https://github.com/yhirose/cpp-httplib) | historical HTTP integration | MIT |
| [rapidcsv](https://github.com/d99kris/rapidcsv) | CommonLibSSE NG | BSD-3-Clause |
| [SKSE Menu Framework](https://github.com/QTR-Modding/SKSE-Menu-Framework-3-Example) header | bridge | MIT |
| [whisper.cpp and GGML](https://github.com/ggml-org/whisper.cpp/releases/tag/b5130) | Whisper RU child and CPU backend | MIT |
| [OpenAI Whisper](https://github.com/openai/whisper) in [GGML format](https://huggingface.co/ggerganov/whisper.cpp) | optional Small and Large v3 Turbo model files | MIT |

## MIT

    Copyright (c) 2018 Ryan-rsm-McKenzie (original CommonLibSSE)
    Copyright (c) 2023-2026 The ggml authors (whisper.cpp and GGML)
    Copyright (c) 2022 OpenAI (Whisper)
    Copyright (c) Microsoft Corporation (DirectXMath and DirectXTK)

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in
    all copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
    FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
    IN THE SOFTWARE.

Copyright holders: CharmedBaryon and contributors (CommonLibSSE-NG); Victor Zverovich
and contributors (fmt); Gabi Melman (spdlog); Niels Lohmann (nlohmann/json);
Yuji Hirose (cpp-httplib); Thiago Kaique (SKSE Menu Framework).

## BSD-3-Clause (rapidcsv)

    Copyright (c) 2017-2026 Kristofer Berggren
    All rights reserved.

    Redistribution and use in source and binary forms, with or without
    modification, are permitted provided that the following conditions are met:

    1. Redistributions of source code must retain the above copyright notice,
       this list of conditions and the following disclaimer.
    2. Redistributions in binary form must reproduce the above copyright notice,
       this list of conditions and the following disclaimer in the documentation
       and/or other materials provided with the distribution.
    3. Neither the name of the copyright holder nor the names of its contributors
       may be used to endorse or promote products derived from this software
       without specific prior written permission.

    THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
    AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
    IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
    ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
    LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
    CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
    SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
    INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
    CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
    ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
    POSSIBILITY OF SUCH DAMAGE.
