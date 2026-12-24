# Runtime OCR models

The repository contains the runtime ONNX models and their dictionaries.
CMake copies `models/` next to the executable.
The detector loads `tooltip-yolox-nano-416.onnx`.
Its license and provenance are in [the detector notice][license].

- Each recognizer lives at `models/paddle/<family>/`.
- Family folders include `en`, `latin`, `fr`, `eslav` and `korean`.
- Japanese and Chinese use `ja`, `ch` or `ch-hant`.
- The body recognizer prefers the custom tooltip model and its dictionary.
- The fallback uses stock PaddleOCR at width 960 for English and 320 otherwise.
- The custom title model uses its own dictionary when both files are present.
- The title fallback looks for the narrow stock pair in that family directory.
- Stock pairs are only present for some families in the checkout.

```text
rec-tooltip-body-48x960.onnx
rec-tooltip-48x960.dict.txt
rec-tooltip-title-48x960.onnx
rec-tooltip-title-48x960.dict.txt
```

Use the model and dictionary from the same checkout.
The app can open when a model is missing. Check the logs for OCR errors.
With the Python `onnx` package installed, read a model's metadata locally.

```bash
python -c "import onnx; print(onnx.load('models/tooltip-yolox-nano-416.onnx').metadata_props)"
```

The [filename constants][files] map the recognizers to their dictionaries.

[license]: ../models/tooltip-yolox-nano.LICENSE.txt
[files]: ../include/gv/ocr/language.h
