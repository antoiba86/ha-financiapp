# Workflow

- **Never push to `main` after the first upload.** Use a branch and a pull request, then squash merge.
- **Merge only when every check is green and the user approves.** A failure you did not cause is
  still yours to clear.
- **Run `bash ci/check.sh` before each push.** CI is not the test runner. Run
  `bash ci/test-image.sh` too when the Dockerfile, `run.sh` or the requirements change, and
  `bash ci/test-browser.sh` when a page changes. Run `bash ci/test-mutation.sh` when code in
  `home_finance/app/` changes, and `bash ci/check-prose.sh` when the README, `DOCS.md` or the
  CHANGELOG change.
- **Review the diff before each push** and list the findings and fixes in the pull request.
- **Read what a check produced.** A green step is not proof, and a pipe can hide a failure: use
  `set -o pipefail`.
- **The plan lives in the pull request**, not in a plan file. It starts with the CHANGELOG bullet.
- **Name the one-way doors:** database columns, option names, the intake endpoint, sensor names and
  CSV columns are hard to change once they are in use.
- **Add a Security section:** for each new route, say who can reach it and what it shows or changes.
- **Never comment on a GitHub issue** unless the user approves the exact text.
- **A UI change shows desktop and phone screenshots**, with invented data only. Open each image
  before you use it. For a subjective choice, show the options first and agree on one.
- **This repository is public.** Before each push, check that no bank data, names, addresses, tokens
  or IPs are in the diff, the commit message or the pull request.
- **When a convention changes, update these rules in the same change.** Keep each fact in one place.

## CHANGELOG and versions

- Each change that the user can notice gets one bullet of at most 3 sentences in
  `home_finance/CHANGELOG.md`. It says what the user gets, not how it works.
- Home Assistant offers an update only when `version` in `config.yaml` changes. Every change under
  `home_finance/` that ships needs a new version and a matching CHANGELOG section.
- Never add an entry to a version that is already on `main`. `ci/check_version.py` checks this and
  the new version.
- A Dependabot pull request for `home_finance/` needs a new version too, so its check stays red
  until someone adds one.
