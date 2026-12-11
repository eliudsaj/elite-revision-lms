# Elite Revision

Elite Revision is a mobile-responsive Flask and SQLAlchemy learning and online tuition platform for Cambridge International and Kenya CBC learners worldwide.

## Run locally

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt
flask --app app init-db
flask --app app run
```

By default, the database is `instance/elite_revision.db` (SQLite). `init-db` creates or upgrades the schema and idempotently seeds six curriculum-aligned courses, structured lessons, practice/exam questions, four tutor profiles, and a free-first resource library across Cambridge International and Kenya CBC academic bands. It does not create learner, parent, or admin accounts unless demo mode is explicitly enabled. The same content bootstrap runs automatically on the first non-static request, including when `DEMO_MODE=false`. For Neon PostgreSQL, place `DATABASE_URL` and a persistent `SECRET_KEY` in a local `.env` file (ignored by Git), or supply them through your hosting provider:

```bash
export DATABASE_URL='postgresql://USER:PASSWORD@HOST/DB?sslmode=require'
export SECRET_KEY='a-long-random-secret-kept-out-of-source-control'
flask --app app init-db
gunicorn app:app
```

Flask CLI loads `.env` when `python-dotenv` is installed. Gunicorn deployments should set environment variables in the hosting platform rather than rely on a local `.env`. The app accepts both `postgres://` and `postgresql://` URLs and uses Psycopg 3. Set a stable, secret `SECRET_KEY` for deployments so sessions remain valid across restarts. `SESSION_COOKIE_SECURE` defaults to false for local HTTP; set it to `true` behind HTTPS.

## Render + Neon deployment

The root `render.yaml` defines the production web service, pre-deploy database initialization, and `/healthz` check. In Render, create a Blueprint from this repository and provide these values when prompted:

- `DATABASE_URL`: the Neon **pooled** connection string for the production branch.
- `SECRET_KEY`: a random value of at least 32 characters.
- `ADMIN_EMAIL`: the initial administrator's email address.
- `ADMIN_PASSWORD`: a unique password of at least 16 characters.
- `INTASEND_PAYMENT_LINK` and `PAYPAL_ME_URL`: optional provider checkout links.
- `CONTENT_ROYALTY_USD` and `CONTENT_ROYALTY_KES`: optional per-completion accrual rates for verified tutor materials (defaults: USD 0.05 and KES 6).

The pre-deploy `flask --app app init-db` command creates/updates tables and creates the initial administrator if `ADMIN_EMAIL` does not already exist. It does not reset an existing administrator's password. `DEMO_MODE` is configured as `false`; do not turn it on for production. The Render service uses HTTPS cookies and Gunicorn binds to Render's injected `$PORT`.

The `/healthz` endpoint returns `{"status":"ok"}` without requiring a database query, so it can also be used with uptime monitors.

### Cloudflare R2 material storage

Tutor material uploads use Cloudflare R2 when all four of these variables are configured:

- `R2_ACCOUNT_ID`: your Cloudflare account ID.
- `R2_ACCESS_KEY_ID`: the R2 API token access key ID.
- `R2_SECRET_ACCESS_KEY`: the R2 API token secret access key.
- `R2_BUCKET_NAME`: the destination R2 bucket name.

Set them in the local shell or `.env` file for development:

```bash
export R2_ACCOUNT_ID='your-account-id'
export R2_ACCESS_KEY_ID='your-access-key-id'
export R2_SECRET_ACCESS_KEY='your-secret-access-key'
export R2_BUCKET_NAME='your-materials-bucket'
```

Render prompts for these values through `render.yaml` and keeps them out of Git. R2 is enabled only when all four values are non-empty. If they are absent, uploads continue to use `static/uploads/materials/` for local development and tests. Downloads remain authenticated: the app creates a short-lived presigned URL only after the existing learner/tutor access checks pass.

To upload existing local tutor material files to R2 once, configure the four variables above and run:

```bash
python migrate_to_r2.py
```

The script uploads files under `materials/<filename>`, skips objects with the same byte size, and prints a final uploaded/skipped/failed summary. Existing database paths such as `uploads/materials/<filename>` remain compatible because `app.py` maps them to the matching R2 key.

## Accounts and roles

- Learners, parents, and tutors can register at `/register`. Passwords are securely hashed.
- A parent can create a learner account from `/parent` or link an existing learner using their secure learner code.
- Tutors submit teaching credentials and appear in `/tutors` only after an administrator verifies their profile.
- Public administrator registration is disabled unless `ADMIN_REGISTRATION_KEY` is configured. For initial setup, use the interactive CLI command:

  ```bash
  flask --app app create-admin
  ```

Administrators can manage courses at `/admin/courses` (or `/admin`), verify tutor profiles at `/admin/tutors`, review individual payments at `/admin/payments`, and approve school subscriptions or tutor payouts at `/admin/approvals`. Tutors can manage their own courses at `/tutor/materials`, update credentials and USD/KES 1-on-1 and group rates at `/tutor/profile`, and publish materials and manage tuition at `/tutor/studio`.

The public welcome page is intentionally concise: it introduces the Cambridge and Kenya CBC learning offer, with links to learner registration, tutor onboarding and the curriculum catalogues. After signing in, learners use `/dashboard` as a searchable study portal with curriculum, grade/stage and subject filters, material cards, a one-to-one tutor link and quiz-score history.

## Demo data

`DEMO_MODE` is **false by default**. To explicitly seed the demo accounts and sample Cambridge/CBC courses in a non-production environment:

```bash
export DEMO_MODE=true
flask --app app seed-demo
```

Demo logins all use `Learn123!`:

