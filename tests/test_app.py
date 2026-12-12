from io import BytesIO
import os

import pytest
import app as app_module
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from botocore.exceptions import ClientError

from app import (
    AssignmentSubmission,
    CURRICULUM_TAXONOMY,
    Course,
    ClassMembership,
    ExamAttempt,
    GroupTuitionBooking,
    Lesson,
    LessonProgress,
    ResourceItem,
    ResourcePurchase,
    ResourceSaleLedger,
    ResourceUsage,
    QuizQuestion,
    PaymentSubmission,
    School,
    SchoolAssignment,
    SchoolClass,
    SchoolPayment,
    Subscription,
    watermark_pdf,
    normalize_kenyan_phone,
    Tutor,
    TutorReview,
    TutorGroupSession,
    TutorPayout,
    TuitionBooking,
    User,
    create_app,
    additive_column_definition,
    db,
    seed_demo_data,
    seed_curriculum_data,
    seed_resource_library_data,
)
from pypdf import PdfReader
from reportlab.pdfgen import canvas
from seed_edtech_demo import seed_edtech_demo_data


@pytest.fixture()
def client():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DEMO_MODE": False,
        "R2_ACCOUNT_ID": "",
        "R2_ACCESS_KEY_ID": "",
        "R2_SECRET_ACCESS_KEY": "",
        "R2_BUCKET_NAME": "",
    })
    with app.app_context():
        db.create_all()
        seed_demo_data()
        yield app.test_client()
        db.session.remove()
        db.drop_all()


def login(client, email="student@eliterevision.test", password="Learn123!"):
    return client.post("/login", data={"email": email, "password": password}, follow_redirects=True)


def test_seeded_homepage_and_student_login(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Trusted Cambridge &amp; Kenya CBC Revision Materials and Online Tutors" in response.data
    assert b"Curated Notes &amp; Past Papers" in response.data
    assert b"dashboard-preview" not in response.data
    response = login(client)
    assert response.status_code == 200
    assert b"My Study Portal" in response.data
    assert b"Study materials" in response.data
    assert b"Grade / Stage" in response.data


def test_homepage_is_focused_and_has_single_clean_navigation(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Trusted Cambridge &amp; Kenya CBC Revision Materials and Online Tutors" in response.data
    assert b"Student Sign Up / Login" in response.data
    assert b"Join as a Tutor" in response.data
    assert b"Curated Notes &amp; Past Papers" in response.data
    assert b"Video Tutorials &amp; Practice Quizzes" in response.data
    assert b"Live Tutors" in response.data
    assert b"Hello, Amani" not in response.data
    assert b"dashboard_preview.html" not in response.data
    assert b"course-card" not in response.data
    assert b"$12 USD" not in response.data
    assert response.data.count(b'<nav class="main-nav"') == 1
    assert b">Login</a>" in response.data
    assert b"Create Free Account" in response.data
    assert b'aria-controls="primary-navigation"' in response.data
    assert b"Quick Access Portals" in response.data
    assert b'href="/resources"' in response.data
    assert b"Browse Resources &amp; Revision Packs" in response.data
    assert b"Students &amp; Parents" in response.data
    assert b"Tutors &amp; Creators" in response.data
    assert b"Schools LMS" in response.data
    assert b"Payments &amp; Plans" in response.data
    dashboard = login(client)
    assert dashboard.status_code == 200
    assert b"Study materials" in dashboard.data
    assert b"$12 USD" not in dashboard.data
    assert b"KES 1500" not in dashboard.data

    skin = client.get("/static/portal.css")
    assert skin.status_code == 200
    assert b"#F4F7F5" in skin.data and b"#0B5D43" in skin.data
    assert b"@media (min-width: 768px)" in skin.data
    assert b"prefers-reduced-motion" in skin.data


def test_resources_navigation_entry_points_and_admin_badge(client):
    resources = client.get("/resources")
    assert resources.status_code == 200
    assert b'class="active" href="/resources"' in resources.data
    assert b">Resources</a>" in resources.data

    login(client)
    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b'href="/resources"' in dashboard.data
    assert b"Browse Resource Library" in dashboard.data
    client.post("/logout")

    login(client, "parent@eliterevision.test")
    parent = client.get("/parent")
    assert parent.status_code == 200
    assert b'href="/resources"' in parent.data
    assert b"Revision Packs &amp; Resources" in parent.data
    client.post("/logout")

    login(client, "tutor@eliterevision.test")
    tutor_studio = client.get("/tutor/studio")
    assert tutor_studio.status_code == 200
    assert b'href="/resources"' in tutor_studio.data
    assert b"Public Resource Storefront" in tutor_studio.data
    tutor_materials = client.get("/tutor/materials")
    assert tutor_materials.status_code == 200
    assert b'href="/resources"' in tutor_materials.data
    client.post("/logout")

    with client.application.app_context():
        tutor = User.query.filter_by(email="tutor@eliterevision.test").one()
        db.session.add(ResourceItem(
            author_id=tutor.id,
            curriculum="Kenya CBC",
            level="Grade 8",
            grade_level="Grade 8",
            subject="Mathematics",
            title="Pending tutor resource",
            resource_type="pdf_notes",
            access_mode="paid_single",
            is_free=False,
            is_published=False,
        ))
        db.session.commit()

    login(client, "admin@eliterevision.test")
    admin_resources = client.get("/admin/resources")
    assert admin_resources.status_code == 200
    assert b'href="/admin/resources"' in admin_resources.data
    assert b"Resources<span>1</span>" in admin_resources.data


def test_admin_resources_get_handles_seeded_and_tutor_owned_resources(client):
    login(client, "admin@eliterevision.test")
    with client.application.app_context():
        tutor_user = User.query.filter_by(email="tutor@eliterevision.test").one()
        admin_resource = ResourceItem(
            author_id=None,
            curriculum="Kenya CBC",
            level="Grade 8",
            grade_level="Grade 8",
            subject="Mathematics",
            title="Admin-authored resource",
            resource_type="study_notes",
            description="Platform-authored resource.",
            content_html="<p>Admin notes.</p>",
            access_mode="free",
            is_free=True,
            is_published=True,
        )
        tutor_resource = ResourceItem(
            author_id=tutor_user.id,
            curriculum="Cambridge International",
            level="IGCSE (Grades 10–11)",
            grade_level="IGCSE (Grades 10–11)",
            subject="Mathematics",
            title="Tutor-owned resource",
            resource_type="pdf_notes",
            description="Tutor-authored resource.",
            content_html="<p>Tutor notes.</p>",
            access_mode="subscription",
            is_free=False,
            is_published=True,
        )
        db.session.add_all([admin_resource, tutor_resource])
        db.session.commit()

    response = client.get("/admin/resources")
    assert response.status_code == 200
    assert b"Admin-authored resource" in response.data
    assert b"Tutor-owned resource" in response.data
    assert b"View live resource" in response.data


def test_empty_catalog_seeds_six_courses_with_lessons_and_quiz_questions():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DEMO_MODE": False,
    })
    with app.app_context():
        db.create_all()
    try:
        response = app.test_client().get("/courses")
        assert response.status_code == 200
        assert response.data.count(b'class="catalog-card"') == 6
        with app.app_context():
            courses = Course.query.order_by(Course.id).all()
            assert len(courses) == 6
            assert User.query.count() == 0
            assert all(course.is_published and 3 <= len(course.lessons) <= 4 for course in courses)
            assert all(course.academic_band for course in courses)
            assert all(len(course.questions) >= 10 for course in courses)
            assert all(
                lesson.objectives_json and len(lesson.notes_html) > 160
                and len(lesson.examples_html) > 100 and lesson.pdf_url
                for course in courses for lesson in course.lessons
            )
            assert all(
                question.correct_option in {"A", "B", "C", "D"}
                and question.explanation for course in courses
                for question in course.questions
            )
            assert {
                course.title for course in courses
            } == {
                "Stage 6 English: Comprehension & Reading Skills",
                "Stage 6 Mathematics: Fractions, Ratios & Geometry",
                "Lower Secondary Combined Science: Cells, Matter & Forces",
                "Grade 6 Mathematics & Integrated Science",
                "Grade 8 Junior School Mathematics & Pre-Technical Studies",
                "Grade 9 KJSEA Comprehensive Revision Pack",
            }
            assert {course.curriculum for course in courses} == {
                "Cambridge International", "Kenya CBC"
            }
            preview_resources = [
                (course.id, course.lessons[0].id) for course in courses
            ]
            before_counts = (
                Course.query.count(), Lesson.query.count(), QuizQuestion.query.count(),
                Tutor.query.filter_by(verified=True).count(), ResourceItem.query.count(),
            )
            seed_curriculum_data()
            after_counts = (
                Course.query.count(), Lesson.query.count(), QuizQuestion.query.count(),
                Tutor.query.filter_by(verified=True).count(), ResourceItem.query.count(),
            )
            assert after_counts == before_counts
        assert response.data.count(b'class="visual-image course-cover-image"') == 6
        assert b"w=600&amp;q=75&amp;fm=webp" in response.data
        tutors_response = app.test_client().get("/tutors")
        assert tutors_response.status_code == 200
        assert b"4 verified educators" in tutors_response.data
        for course_id, lesson_id in preview_resources:
            pdf_response = app.test_client().get(
                f"/course/{course_id}/preview/{lesson_id}/resources.pdf"
            )
            assert pdf_response.status_code == 200
            assert pdf_response.data.startswith(b"%PDF-1.4")
    finally:
        with app.app_context():
            db.session.remove()
            db.drop_all()


def test_seeded_resource_starters_cover_every_curriculum_band_idempotently(client):
    with client.application.app_context():
        expected_pairs = [
            (curriculum, level, subject)
            for curriculum, bands in CURRICULUM_TAXONOMY.items()
            for level, subjects in bands.items()
            for subject in subjects
        ]
        assert len(expected_pairs) == 70
        for curriculum, level, subject in expected_pairs:
            resources = ResourceItem.query.filter_by(
                curriculum=curriculum,
                level=level,
                subject=subject,
                is_published=True,
            ).all()
            samples = [resource for resource in resources if resource.is_free]
            assert {"study_notes", "video_tutorial", "topical_test", "past_paper"} <= {
                resource.resource_type for resource in samples
            }, (curriculum, level, subject)
            notes = next(item for item in samples if item.resource_type == "study_notes")
            video = next(item for item in samples if item.resource_type == "video_tutorial")
            drill = next(item for item in samples if item.resource_type == "topical_test")
            assert "Worked example" in notes.content_html
            assert video.video_url.startswith("https://www.youtube.com/results?")
            assert drill.practice_json and drill.practice_json["explanation"]
            assert any(
                item.resource_type == "past_paper" and item.pdf_filename
                for item in samples
            )
            assert any(
                item.resource_type == "past_paper" and not item.is_free
                for item in resources
            )
        before = ResourceItem.query.count()
        seed_resource_library_data()
        assert ResourceItem.query.count() == before


def test_health_and_public_catalog_routes(client):
    assert client.get("/healthz").get_json() == {"status": "ok"}
    for path in ("/", "/cambridge", "/cbc", "/courses", "/exams"):
        response = client.get(path)
        assert response.status_code == 200
        if path in {"/courses", "/exams"}:
            assert b"5-question diagnostic" in response.data.lower()
            assert b"Cambridge practice" in response.data
            assert b"Kenya CBC practice" in response.data
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).first()
        course_id, lesson_id = course.id, course.lessons[0].id
    preview = client.get(f"/course/{course_id}/preview/{lesson_id}")
    assert preview.status_code == 200
    assert b"FREE PREVIEW" in preview.data
    assert b"Understanding fractions" in preview.data
    pdf = client.get(
        f"/course/{course_id}/preview/{lesson_id}/resources.pdf"
    )
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"
    assert pdf.data.startswith(b"%PDF-1.4")


def test_healthz_does_not_trigger_database_bootstrap():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DEMO_MODE": False,
    })
    response = app.test_client().get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
    assert "curriculum_content_ready" not in app.extensions


def test_seeded_lesson_has_instant_practice_with_explanation(client):
    login(client)
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).one()
        lesson = course.lessons[0]
        course_id, lesson_id = course.id, lesson.id
    response = client.get(f"/course/{course_id}/lesson/{lesson_id}")
    assert response.status_code == 200
    assert b"Check Your Understanding (Instant Practice)" in response.data
    assert b"data-explanation=" in response.data
    assert b"Use a common denominator of 4" in response.data


def test_lesson_tabs_surface_free_samples_and_a_five_question_drill(client):
    login(client)
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).one()
        course_id, lesson_id = course.id, course.lessons[0].id
    response = client.get(f"/course/{course_id}/lesson/{lesson_id}")
    assert response.status_code == 200
    assert b"FREE SAMPLE NOTES" in response.data
    assert b"Worked Past Paper Preview" in response.data
    assert b"5-Question Quick Drill" in response.data
    assert response.data.count(b'class="quick-drill-item"') == 5
    assert b"Video Tutorial" in response.data
    assert b"panel-resources" in response.data


