from io import BytesIO

import pytest
from datetime import datetime, timedelta, timezone

from app import (
    Course,
    ExamAttempt,
    Lesson,
    QuizQuestion,
    PaymentSubmission,
    Subscription,
    Tutor,
    TuitionBooking,
    User,
    create_app,
    db,
    seed_demo_data,
    seed_curriculum_data,
)


@pytest.fixture()
def client():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DEMO_MODE": False,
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
    assert b"Learn. Practise." in response.data
    assert b"Fractions" in response.data
    response = login(client)
    assert response.status_code == 200
    assert b"My subjects" in response.data
    assert b"LEARNER DASHBOARD \xc2\xb7 CAMBRIDGE \xc2\xb7 STAGE 6" in response.data


def test_homepage_dashboard_preview_and_single_navigation(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Hello, Amani" in response.data
    assert b"83%" in response.data
    assert b"71%" in response.data
    assert b"My subjects" in response.data
    assert b"Recommended revision" in response.data
    assert b"showcase-photo-image" in response.data
    assert b"photo-1522202176988-66273c2fd55f" in response.data
    assert b"6-Day Study Streak" in response.data
    assert b"preview-feature-chips" in response.data
    assert response.data.count(b'loading="lazy"') >= 8
    assert b'width="900" height="600"' in response.data
    assert b'width="600" height="360"' in response.data
    assert response.data.count(b'<nav class="main-nav">') == 1
    assert b"Learner login" in response.data
    assert b"Parent login" in response.data

    skin = client.get("/static/dashboard-skin.css")
    assert skin.status_code == 200
    assert b"#F4F7F5" in skin.data
    assert b"#0B5D43" in skin.data
    assert b"@media (min-width: 768px)" in skin.data
    assert b".menu-toggle { display: none !important; }" in skin.data
    assert b"object-fit: cover" in skin.data
    assert b"prefers-reduced-motion" in skin.data
    script = client.get("/static/app.js")
    assert b"showFallback" in script.data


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
        response = app.test_client().get("/")
        assert response.status_code == 200
        assert response.data.count(b'class="course-card"') == 6
        with app.app_context():
            courses = Course.query.order_by(Course.id).all()
            assert len(courses) == 6
            assert User.query.count() == 0
            assert all(course.is_published and 3 <= len(course.lessons) <= 4 for course in courses)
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
                Tutor.query.filter_by(verified=True).count(),
            )
            seed_curriculum_data()
            after_counts = (
                Course.query.count(), Lesson.query.count(), QuizQuestion.query.count(),
                Tutor.query.filter_by(verified=True).count(),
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
    result = app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code == 0
    with app.app_context():
        admin = User.query.filter_by(email="bootstrap.admin@example.test").one()
        assert admin.role == "admin"
        assert admin.check_password("A-very-strong-admin-password")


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


def test_dashboard_recommends_low_scoring_lessons(client):
    login(client)
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert b"Recommended revision" in response.data
    assert b"Understanding fractions" in response.data
    assert b"Revise" in response.data


def test_learner_dashboard_uses_visual_welcome_kpis_subjects_and_revision(client):
    login(client)
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert b"welcome-avatar" in response.data
    assert b"Resume Lesson" in response.data
    assert response.data.count(b'class="kpi-icon kpi-') == 4
    assert response.data.count(b'class="visual-image subject-cover"') == 2
    assert b"revision-skill-icon" in response.data
    assert b'class="button revise-button"' in response.data
    assert b"6-Day Study Streak" in response.data
    assert b"Basic plan" in response.data


def test_recommendation_clears_after_latest_score_reaches_sixty(client):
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
    assert b"No topics below 60% yet" in response.data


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
    client.get("/logout")
    login(client)
    assert b"Diaspora Tuition Plan" in client.get("/dashboard").data
