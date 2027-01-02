# LED Raster Designer on Cloudflare

One hosted server that LEC's paperwork task (a Claude task) uses through an
MCP connector to make pixel maps and cable paperwork for LED walls, and that
techs can open in a browser.

```
Claude ──OAuth──► Worker (this folder) ──► Durable Object LrdServer ──► container
                  lrd-mcp.example.com         one instance, "lrd"         app :8080 (many shows)
techs ──Access──► lrd.example.com                                        MCP :8081
                                                                         headless Chromium
                  D1        ◄── store.lrd ──┘  (the container's only ways out:
                  R2        ◄── files.lrd ──┘   virtual hosts the Worker answers)
```

- **Shows** live in D1 (`shows`, `show_versions`); the server keeps open ones
  in memory and writes them back every few seconds and when it stops.
- **Files** (PNGs, PSD, binder PDF, pull sheet, Resolume XML) are made by the
  app's own page in headless Chromium and kept in R2, with a record each in
  D1 (`jobs`, `outputs`). The MCP tools return download links signed with
  `FILE_KEY`, good for a day.
- **Sign-in**: Claude connects with OAuth. With auto-connect set up, Claude
  presents a Claude-issued identity assertion (jwt-bearer grant) and nobody
  sees a sign-in screen; otherwise a person signs in with their LEC Google
  account through Cloudflare Access. Only accounts in
  `ALLOWED_EMAIL_DOMAINS` get in.
  Techs reach the editor through Cloudflare Access the same way.

## Code

| Path | What |
| - | - |
| `src/index.ts` | Routes for both hosts, the consent page |
| `src/oauth.ts` | The OAuth server: metadata, CIMD clients, code + PKCE, refresh rotation, ID-JAG checks |
| `src/access.ts` | Checks Cloudflare Access's JWT |
| `src/server.ts` | `LrdServer` (starts the container) and the D1 / R2 gateways |
| `migrations/` | D1 tables (the show tables match `src/show_store.py`) |
| `container/Dockerfile` | The image: Python app, MCP server, Playwright Chromium |
| `../src/serve_hosted.py` | The container's entrypoint |
| `../mcp_server/lrd_hosted_mcp.py` | The MCP tools |

Tests: `npm test` here (sign-in rules), and `tests/test_hosted_mcp.py`,
`tests/test_multi_show.py`, `tests/test_show_jobs.py` for the Python side.

## First deploy

This repo is public. Host names, the email domain, account, database and
Access values, and the names of the database and bucket go only in
`wrangler.lec.jsonc`, a filled-in copy of `wrangler.jsonc` that git ignores.
The names below (`example.com`, `led-raster-designer`) are placeholders.

Copy `wrangler.jsonc` to `wrangler.lec.jsonc` first and fill in the names and
hosts, then the ids as the steps give them. Every command below reads it.

Needs a Workers Paid plan (Containers), and Docker wherever `wrangler deploy`
runs (it builds the image), which the GitHub workflow has.

1. **Database and bucket**
   ```sh
   npx wrangler d1 create led-raster-designer   # note the database_id
   npx wrangler r2 bucket create led-raster-designer-files
   ```
2. **Secrets**, each 32+ random characters (`openssl rand -base64 48`):
   ```sh
   npx wrangler secret put TOKEN_SECRET -c wrangler.lec.jsonc   # signs access tokens
   npx wrangler secret put FILE_KEY -c wrangler.lec.jsonc       # signs download links
   ```
3. **Cloudflare Access** (Zero Trust), with Google as the login method and a
   policy that allows your own email domain:
   - an application for `lrd.example.com` (the whole host)
   - an application for `lrd-mcp.example.com/authorize` (that path only: the
     rest of the MCP host must stay public for Claude)

   Copy each application's **Application Audience (AUD) tag**, and the team
   domain (`https://<team>.cloudflareaccess.com`).
4. **The logo on the pixel maps**: save it as `src/static/brand/logo-white.png`,
   a PNG with a transparent background, white for a black page and about 1600
   pixels wide. Git ignores that folder, so a deploy from GitHub Actions has no
   logo and its pixel maps are drawn without one (the job's `warnings` say so).
5. **Deploy**, one of:
   - A computer with Docker running and `npx wrangler login` done:
     `npm ci`,
     `npx wrangler d1 migrations apply DB --remote -c wrangler.lec.jsonc` and
     `npx wrangler deploy -c wrangler.lec.jsonc`.
   - GitHub: set the repository secrets `CLOUDFLARE_API_TOKEN`,
     `CLOUDFLARE_ACCOUNT_ID` and `LRD_WRANGLER_CONFIG` (the whole text of
     `wrangler.lec.jsonc`), then run **Actions > Deploy to Cloudflare**. Its
     log is public, so it hides what wrangler prints.
6. **Claude connector** (an Owner of LEC's Claude organization):
   1. Organization settings > Connectors > add a custom connector for the
      organization, URL `https://lrd-mcp.example.com/mcp`.
   2. Open it, and on the **Auto-connect** row click **Set up**. Choose
      **Claude-issued** and copy the **Issuer URL**
      (`https://identity.anthropic.com/issuers/...`).
   3. Put that URL in `TRUSTED_ISSUERS` in `wrangler.lec.jsonc` and deploy
      again.
   4. Back in Claude, click **Test connection**. It shows which check failed,
      if one does.

## Running it

- The container stops after 10 minutes with no request and starts again on
  the next one (a cold start takes a little while: Python and Chromium).
- The Worker answers the questions Claude's connector asks by itself every few
  minutes (what the server is, which tools it has), so they don't keep the
  container up. After changing a tool or its description, run
  `python mcp_server/standing_replies.py` to write the answers again (CI
  checks them).
- A deploy does not restart a container that is already running: it keeps the
  old image until it has been idle for 10 minutes. To replace it at once,
  change `SERVER_NAME` in `src/index.ts` and deploy (the server keeps nothing
  itself, and saves changed shows to D1 every few seconds).
- Logs: `npx wrangler tail -c wrangler.lec.jsonc`, and the container's in the Cloudflare dashboard.
- Removing someone: they lose access when they leave LEC's Google Workspace
  or Claude organization. An access token already issued lasts at most an
  hour; a refresh token (interactive sign-in only) is refused once their
  email is off the allowed domain.

## Pixel maps

The hosted server draws every Pixel Map in one style
(`src/static/js/canvas-lec-style.js`): three blues in diagonal steps, an X on
each tile, center lines, a dashed circle and diagonals, a badge with the wall's
name, place and size, and on a solid black canvas the logo, the show, venue and
year, the map number and the version. There is no setting to turn it off. The
words come from the **Map Title** panel on the Pixel Map tab or the
`set_map_title` tool, and follow the project name and the binder when empty. A
new show's canvas is 3840 x 2160. The desktop app keeps the original's style
and its 1920 x 1080 canvas.

## Known limits

- LED, cable and processor presets the app saves to disk live on the
  container's disk and are lost when it restarts. Shows and files are not.
- The app runs on Flask's own server (threading). Fine for LEC's use; a
  busier server would want gunicorn with eventlet.
- One export at a time (`LRD_JOB_WORKERS`). A 6-file job for a 22x6 wall took
  about 10 seconds in testing.