def test_seeder_restores_missing_practice_questions_without_duplicate_rows(client):
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).one()
        missing = QuizQuestion.query.filter_by(
            course_id=course.id, question_text="What is 1/2 + 1/4?"
        ).one()
        question_count = QuizQuestion.query.count()
        db.session.delete(missing)
        db.session.commit()
        seed_curriculum_data()
        assert QuizQuestion.query.count() == question_count
        assert QuizQuestion.query.filter_by(
            course_id=course.id, question_text="What is 1/2 + 1/4?"
        ).count() == 1


def test_apply_additive_schema_updates_translates_datetime_for_postgresql():
    definition = "subscription_expires_at DATETIME"
    assert additive_column_definition(
        definition, "postgresql"
    ) == "subscription_expires_at TIMESTAMP"
    assert additive_column_definition(
        definition, "sqlite"
    ) == definition


@pytest.mark.parametrize("curriculum", ["Cambridge International", "Kenya CBC"])
def test_guest_can_complete_five_question_diagnostic(client, curriculum):
    start = client.get("/practice", query_string={"curriculum": curriculum})
    assert start.status_code == 200
    assert b"5-Question Diagnostic Practice" in start.data
    assert start.data.count(b"QUESTION ") == 5

    with client.application.app_context():
        questions = QuizQuestion.query.join(Course).filter(
            Course.curriculum == curriculum,
            Course.is_published.is_(True),
        ).order_by(Course.id, QuizQuestion.id).limit(5).all()
        answers = {
            f"question_{question.id}": question.correct_option
            for question in questions
        }
    response = client.post(
        "/practice",
        data={"curriculum": curriculum, **answers},
    )
    assert response.status_code == 200
    assert b"100%" in response.data
    assert b"Topic mastery" in response.data
    assert b"Create a Free Learner Account" in response.data


@pytest.mark.parametrize(
    "database_url",
    [
        "postgres://user:password@database.example.test/app",
        "postgresql://user:password@database.example.test/app",
    ],
)
def test_postgres_url_normalization_and_pool_settings(monkeypatch, database_url):
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
    })
    assert app.config["SQLALCHEMY_DATABASE_URI"] == (
        "postgresql+psycopg://user:password@database.example.test/app"
    )
    assert app.config["SQLALCHEMY_ENGINE_OPTIONS"] == {
        "pool_pre_ping": True,
        "pool_recycle": 280,
    }


def test_demo_mode_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DEMO_MODE", raising=False)
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
    })
    assert app.config["DEMO_MODE"] is False


