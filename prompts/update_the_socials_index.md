# Update The Socials Index

Use this prompt in Copilot Chat whenever files are added or removed in content/the_socials.

---

Update content/the_socials/index.html so the summaries list matches the files that exist right now.

Requirements:

- Read the directory content/the_socials and find all files matching thesocials_*.html.
- Update only the const summaries = [ ... ]; block in content/the_socials/index.html.
- Keep entries sorted newest first.
- Keep labels user-friendly:
  - Full year file (for example thesocials_20250101_20251231.html) -> label "2025"
  - Quarter file (for example thesocials_20260101_20260331.html) -> label "2026 Q1"
  - If a file is not a clean year or quarter span, use a date-range label like "2026-04-01 to 2026-06-30"
- Keep file names exactly as they are.
- Do not change any HTML, CSS, or JavaScript outside the summaries array.
- After editing, verify there are no syntax errors and report which files were included.

Optional preference:

- If both a partial-quarter file and a newer complete period file exist for the same timeframe, include both unless I explicitly ask you to exclude one.
