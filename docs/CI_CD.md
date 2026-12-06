# CI/CD - how code is tested and shipped

Three GitHub Actions workflows. Nothing reaches a customer without passing the tests on Windows, macOS and Linux.

```mermaid
flowchart LR
    subgraph CI["CI - every push and pull request (ci.yml)"]
        L[Lint<br/>ruff] --> T[Tests x6<br/>Windows, macOS, Linux<br/>Python 3.10 + 3.13<br/>with coverage]
        T --> E[End-to-end<br/>start real server, open every page,<br/>WhatsApp webhook -> ticket,<br/>licence keygen / issue / verify]
        L --> DK[Docker<br/>build + container health]
    end
    subgraph CD["CD - main branch after CI passes (cd.yml)"]
        IMG[Docker image x86 + ARM<br/>ghcr.io/...:main] --> STG[Deploy to staging<br/>over SSH] --> HC[Health check<br/>STAGING_URL/login]
    end
    subgraph REL["Release - version tag v* (release.yml)"]
        V[Lint + tests] --> EX[Executables<br/>Windows, macOS Intel + Apple,<br/>Linux x86 + ARM]
        V --> OB[Offline bundle<br/>all OS packages]
        V --> MI[Docker image<br/>:v1.1.0 and :latest]
        EX --> GR[GitHub Release<br/>downloads for customers]
        OB --> GR
    end
    PUSH([git push]) --> CI
    CI -->|main, green| CD
    TAG([git tag v1.1.0]) --> REL
```

## What each stage proves

| Stage | Checks |
|---|---|
| Lint | Code style and common bugs (unused variables, wrong imports, risky patterns) |
| Tests (6 combinations) | 68+ automated tests: invoicing, stock, serial reading from photos / Excel, tags and lots, parts and part replacement, warranty decisions, every message channel, courier tracking and alerts, licensing and activation, branding, every page |
| End-to-end | The real server starts like a customer would run it, staff log in, every main page answers, a WhatsApp webhook creates a ticket, the vendor licence tool works |
| Docker | The image builds and the container serves the app |
| Staging deploy | The new image runs on a real server before customers get it |
| Release | Same tests again, then installable downloads for every OS |

## Everyday use

```bash
# before pushing, locally
pip install -r requirements-dev.txt
ruff check . && python -m pytest

# ship a version to customers
git tag v1.1.0 && git push --tags      # builds downloads + Docker image, creates the GitHub Release
```

## Setting up staging (optional)

Until these exist, CD only publishes the Docker image and skips the deploy:

| Secret (repo Settings > Secrets and variables > Actions) | Value |
|---|---|
| `STAGING_HOST` | Server IP or name with Docker installed |
| `STAGING_USER` | SSH user |
| `STAGING_SSH_KEY` | Private SSH key for that user |
| `STAGING_URL` | e.g. `https://staging.yourcompany.in` |

Recommended: protect `main` (Settings > Branches) so pull requests must pass **CI** before merging.


## Browser job (v1.4)

`browsers` runs every key screen in **Chromium (Chrome / Edge), Firefox and WebKit (Safari)** at phone (390 px),
tablet (820 px) and laptop (1366 px) sizes: each page must open without errors, fit a phone screen, and the
signature pad must draw. It then plays the three stories (`tools/story_screenshots.py`) and keeps the screenshots as
the `story-screenshots` artifact of the run. Locally: `RUN_BROWSER_TESTS=1 BROWSERS=chromium pytest tests/browser`.