def test_production_startup_requires_database_and_admin_credentials(monkeypatch):
    for key in ("DATABASE_URL", "SECRET_KEY", "ADMIN_EMAIL", "ADMIN_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(RuntimeError, match="missing required environment variables"):
        create_app({"APP_ENV": "production"})


def test_production_rejects_demo_mode(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://db.example.test/app")
    monkeypatch.setenv("SECRET_KEY", "s" * 48)
    monkeypatch.setenv("ADMIN_EMAIL", "admin@example.test")
    monkeypatch.setenv("ADMIN_PASSWORD", "a" * 20)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    with pytest.raises(RuntimeError, match="DEMO_MODE must remain disabled"):
        create_app({"APP_ENV": "production", "DEMO_MODE": True})


def test_init_db_bootstraps_environment_configured_admin():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DEMO_MODE": False,
        "ADMIN_EMAIL": "bootstrap.admin@example.test",
        "ADMIN_PASSWORD": "A-very-strong-admin-password",
    })
    with app.app_context():
        admin = User.query.filter_by(email="bootstrap.admin@example.test").one()
        assert admin.role == "admin"
        assert admin.check_password("A-very-strong-admin-password")
    response = app.test_client().post(
        "/login",
        data={
            "email": "bootstrap.admin@example.test",
            "password": "A-very-strong-admin-password",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    result = app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code == 0
    with app.app_context():
        admin = User.query.filter_by(email="bootstrap.admin@example.test").one()
        assert admin.role == "admin"
        assert admin.check_password("A-very-strong-admin-password")


def test_startup_sync_promotes_existing_admin_email_and_allows_login(tmp_path):
    database_uri = f"sqlite:///{tmp_path / 'admin-startup-sync.db'}"
    initial_app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": database_uri,
        "DEMO_MODE": False,
        "ADMIN_EMAIL": "",
        "ADMIN_PASSWORD": "",
    })
    with initial_app.app_context():
        db.create_all()
        existing_user = User(
            full_name="Previously Registered",
            email="configured.admin@example.test",
            role="student",
        )
        existing_user.set_password("Old-account-password")
        db.session.add(existing_user)
        db.session.commit()
        db.session.remove()
        db.engine.dispose()

    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": database_uri,
        "DEMO_MODE": False,
        "ADMIN_EMAIL": "CONFIGURED.ADMIN@example.test",
        "ADMIN_PASSWORD": "Updated-admin-password",
    })
    with app.app_context():
        administrator = User.query.filter_by(
            email="configured.admin@example.test"
        ).one()
        assert administrator.role == "admin"
        assert administrator.check_password("Updated-admin-password")
        assert not administrator.check_password("Old-account-password")

    client = app.test_client()
    rejected_old_password = client.post("/login", data={
        "email": "configured.admin@example.test",
        "password": "Old-account-password",
    })
    assert b"Email or password was not recognised." in rejected_old_password.data
    response = client.post("/login", data={
        "email": "configured.admin@example.test",
        "password": "Updated-admin-password",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert client.get("/admin/approvals").status_code == 200


def test_student_can_complete_lesson_and_submit_exam(client):
    login(client)
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).first()
        lesson = course.lessons[0]
        question = course.questions[0]
        course_id, lesson_id, question_id = course.id, lesson.id, question.id
    lesson_response = client.post(f"/lesson/{lesson_id}/complete", follow_redirects=True)
    assert lesson_response.status_code == 200
    response = client.get(f"/course/{course_id}/exam")
    assert response.status_code == 200
    response = client.post(
        f"/course/{course_id}/exam",
        data={f"question_{question_id}": "B"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"EXAM COMPLETE" in response.data
    with client.application.app_context():
        attempt = ExamAttempt.query.order_by(ExamAttempt.id.desc()).first()
        assert attempt.score_percent == 10
        assert attempt.total_questions == 10


def test_parent_report_only_available_to_parent(client):
    response = client.get("/parent")
    assert response.status_code == 302
    login(client, "parent@eliterevision.test")
    response = client.get("/parent")
    assert response.status_code == 200
    assert b"Amani Learner" in response.data


def test_lesson_pdf_is_downloadable(client):
    login(client)
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).first()
        course_id, lesson_id = course.id, course.lessons[0].id
    response = client.get(
        f"/course/{course_id}/lesson/{lesson_id}/resources.pdf"
    )
    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    assert response.data.startswith(b"%PDF-1.4")


def test_expired_exam_attempt_is_not_graded(client):
    login(client)
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).first()
        course_id, question_id = course.id, course.questions[0].id
    client.get(f"/course/{course_id}/exam")
    with client.session_transaction() as browser_session:
        browser_session[f"exam_started_{course_id}"] = (
            datetime.now(timezone.utc) - timedelta(minutes=31)
        ).timestamp()
    response = client.post(
        f"/course/{course_id}/exam",
        data={f"question_{question_id}": "B"},
    )
    assert response.status_code == 200
    assert b"TIME IS UP" in response.data
    assert b"0%" in response.data
    with client.application.app_context():
        latest = ExamAttempt.query.order_by(ExamAttempt.id.desc()).first()
        assert latest.score_percent == 0


def test_course_content_requires_enrollment(client):
    with client.application.app_context():
        science = Course.query.filter_by(
            title="Lower Secondary Combined Science: Cells, Matter & Forces"
        ).first()
        science_id = science.id
        lesson_id = science.lessons[0].id
    login(client)
    response = client.get(f"/course/{science_id}/lesson/{lesson_id}")
    assert response.status_code == 403


def test_signup_and_enroll(client):
    response = client.post("/signup", data={
        "full_name": "New Learner",
        "email": "new@example.test",
        "password": "SecurePass123",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"New" in response.data
    with client.application.app_context():
        learner = User.query.filter_by(email="new@example.test").first()
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).first()
        course_id = course.id
        assert learner.role == "student"
    response = client.post(f"/course/{course_id}/enroll", follow_redirects=True)
    assert response.status_code == 200
    assert b"Fractions" in response.data


def test_tutor_directory_and_timezone_booking(client):
    login(client)
    directory = client.get("/tutors")
    assert directory.status_code == 200
    assert b"Verified 1-on-1 tutors" in directory.data
    assert b"4 verified educators" in directory.data
    assert b"TSC profile:" in directory.data
    assert b"learner reviews" in directory.data
    assert b"Mon" in directory.data
    assert b"PST (USA/Canada)" in directory.data
    with client.application.app_context():
        seeded_tutors = Tutor.query.filter_by(verified=True).all()
        assert len(seeded_tutors) == 4
        assert {tutor.timezone for tutor in seeded_tutors} == {
            "Africa/Nairobi", "Europe/London", "America/New_York", "Asia/Dubai"
        }
        assert all(tutor.rating >= 4.5 and tutor.review_count > 0 for tutor in seeded_tutors)
        tutor = Tutor.query.filter_by(verified=True).first()
        tutor_id = tutor.id
    local_start = (datetime.now() + timedelta(days=3)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    response = client.post("/tutors/book", data={
        "tutor_id": str(tutor_id),
        "student_timezone": "America/Los_Angeles",
        "scheduled_local": local_start.strftime("%Y-%m-%dT%H:%M"),
        "duration_minutes": "60",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Your session with David Tutor is confirmed" in response.data
    with client.application.app_context():
        booking = TuitionBooking.query.one()
        assert booking.student_timezone == "America/Los_Angeles"
        assert booking.scheduled_utc.hour == (local_start.hour + 8) % 24
        assert booking.meeting_link.startswith("https://meet.jit.si/EliteRevision-")


def test_tutor_booking_rejects_time_conflicts(client):
    login(client)
    with client.application.app_context():
        tutor_id = Tutor.query.filter_by(verified=True).first().id
    local_start = (datetime.now() + timedelta(days=4)).replace(
        hour=11, minute=0, second=0, microsecond=0
    )
    booking_data = {
        "tutor_id": str(tutor_id),
        "student_timezone": "Europe/London",
        "scheduled_local": local_start.strftime("%Y-%m-%dT%H:%M"),
        "duration_minutes": "60",
    }
    assert client.post("/tutors/book", data=booking_data).status_code == 302
    response = client.post("/tutors/book", data=booking_data, follow_redirects=True)
    assert b"already has a session at this time" in response.data
    with client.application.app_context():
        assert TuitionBooking.query.count() == 1


def test_parent_can_book_for_linked_child(client):
    login(client, "parent@eliterevision.test")
    response = client.get("/tutors")
    assert response.status_code == 200
    assert b"Amani Learner" in response.data
    with client.application.app_context():
        tutor_id = Tutor.query.filter_by(verified=True).first().id
        child_id = User.query.filter_by(email="student@eliterevision.test").first().id
    local_start = (datetime.now() + timedelta(days=5)).replace(
        hour=12, minute=0, second=0, microsecond=0
    )
    response = client.post("/tutors/book", data={
        "tutor_id": str(tutor_id),
        "student_id": str(child_id),
        "student_timezone": "Europe/London",
        "scheduled_local": local_start.strftime("%Y-%m-%dT%H:%M"),
        "duration_minutes": "30",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        booking = TuitionBooking.query.one()
        assert booking.student_id == child_id
        assert booking.duration_minutes == 30


def test_learner_portal_filters_materials_and_keeps_quiz_scores(client):
    login(client)
    response = client.get(
        "/dashboard?curriculum=Cambridge%20International&subject=English"
    )
    assert response.status_code == 200
    assert b"Free English starter notes" in response.data
    assert b"Free Mathematics starter notes" not in response.data
    assert b"Book a 1-on-1 Tutor" in response.data
    assert b"My Quiz Scores" in response.data
    assert b"Equivalent &amp; Improper Fractions" in response.data
    assert b"40%" in response.data
    stage_results = client.get("/dashboard?level=Stage%206")
    assert stage_results.status_code == 200
    assert b"Stage 6" in stage_results.data
    assert b"Algebraic Expressions" not in stage_results.data


def test_learner_dashboard_is_a_clean_material_catalogue(client):
    login(client)
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert b'name="curriculum"' in response.data
    assert b'name="level"' in response.data
    assert b'name="subject"' in response.data
    assert b"PDF Notes" in response.data
    assert b"Video Tutorial" in response.data
    assert b"Practice Quiz" in response.data
    assert b"Open Material" in response.data
    assert b"Recommended revision" not in response.data


def test_quiz_score_history_shows_updated_result_without_revision_widgets(client):
    login(client)
    with client.application.app_context():
        lesson = Lesson.query.filter(
            Lesson.title.like("%Equivalent & Improper Fractions%")
        ).first()
        latest_attempt = ExamAttempt.query.filter_by(lesson_id=lesson.id).first()
        latest_attempt.score_percent = 80
        latest_attempt.completed_at = datetime.now(timezone.utc) + timedelta(seconds=1)
        db.session.commit()
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert b"My Quiz Scores" in response.data
    assert b"80%" in response.data
    assert b"Recommended revision" not in response.data


def test_demo_role_switcher_and_disabled_mode(client):
    assert client.application.config["DEMO_MODE"] is False
    response = client.get("/")
    assert b"Prototype" not in response.data
    client.application.config["DEMO_MODE"] = True
    response = client.get("/demo-view/learner", follow_redirects=True)
    assert response.status_code == 200
    assert b"Hello, Amani" in response.data

    client.application.config["DEMO_MODE"] = False
    assert client.get("/demo-view/parent").status_code == 404


def test_init_db_does_not_seed_demo_content_by_default():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DEMO_MODE": False,
    })
    runner = app.test_cli_runner()
    result = runner.invoke(args=["init-db"])
    assert result.exit_code == 0
    with app.app_context():
        assert User.query.count() == 0
        courses = Course.query.order_by(Course.id).all()
        assert len(courses) == 6
        assert all(course.is_published and course.lessons for course in courses)
        assert sum(len(course.questions) for course in courses) >= 18
    result = runner.invoke(args=["seed-demo"])
    assert result.exit_code != 0


def test_parent_can_create_child_and_link_existing_student(client):
    login(client, "parent@eliterevision.test")
    response = client.post("/parent/children", data={
        "full_name": "Child Account",
        "email": "child@example.test",
        "password": "SecurePassword123",
        "timezone": "Europe/London",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        child = User.query.filter_by(email="child@example.test").first()
        assert child.parent_id is not None
        assert child.student_link_code
        assert child.check_password("SecurePassword123")

    with client.application.app_context():
        existing = User(
            full_name="Existing Learner",
            email="existing@example.test",
            role="student",
            student_link_code="safe-existing-code",
        )
        existing.set_password("SecurePassword123")
        db.session.add(existing)
        db.session.commit()
    response = client.post("/parent/link-student", data={
        "student_link_code": "safe-existing-code",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        existing = User.query.filter_by(email="existing@example.test").first()
        parent = User.query.filter_by(email="parent@eliterevision.test").first()
        assert existing.parent_id == parent.id


def test_parent_and_invited_admin_can_register(client):
    response = client.post("/register", data={
        "role": "parent",
        "full_name": "Self Registered Parent",
        "email": "self.parent@example.test",
        "password": "SecurePassword123",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        parent = User.query.filter_by(email="self.parent@example.test").first()
        assert parent is not None and parent.role == "parent"
        assert parent.check_password("SecurePassword123")

    client.get("/logout")
    response = client.post("/register", data={
        "role": "admin",
        "full_name": "Uninvited Admin",
        "email": "uninvited.admin@example.test",
        "password": "SecurePassword123",
    }, follow_redirects=True)
    assert b"Administrator registration requires a valid invitation key" in response.data
    with client.application.app_context():
        assert User.query.filter_by(email="uninvited.admin@example.test").first() is None

    client.application.config["ADMIN_REGISTRATION_KEY"] = "private-invitation"
    response = client.post("/register", data={
        "role": "admin",
        "full_name": "Invited Admin",
        "email": "invited.admin@example.test",
        "password": "SecurePassword123",
        "admin_registration_key": "private-invitation",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        administrator = User.query.filter_by(email="invited.admin@example.test").first()
        assert administrator is not None and administrator.role == "admin"


def test_register_tutor_pending_admin_verification(client):
    response = client.post("/register", data={
        "role": "tutor",
        "full_name": "New Tutor",
        "email": "new.tutor@example.test",
        "password": "SecurePassword123",
        "timezone": "Africa/Nairobi",
        "curriculum": "Kenya CBC",
        "subjects": "English, Mathematics",
        "tsc_credentials": "TSC-12345",
        "hourly_rate_usd": "18",
        "hourly_rate_kes": "2300",
        "meeting_platform": "Jitsi",
        "is_available": "on",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        tutor = Tutor.query.filter_by(full_name="New Tutor").first()
        assert tutor is not None and not tutor.verified
        tutor_id = tutor.id
        user = User.query.filter_by(email="new.tutor@example.test").first()
        assert user.role == "tutor" and user.check_password("SecurePassword123")

    client.get("/logout")
    login(client, "admin@eliterevision.test")
    response = client.post(
        f"/admin/tutors/{tutor_id}/verify",
        data={"verification_notes": "Credentials checked"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    with client.application.app_context():
        assert db.session.get(Tutor, tutor_id).verified


def test_edtech_mock_seed_is_idempotent_and_routes_roles(client):
    seed_edtech_demo_data()
    seed_edtech_demo_data()

    with client.application.app_context():
        baraka = User.query.filter_by(email="baraka.cbc@demo-edu.co.ke").one()
        maya = User.query.filter_by(email="maya.igcse@demo-edu.co.ke").one()
        grace = User.query.filter_by(email="grace.parent@demo-edu.co.ke").one()
        kelvin = User.query.filter_by(email="kelvin.tutor@demo-edu.co.ke").one()
        school_admin = User.query.filter_by(
            email="admin@nyandarua-academy.ac.ke"
        ).one()
        school_teacher = User.query.filter_by(
            email="s.otieno@nyandarua-academy.ac.ke"
        ).one()
        system_admin = User.query.filter_by(
            email="sysadmin@demo-edu.co.ke"
        ).one()
        assert baraka.curriculum == "KENYA_CBC"
        assert baraka.grade_level == "Grade 8"
        assert baraka.parent_id == grace.id
        assert maya.curriculum == "CAMBRIDGE_IGCSE"
        assert maya.grade_level == "Year 10"
        assert maya.exam_centre_access
        assert kelvin.role == "tutor"
        assert Tutor.query.filter_by(user_id=kelvin.id).one().verified
        assert school_admin.role == "school_admin"
        assert school_teacher.role == "school_teacher"
        assert school_admin.school_id == school_teacher.school_id
        assert school_admin.school.student_limit == 250
        assert school_admin.school.is_active
        assert system_admin.role == "system_admin"
        assert Subscription.query.filter_by(student_id=baraka.id).one().status == "active"
        assert Subscription.query.filter_by(student_id=maya.id).one().status == "active"
        assert PaymentSubmission.query.filter_by(
            transaction_code="MPESA-PARENT-2026"
        ).one().status == "approved"
        assert SchoolPayment.query.filter_by(
            school_id=school_admin.school_id,
            method="Card",
        ).one().status == "approved"
        assert baraka.check_password("Learn@2026!")
        assert grace.check_password("Parent@2026!")

    login_redirects = (
        ("baraka.cbc@demo-edu.co.ke", "Learn@2026!", "/dashboard"),
        ("grace.parent@demo-edu.co.ke", "Parent@2026!", "/parent"),
        ("kelvin.tutor@demo-edu.co.ke", "Tutor@2026!", "/tutor/studio"),
        ("admin@nyandarua-academy.ac.ke", "School@2026!", "/school-admin"),
        ("s.otieno@nyandarua-academy.ac.ke", "Teach@2026!", "/school-admin"),
        ("sysadmin@demo-edu.co.ke", "Root@2026!", "/admin"),
    )
    for email, password, redirect in login_redirects:
        response = client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert response.location.endswith(redirect)
        client.post("/logout")

    login(client, "sysadmin@demo-edu.co.ke", "Root@2026!")
    assert client.get("/admin/payments").status_code == 200
    client.post("/logout")
    login(client, "s.otieno@nyandarua-academy.ac.ke", "Teach@2026!")
    assert client.get("/school-admin").status_code == 200


def test_tutor_trust_pipeline_cv_fee_admin_approval_and_public_badges(client):
    login(client, "tutor@eliterevision.test")
    upload = client.post(
        "/tutor/profile",
        data={
            "action": "upload_documents",
            "cv_file": (BytesIO(b"PK\x03\x04cv contents"), "cv.docx"),
            "certificate_file": (
                BytesIO(b"%PDF-certificate contents"),
                "certificate.pdf",
            ),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert upload.status_code == 200
    with client.application.app_context():
        tutor = Tutor.query.filter_by(
            user_id=User.query.filter_by(email="tutor@eliterevision.test").one().id
        ).one()
        assert tutor.cv_object_key.startswith("uploads/tutor-docs/")
        assert tutor.certificate_object_key.startswith("uploads/tutor-docs/")
        assert os.path.isfile(os.path.join(
            client.application.static_folder, tutor.cv_object_key
        ))
        assert os.path.isfile(os.path.join(
            client.application.static_folder, tutor.certificate_object_key
        ))
        tutor_id = tutor.id

    fee = client.post(
        "/tutor/profile",
        data={
            "action": "submit_fee",
            "commitment_fee_reference": "MPESA-ABC123",
            "commitment_fee_amount": "2500",
        },
        follow_redirects=True,
    )
    assert fee.status_code == 200
    with client.application.app_context():
        tutor = db.session.get(Tutor, tutor_id)
        assert tutor.commitment_fee_status == "pending"
        assert tutor.commitment_fee_reference == "MPESA-ABC123"

    client.post("/logout")
    login(client, "admin@eliterevision.test")
    approved = client.post(
        f"/admin/tutors/{tutor_id}/approve-fee",
        follow_redirects=True,
    )
    assert approved.status_code == 200
    verified = client.post(
        f"/admin/tutors/{tutor_id}/verify",
        data={
            "is_verified": "on",
            "cv_screened": "on",
            "tsc_academic_verified": "on",
            "fee_verified": "on",
            "verification_notes": "Documents and fee checked",
        },
        follow_redirects=True,
    )
    assert verified.status_code == 200
    with client.application.app_context():
        tutor = db.session.get(Tutor, tutor_id)
        assert tutor.verified
        assert tutor.cv_screened
        assert tutor.tsc_academic_verified
        assert tutor.fee_verified
        assert tutor.commitment_fee_status == "paid"
        tutor.intro_video_url = "https://www.youtube-nocookie.com/embed/abc123"
        student = User.query.filter_by(email="student@eliterevision.test").one()
        db.session.add(TuitionBooking(
            tutor_id=tutor.id,
            student_id=student.id,
            subject="Mathematics",
            scheduled_utc=datetime.now(timezone.utc).replace(tzinfo=None),
            student_timezone="Africa/Nairobi",
            status="completed",
        ))
        db.session.commit()

    admin_documents = client.get(f"/admin/tutors/{tutor_id}/documents/cv")
    assert admin_documents.status_code == 200
    assert admin_documents.data.startswith(b"PK\x03\x04")
    client.post("/logout")
    login(client)
    directory = client.get("/tutors")
    assert directory.status_code == 200
    assert b"CV Screened" in directory.data
    assert b"TSC/Academic Verified" in directory.data
    assert b"Fee Verified" in directory.data
    assert b"Watch tutor intro video" in directory.data
    assert b"1</strong> completed sessions" in directory.data


def test_tutor_review_requires_completed_verified_booking(client):
    login(client)
    with client.application.app_context():
        tutor = Tutor.query.filter_by(verified=True).first()
        student = User.query.filter_by(email="student@eliterevision.test").one()
        booking = TuitionBooking(
            tutor_id=tutor.id,
            student_id=student.id,
            subject="Mathematics",
            scheduled_utc=datetime.now(timezone.utc).replace(tzinfo=None),
            student_timezone="Africa/Nairobi",
            status="confirmed",
        )
        db.session.add(booking)
        db.session.commit()
        booking_id = booking.id

    incomplete = client.post(
        "/tutors/reviews",
        data={"booking_id": str(booking_id), "rating": "5", "comment": "Helpful"},
    )
    assert incomplete.status_code == 409

    with client.application.app_context():
        booking = db.session.get(TuitionBooking, booking_id)
        booking.status = "completed"
        booking.tutor.verified = False
        db.session.commit()
    unverified = client.post(
        "/tutors/reviews",
        data={"booking_id": str(booking_id), "rating": "5", "comment": "Helpful"},
    )
    assert unverified.status_code == 409

    with client.application.app_context():
        booking = db.session.get(TuitionBooking, booking_id)
        booking.tutor.verified = True
        db.session.commit()
    db.session.expire_all()
    submitted = client.post(
        "/tutors/reviews",
        data={"booking_id": str(booking_id), "rating": "5", "comment": "Helpful"},
        follow_redirects=True,
    )
    assert submitted.status_code == 200, submitted.data
    with client.application.app_context():
        review = TutorReview.query.filter_by(booking_id=booking_id).one()
        assert review.rating == 5
        assert review.comment == "Helpful"
        assert review.tutor.review_count > 0
        assert 1 <= review.tutor.rating <= 5
    duplicate = client.post(
        "/tutors/reviews",
        data={"booking_id": str(booking_id), "rating": "4", "comment": "Again"},
    )
    assert duplicate.status_code == 409


def test_portal_navigation_and_footer_links_are_present(client):
    response = client.get("/")
    assert response.status_code == 200
    for label, href in (
        (b">Home</a>", b'href="/"'),
        (b">Cambridge</a>", b'href="/cambridge"'),
        (b">CBC</a>", b'href="/cbc"'),
        (b">Live Tutors</a>", b'href="/tutors"'),
        (b">For Schools</a>", b'href="/schools"'),
        (b"Pricing &amp; Payments", b'href="/pricing"'),
        (b"Cambridge International", b'href="/cambridge"'),
        (b"Kenya CBC", b'href="/cbc"'),
        (b"Examination Centre", b'href="/exams"'),
        (b"Live Online Tutors", b'href="/tutors"'),
        (b"Learner &amp; Parent Login", b'href="/login"'),
        (b"Tutor Creator Studio", b'href="/tutor/studio"'),
        (b"School Admin &amp; Onboarding", b'href="/schools"'),
        (b"School Workspace Login", b'href="/school-admin"'),
        (b"System Admin Dashboard", b'href="/admin"'),
        (b"Plans &amp; Pricing", b'href="/pricing"'),
        (b"Subscribe / Pay Now", b'href="/subscribe"'),
    ):
        assert label in response.data
        assert href in response.data
    assert b"Open your learning portal or create an account" in response.data
    assert b"Register a school or open your admin workspace" in response.data
    assert b"Compare subscriptions or continue to secure checkout" in response.data


def test_pricing_and_checkout_show_individual_and_school_payment_options(client):
    pricing = client.get("/pricing")
    assert pricing.status_code == 200
    for label in (
        b"INDIVIDUAL LEARNERS &amp; DIASPORA FAMILIES",
        b"Basic plan",
        b"Standard",
        b"Diaspora 1-on-1 Tuition",
        b"SCHOOL SUBSCRIPTION TIERS",
        b"Starter School",
        b"Campus Pro",
        b"Enterprise",
        b"Termly:",
        b"Annual:",
        b"Paybill",
        b"522522",
        b"7971204",
        b"Card",
        b"PayPal",
    ):
        assert label in pricing.data
    assert b'href="/subscribe"' in pricing.data
    assert b'href="/schools"' in pricing.data

    login(client)
    checkout = client.get("/subscribe")
    assert checkout.status_code == 200
    for label in (
        b"Select a plan",
        b"payment_method",
        b"M-Pesa Paybill",
        b"Card / IntaSend",
        b"PayPal",
        b"transaction_code",
        b"522522",
        b"7971204",
        b"SCHOOL SUBSCRIPTION TIERS",
        b"Campus Pro",
        b"Enterprise",
        b"Register or manage a school",
    ):
        assert label in checkout.data
    assert b' href="/schools"' in checkout.data


def test_admin_can_create_course_lesson_question_and_pdf(client):
    login(client, "admin@eliterevision.test")
    response = client.post("/admin/courses", data={
        "title": "New CBC Mathematics",
        "curriculum": "Kenya CBC",
        "level": "Grade 7",
        "subject": "Mathematics",
        "price_usd": "10",
        "price_kes": "1250",
        "is_published": "on",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        course = Course.query.filter_by(title="New CBC Mathematics").first()
        course_id = course.id
        assert course.is_published
    response = client.post(
        f"/content/course/{course_id}/lessons",
        data={
            "title": "Decimals",
            "objectives": "Compare decimals\nRound decimals",
            "notes_html": "<script>alert(1)</script><p>Place value matters.</p>",
            "examples_html": "<p>Example: 0.5 = 0.50</p>",
            "pdf_file": (BytesIO(b"%PDF-1.4\nlesson pack"), "revision.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    with client.application.app_context():
        lesson = Lesson.query.filter_by(title="Decimals").first()
        lesson_id = lesson.id
        assert lesson.objectives_json == ["Compare decimals", "Round decimals"]
        assert "<script>" not in lesson.notes_html
        assert lesson.pdf_data.startswith(b"%PDF-1.4")
    response = client.post(f"/content/lesson/{lesson_id}/questions", data={
        "question_text": "Which is greater?",
        "option_a": "0.5",
        "option_b": "0.05",
        "option_c": "0.005",
        "option_d": "0.0005",
        "correct_option": "A",
        "explanation": "Compare tenths.",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        question = QuizQuestion.query.filter_by(lesson_id=lesson_id).first()
        assert question.correct_option == "A"
        course_id = question.course_id
    client.get("/logout")
    login(client)
    client.post(f"/course/{course_id}/enroll")
    response = client.get(f"/course/{course_id}/exam")
    assert response.status_code == 200
    response = client.post(
        f"/course/{course_id}/exam",
        data={f"question_{question.id}": "A"},
    )
    assert response.status_code == 200
    assert b"100%" in response.data


def test_system_admin_user_course_and_payment_crud(client):
    with client.application.app_context():
        system_admin = User(
            full_name="System Admin",
            email="system.admin@example.test",
            role="system_admin",
            is_active=True,
        )
        system_admin.set_password("Root@2026!")
        db.session.add(system_admin)
        db.session.commit()
        system_admin_id = system_admin.id

    login(client, "system.admin@example.test", "Root@2026!")
    create_user = client.post(
        "/admin/users",
        data={
            "action": "create",
            "full_name": "CRUD Learner",
            "email": "crud.learner@example.test",
            "role": "student",
            "curriculum": "KENYA_CBC",
            "grade_level": "Grade 8",
            "exam_centre_access": "on",
            "is_active": "on",
            "password": "Learn@2026!",
        },
        follow_redirects=True,
    )
    assert create_user.status_code == 200
    with client.application.app_context():
        learner = User.query.filter_by(email="crud.learner@example.test").one()
        learner_id = learner.id
        assert learner.check_password("Learn@2026!")
        assert learner.exam_centre_access

    edit_user = client.post(
        "/admin/users",
        data={
            "action": "edit",
            "user_id": str(learner_id),
            "full_name": "CRUD Learner Updated",
            "email": "crud.learner@example.test",
            "role": "student",
            "curriculum": "CAMBRIDGE_IGCSE",
            "grade_level": "Year 10",
            "exam_centre_access": "on",
            "is_active": "on",
            "password": "",
        },
        follow_redirects=True,
    )
    assert edit_user.status_code == 200
    with client.application.app_context():
        learner = db.session.get(User, learner_id)
        assert learner.full_name == "CRUD Learner Updated"
        assert learner.curriculum == "CAMBRIDGE_IGCSE"
        assert learner.grade_level == "Year 10"

    suspend = client.post(
        "/admin/users",
        data={
            "action": "edit",
            "user_id": str(learner_id),
            "full_name": "CRUD Learner Updated",
            "email": "crud.learner@example.test",
            "role": "student",
            "curriculum": "CAMBRIDGE_IGCSE",
            "grade_level": "Year 10",
            "password": "",
        },
        follow_redirects=True,
    )
    assert suspend.status_code == 200
    with client.application.app_context():
        assert not db.session.get(User, learner_id).is_active

    self_delete = client.post(
        f"/admin/users/{system_admin_id}/delete",
        follow_redirects=True,
    )
    assert self_delete.status_code == 200
    with client.application.app_context():
        assert db.session.get(User, system_admin_id) is not None

    delete_user = client.post(
        f"/admin/users/{learner_id}/delete",
        follow_redirects=True,
    )
    assert delete_user.status_code == 200
    with client.application.app_context():
        assert db.session.get(User, learner_id) is None

    course_create = client.post(
        "/admin/courses",
        data={
            "title": "CRUD Cambridge Mathematics",
            "slug": "crud-cambridge-mathematics",
            "curriculum": "Cambridge International",
            "level": "Year 10",
            "academic_band": "IGCSE (Grades 10–11)",
            "subject": "Mathematics",
            "summary": "A CRUD test course.",
            "price_usd": "10",
            "price_kes": "1200",
            "exam_mode": "on",
            "is_published": "on",
        },
        follow_redirects=True,
    )
    assert course_create.status_code == 200
    with client.application.app_context():
        course = Course.query.filter_by(
            slug="crud-cambridge-mathematics"
        ).one()
        course_id = course.id
        assert course.exam_mode and course.is_published

    course_edit = client.post(
        f"/admin/courses/{course_id}/edit",
        data={
            "title": "Updated CRUD Cambridge Mathematics",
            "slug": "crud-cambridge-mathematics",
            "curriculum": "Cambridge International",
            "level": "Year 11",
            "academic_band": "IGCSE (Grades 10–11)",
            "subject": "Mathematics",
            "summary": "Updated summary.",
            "price_usd": "12",
            "price_kes": "1500",
            "exam_mode": "on",
        },
        follow_redirects=True,
    )
    assert course_edit.status_code == 200
    with client.application.app_context():
        course = db.session.get(Course, course_id)
        assert course.title == "Updated CRUD Cambridge Mathematics"
        assert course.level == "Year 11"
        assert not course.is_published

    publish = client.post(
        f"/admin/courses/{course_id}/publish",
        follow_redirects=True,
    )
    assert publish.status_code == 200
    with client.application.app_context():
        assert db.session.get(Course, course_id).is_published

    lesson_create = client.post(
        f"/content/course/{course_id}/lessons",
        data={
            "title": "CRUD Lesson",
            "objectives": "Understand algebra",
            "notes_html": "<p>Lesson notes</p>",
            "examples_html": "<p>Worked example</p>",
        },
        follow_redirects=True,
    )
    assert lesson_create.status_code == 200
    with client.application.app_context():
        lesson = Lesson.query.filter_by(
            course_id=course_id, title="CRUD Lesson"
        ).one()
        lesson_id = lesson.id

    lesson_edit = client.post(
        f"/content/lesson/{lesson_id}/edit",
        data={
            "title": "Updated CRUD Lesson",
            "objectives": "Solve equations",
            "notes_html": "<p>Updated notes</p>",
            "examples_html": "<p>Updated example</p>",
            "video_url": "https://www.youtube.com/watch?v=abc123",
            "pdf_url": "",
        },
        follow_redirects=True,
    )
    assert lesson_edit.status_code == 200
    with client.application.app_context():
        lesson = db.session.get(Lesson, lesson_id)
        assert lesson.title == "Updated CRUD Lesson"
        assert lesson.video_url == "https://www.youtube.com/watch?v=abc123"

    lesson_delete = client.post(
        f"/content/lesson/{lesson_id}/delete",
        follow_redirects=True,
    )
    assert lesson_delete.status_code == 200
    with client.application.app_context():
        assert db.session.get(Lesson, lesson_id) is None

    course_delete = client.post(
        f"/admin/courses/{course_id}/delete",
        follow_redirects=True,
    )
    assert course_delete.status_code == 200
    with client.application.app_context():
        assert db.session.get(Course, course_id) is None

    with client.application.app_context():
        student_id = User.query.filter_by(
            email="student@eliterevision.test"
        ).one().id
    manual_payment = client.post(
        "/admin/payments/manual",
        data={
            "target_type": "learner",
            "target_id": str(student_id),
            "plan_key": "standard",
            "payment_method": "M-Pesa",
            "currency": "KES",
            "amount": "1500",
            "transaction_code": "CRUD-MPESA-001",
            "status": "pending",
            "admin_notes": "Manual offline payment",
        },
        follow_redirects=True,
    )
    assert manual_payment.status_code == 200
    with client.application.app_context():
        payment = PaymentSubmission.query.filter_by(
            transaction_code="CRUD-MPESA-001"
        ).one()
        payment_id = payment.id
        assert payment.status == "pending"

    approve = client.post(
        f"/admin/payments/{payment_id}/approve",
        follow_redirects=True,
    )
    assert approve.status_code == 200
    with client.application.app_context():
        payment = db.session.get(PaymentSubmission, payment_id)
        subscription = Subscription.query.filter_by(
            student_id=payment.student_id
        ).one()
        assert payment.status == "approved"
        assert subscription.status == "active"
        assert subscription.plan_key == "standard"


def test_non_admin_roles_cannot_access_admin_crud(client):
    with client.application.app_context():
        school_teacher = User(
            full_name="School Teacher",
            email="school.teacher@example.test",
            role="school_teacher",
            is_active=True,
        )
        school_teacher.set_password("Teach@2026!")
        db.session.add(school_teacher)
        db.session.commit()
    for email, password in (
        ("student@eliterevision.test", "Learn123!"),
        ("tutor@eliterevision.test", "Learn123!"),
        ("school.teacher@example.test", "Teach@2026!"),
    ):
        login(client, email, password)
        assert client.get("/admin/users").status_code == 403
        assert client.post("/admin/users", data={"action": "create"}).status_code == 403
        client.post("/logout")


def test_mpesa_submission_requires_admin_approval_to_activate_plan(client):
    login(client)
    response = client.post("/subscribe", data={
        "plan_key": "diaspora",
        "payment_method": "mpesa",
        "transaction_code": "QWE12345RT",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        payment = PaymentSubmission.query.one()
        assert payment.status == "pending"
        student_id = payment.student_id
        existing_plan = Subscription.query.filter_by(student_id=student_id).first()
        assert existing_plan.status == "active"
        assert existing_plan.plan_key == "basic"

    client.get("/logout")
    login(client, "admin@eliterevision.test")
    response = client.post(
        f"/admin/payments/{payment.id}/approve",
        follow_redirects=True,
    )
    assert response.status_code == 200
    with client.application.app_context():
        subscription = Subscription.query.filter_by(student_id=student_id).one()
        assert subscription.status == "active"
        assert subscription.plan_key == "diaspora"
        assert PaymentSubmission.query.one().status == "approved"


def test_kenyan_phone_normalization():
    assert normalize_kenyan_phone("0712345678") == "254712345678"
    assert normalize_kenyan_phone("+254712345678") == "254712345678"
    assert normalize_kenyan_phone("254112345678") == "254112345678"
    with pytest.raises(ValueError):
        normalize_kenyan_phone("12345")


def test_intasend_checkout_and_webhook_activation_is_idempotent(client, monkeypatch):
    monkeypatch.setenv("INTASEND_WEBHOOK_CHALLENGE", "test-challenge")
    monkeypatch.setenv("INTASEND_SECRET_KEY", "test-secret")
    client.application.config.update(
        INTASEND_PUBLISHABLE_KEY="publishable",
        INTASEND_SECRET_KEY="test-secret",
        INTASEND_WEBHOOK_CHALLENGE="test-challenge",
        INTASEND_TEST_MODE=True,
    )

    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, json))
        return type("Response", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {
                "invoice_id": "INV-TEST-001",
                "checkout_request_id": "CHK-TEST-001",
            },
        })()

    monkeypatch.setattr("app.requests.post", fake_post)
    login(client, "parent@eliterevision.test")
    checkout = client.post(
        "/parent/checkout",
        data={
            "student_id": str(
                User.query.filter_by(
                    email="student@eliterevision.test"
                ).one().id
            ),
            "plan_key": "standard",
            "billing_period": "monthly",
            "method": "mpesa",
            "phone_number": "0712345678",
        },
    )
    assert checkout.status_code == 200
    api_ref = checkout.get_json()["api_ref"]
    with client.application.app_context():
        payment = PaymentSubmission.query.filter_by(api_ref=api_ref).one()
        assert payment.status == "pending"
        assert payment.phone_number == "254712345678"
        assert payment.provider == "intasend_mpesa"

    webhook = {
        "challenge": "test-challenge",
        "api_ref": api_ref,
        "invoice_id": "INV-TEST-001",
        "state": "COMPLETE",
        "mpesa_reference": "QWE123RTY4",
        "phone_number": "0712345678",
    }
    first = client.post("/webhooks/intasend", json=webhook)
    assert first.status_code == 200
    with client.application.app_context():
        payment = PaymentSubmission.query.filter_by(api_ref=api_ref).one()
        subscription = Subscription.query.filter_by(
            student_id=payment.student_id
        ).one()
        first_expiry = subscription.renews_at
        assert payment.status == "approved"
        assert payment.mpesa_receipt == "QWE123RTY4"
        assert payment.raw_payload
        assert subscription.status == "active"

    second = client.post("/webhooks/intasend", json=webhook)
    assert second.get_json()["status"] == "already_processed"
    with client.application.app_context():
        subscription = Subscription.query.filter_by(
            student_id=payment.student_id
        ).one()
        assert subscription.renews_at == first_expiry

    status = client.get(f"/api/payments/status/{api_ref}")
    assert status.status_code == 200
    assert status.get_json()["status"] == "approved"
    assert calls


def test_intasend_webhook_security_and_failure(client, monkeypatch):
    monkeypatch.setenv("INTASEND_WEBHOOK_CHALLENGE", "correct-challenge")
    client.application.config["INTASEND_WEBHOOK_CHALLENGE"] = "correct-challenge"
    login(client, "parent@eliterevision.test")
    with client.application.app_context():
        student = User.query.filter_by(email="student@eliterevision.test").one()
        payment = PaymentSubmission(
            student_id=student.id,
            plan_key="standard",
            plan_name="Standard",
            amount_usd=12,
            amount_kes=1500,
            currency="KES",
            payment_method="M-Pesa",
            provider="intasend_mpesa",
            api_ref="ER-PAR-SECURITY",
            status="pending",
            billing_period="monthly",
        )
        db.session.add(payment)
        db.session.commit()

    invalid = client.post(
        "/webhooks/intasend",
        json={
            "challenge": "wrong",
            "api_ref": "ER-PAR-SECURITY",
            "state": "COMPLETE",
        },
    )
    assert invalid.status_code == 401
    with client.application.app_context():
        assert PaymentSubmission.query.filter_by(
            api_ref="ER-PAR-SECURITY"
        ).one().status == "pending"

    failed = client.post(
        "/webhooks/intasend",
        json={
            "challenge": "correct-challenge",
            "api_ref": "ER-PAR-SECURITY",
            "state": "FAILED",
            "failed_reason": "Insufficient funds",
        },
    )
    assert failed.status_code == 200
    with client.application.app_context():
        payment = PaymentSubmission.query.filter_by(
            api_ref="ER-PAR-SECURITY"
        ).one()
        assert payment.status == "failed"
        assert payment.failed_reason == "Insufficient funds"


def test_school_intasend_checkout_and_webhook_activation(client, monkeypatch):
    monkeypatch.setenv("INTASEND_WEBHOOK_CHALLENGE", "school-challenge")
    client.application.config.update(
        INTASEND_PUBLISHABLE_KEY="publishable",
        INTASEND_SECRET_KEY="school-secret",
        INTASEND_WEBHOOK_CHALLENGE="school-challenge",
        INTASEND_TEST_MODE=True,
    )

    def fake_post(url, headers, json, timeout):
        return type("Response", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {
                "invoice_id": "INV-SCHOOL-001",
                "checkout_request_id": "CHK-SCHOOL-001",
            },
        })()

    monkeypatch.setattr("app.requests.post", fake_post)
    with client.application.app_context():
        school = School(
            name="Checkout Academy",
            code="CHECKOUT01",
            curriculum_focus="Both",
            student_limit=250,
            max_seats=250,
            is_active=True,
        )
        db.session.add(school)
        db.session.flush()
        administrator = User(
            full_name="Checkout Admin",
            email="checkout.admin@example.test",
            role="school_admin",
            school_id=school.id,
            is_active=True,
        )
        administrator.set_password("School@2026!")
        school.created_by_id = administrator.id
        db.session.add(administrator)
        db.session.commit()

    login(client, "checkout.admin@example.test", "School@2026!")
    checkout = client.post(
        "/school/checkout",
        data={
            "subscription_tier": "Campus Pro",
            "billing_period": "annual",
            "method": "mpesa",
            "phone_number": "0112345678",
        },
    )
    assert checkout.status_code == 200
    api_ref = checkout.get_json()["api_ref"]
    with client.application.app_context():
        payment = SchoolPayment.query.filter_by(api_ref=api_ref).one()
        assert payment.status == "pending"
        assert payment.phone_number == "254112345678"

    webhook = client.post(
        "/webhooks/intasend",
        json={
            "challenge": "school-challenge",
            "api_ref": api_ref,
            "invoice_id": "INV-SCHOOL-001",
            "state": "COMPLETE",
            "mpesa_reference": "SCHOOL123",
        },
    )
    assert webhook.status_code == 200
    with client.application.app_context():
        payment = SchoolPayment.query.filter_by(api_ref=api_ref).one()
        school = db.session.get(School, payment.school_id)
        assert payment.status == "approved"
        assert payment.mpesa_receipt == "SCHOOL123"
        assert school.is_active
        assert school.subscription_tier == "Campus Pro"
        assert school.max_seats == 1500
        assert school.subscription_expires_at is not None
    client.get("/logout")
    login(client)
    assert b"Study materials" in client.get("/dashboard").data


def test_resource_library_free_previews_practice_and_upgrade_gates(client):
    response = client.get("/resources?curriculum=Cambridge%20International")
    assert response.status_code == 200
    assert b"Start revising free." in response.data
    assert b"Free Mathematics starter notes" in response.data
    assert b"Original Mathematics past-paper preview" in response.data

    with client.application.app_context():
        drill = ResourceItem.query.filter_by(
            curriculum="Cambridge International",
            level="Primary (Stages 1–6)",
            subject="Mathematics",
            resource_type="topical_test",
        ).first()
        locked_pack = ResourceItem.query.filter_by(
            curriculum="Cambridge International",
            level="Primary (Stages 1–6)",
            subject="Mathematics",
            is_free=False,
        ).first()
        paper_preview = ResourceItem.query.filter_by(
            curriculum="Cambridge International",
            level="Primary (Stages 1–6)",
            subject="Mathematics",
            resource_type="past_paper",
            is_free=True,
        ).first()
        assert drill and drill.practice_json["correct"] == "A"
        drill_id, locked_id, paper_id = drill.id, locked_pack.id, paper_preview.id

    detail = client.get(f"/resources/{drill_id}")
    assert detail.status_code == 200
    assert b"Which fraction is greater" in detail.data
    answer = client.post(
        f"/resources/{drill_id}/practice", data={"answer": "A"}, follow_redirects=True
    )
    assert answer.status_code == 200
    assert b"Correct" in answer.data
    pdf_response = client.get(f"/resources/{paper_id}/download")
    assert pdf_response.status_code == 200
    assert pdf_response.mimetype == "application/pdf"
    assert pdf_response.data.startswith(b"%PDF-1.4")
    client.post("/logout")
    login(client)
    completion = client.post(
        f"/resources/{drill_id}/complete", follow_redirects=True
    )
    assert completion.status_code == 200
    with client.application.app_context():
        assert ResourceUsage.query.filter_by(resource_id=drill_id).count() == 1

    client.post("/logout")
    locked = client.get(f"/resources/{locked_id}")
    assert locked.status_code == 200
    assert b"Preview first. Unlock when you\xe2\x80\x99re ready." in locked.data
    assert b"Complete original practice papers" not in locked.data
    download = client.get(f"/resources/{locked_id}/download")
    assert download.status_code == 302
    assert "/pricing" in download.location


def test_paid_resource_checkout_webhook_purchase_watermark_and_quota(
    client, monkeypatch
):
    monkeypatch.setenv("INTASEND_WEBHOOK_CHALLENGE", "resource-challenge")
    client.application.config.update(
        INTASEND_PUBLISHABLE_KEY="publishable",
        INTASEND_SECRET_KEY="resource-secret",
        INTASEND_WEBHOOK_CHALLENGE="resource-challenge",
        INTASEND_TEST_MODE=True,
    )

    def fake_post(url, headers, json, timeout):
        return type("Response", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {
                "invoice_id": "INV-RESOURCE-001",
                "checkout_request_id": "CHK-RESOURCE-001",
            },
        })()

    monkeypatch.setattr(app_module.requests, "post", fake_post)

    pdf_buffer = BytesIO()
    pdf_canvas = canvas.Canvas(pdf_buffer)
    pdf_canvas.drawString(72, 720, "Original paid resource")
    pdf_canvas.save()
    pdf_bytes = pdf_buffer.getvalue()
    upload_folder = os.path.join(
        client.application.static_folder, "uploads", "materials"
    )
    os.makedirs(upload_folder, exist_ok=True)
    file_path = os.path.join(upload_folder, "paid-resource.pdf")
    with open(file_path, "wb") as destination:
        destination.write(pdf_bytes)

    try:
        with client.application.app_context():
            tutor_user = User.query.filter_by(
                email="tutor@eliterevision.test"
            ).one()
            resource = ResourceItem(
                author_id=tutor_user.id,
                curriculum="Kenya CBC",
                level="Grade 8",
                grade_level="Grade 8",
                subject="Mathematics",
                title="Paid Algebra Pack",
                resource_type="pdf_notes",
                description="A paid revision pack.",
                content_html="<p>Algebra revision.</p>",
                file_path="uploads/materials/paid-resource.pdf",
                pdf_filename="paid-resource.pdf",
                access_mode="paid_single",
                price_kes=200,
                price_usd=3,
                tutor_share_pct=70,
                watermark_enabled=True,
                max_downloads_per_purchase=1,
                page_count=1,
                is_free=False,
                is_published=True,
            )
            db.session.add(resource)
            db.session.commit()
            resource_id = resource.id

        login(client)
        checkout = client.post(
            f"/resources/{resource_id}/checkout",
            data={
                "method": "mpesa",
                "currency": "KES",
                "phone_number": "0712345678",
            },
        )
        assert checkout.status_code == 200
        api_ref = checkout.get_json()["api_ref"]
        with client.application.app_context():
            payment = PaymentSubmission.query.filter_by(api_ref=api_ref).one()
            assert payment.status == "pending"
            assert payment.plan_key == "resource"

        webhook = client.post(
            "/webhooks/intasend",
            json={
                "challenge": "resource-challenge",
                "api_ref": api_ref,
                "invoice_id": "INV-RESOURCE-001",
                "state": "COMPLETE",
                "mpesa_reference": "RESOURCE123",
            },
        )
        assert webhook.status_code == 200
        with client.application.app_context():
            purchase = ResourcePurchase.query.filter_by(
                resource_id=resource_id
            ).one()
            resource = db.session.get(ResourceItem, resource_id)
            ledger = ResourceSaleLedger.query.filter_by(
                purchase_id=purchase.id
            ).one()
            assert purchase.amount_paid == 200
            assert purchase.tutor_share_amount == 140
            assert purchase.platform_fee_amount == 60
            assert purchase.max_downloads == 1
            assert resource.sales_count == 1
            assert ledger.amount_kes == 140
            assert ledger.platform_fee_kes == 60

        second_webhook = client.post(
            "/webhooks/intasend",
            json={
                "challenge": "resource-challenge",
                "api_ref": api_ref,
                "invoice_id": "INV-RESOURCE-001",
                "state": "COMPLETE",
                "mpesa_reference": "RESOURCE123",
            },
        )
        assert second_webhook.get_json()["status"] == "already_processed"
        with client.application.app_context():
            assert ResourcePurchase.query.filter_by(
                resource_id=resource_id
            ).count() == 1
            assert db.session.get(ResourceItem, resource_id).sales_count == 1

        download = client.get(f"/resources/{resource_id}/download")
        assert download.status_code == 200
        assert download.mimetype == "application/pdf"
        assert download.headers["Cache-Control"] == "no-store"
        assert PdfReader(BytesIO(download.data)).pages
        with client.application.app_context():
            purchase = ResourcePurchase.query.filter_by(
                resource_id=resource_id
            ).one()
            assert purchase.download_count == 1
            assert purchase.last_downloaded_at is not None

        exhausted = client.get(f"/resources/{resource_id}/download")
        assert exhausted.status_code == 403
        assert b"Download limit" in exhausted.data

        watermarked = watermark_pdf(
            pdf_bytes,
            "Licensed to Test User • Ref #1 • Download 1/5 • Elite Revision",
        )
        assert PdfReader(watermarked).pages
    finally:
        if os.path.isfile(file_path):
            os.remove(file_path)


def test_admin_resource_manager_create_edit_reset_and_delete(client):
    login(client, "admin@eliterevision.test")
    pdf_buffer = BytesIO()
    pdf_canvas = canvas.Canvas(pdf_buffer)
    pdf_canvas.drawString(72, 720, "Admin resource")
    pdf_canvas.save()
    pdf_bytes = pdf_buffer.getvalue()

    created = client.post(
        "/admin/resources",
        data={
            "action": "create",
            "title": "Admin Paid Algebra",
            "resource_type": "pdf_notes",
            "curriculum": "Kenya CBC",
            "level": "Grade 8",
            "subject": "Mathematics",
            "description": "Paid admin resource.",
            "access_mode": "paid_single",
            "price_kes": "250",
            "price_usd": "4",
            "tutor_share_pct": "0",
            "max_downloads_per_purchase": "5",
            "watermark_enabled": "on",
            "is_published": "on",
            "resource_file": (BytesIO(pdf_bytes), "admin-algebra.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert created.status_code == 200
    with client.application.app_context():
        resource = ResourceItem.query.filter_by(
            title="Admin Paid Algebra"
        ).one()
        resource_id = resource.id
        assert resource.access_mode == "paid_single"
        assert resource.tutor_share_pct == 0
        assert resource.page_count == 1
        stored_file = os.path.join(
            client.application.static_folder, resource.file_path
        )
        assert os.path.isfile(stored_file)

    live_detail = client.get(f"/resources/{resource_id}")
    assert live_detail.status_code == 200
    assert b"Admin Paid Algebra" in live_detail.data
    assert b"resource-detail-meta" in live_detail.data

    edited = client.post(
        "/admin/resources",
        data={
            "action": "edit",
            "resource_id": str(resource_id),
            "title": "Updated Admin Paid Algebra",
            "resource_type": "pdf_notes",
            "curriculum": "Kenya CBC",
            "level": "Grade 9",
            "subject": "Mathematics",
            "description": "Updated admin resource.",
            "access_mode": "subscription",
            "price_kes": "0",
            "price_usd": "0",
            "tutor_share_pct": "0",
            "max_downloads_per_purchase": "0",
            "watermark_enabled": "on",
            "is_published": "on",
        },
        follow_redirects=True,
    )
    assert edited.status_code == 200
    with client.application.app_context():
        resource = db.session.get(ResourceItem, resource_id)
        assert resource.title == "Updated Admin Paid Algebra"
        assert resource.access_mode == "subscription"
        assert resource.max_downloads_per_purchase == 0
        student = User.query.filter_by(email="student@eliterevision.test").one()
        billing = PaymentSubmission(
            student_id=student.id,
            plan_key="resource",
            plan_name=resource.title,
            amount_usd=4,
            amount_kes=250,
            currency="KES",
            payment_method="M-Pesa",
            provider="intasend_mpesa",
            api_ref="ER-RES-ADMIN-TEST",
            status="approved",
        )
        db.session.add(billing)
        db.session.flush()
        purchase = ResourcePurchase(
            user_id=student.id,
            resource_id=resource.id,
            billing_record_id=billing.id,
            amount_paid=250,
            currency="KES",
            download_count=3,
            max_downloads=5,
        )
        db.session.add(purchase)
        db.session.commit()

    reset = client.post(
        "/admin/resources",
        data={
            "action": "reset_quota",
            "resource_id": str(resource_id),
        },
        follow_redirects=True,
    )
    assert reset.status_code == 200
    with client.application.app_context():
        purchase = ResourcePurchase.query.filter_by(
            resource_id=resource_id
        ).one()
        assert purchase.download_count == 0

    deleted = client.post(
        "/admin/resources",
        data={
            "action": "delete",
            "resource_id": str(resource_id),
        },
        follow_redirects=True,
    )
    assert deleted.status_code == 200
    with client.application.app_context():
        assert db.session.get(ResourceItem, resource_id) is None
        assert ResourcePurchase.query.filter_by(
            resource_id=resource_id
        ).count() == 0
    assert not os.path.exists(stored_file)


def test_verified_tutor_paid_resource_requires_admin_approval(client):
    login(client, "tutor@eliterevision.test")
    pdf_buffer = BytesIO()
    pdf_canvas = canvas.Canvas(pdf_buffer)
    pdf_canvas.drawString(72, 720, "Tutor paid resource")
    pdf_canvas.save()
    response = client.post(
        "/tutor/studio",
        data={
            "action": "publish",
            "title": "Tutor Paid Mathematics Pack",
            "resource_type": "pdf_notes",
            "curriculum": "Kenya CBC",
            "level": "Grade 8",
            "subject": "Mathematics",
            "description": "A tutor-paid pack.",
            "content_html": "Algebra practice.",
            "access_mode": "paid_single",
            "price_kes": "250",
            "price_usd": "4",
            "max_downloads_per_purchase": "5",
            "watermark_enabled": "on",
            "material_file": (
                BytesIO(pdf_buffer.getvalue()),
                "tutor-paid.pdf",
            ),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    with client.application.app_context():
        resource = ResourceItem.query.filter_by(
            title="Tutor Paid Mathematics Pack"
        ).one()
        resource_id = resource.id
        assert resource.access_mode == "paid_single"
        assert resource.tutor_share_pct == 70
        assert not resource.is_published

    client.post("/logout")
    login(client, "admin@eliterevision.test")
    approved = client.post(
        "/admin/resources",
        data={
            "action": "edit",
            "resource_id": str(resource_id),
            "title": "Tutor Paid Mathematics Pack",
            "resource_type": "pdf_notes",
            "curriculum": "Kenya CBC",
            "level": "Grade 8",
            "subject": "Mathematics",
            "description": "A tutor-paid pack.",
            "access_mode": "paid_single",
            "price_kes": "250",
            "price_usd": "4",
            "tutor_share_pct": "70",
            "max_downloads_per_purchase": "5",
            "watermark_enabled": "on",
            "is_published": "on",
        },
        follow_redirects=True,
    )
    assert approved.status_code == 200
    with client.application.app_context():
        resource = db.session.get(ResourceItem, resource_id)
        assert resource.is_published
        assert resource.tutor_share_pct == 70


def test_admin_can_create_video_and_topical_resources(client):
    login(client, "admin@eliterevision.test")
    video = client.post(
        "/admin/resources",
        data={
            "action": "create",
            "title": "Cambridge Video Guide",
            "resource_type": "video_tutorial",
            "curriculum": "Cambridge International",
            "level": "IGCSE (Grades 10–11)",
            "subject": "Mathematics",
            "description": "A responsive video guide.",
            "access_mode": "free",
            "price_kes": "0",
            "price_usd": "0",
            "tutor_share_pct": "0",
            "max_downloads_per_purchase": "5",
            "video_url": "https://youtu.be/abcDEF12345",
            "is_published": "on",
        },
        follow_redirects=True,
    )
    assert video.status_code == 200
    quiz = client.post(
        "/admin/resources",
        data={
            "action": "create",
            "title": "CBC Topical Drill",
            "resource_type": "topical_test",
            "curriculum": "Kenya CBC",
            "level": "Grade 8",
            "subject": "Mathematics",
            "description": "A multiple-choice drill.",
            "access_mode": "free",
            "price_kes": "0",
            "price_usd": "0",
            "tutor_share_pct": "0",
            "max_downloads_per_purchase": "5",
            "question_text": "Which value is greatest?",
            "option_a": "1",
            "option_b": "2",
            "option_c": "3",
            "option_d": "4",
            "correct_option": "D",
            "explanation": "Four is greatest.",
            "is_published": "on",
        },
        follow_redirects=True,
    )
    assert quiz.status_code == 200
    with client.application.app_context():
        video_resource = ResourceItem.query.filter_by(
            title="Cambridge Video Guide"
        ).one()
        quiz_resource = ResourceItem.query.filter_by(
            title="CBC Topical Drill"
        ).one()
        assert video_resource.video_url == (
            "https://www.youtube-nocookie.com/embed/abcDEF12345"
        )
        assert quiz_resource.practice_json["correct"] == "D"
        video_id = video_resource.id
        quiz_id = quiz_resource.id

    video_detail = client.get(f"/resources/{video_id}")
    quiz_detail = client.get(f"/resources/{quiz_id}")
    assert video_detail.status_code == 200
    assert quiz_detail.status_code == 200
    assert b"resource-video-frame" in video_detail.data
    assert b"resource-practice-options" in quiz_detail.data



def test_resource_school_pricing_and_workspace_pages_render(client):
    for path in (
        "/", "/cambridge", "/cbc", "/courses", "/exams", "/tutors",
        "/resources", "/pricing", "/schools",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.data.count(b'<nav class="main-nav"') == 1, path
    login(client)
    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b"Study materials" in dashboard.data
    assert b"$12 USD" not in dashboard.data
    client.get("/logout")
    login(client, "tutor@eliterevision.test")
    assert client.get("/tutor/studio").status_code == 200
    client.get("/logout")
    login(client, "admin@eliterevision.test")
    assert client.get("/admin/approvals").status_code == 200


def test_verified_tutor_can_publish_sanitized_material_and_embed_video(client):
    login(client, "tutor@eliterevision.test")
    response = client.get("/tutor/studio")
    assert response.status_code == 200
    assert b"Tutor Material Studio" in response.data
    response = client.post("/tutor/studio", data={
        "action": "publish",
        "title": "Stage 6 inference notes",
        "resource_type": "study_notes",
        "curriculum": "Cambridge International",
        "level": "Stage 6",
        "subject": "English",
        "description": "Original reading strategy notes",
        "notes_html": "<script>alert(1)</script><p>Use a clue from the passage.</p>",
        "worked_example": "<p>Example: infer mood from actions.</p>",
        "is_free": "on",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        material = ResourceItem.query.filter_by(
            title="Stage 6 inference notes"
        ).one()
        material_id = material.id
        assert material.author_id == User.query.filter_by(
            email="tutor@eliterevision.test"
        ).one().id
        assert material.is_free and "<script>" not in material.content_html
    public = client.get(f"/resources/{material_id}")
    assert public.status_code == 200
    assert b"Use a clue from the passage" in public.data

    response = client.post("/tutor/studio", data={
        "title": "Stage 6 classroom video",
        "resource_type": "video_tutorial",
        "curriculum": "Cambridge International",
        "level": "Stage 6",
        "subject": "English",
        "video_url": "https://youtu.be/abcDEF12345",
        "video_context": "A short guided comprehension lesson.",
        "is_free": "on",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        video = ResourceItem.query.filter_by(title="Stage 6 classroom video").one()
        assert video.video_url == "https://www.youtube-nocookie.com/embed/abcDEF12345"

    response = client.post("/tutor/studio", data={
        "title": "Stage 6 inference drill",
        "resource_type": "topical_test",
        "curriculum": "Cambridge International",
        "level": "Stage 6",
        "subject": "English",
        "question_text": "Which clue supports an inference?",
        "option_a": "A character returns a lost wallet",
        "option_b": "The page is numbered 4",
        "option_c": "The story has a title",
        "option_d": "The paragraph is short",
        "correct_option": "A",
        "explanation": "The action is evidence about the character.",
        "is_free": "on",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        drill = ResourceItem.query.filter_by(title="Stage 6 inference drill").one()
        drill_id = drill.id
        assert drill.practice_json["correct"] == "A"
    response = client.post(
        f"/resources/{drill_id}/practice", data={"answer": "A"}, follow_redirects=True
    )
    assert b"Correct" in response.data

    response = client.post(
        "/tutor/studio",
        data={
            "title": "Stage 6 printable practice paper",
            "resource_type": "past_paper",
            "curriculum": "Cambridge International",
            "level": "Stage 6",
            "subject": "English",
            "pdf_file": (BytesIO(b"%PDF-1.4\noriginal revision sheet"), "practice.pdf"),
            "past_paper_notes": "<p>Includes original questions and marking notes.</p>",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    with client.application.app_context():
        pdf_resource = ResourceItem.query.filter_by(
            title="Stage 6 printable practice paper"
        ).one()
        assert pdf_resource.file_path.endswith(".pdf")
        assert os.path.isfile(
            os.path.join(client.application.static_folder, pdf_resource.file_path)
        )
        pdf_resource_id = pdf_resource.id
    pdf_response = client.get(
        f"/resources/{pdf_resource_id}/download", follow_redirects=True
    )
    assert pdf_response.status_code == 200
    assert pdf_response.mimetype == "application/pdf"
    assert pdf_response.data.startswith(b"%PDF-1.4")
    client.post(
        f"/tutor/studio/materials/{pdf_resource_id}/delete",
        follow_redirects=True,
    )
    assert not os.path.exists(
        os.path.join(client.application.static_folder, pdf_resource.file_path)
    )

    response = client.post("/tutor/studio", data={
        "title": "Unsafe video",
        "resource_type": "video_tutorial",
        "curriculum": "Cambridge International",
        "level": "Stage 6",
        "subject": "English",
        "video_url": "https://evil.example/track",
    }, follow_redirects=True)
    assert b"Use a direct YouTube, Vimeo, or HTTPS MP4 video link." in response.data


def test_tutor_material_can_be_linked_to_a_lesson_and_earns_usage_royalties(client):
    login(client, "tutor@eliterevision.test")
    with client.application.app_context():
        course = Course.query.filter_by(
            title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
        ).one()
        lesson = course.lessons[0]
        course_id, lesson_id = course.id, lesson.id

    published = client.post("/tutor/studio", data={
        "action": "publish",
        "title": "Linked lesson fraction notes",
        "resource_type": "study_notes",
        "lesson_id": str(lesson_id),
        "notes_html": "<p>Use equivalent fractions to compare values.</p>",
        "worked_example": "<p>2/4 = 1/2.</p>",
        "is_free": "on",
    }, follow_redirects=True)
    assert published.status_code == 200
    with client.application.app_context():
        material = ResourceItem.query.filter_by(
            title="Linked lesson fraction notes"
        ).one()
        material_id = material.id
        tutor_id = material.author_id
        assert material.course_id == course_id
        assert material.lesson_id == lesson_id
        assert (
            material.curriculum,
            material.level,
            material.subject,
        ) == ("Cambridge International", "Stage 6", "Mathematics")

    tutor_quiz = client.post("/tutor/studio", data={
        "action": "publish",
        "title": "Linked lesson tutor quiz",
        "resource_type": "topical_test",
        "lesson_id": str(lesson_id),
        "question_text": "Which fraction is equivalent to one half?",
        "option_a": "2/4",
        "option_b": "2/3",
        "option_c": "3/5",
        "option_d": "1/3",
        "correct_option": "A",
        "explanation": "Multiply both parts of 1/2 by two.",
        "is_free": "on",
    }, follow_redirects=True)
    assert tutor_quiz.status_code == 200

    client.post("/logout")
    login(client)
    lesson_page = client.get(f"/course/{course_id}/lesson/{lesson_id}")
    assert lesson_page.status_code == 200
    assert b"Linked lesson fraction notes" in lesson_page.data
    assert b"Which fraction is equivalent to one half?" in lesson_page.data
    assert b"TUTOR-PUBLISHED QUICK QUIZ" in lesson_page.data
    assert b"Open this topical quiz and review its explanation" in lesson_page.data
    detail = client.get(f"/resources/{material_id}")
    assert detail.status_code == 200
    completed = client.post(
        f"/resources/{material_id}/complete", follow_redirects=True
    )
    assert completed.status_code == 200
    assert b"Revision activity saved to your progress." in completed.data

    client.post("/logout")
    login(client, "tutor@eliterevision.test")
    studio = client.get("/tutor/studio")
    assert studio.status_code == 200
    assert b"CONTENT &amp; TUITION EARNINGS LEDGER" in studio.data
    with client.application.app_context():
        item = db.session.get(ResourceItem, material_id)
        assert item.view_count >= 1
        assert item.completion_count == 1
        usage = ResourceUsage.query.filter_by(
            resource_id=material_id,
            user_id=User.query.filter_by(email="student@eliterevision.test").one().id,
        ).one()
        assert usage.royalty_usd > 0 or usage.royalty_kes > 0
        tutor = Tutor.query.filter_by(user_id=tutor_id).one()
        assert tutor.verified


def test_tutor_material_upload_edit_delete_and_authenticated_download(client):
    login(client, "tutor@eliterevision.test")
    response = client.post(
        "/tutor/studio",
        data={
            "title": "Grade 8 revision document",
            "resource_type": "pdf_notes",
            "curriculum": "Kenya CBC",
            "level": "Grade 8",
            "subject": "Mathematics",
            "description": "A concise revision document.",
            "content_html": "Review algebraic expressions.",
            "material_file": (
                BytesIO(b"PK\x03\x04word document contents"),
                "../../grade-eight-notes.docx",
            ),
            "is_free": "on",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Grade 8 revision document" in response.data
    assert b"Edit" in response.data and b"Delete" in response.data
    with client.application.app_context():
        material = ResourceItem.query.filter_by(
            title="Grade 8 revision document"
        ).one()
        material_id = material.id
        stored_path = material.file_path
        assert stored_path.startswith("uploads/materials/")
        assert ".." not in stored_path
        stored_file = os.path.join(client.application.static_folder, stored_path)
        assert os.path.isfile(stored_file)
        assert material.pdf_filename == "grade-eight-notes.docx"

    direct_file = client.get("/static/" + stored_path)
    assert direct_file.status_code == 404
    client.post("/logout")
    login(client)
    download = client.get(f"/materials/{material_id}/download")
    assert download.status_code == 200
    assert download.mimetype == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert download.data.startswith(b"PK\x03\x04")

    client.post("/logout")
    login(client, "tutor@eliterevision.test")
    edited = client.post(
        f"/tutor/studio/materials/{material_id}/edit",
        data={
            "title": "Updated Grade 8 revision document",
            "resource_type": "pdf_notes",
            "curriculum": "Kenya CBC",
            "level": "Grade 8",
            "subject": "Mathematics",
            "description": "Updated description.",
            "content_html": "Updated learning summary.",
            "is_free": "on",
        },
        follow_redirects=True,
    )
    assert edited.status_code == 200
    with client.application.app_context():
        material = db.session.get(ResourceItem, material_id)
        assert material.title == "Updated Grade 8 revision document"
    removed = client.post(
        f"/tutor/studio/materials/{material_id}/delete",
        follow_redirects=True,
    )
    assert removed.status_code == 200
    assert not os.path.exists(stored_file)
    with client.application.app_context():
        assert db.session.get(ResourceItem, material_id) is None


def test_tutor_material_r2_upload_download_replace_and_delete(monkeypatch, tmp_path):
    monkeypatch.setenv("R2_ACCOUNT_ID", "account-id")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "access-key")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret-key")
    monkeypatch.setenv("R2_BUCKET_NAME", "materials-bucket")

    factory_calls = []
    put_calls = []
    delete_calls = []
    presign_calls = []

    class FakeR2Client:
        def put_object(self, **kwargs):
            kwargs["Body"] = kwargs["Body"].read()
            put_calls.append(kwargs)

        def generate_presigned_url(self, operation, Params, ExpiresIn):
            presign_calls.append((operation, Params, ExpiresIn))
            return "https://r2.example.test/presigned"

        def delete_object(self, **kwargs):
            delete_calls.append(kwargs)
            if kwargs["Key"] == old_key:
                raise ClientError(
                    {"Error": {"Code": "NoSuchKey"}},
                    "DeleteObject",
                )

    def fake_boto3_client(service_name, **kwargs):
        factory_calls.append((service_name, kwargs))
        return FakeR2Client()

    monkeypatch.setattr(app_module.boto3, "client", fake_boto3_client)
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DEMO_MODE": False,
        "MATERIAL_UPLOAD_FOLDER": str(tmp_path / "materials"),
    })
    assert factory_calls == [
        (
            "s3",
            {
                "endpoint_url": (
                    "https://account-id.r2.cloudflarestorage.com"
                ),
                "aws_access_key_id": "access-key",
                "aws_secret_access_key": "secret-key",
                "region_name": "auto",
            },
        )
    ]

    with app.app_context():
        db.create_all()
        seed_demo_data()
    try:
        client = app.test_client()
        login(client, "tutor@eliterevision.test")
        response = client.post(
            "/tutor/studio",
            data={
                "title": "R2 revision document",
                "resource_type": "pdf_notes",
                "curriculum": "Kenya CBC",
                "level": "Grade 8",
                "subject": "Mathematics",
                "description": "Stored in R2.",
                "content_html": "Review algebraic expressions.",
                "material_file": (
                    BytesIO(b"PK\x03\x04r2 document contents"),
                    "../../r2-notes.docx",
                ),
                "is_free": "on",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert len(put_calls) == 1
        assert put_calls[0]["Bucket"] == "materials-bucket"
        assert put_calls[0]["Key"].startswith("materials/")
        assert put_calls[0]["Body"] == b"PK\x03\x04r2 document contents"
        assert put_calls[0]["ContentType"] == (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert put_calls[0]["ContentDisposition"] == (
            'attachment; filename="r2-notes.docx"'
        )
        assert not (tmp_path / "materials").exists()

        with app.app_context():
            material = ResourceItem.query.filter_by(
                title="R2 revision document"
            ).one()
            material_id = material.id
            old_key = material.file_path
            assert old_key == put_calls[0]["Key"]
            assert material.pdf_filename == "r2-notes.docx"

        client.post("/logout")
        login(client)
        download = client.get(f"/materials/{material_id}/download")
        assert download.status_code == 302
        assert download.location == "https://r2.example.test/presigned"
        assert presign_calls == [
            (
                "get_object",
                {
                    "Bucket": "materials-bucket",
                    "Key": old_key,
                    "ResponseContentDisposition": (
                        'attachment; filename="r2-notes.docx"'
                    ),
                },
                300,
            )
        ]

        client.post("/logout")
        login(client, "tutor@eliterevision.test")
        edited = client.post(
            f"/tutor/studio/materials/{material_id}/edit",
            data={
                "title": "Updated R2 revision document",
                "resource_type": "pdf_notes",
                "curriculum": "Kenya CBC",
                "level": "Grade 8",
                "subject": "Mathematics",
                "description": "Replacement stored in R2.",
                "content_html": "Updated learning summary.",
                "material_file": (
                    BytesIO(b"%PDF-replacement contents"),
                    "replacement.pdf",
                ),
                "is_free": "on",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert edited.status_code == 200
        assert len(put_calls) == 2
        assert put_calls[1]["ContentType"] == "application/pdf"
        with app.app_context():
            material = db.session.get(ResourceItem, material_id)
            new_key = material.file_path
            assert new_key != old_key
            assert new_key == put_calls[1]["Key"]
        assert delete_calls == [
            {"Bucket": "materials-bucket", "Key": old_key}
        ]

        deleted = client.post(
            f"/tutor/studio/materials/{material_id}/delete",
            follow_redirects=True,
        )
        assert deleted.status_code == 200
        assert delete_calls[-1] == {
            "Bucket": "materials-bucket",
            "Key": new_key,
        }
        with app.app_context():
            assert db.session.get(ResourceItem, material_id) is None
    finally:
        with app.app_context():
            db.session.remove()
            db.drop_all()


def test_tutor_can_schedule_and_complete_group_tuition(client):
    tutor_timezone = ZoneInfo("Africa/Nairobi")
    group_start = (datetime.now(tutor_timezone) + timedelta(days=2)).replace(
        minute=0, second=0, microsecond=0
    )
    login(client, "tutor@eliterevision.test")
    response = client.post("/tutor/studio", data={
        "action": "create_group",
        "group_subject": "Mathematics",
        "scheduled_local": group_start.strftime("%Y-%m-%dT%H:%M"),
        "duration_minutes": "60",
        "capacity": "2",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        group = TutorGroupSession.query.one()
        group_id = group.id
        assert group.status == "open"
        assert group.capacity == 2
        assert group.meeting_link.startswith("https://meet.jit.si/EliteRevision-Group-")

    client.get("/logout")
    response = client.get("/tutors")
    assert response.status_code == 200
    assert b"Small-group revision" in response.data
    assert b"2 places left" in response.data
    login(client)
    response = client.post(
        f"/tutors/group/{group_id}/book",
        data={"student_timezone": "America/New_York"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Your place in Mathematics group tuition is confirmed" in response.data
    with client.application.app_context():
        booking = GroupTuitionBooking.query.one()
        assert booking.status == "confirmed"
        assert booking.student_timezone == "America/New_York"

    client.get("/logout")
    login(client, "tutor@eliterevision.test")
    response = client.post(
        f"/tutor/studio/groups/{group_id}/complete", follow_redirects=True
    )
    assert response.status_code == 200
    assert b"Group tuition attendance and earnings added" in response.data
    with client.application.app_context():
        assert GroupTuitionBooking.query.one().status == "completed"
        assert TutorGroupSession.query.one().status == "completed"


def test_school_onboarding_payment_and_tenant_scoped_assessments(client):
    response = client.post("/schools", data={
        "action": "create",
        "school_name": "North Star Academy",
        "full_name": "Principal One",
        "email": "principal.one@example.test",
        "password": "SecureSchoolPassword",
        "curriculum_focus": "Both",
        "country": "Kenya",
        "subscription_tier": "Starter School",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"North Star Academy" in response.data
    with client.application.app_context():
        school_one = School.query.filter_by(name="North Star Academy").one()
        school_one_id = school_one.id
        school_code = school_one.code
        assert school_one.is_active and school_one.student_limit == 250
        principal_one_id = school_one.created_by_id
        class_one = SchoolClass(
            school_id=school_one.id,
            name="Grade 8 East",
            grade="Grade 8",
            curriculum="Kenya CBC",
        )
        student_one = User(
            full_name="Learner One",
            email="learner.one@example.test",
            role="student",
        )
        student_one.set_password("Learn123!")
        school_two_admin = User(
            full_name="Principal Two",
            email="principal.two@example.test",
            role="school_admin",
        )
        school_two_admin.set_password("Learn123!")
        db.session.add_all([class_one, student_one, school_two_admin])
        db.session.flush()
        school_two = School(
            name="South Star Academy",
            code="SOUTHSTAR2",
            curriculum_focus="Kenya CBC",
            created_by_id=school_two_admin.id,
            is_active=True,
        )
        db.session.add(school_two)
        db.session.flush()
        school_two_admin.school_id = school_two.id
        student_two = User(
            full_name="Learner Two",
            email="learner.two@example.test",
            role="student",
            school_id=school_two.id,
            class_stream="Grade 8 East",
        )
        student_two.set_password("Learn123!")
        db.session.add(student_two)
        db.session.commit()
        student_one.parent_id = User.query.filter_by(
            email="parent@eliterevision.test"
        ).one().id
        db.session.commit()
        school_two_id = school_two.id
        assignment = SchoolAssignment(
            school_id=school_one.id,
            class_id=class_one.id,
            created_by_id=principal_one_id,
            title="Fractions check-in",
            instructions="Choose the correct equivalent fraction.",
            questions_json=[{
                "question": "Which fraction is equivalent to 1/2?",
                "options": ["2/4", "2/3", "3/5", "1/3"],
                "correct": "A",
                "explanation": "Multiply numerator and denominator by two.",
            }],
        )
        db.session.add(assignment)
        db.session.commit()
        assignment_id = assignment.id
        student_one_id = student_one.id
        student_two_id = student_two.id

    response = client.get("/school-admin")
    assert response.status_code == 200
    assert b"North Star Academy" in response.data
    assert b"South Star Academy" not in response.data

    client.get("/logout")
    login(client, "learner.one@example.test")
    response = client.post(
        "/schools/join",
        data={"school_code": school_code, "class_name": "Grade 8 East"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    response = client.get(f"/school/assignments/{assignment_id}")
    assert response.status_code == 200
    response = client.post(
        f"/school/assignments/{assignment_id}",
        data={"answer_0": "A"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"100%" in response.data
    with client.application.app_context():
        result = AssignmentSubmission.query.filter_by(
            assignment_id=assignment_id, student_id=student_one_id
        ).one()
        assert result.score_percent == 100

    client.get("/logout")
    login(client, "learner.two@example.test")
    response = client.get(f"/school/assignments/{assignment_id}")
    assert response.status_code == 404
    with client.application.app_context():
        assert db.session.get(School, school_one_id).id != db.session.get(
            School, school_two_id
        ).id
        assert db.session.get(User, student_two_id).school_id == school_two_id
    client.get("/logout")
    login(client, "parent@eliterevision.test")
    report = client.get(f"/school-report/{student_one_id}")
    assert report.status_code == 200
    assert b"TERM PROGRESS REPORT" in report.data
    pdf_report = client.get(
        f"/school-report/{student_one_id}?format=pdf&start=2020-01-01&end=2099-12-31"
    )
    assert pdf_report.status_code == 200
    assert pdf_report.mimetype == "application/pdf"
    assert pdf_report.data.startswith(b"%PDF-1.4")
    invalid_period = client.get(
        f"/school-report/{student_one_id}?start=2026-02-01&end=2026-01-01"
    )
    assert invalid_period.status_code == 400


def test_school_assigns_library_resources_and_tutors_can_join_by_code(client):
    created = client.post("/schools", data={
        "action": "create",
        "school_name": "Resource Academy",
        "full_name": "Resource Principal",
        "email": "resource.principal@example.test",
        "password": "SecureSchoolPassword",
        "curriculum_focus": "Kenya CBC",
        "country": "Kenya",
        "subscription_tier": "Starter School",
    }, follow_redirects=True)
    assert created.status_code == 200
    with client.application.app_context():
        school = School.query.filter_by(name="Resource Academy").one()
        school_code = school.code
        free_resource = ResourceItem.query.filter_by(
            curriculum="Kenya CBC",
            level="Junior School / KJSEA (Grades 7–9)",
            subject="Mathematics",
            resource_type="study_notes",
            is_free=True,
            is_published=True,
        ).first()
        assert free_resource is not None
        resource_id = free_resource.id

    class_response = client.post("/school-admin", data={
        "action": "create_class",
        "name": "Grade 8 East",
        "grade": "Grade 8",
        "curriculum": "Kenya CBC",
    }, follow_redirects=True)
    assert class_response.status_code == 200
    with client.application.app_context():
        school = School.query.filter_by(name="Resource Academy").one()
        school_class = SchoolClass.query.filter_by(
            school_id=school.id, name="Grade 8 East"
        ).one()
        school_id, class_id = school.id, school_class.id

    assigned = client.post("/school-admin", data={
        "action": "assign",
        "class_id": str(class_id),
        "resource_id": str(resource_id),
        "title": "Grade 8 free notes",
        "instructions": "Review the notes before class.",
    }, follow_redirects=True)
    assert assigned.status_code == 200
    assert b"Grade 8 free notes" in assigned.data
    with client.application.app_context():
        assignment = SchoolAssignment.query.filter_by(
            school_id=school_id, title="Grade 8 free notes"
        ).one()
        assert assignment.resource_id == resource_id
        assignment_id = assignment.id

    client.post("/logout")
    login(client)
    joined = client.post("/schools/join", data={
        "school_code": school_code,
        "class_name": "Grade 8 East",
    }, follow_redirects=True)
    assert joined.status_code == 200
    student_assignment = client.get(f"/school/assignments/{assignment_id}")
    assert student_assignment.status_code == 200
    assert b"Grade 8 free notes" in student_assignment.data
    assert f"/resources/{resource_id}".encode() in student_assignment.data

    client.post("/logout")
    login(client, "tutor@eliterevision.test")
    tutor_joined = client.post("/schools/join", data={
        "school_code": school_code,
        "class_name": "Grade 8 East",
    }, follow_redirects=True)
    assert tutor_joined.status_code == 200
    profile = client.get("/tutor/profile")
    assert profile.status_code == 200
    assert b"Resource Academy" in profile.data
    school_workspace = client.get("/school-admin")
    assert school_workspace.status_code == 200
    assert b"Resource Academy" in school_workspace.data


def test_school_mpay_request_approval_activates_tier(client):
    client.post("/logout")
    response = client.post("/schools", data={
        "action": "create",
        "school_name": "Payment Test Academy",
        "full_name": "Payment Principal",
        "email": "payment.principal@example.test",
        "password": "SecureSchoolPassword",
        "curriculum_focus": "Cambridge International",
        "country": "Kenya",
        "subscription_tier": "Starter School",
    }, follow_redirects=True)
    assert response.status_code == 200
    response = client.post("/schools", data={
        "action": "payment",
        "subscription_tier": "Campus Pro",
        "billing_period": "annual",
        "method": "M-Pesa",
        "transaction_code": "PAY123456789",
    }, follow_redirects=True)
    assert response.status_code == 200
    with client.application.app_context():
        school = School.query.filter_by(name="Payment Test Academy").one()
        assert school.is_active
        payment = SchoolPayment.query.filter_by(school_id=school.id).one()
        assert payment.billing_period == "annual"
        assert payment.amount_usd > 1000
        assert payment.amount_kes > 100000
        payment_id = payment.id
    client.post("/logout")
    login(client, "admin@eliterevision.test")
    response = client.post(
        f"/admin/school-payments/{payment_id}/approve", follow_redirects=True
    )
    assert response.status_code == 200
    with client.application.app_context():
        school = School.query.filter_by(name="Payment Test Academy").one()
        assert school.is_active
        assert school.subscription_tier == "Campus Pro"
        assert school.subscription_period == "annual"
        assert school.student_limit == 1500


def test_school_workspace_crud_seat_limit_and_tenant_isolation(client):
    with client.application.app_context():
        school = School(
            name="Tenant School",
            code="TENANT001",
            curriculum_focus="Both",
            student_limit=2,
            is_active=True,
            subscription_tier="Campus Pro",
        )
        db.session.add(school)
        db.session.flush()
        admin = User(
            full_name="Tenant Admin",
            email="tenant.admin@example.test",
            role="school_admin",
            school_id=school.id,
            is_active=True,
        )
        admin.set_password("School@2026!")
        teacher = User(
            full_name="Tenant Teacher",
            email="tenant.teacher@example.test",
            role="school_teacher",
            school_id=school.id,
            is_active=True,
        )
        teacher.set_password("Teach@2026!")
        db.session.add_all([admin, teacher])
        db.session.flush()
        school.created_by_id = admin.id
        db.session.commit()
        school_id = school.id
        admin_id = admin.id
        teacher_id = teacher.id

    login(client, "tenant.admin@example.test", "School@2026!")
    create_teacher = client.post(
        "/school-admin",
        data={
            "action": "create_teacher",
            "full_name": "New Teacher",
            "email": "new.teacher@example.test",
            "subject_specialization": "Mathematics",
            "password": "Teach@2026!",
        },
        follow_redirects=True,
    )
    assert create_teacher.status_code == 200
    with client.application.app_context():
        new_teacher = User.query.filter_by(
            email="new.teacher@example.test"
        ).one()
        new_teacher_id = new_teacher.id
        assert new_teacher.school_id == school_id

    edit_teacher = client.post(
        "/school-admin",
        data={
            "action": "edit_teacher",
            "teacher_id": str(new_teacher_id),
            "full_name": "Updated Teacher",
            "subject_specialization": "Physics",
            "password": "",
        },
        follow_redirects=True,
    )
    assert edit_teacher.status_code == 200

    create_class = client.post(
        "/school-admin",
        data={
            "action": "create_class",
            "name": "Grade 8 Red",
            "grade": "Grade 8",
            "curriculum": "Kenya CBC",
            "teacher_id": str(new_teacher_id),
        },
        follow_redirects=True,
    )
    assert create_class.status_code == 200
    with client.application.app_context():
        school_class = SchoolClass.query.filter_by(
            school_id=school_id, name="Grade 8 Red"
        ).one()
        class_id = school_class.id

    for index in range(3):
        response = client.post(
            "/school-admin",
            data={
                "action": "enrol_learner",
                "full_name": f"Learner {index}",
                "email": f"learner{index}@example.test",
                "password": "Learn@2026!",
                "curriculum": "Kenya CBC",
                "grade_level": "Grade 8",
            },
            follow_redirects=True,
        )
        assert response.status_code == 200
    with client.application.app_context():
        assert User.query.filter_by(
            school_id=school_id, role="student", is_active=True
        ).count() == 2
        learner = User.query.filter_by(
            email="learner1@example.test"
        ).one()
        learner_id = learner.id

    client.post("/logout")
    login(client, "tenant.teacher@example.test", "Teach@2026!")
    own_class = client.post(
        "/school-admin",
        data={
            "action": "create_class",
            "name": "Teacher Class",
            "grade": "Grade 8",
            "curriculum": "Kenya CBC",
        },
        follow_redirects=True,
    )
    assert own_class.status_code == 200
    with client.application.app_context():
        teacher_class = SchoolClass.query.filter_by(
            school_id=school_id, name="Teacher Class"
        ).one()
        teacher_class_id = teacher_class.id

    add_to_class = client.post(
        "/school-admin",
        data={
            "action": "add_to_class",
            "class_id": str(teacher_class_id),
            "learner_id": str(learner_id),
        },
        follow_redirects=True,
    )
    assert add_to_class.status_code == 200
    with client.application.app_context():
        assert ClassMembership.query.filter_by(
            class_id=teacher_class_id, learner_id=learner_id
        ).one()

    forbidden_teacher = client.post(
        "/school-admin",
        data={
            "action": "create_teacher",
            "full_name": "Forbidden",
            "email": "forbidden@example.test",
            "password": "Teach@2026!",
        },
    )
    assert forbidden_teacher.status_code == 403

    cross_school = client.post(
        "/school-admin",
        data={
            "action": "edit_class",
            "class_id": str(class_id),
            "name": "Cross school edit",
            "grade": "Grade 8",
            "curriculum": "Kenya CBC",
        },
    )
    assert cross_school.status_code == 403

    assignment = client.post(
        "/school-admin",
        data={
            "action": "assign",
            "class_id": str(teacher_class_id),
            "title": "Teacher assignment",
            "instructions": "Complete the revision.",
            "course_id": "",
            "resource_id": "",
            "question_text": "1 + 1?",
            "option_a": "1",
            "option_b": "2",
            "option_c": "3",
            "option_d": "4",
            "correct_option": "B",
        },
        follow_redirects=True,
    )
    assert assignment.status_code == 200
    with client.application.app_context():
        school_assignment = SchoolAssignment.query.filter_by(
            school_id=school_id, title="Teacher assignment"
        ).one()
        assignment_id = school_assignment.id

    delete_assignment = client.post(
        "/school-admin",
        data={
            "action": "delete_assignment",
            "assignment_id": str(assignment_id),
        },
        follow_redirects=True,
    )
    assert delete_assignment.status_code == 200
    with client.application.app_context():
        assert db.session.get(SchoolAssignment, assignment_id) is None
