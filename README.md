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

By default, the database is `instance/elite_revision.db` (SQLite). `init-db` creates or upgrades the schema and idempotently seeds six curriculum-aligned courses, structured lessons, practice/exam questions, and four tutor profiles. It does not create learner, parent, or admin accounts unless demo mode is explicitly enabled. The same content bootstrap runs automatically on the first non-static request, including when `DEMO_MODE=false`. For Neon PostgreSQL, place `DATABASE_URL` and a persistent `SECRET_KEY` in a local `.env` file (ignored by Git), or supply them through your hosting provider:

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

The pre-deploy `flask --app app init-db` command creates/updates tables and creates the initial administrator if `ADMIN_EMAIL` does not already exist. It does not reset an existing administrator's password. `DEMO_MODE` is configured as `false`; do not turn it on for production. The Render service uses HTTPS cookies and Gunicorn binds to Render's injected `$PORT`.

The `/healthz` endpoint returns `{"status":"ok"}` without requiring a database query, so it can also be used with uptime monitors.

## Accounts and roles

- Learners, parents, and tutors can register at `/register`. Passwords are securely hashed.
- A parent can create a learner account from `/parent` or link an existing learner using their secure learner code.
- Tutors submit teaching credentials and appear in `/tutors` only after an administrator verifies their profile.
- Public administrator registration is disabled unless `ADMIN_REGISTRATION_KEY` is configured. For initial setup, use the interactive CLI command:

  ```bash
  flask --app app create-admin
  ```

Administrators can manage courses at `/admin/courses` (or `/admin`), verify tutor profiles at `/admin/tutors`, and review payment submissions at `/admin/payments`. Tutors can manage their own courses at `/tutor/materials` and update credentials, subjects, rates, and availability at `/tutor/profile`.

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

## Tuition bookings and payments

Verified tutors can be booked in a learner's selected local time zone. Session times are stored in UTC. Jitsi rooms are generated per booking; Google Meet and Zoom classroom URLs can be configured in the tutor profile.

Published courses are available at `/courses`, with curriculum tracks at `/cambridge` and `/cbc`; the first lesson in each published course is available as a free preview, including its PDF materials. Lesson pages provide instant practice feedback and worked explanations. Visitors can start a free five-question Cambridge or Kenya CBC diagnostic at `/practice` from `/courses` or `/exams`, then create an account to save progress and access full revision packs. `/exams` and `/examinations` list published timed exam courses.

The M-Pesa instructions use Paybill **522522**, Account **7971204**. Learners submit the transaction code and an administrator activates the plan after confirming the payment. Configure `INTASEND_PAYMENT_LINK` for the card/IntaSend checkout option and `PAYPAL_ME_URL` for PayPal. External checkout links are provider-managed; submitted external payments remain pending until an administrator confirms payment and activates the plan.

Plans are configured in `app.py` in USD and KES. Configure payment providers and account credentials in the deployment environment, never in source control.

## Tests

```bash
pytest
```

The test suite uses isolated in-memory SQLite databases and covers idempotent curriculum seeding, guest diagnostics, instant lesson practice, registration, parent-child linking, course and lesson authoring, PDF materials, exam grading, tutor profiles/verification/booking, dashboard revision suggestions, and subscription activation.
# elite-revision-lms
