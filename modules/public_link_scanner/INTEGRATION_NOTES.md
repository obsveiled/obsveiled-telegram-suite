# Public Link Scanner — Integration Notes

The imported source tree is preserved under this folder.

## Active path in the suite

- Telegram webhook ingress: `cloudflare-worker/src/index.js`.
- Python scan runner: `app/scan_job.py`, dispatched by the root workflow `.github/workflows/scan.yml`.
- Scan runner communicates with the new Cloudflare Worker using the internal endpoints and secret.

## Legacy source files

- `app/main.py` is the original standalone FastAPI/aiogram webhook application.
- `render.yaml` and the source README describe the previous standalone deployment layout.

They are retained for source history/reference, but **must not be deployed as a second Telegram webhook** in the unified suite. The suite's Cloudflare Worker is the sole public Telegram update ingress.

## Configuration

Set Worker `GITHUB_REPO=obsveiled/obsveiled-telegram-suite`. The GitHub PAT must be allowed to dispatch the root `scan.yml` workflow. The scan workflow's secrets are listed in `docs/unified-webhook.md` and `docs/cloudflare-deployment-checklist.md`.
