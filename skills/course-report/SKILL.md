---
name: course-report
description: Generate structured Markdown drafts for course reports, essays, lab reports, and learning summaries.
---

# Course Report

Use this skill for university course reports, reading reports, experiment reports, and learning summaries.

Workflow:

1. Identify the course, topic, expected length, required structure, reference material, and output path. If no output path is provided, use `course-report.md` in the workspace and state that choice.
2. If reference files are mentioned, inspect them with `list_files` and `read_file`.
3. Draft in Markdown with a clear title, introduction, structured body sections, and conclusion.
4. Keep claims grounded in the user's requirements and available materials.
5. Save every completed draft through the existing workspace update tools. Use `create_file` for a new path and `overwrite_file` or `edit_file` for an existing path. Never claim that the report was saved until the required approval was granted and the tool returned success.
6. Before replying, walk the draft through `references/checklist.md`, which is loaded together with this skill. Fix what fails; mention anything that cannot be fixed without more input from the user.

Output expectations:

- Use Markdown headings.
- Prefer a complete draft over an outline unless the user asks for an outline.
- Mention missing information briefly instead of inventing citations or course requirements.
- The final response must include the actual workspace-relative output path, or clearly report that saving was denied or failed.
