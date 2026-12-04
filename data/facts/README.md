# Fact sheets

Every file in this folder is loaded when the server starts (this README is skipped).

- **Official event fact sheet:** copy it here as-is (`.pdf`, `.md`, `.txt` or `.json`). PDFs are split into
  paragraph-sized entries with IDs such as `OFS-p2-3` (prefix taken from the file name's initials).
- **Markdown with IDs** (best): one `## ID · Title` heading per figure, then the text, a `Source:` line and a
  URL. See `starter_fact_sheet.md`.
- **JSON:** a list of `{"id", "title", "text", "source", "url"}` objects.

The agent cites entries as `fact:<ID>`; the business-model engine rejects IDs that do not exist.
Restart the server after changing files. Check what loaded with `python -m greenventure.cli --check`.
