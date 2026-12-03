# Private Railway deployment

This app is a single-owner workspace. Google OAuth restricts access to `OWNER_EMAIL`; the production session cookie is HTTP-only, SameSite=Lax, and Secure. The public health route contains no account or report data. No content is published or changed by the agent.

## Services

Create a Railway project with a PostgreSQL service and two services built from the repository root `Dockerfile`:

1. **Web** uses the Dockerfile default command, which upgrades the database to the current Alembic revision and starts FastAPI. Generate a Railway domain or attach a private custom hostname, then set `PUBLIC_BASE_URL` to its HTTPS origin.
2. **Weekly report** uses the same image, with start command `uv run --no-sync python -m app.jobs.weekly_report` and cron schedule `0 5 * * 4`. Railway cron schedules use UTC; this runs Thursday at 08:00 in Nairobi. The job reports on the latest Monday–Sunday week that ended at least three days earlier, because Search Console and GA4 are still processing the most recent days. On Thursday that is the week that just ended. The process exits after one report run and closes the database session.

Set the cron schedule in the service’s Settings. Do not run a second in-process scheduler. The job is idempotent for a completed week: if a ready report already exists it does nothing, and a new run replaces any earlier partial report for that week.

The job logs each run, including every finding, to the service’s Railway logs and exits with status 1 when a report could not be produced, for example when Google authorization has expired. With email configured, it also emails the failure and what to do about it. Check the cron service’s run history after setup, and reconnect Google in the app if a run fails.

## Weekly email

When `EMAIL_PROVIDER` is set, the weekly job emails a summary after each new weekly report: the headline metrics against the previous week, the top five findings (with suggested actions, when `SUGGESTED_ACTIONS` is on), and a link to the full report. A failed run sends an alert instead. No email is sent when the week already had a ready report.

Railway blocks outbound SMTP on the Free, Trial and Hobby plans, so use `EMAIL_PROVIDER=resend` there; it sends over HTTPS. To set it up, create a Resend account, verify the domain you will send from, create an API key with sending access, and set `EMAIL_FROM` to an address on that domain. On a Railway Pro plan, `EMAIL_PROVIDER=smtp` works with any SMTP service.

Set the email variables on both services: the weekly report service sends the email, and the web service uses them for the **Send test email** button on the Setup page. Production startup fails if `EMAIL_PROVIDER` is set but its settings are incomplete. If the job saves a report but cannot send its email, it exits with status 1 and logs the reason; the report stays in the app.

## Variables and secrets

Set these in Railway service variables. Share `DATABASE_URL` and the app secrets with both services; `PUBLIC_BASE_URL` and OAuth values are required by the web service. Railway reference variables can point `DATABASE_URL` at the PostgreSQL service.

| Variable | Value |
|---|---|
| `APP_ENV` | `production` |
| `OWNER_EMAIL` | Your exact Google account email |
| `SESSION_SIGNING_KEY` | Random secret of at least 32 characters |
| `TOKEN_ENCRYPTION_KEY` | Fernet key generated with `python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` |
| `DATABASE_URL` | Railway PostgreSQL connection URL using `postgresql+psycopg://` or `postgresql://` |
| `GOOGLE_CLIENT_ID` | OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | OAuth client secret |
| `GOOGLE_REDIRECT_URI` | Exactly `${PUBLIC_BASE_URL}/api/auth/google/callback` |
| `PUBLIC_BASE_URL` | Public HTTPS origin, without a path |
| `OPENAI_API_KEY` | OpenAI API key for **Ask the agent** chat, and for suggested actions when they are on. Optional otherwise |
| `OPENAI_MODEL` | `gpt-4.1-mini` unless you intentionally configure another supported model |
| `SUGGESTED_ACTIONS` | Optional. `true` asks the model to write a suggested action for each finding; off by default, so reports list findings only |
| `EMAIL_PROVIDER` | Optional. `resend` or `smtp` to email the weekly summary; leave empty to turn email off |
| `EMAIL_FROM` | Sender, such as `Sparestracker Reports <reports@yourdomain.com>`; must be on a domain verified with your provider |
| `EMAIL_TO` | Optional recipient; defaults to `OWNER_EMAIL` |
| `RESEND_API_KEY` | Resend API key, when `EMAIL_PROVIDER` is `resend` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS` | SMTP server details, when `EMAIL_PROVIDER` is `smtp`. Port 465 uses implicit TLS; other ports use STARTTLS unless `SMTP_STARTTLS=false` |

Generate a signing secret with `python -c 'import secrets; print(secrets.token_urlsafe(48))'`. Enter credentials only in Railway’s secret variable controls. Do not put them in this repository or the image.

Configure the Google OAuth consent screen as External or Internal according to the owner account. Add the owner as a test user while the consent screen is in Testing. Add the exact callback URL as an authorized redirect URI. **While an External consent screen is in Testing, Google expires refresh tokens after seven days, so the weekly job will fail with an authorization error about a week after each reconnect.** For unattended weekly use, publish the app to Production (or use an Internal consent screen on a Google Workspace account). Keep the scopes read-only.

Production startup fails early if required secrets are missing, the redirect URI does not match, the public URL is not HTTPS, or the database URL is not PostgreSQL. The default web start command applies Alembic migrations before serving requests. Health check path: `/api/health`.

## Local image check

From the repository root, build with `docker build -t sparestracker-marketing-agent .`. For a local run, pass the values from `backend/.env.example`; the production checks are skipped when `APP_ENV` is not `production`. The Docker image serves the built React app and API from one origin.

## Current deployment status

This repository contains deployment packaging and checks. No Railway service has been created from this workspace yet. The external Google and OpenAI credentials must be entered as deployment secrets before a report can run.
