# SmokeTrace Live V2 Pages release

> Hosting has moved to Vercel (<https://smoketrace-live-site.vercel.app>). Latest is built by `.github/workflows/latest.yml`. `pages.yml` is no longer scheduled; the steps below apply only to a manual Pages release.

## Review the local package

Run these commands from a clean checkout of the reviewed source. Python 3.13 is used by the workflows.

```sh
python -m pip install -r backend/requirements.txt -r requirements-dev.txt -r requirements-browser.txt
python -m playwright install chromium
python -m pytest -q -m "not live"
python -m ruff check backend scripts tests
actionlint
python -m scripts.pages_release package --preview --output .tmp/pages-review/smoketrace-live
gitleaks dir --redact=100 --no-banner .tmp/pages-review/smoketrace-live
python -m http.server 5173 --bind 127.0.0.1 --directory .tmp/pages-review
```

Open `/smoketrace-live/` on port 5173. Use a fresh output directory for each build. This preview contains the built season days and the version 1 research results. The bundled Replay is checked but not published. Latest shows as not available unless a current `site/data/v2/latest.json` exists.

The clean release repository must contain only the reviewed, tracked source and assets. Export the reviewed tree into a new directory, initialize new Git history on `main`, and scan both the exact files and the new Git history with Gitleaks 8.30.1 in redacted mode. The existing development branch has inherited history and must stay local. Keep the original repository and Team Codevaders attribution intact. The station archive inputs and daily measurement tables remain outside the public tree.

## After explicit publication approval

1. Confirm the public destination, team redistribution rights and that use qualifies for Open-Meteo's noncommercial free tier. Use a separate public project on GitHub Free and standard Ubuntu runners. Review the account's billing settings so artifact storage cannot incur paid overage.
2. In the new repository set Pages source to **GitHub Actions**. Configure `github-pages-ingestion` and `github-pages` environments with deployments limited to the trusted default branch. Store the rotated `FIRMS_MAP_KEY` as a secret on the ingestion environment only. Scheduled ingestion needs that environment to permit default-branch runs without manual reviewers. The deployment environment may retain review rules if the owner wants manual approval of each deployment.
3. Push only the reviewed clean history to the approved destination. Set repository variable `SMOKETRACE_PUBLISH=true` when ready to enable the workflow. Dispatch `pages.yml` on the default branch with `bootstrap=true` for the first release. The workflow checks that no release has succeeded before bootstrapping. Subsequent manual runs omit that input.

The workflow runs at minute 17 every third UTC hour. It reads the canonical Pages URL from GitHub and validates the previous health and observation files before ingestion. Transient reads or mismatched state stop the run. On handled provider failure, the workflow packages the previous snapshot byte-for-byte and advances only health. It uploads a validated, scanned Pages artifact with one-day retention, deploys it from a separate job, then records the processing failure. An upload or deployment failure leaves the prior public release intact.

## Verify a real publication

The workflow still builds the version 1 snapshot, `data/latest.json`, which the current page does not read. Latest is not automated yet. Inspect the completed workflow and check the deployed `data/latest.json` against the identified run's snapshot, including its schema, target time and snapshot ID. Confirm the season days and How it works under the real project subpath. Record the actual URL, run link, counts, payload bytes, model and schema versions. Confirm a scheduled run as well as the first manual run. Calculate expected, started, valid and deployed counts over complete UTC days at 7 and 30 days, with eight expected runs per day. Record age and duration distributions, coverage, billing and environment before making any operational claims.

If ingestion is failing, disable scheduling with the repository variable and keep the last published bytes and their original time. For incompatible schema or corrupted state, restore a reviewed compatible site and recovery pair in an approved recovery deployment. Reuse the normal continuity validation after the pair is restored.
