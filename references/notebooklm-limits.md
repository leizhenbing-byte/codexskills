# NotebookLM Source Limits Snapshot

Last checked: 2026-06-26.

Primary official references:

- Add or discover sources: https://support.google.com/notebooklm/answer/16215270
- FAQ and limits: https://support.google.com/notebooklm/answer/16269187

Current desktop source types listed by Google:

- Audio files, including MP3 and WAV among others.
- Copy and pasted text.
- Google Drive files: Google Docs, Google Slides, and Google Sheets.
- Google Slides: up to 100 slides.
- Google Sheets: currently limited to 100k tokens.
- Images: avif, bmp, gif, heic, heif, ico, jp2, jpe, jpeg, jpg, png, tif, tiff, webp. Some image types may work less well.
- Local files: Microsoft Word docx, txt, md, pdf, csv, pptx, and ePub.
- Web URLs.
- Public YouTube URLs with captions.
- Gemini Chats.

Current limits:

- Each source can contain up to 500,000 words.
- Local uploaded files can be up to 200MB.
- Free users can include up to 50 sources in a notebook.
- FAQ currently says free users get 100 notebooks, up to 50 sources each, 500,000 words each, 50 chat queries per day, and 3 audio generations per day.

Common import failures:

- Source exceeds 500,000 words.
- Local file exceeds 200MB.
- PDF is copy-protected.
- YouTube URL is invalid, private/deleted, unsafe, has no captions, has unsupported language, or was uploaded too recently.
- Audio has no speech or poor audio quality.
- Work or school accounts may need NotebookLM enabled by the Workspace administrator.

Operational notes:

- Use NotebookLM on desktop for this skill.
- Drive imports can sync with the original Drive file; local uploads are copied into NotebookLM as sources.
- NotebookLM may not preserve original formatting exactly.
- Because limits can change without warning, refresh the official references when handling a large import, a paid plan, an enterprise account, or an import failure.
