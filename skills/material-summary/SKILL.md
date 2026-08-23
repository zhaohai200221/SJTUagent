---
name: material-summary
description: Summarize workspace notes, readings, transcripts, or research material into concise study notes.
---

# Material Summary

Use this skill when the user asks to summarize files, notes, course material, readings, transcripts, or research documents.

Workflow:

1. Identify the source files or folders.
2. Use `list_files` to build a file map when needed.
3. Read relevant files in chunks with `read_file`.
4. Extract key concepts, claims, evidence, definitions, dates, tasks, and open questions.
5. Produce a concise summary organized by theme or source.

Output expectations:

- Preserve important names, paths, dates, and terminology.
- Separate facts from your interpretation.
- If materials are too long, state what was inspected and what remains unread.
