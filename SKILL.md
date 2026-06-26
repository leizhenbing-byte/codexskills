---
name: notebooklm-importer
description: Prepare local folders for NotebookLM and import them as a new NotebookLM notebook/knowledge base. Use when Codex needs to create a NotebookLM topic from files on the computer, batch-upload local sources, convert unsupported files, split or compress oversized sources, handle NotebookLM source limits, or automate NotebookLM through a logged-in browser session.
---

# NotebookLM Importer

## Overview

Use this skill to turn a local folder of research materials into an upload-ready NotebookLM notebook. The bundled script prepares files, converts or splits sources that are too large, and emits a manifest plus upload order. Browser automation is then used to create the NotebookLM notebook and add the prepared sources.

NotebookLM does not provide a stable public upload API for general Codex use. Treat the web UI as the integration surface, using the user's logged-in Google session when available.

## Workflow

1. Identify the source folder and notebook title. If the user did not provide a title, derive one from the folder name.
2. Read `references/notebooklm-limits.md` before relying on source limits, and refresh the official NotebookLM help pages if limits are material to the task or an import fails.
3. Prepare sources:

```bash
python3 /Users/leizhenbing/.codex/skills/notebooklm-importer/scripts/prepare_notebooklm_sources.py \
  "/absolute/path/to/source-folder" \
  --notebook-title "Notebook title"
```

4. Inspect the generated `import_summary.md`, `notebooklm_upload_manifest.csv`, and `upload_order.txt`. Upload only files listed in `upload_order.txt`.
5. Open NotebookLM on desktop at `https://notebooklm.google.com/`. Prefer Chrome control when the task depends on the user's existing Google login; otherwise use the in-app browser. Never ask the user for a password.
6. Create a new notebook with the chosen title, add the prepared sources, and wait for import to finish.
7. Verify the visible notebook title, source count, and any failed sources. If a source fails because it is too large, copy-protected, unsupported, or low-quality media, rerun preparation with a lower `--max-mb`, lower `--max-words`, or manual conversion for that file.

## Preparation Script

The script creates a timestamped folder named `_notebooklm_ready/...` unless `--output-dir` is supplied. It supports:

- Direct copy for supported files under limits.
- Conversion of text-like unsupported files to Markdown.
- Extraction/splitting for large DOCX, PPTX, XLSX, ePub, text, CSV, and PDF files when text can be extracted.
- Image conversion/compression through macOS `sips` when needed.
- Audio/video compression to MP3 through `ffmpeg` when available.
- Upload order files and batch lists when the source count exceeds the configured notebook limit.

Useful options:

```bash
python3 /Users/leizhenbing/.codex/skills/notebooklm-importer/scripts/prepare_notebooklm_sources.py \
  "/path/to/folder" \
  --notebook-title "主题名称" \
  --max-sources 50 \
  --max-mb 190 \
  --max-words 450000
```

Use the default safety margins unless the user explicitly wants to target NotebookLM's hard limits. The safety margins reduce failed uploads caused by metadata, encoding expansion, or NotebookLM-side counting differences.

## Import Guidance

When controlling NotebookLM:

- Use the prepared output folder, not the original folder.
- Upload in the order listed in `upload_order.txt`.
- If the file picker cannot select many files at once, upload one batch list at a time from `batches/`.
- Keep the local manifest open while verifying failed imports.
- Do not upload files outside the user-requested folder unless the user explicitly expands the scope.
- Do not delete or overwrite the user's original materials.

## Verification

A NotebookLM import is complete only after visible UI verification:

- The notebook exists and has the requested title.
- The source panel shows the expected imported source count.
- No sources remain in a failed or processing state.
- Any skipped, converted, split, or compressed files are reported back to the user.

If imports fail, preserve the prepared folder and manifest so the next pass can target only the failed sources.