| Role | Email |
| --- | --- |
| Learner | `student@eliterevision.test` |
| Parent | `parent@eliterevision.test` |
| Tutor | `tutor@eliterevision.test` |
| Admin | `admin@eliterevision.test` |

Never enable demo mode or use these credentials on a public production deployment.

### Mock EdTech accounts

`mock_auth_config.json` contains mock RBAC accounts for Kenya CBC, Cambridge IGCSE, parent, tutor, school admin, school teacher, and system admin flows. Seed or refresh them idempotently with:

```bash
python seed_edtech_demo.py
```

The script initializes/upgrades the database, hashes each password, upserts users and tutor profiles, links Baraka to Grace, creates active learner subscriptions, and creates approved M-Pesa/card billing records for the parent and Nyandarua Academy. The configuration is for local/staging mock authentication only; never use it in a public production deployment.

## Tuition bookings and payments

Verified tutors can be booked in a learner's selected local time zone. Session times are stored in UTC. Jitsi rooms are generated per booking; Google Meet and Zoom classroom URLs can be configured in the tutor profile.

Published courses are available at `/courses`, with curriculum tracks at `/cambridge` and `/cbc`; the first lesson in each published course is available as a free preview, including its PDF materials. Lesson pages provide instant practice feedback and worked explanations. Visitors can start a free five-question Cambridge or Kenya CBC diagnostic at `/practice` from `/courses` or `/exams`, then create an account to save progress. Full revision packs unlock with an eligible plan. `/exams` and `/examinations` list published timed exam courses.

The open resource library is available at `/resources`. It includes free sample notes, worked examples, video tutorial collections, original topical drills and downloadable past-paper previews for all seeded curriculum bands. Full mock-paper banks and bundles are access-controlled by an active Standard/Diaspora plan or an active Campus Pro/Enterprise school workspace. Resource completion tracking contributes to the verified educator ledger; configure the optional royalty rates in the environment. Verified tutors publish sanitized notes, validated YouTube/Vimeo/MP4 links, multiple-choice topical tests, PDF notes and past papers from `/tutor/studio`. PDF, DOC and DOCX uploads are limited to 8 MB and use generated safe filenames. When the four `R2_*` variables are configured, files are uploaded to the R2 bucket; otherwise they are stored under `static/uploads/materials/` for local development and tests. Downloads are served through an authenticated route rather than the public static-file handler. Tutors can edit or delete their own published materials from the studio.

### School workspaces

Principals can register a school and workspace at `/schools`. Starter School workspaces are activated immediately; Campus Pro and Enterprise subscriptions can be submitted by M-Pesa Paybill **522522**, Account **7971204**, or configured IntaSend/card checkout, then activated after administrator review. School administrators generate join codes, create classes/streams and assign central library courses or school-authored CBT questions at `/school-admin`. Student membership, course access, assignments, markbooks and reports are scoped to the learner's school. Linked parents can view the printable term report at `/school-report/<learner-id>`.

Tutors can create small-group tuition sessions from `/tutor/studio`; learners and parents book a place in their chosen local time zone and join the shared classroom link. Group capacity is enforced alongside the existing 1-on-1 booking workflow.

Parents and school administrators can initiate automatic M-Pesa STK Push or IntaSend card checkout from `/parent/checkout` and `/school/checkout`. The app saves a pending billing record with a unique `api_ref`, calls IntaSend, and activates the linked learner or school subscription when the signed webhook reports `COMPLETE`. Configure these deployment variables:

- `INTASEND_PUBLISHABLE_KEY`: IntaSend public key.
- `INTASEND_SECRET_KEY`: IntaSend secret key used for API calls and webhook HMAC verification.
- `INTASEND_WEBHOOK_CHALLENGE`: secret challenge value expected in webhook JSON.
- `INTASEND_TEST_MODE`: `true` for IntaSend test transactions, `false` for live payments.
- `INTASEND_PAYMENT_LINK`: optional hosted-checkout fallback for local development.
- `PAYPAL_ME_URL`: optional PayPal fallback.

Configure the IntaSend callback URL as `https://<your-domain>/webhooks/intasend`. The webhook verifies the challenge and optional HMAC signature, processes each `api_ref`/`invoice_id` once, and stores the raw payload for audit. `/admin/payments` retains manual review and re-verification fallback tools.

### Digital resource storefront

`/resources` supports free, subscription-included and paid one-time resource packs. Admins manage the catalogue at `/admin/resources`; verified tutors publish paid or subscription packs from `/tutor/studio`, where they remain pending until an administrator approves them. Paid resources use IntaSend M-Pesa STK Push or card checkout, create a `ResourcePurchase` after the signed webhook completes, and credit 70% of the sale to the verified tutor's earnings ledger (30% remains with the platform). Set `RESOURCE_TUTOR_SHARE_PCT=70` to change the default tutor share for new tutor resources.

PDF downloads are watermarked in memory with the buyer's name, email, purchase reference and download count. Purchases default to five downloads; administrators can reset a buyer's quota from `/admin/resources`. The app streams R2 objects with short-lived presigned URLs for non-PDF/free files and reads R2/local PDF bytes only after authorization and quota checks succeed.

Plans are configured in `app.py` in USD and KES. Configure payment providers and account credentials in the deployment environment, never in source control.

## Tests

```bash
pytest
```

The test suite uses isolated in-memory SQLite databases and covers idempotent curriculum and resource seeding, the focused public welcome page, learner material filtering and score history, free/locked library access, interactive resource grading, authenticated tutor material upload/edit/delete/download, video URL validation, 1-on-1 and group tuition, school onboarding and payments, tenant-scoped assignments and reports, guest diagnostics, registration, parent-child linking, course/lesson authoring, PDF materials, exam grading, and subscription activation.
# elite-revision-lms
