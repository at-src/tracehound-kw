---
inclusion: always
---

# Working rules

These rules apply to every session and every spec task in this workspace.

## Stay inside the workspace

- The tracehound folder is the only place to read, search or write. Do not scan parent folders, the home directory or other projects unless the user names a specific path.
- Searches start from the workspace root and skip `.venv/`, `scratch/`, `runs/` and `.private/` unless the task is about them.

## One virtual environment

- The project uses a single virtual environment at `.venv/`, created once at the start.
- Every Python, pip and pytest command runs through it: `.venv/Scripts/python -m …` on Windows, `.venv/bin/python -m …` elsewhere.
- Never install into the system Python and never upgrade the global pip.

## Dependencies

- Install the latest release: `python -m pip install -U <package>`. Never install an older version from memory.
- Do not add `==` pins or upper bounds in `pyproject.toml`. Exact versions are locked only at release time.
- Before adding a package, check whether the standard library or an existing dependency already covers the need.
- If a package turns out to be unnecessary, uninstall it and remove it from `pyproject.toml` in the same change.

## Keep the codebase clean

- Change only what the task needs. No unrequested refactors, renames or style sweeps. Note anything else that looks wrong instead of fixing it.
- Throwaway scripts, debug output and experiments go in `scratch/`, which is gitignored. Nothing temporary goes in the source tree or the repository root.
- If an attempt does not work, revert all of its changes (code, new files, installed packages) before trying another approach. The codebase returns to the last working state.

## Specs are changed only on purpose

- If the code needs to differ from a spec, or a spec looks wrong or incomplete, stop and explain the problem. Do not edit requirements, design or tasks on your own, and do not quietly build something different.

## Ask before

- **Any network call that costs money**, for example a paid model or image API. Tests and development use fakes unless the user has explicitly approved a specific paid call.
- **Deleting files or folders** outside `scratch/`, including any recursive delete.
- **Rewriting git history** or force-pushing.
- **Changing files outside the workspace.**

## Report truthfully

- A task is done only when its tests pass. Say which commands were run and what they returned.
- State plainly what failed, what was skipped and what was not verified.
- Never say the user chose or approved something unless they did in this session.
