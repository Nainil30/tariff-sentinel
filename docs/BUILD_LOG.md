# Build log

What was built in each phase, and why. Read this first when you come back to the project.

## Phase 0: setup (2026-12-14)

- Checked `gh auth status` (logged in as Nainil30), Python 3.11.9, git, uv.
- Verified the tariff facts in the build prompt against official sources before writing any rule:
  - Live USITC HTS REST API: current release is **2026 HTS Revision 24**. Exported 9903.03, 9903.05/06,
    9903.79, 9903.82, 9903.88, 9903.91 headings and the BOM lines into `data/fixtures/hts/`.
  - The forced-labor 301 country tiers, the EU/Taiwan 10% cap, and the Japan/Korea/Switzerland 12.5% cap
    are read directly from heading text (9903.05.20-9903.05.84). Japan, Korea and Switzerland were
    flagged "verify" in the prompt: the HTS shows they are capped at 12.5% total including MFN.
  - FY2027 MPF limits ($34.58 min, $670.86 max, rate 0.3464%) are from FR Doc 2026-15530.
  - 30 Federal Register notices were pulled from the FR API into `data/fixtures/notices/` for the
    extraction eval.
- Scaffold: `pyproject.toml` (versions pinned), `.gitignore` before the first commit, `.env.example`
  with empty values, MIT license, CI workflow.
- Golden cases (`tests/golden/golden_cases.yaml`) were written by hand **before** the resolver.
