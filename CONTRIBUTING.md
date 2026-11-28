# Contributing to Klipp

Klipp is maintained by one person, so replies can take a few days.

## Reporting a problem

Open an issue with the bug report form. The most useful reports say:

- the Klipp version and the operating system;
- the speech model and the editing style;
- what you did, what you expected and what happened instead;
- the video's format (container, codec, frame rate, length), or a short sample that shows the problem if you can share one.

Settings › Interface › **Show the log** opens `backend.log`. Issues are public and the log contains the names and folders of your videos: read it before attaching it and remove what you do not want to publish.

Questions, ideas and feature requests go in Discussions rather than issues.

## Changing the code

Read [docs/architecture.md](docs/architecture.md) and set up the environment with [docs/development.md](docs/development.md). For anything larger than a small fix, open an issue or a discussion first, so we can agree on the approach before you spend time on it.

A pull request should:

- do one thing, with no unrelated changes or reformatting;
- come with a test of the observable behaviour for any change to the engine or the API; for a bug, a test that fails without the fix;
- keep every text the interface shows in `frontend/src/i18n.ts`, in English and Italian, and have the engine and the host report codes rather than sentences;
- pass the same checks as CI:

```sh
cd backend && ../.venv/bin/python -m pytest
cd frontend && npm test && npm run build
cd frontend/src-tauri && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test
```

Dependencies are pinned. If you change `backend/requirements*.txt`, regenerate `backend/requirements-lock.txt` with the command at its top; the backend tests fail while the two disagree.

## Commit messages

Write the title in the imperative ("Keep the audio in sync after a cut"), in English. Use the body to explain why the change is needed and, when there is one, the measurement that shows it works.

## Sign-off

Klipp is licensed under the Apache License 2.0, and contributions are accepted under the same license. Every commit in a pull request must be signed off, which certifies the [Developer Certificate of Origin](https://developercertificate.org): that you wrote the change or otherwise have the right to submit it under the project's license.

```sh
git commit -s
```

adds the line `Signed-off-by: Your Name <you@example.com>` with the name and email of your Git configuration.
