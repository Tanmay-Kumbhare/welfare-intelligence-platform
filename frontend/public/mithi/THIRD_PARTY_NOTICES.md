## Mithi v1 Edge

The browser speech worker and model are from [Oomni/mithi-v1-edge](https://huggingface.co/Oomni/mithi-v1-edge), licensed under Apache License 2.0. See `LICENSE`.

The demo runtime assets in this directory are from the [Mithi v1 Edge demo](https://huggingface.co/spaces/Oomni/mithi-v1-edge-demo). They include:

- eSpeak NG, licensed under GPL-3.0; see `vendor/espeak/COPYING` and its [corresponding source](https://github.com/echogarden-project/espeak-ng-emscripten).
- ONNX Runtime Web, licensed under MIT; see the [upstream project](https://github.com/microsoft/onnxruntime).
- Pyodide, loaded from its CDN at runtime and licensed under MPL-2.0; see the [upstream project](https://github.com/pyodide/pyodide).

The ONNX model weights are downloaded from Hugging Face on first use and cached by the browser. Speech synthesis runs on the user's device; chat text is sent to the model host only as part of fetching the model assets, not as a synthesis request.
