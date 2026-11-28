import os
import re
import secrets
import click
from threading import Lock
from functools import wraps
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html import escape, unescape
from html.parser import HTMLParser
from io import BytesIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import urlparse

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, session, url_for
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_sqlalchemy import SQLAlchemy
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
from sqlalchemy import UniqueConstraint, inspect as sqlalchemy_inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy import or_
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.login_message_category = "info"

STUDENT_TIMEZONES = {
    "Africa/Nairobi": "EAT (Nairobi)",
    "Europe/London": "GMT/BST (UK)",
    "America/New_York": "EST (USA/Canada)",
    "America/Los_Angeles": "PST (USA/Canada)",
    "Asia/Dubai": "GST (UAE)",
    "Asia/Qatar": "GST (Qatar)",
}
PLANS = {
    "basic": {"name": "Basic plan", "price_usd": 0, "price_kes": 0},
    "standard": {"name": "Standard", "price_usd": 12, "price_kes": 1500},
    "diaspora": {"name": "Diaspora 1-on-1 Tuition", "price_usd": 49, "price_kes": 6200},
}
ALLOWED_RICH_TAGS = {
    "p", "strong", "b", "em", "i", "ul", "ol", "li", "h3", "h4", "blockquote", "code", "br",
}


class RichTextSanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.output = []

    def handle_starttag(self, tag, attrs):
        if tag in ALLOWED_RICH_TAGS:
            self.output.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag in ALLOWED_RICH_TAGS and tag != "br":
            self.output.append(f"</{tag}>")

    def handle_data(self, data):
        self.output.append(escape(data))


def sanitize_rich_text(value):
    parser = RichTextSanitizer()
    parser.feed(value or "")
    parser.close()
    return "".join(parser.output)


def build_lesson_pdf(lesson, course):
    """Build a printable handout locally without sending lesson content externally."""
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.7 * inch,
        leftMargin=0.7 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.65 * inch,
        title=f"{course.title} - {lesson.title}",
    )
    story = [
        Paragraph("ELITE REVISION", styles["Title"]),
        Spacer(1, 0.18 * inch),
        Paragraph(escape(course.title), styles["Heading1"]),
        Paragraph(escape(lesson.title), styles["Heading2"]),
        Spacer(1, 0.12 * inch),
        Paragraph("Learning objectives", styles["Heading3"]),
    ]
    for objective in lesson.objectives_json:
        safe_objective = escape(objective.encode("latin-1", "replace").decode("latin-1"))
        story.append(Paragraph(f"- {safe_objective}", styles["BodyText"]))
    for heading, content in (
        ("Study notes", lesson.notes_html),
        ("Worked examples", lesson.examples_html),
    ):
        story.extend((Spacer(1, 0.16 * inch), Paragraph(heading, styles["Heading3"])))
        text = re.sub(r"</(?:p|li|h[34]|blockquote)>", "\n", content or "")
        text = re.sub(r"<[^>]+>", " ", unescape(text))
        for paragraph in (part.strip() for part in text.splitlines()):
            if paragraph:
                safe_paragraph = escape(
                    paragraph.encode("latin-1", "replace").decode("latin-1")
                )
                story.append(Paragraph(safe_paragraph, styles["BodyText"]))
                story.append(Spacer(1, 0.07 * inch))
    document.build(story)
    return buffer.getvalue()


class Enrollment(db.Model):
    __tablename__ = "enrollments"
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), primary_key=True)
    enrolled_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="student")
    timezone = db.Column(db.String(64), nullable=False, default="Africa/Nairobi")
    study_streak_days = db.Column(db.Integer, nullable=False, default=0)
    student_link_code = db.Column(db.String(64), unique=True, index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    parent = db.relationship("User", remote_side=[id], backref="children")
    enrolled_courses = db.relationship(
        "Course", secondary="enrollments", back_populates="students"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def first_name(self):
        return self.full_name.split(maxsplit=1)[0]


class Course(db.Model):
    __tablename__ = "courses"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    curriculum = db.Column(db.String(40), nullable=False)
    level = db.Column(db.String(80), nullable=False)
    subject = db.Column(db.String(80), nullable=False)
    price_usd = db.Column(db.Numeric(8, 2), nullable=False, default=0)
    price_kes = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    is_published = db.Column(db.Boolean, nullable=False, default=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    creator = db.relationship("User", foreign_keys=[created_by_id])
    students = db.relationship(
        "User", secondary="enrollments", back_populates="enrolled_courses"
    )
    lessons = db.relationship(
        "Lesson", back_populates="course", cascade="all, delete-orphan",
        order_by="Lesson.order_index",
    )
    questions = db.relationship(
        "QuizQuestion", back_populates="course", cascade="all, delete-orphan"
    )


class Lesson(db.Model):
    __tablename__ = "lessons"
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    objectives_json = db.Column(db.JSON, nullable=False, default=list)
    notes_html = db.Column(db.Text, nullable=False, default="")
    examples_html = db.Column(db.Text, nullable=False, default="")
    pdf_url = db.Column(db.String(500))
    pdf_data = db.Column(db.LargeBinary)
    pdf_filename = db.Column(db.String(255))
    order_index = db.Column(db.Integer, nullable=False, default=0)
    course = db.relationship("Course", back_populates="lessons")
    questions = db.relationship("QuizQuestion", back_populates="lesson")


class QuizQuestion(db.Model):
    __tablename__ = "quiz_questions"
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    lesson_id = db.Column(db.Integer, db.ForeignKey("lessons.id"))
    question_text = db.Column(db.Text, nullable=False)
    option_a = db.Column(db.String(500), nullable=False)
    option_b = db.Column(db.String(500), nullable=False)
    option_c = db.Column(db.String(500), nullable=False)
    option_d = db.Column(db.String(500), nullable=False)
    correct_option = db.Column(db.String(1), nullable=False)
    explanation = db.Column(db.Text, nullable=False, default="")
    course = db.relationship("Course", back_populates="questions")
    lesson = db.relationship("Lesson", back_populates="questions")


class ExamAttempt(db.Model):
    __tablename__ = "exam_attempts"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    lesson_id = db.Column(db.Integer, db.ForeignKey("lessons.id"))
    score_percent = db.Column(db.Float, nullable=False)
    total_questions = db.Column(db.Integer, nullable=False)
    completed_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    student = db.relationship("User")
    course = db.relationship("Course")
    lesson = db.relationship("Lesson")


class TutorSlot(db.Model):
    __tablename__ = "tutor_slots"
    id = db.Column(db.Integer, primary_key=True)
    tutor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    subject = db.Column(db.String(80), nullable=False)
    scheduled_utc = db.Column(db.DateTime, nullable=False)
    meeting_link = db.Column(db.String(500))
    tutor = db.relationship("User")
    booking = db.relationship("TutorBooking", back_populates="slot", uselist=False)


class TutorBooking(db.Model):
    __tablename__ = "tutor_bookings"
    id = db.Column(db.Integer, primary_key=True)
    slot_id = db.Column(db.Integer, db.ForeignKey("tutor_slots.id"), unique=True)
    tutor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    subject = db.Column(db.String(80), nullable=False)
    scheduled_utc = db.Column(db.DateTime, nullable=False)
    meeting_link = db.Column(db.String(500))
    status = db.Column(db.String(20), nullable=False, default="upcoming")
    tutor = db.relationship("User", foreign_keys=[tutor_id])
    student = db.relationship("User", foreign_keys=[student_id])
    slot = db.relationship("TutorSlot", back_populates="booking")


class LessonProgress(db.Model):
    __tablename__ = "lesson_progress"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    lesson_id = db.Column(db.Integer, db.ForeignKey("lessons.id"), nullable=False)
    completed_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    __table_args__ = (UniqueConstraint("student_id", "lesson_id"),)


class Subscription(db.Model):
    __tablename__ = "subscriptions"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    status = db.Column(db.String(30), nullable=False, default="active")
    plan_name = db.Column(db.String(100), nullable=False, default="Family learning plan")
    plan_key = db.Column(db.String(40), nullable=False, default="basic")
    amount_usd = db.Column(db.Numeric(8, 2), nullable=False, default=0)
    amount_kes = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    renews_at = db.Column(db.DateTime)


class Tutor(db.Model):
    __tablename__ = "tutors"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True)
    full_name = db.Column(db.String(120), nullable=False)
    bio = db.Column(db.Text, nullable=False, default="")
    tsc_credentials = db.Column(db.String(255), nullable=False, default="")
    cambridge_credentials = db.Column(db.String(255), nullable=False, default="")
    verification_notes = db.Column(db.Text)
    verified = db.Column(db.Boolean, nullable=False, default=False)
    curriculum = db.Column(db.String(80), nullable=False)
    subjects = db.Column(db.JSON, nullable=False, default=list)
    hourly_rate_usd = db.Column(db.Numeric(8, 2), nullable=False)
    hourly_rate_kes = db.Column(db.Numeric(10, 2), nullable=False)
    timezone = db.Column(db.String(64), nullable=False, default="Africa/Nairobi")
    rating = db.Column(db.Float, nullable=False, default=4.8)
    review_count = db.Column(db.Integer, nullable=False, default=0)
    availability_summary = db.Column(db.String(255), nullable=False, default="")
    meeting_platform = db.Column(db.String(30), nullable=False, default="Jitsi")
    meeting_link = db.Column(db.String(500))
    is_available = db.Column(db.Boolean, nullable=False, default=True)
    user = db.relationship("User")


class TuitionBooking(db.Model):
    __tablename__ = "tuition_bookings"
    id = db.Column(db.Integer, primary_key=True)
    tutor_id = db.Column(db.Integer, db.ForeignKey("tutors.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    subject = db.Column(db.String(80), nullable=False)
    scheduled_utc = db.Column(db.DateTime, nullable=False)
    student_timezone = db.Column(db.String(64), nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False, default=60)
    status = db.Column(db.String(20), nullable=False, default="confirmed")
    meeting_link = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    tutor = db.relationship("Tutor")
    student = db.relationship("User")
    __table_args__ = (
        UniqueConstraint("tutor_id", "scheduled_utc", name="uq_tutor_booking_time"),
    )


class PaymentSubmission(db.Model):
    __tablename__ = "payment_submissions"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    plan_key = db.Column(db.String(40), nullable=False)
    plan_name = db.Column(db.String(100), nullable=False)
    amount_usd = db.Column(db.Numeric(8, 2), nullable=False)
    amount_kes = db.Column(db.Numeric(10, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    payment_method = db.Column(db.String(20), nullable=False)
    transaction_code = db.Column(db.String(30), unique=True)
    checkout_url = db.Column(db.String(1000))
    status = db.Column(db.String(20), nullable=False, default="pending")
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    reviewed_at = db.Column(db.DateTime)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    student = db.relationship("User", foreign_keys=[student_id])
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    configured_database_url = os.environ.get("DATABASE_URL", "").strip()
    database_url = configured_database_url or "sqlite:///elite_revision.db"
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        SQLALCHEMY_DATABASE_URI=database_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True, "pool_recycle": 280},
        EXAM_DURATION_SECONDS=30 * 60,
        APP_ENV=os.environ.get("APP_ENV", "development").lower(),
        DEMO_MODE=os.environ.get("DEMO_MODE", "false").lower() in {"1", "true", "yes"},
        ADMIN_EMAIL=os.environ.get("ADMIN_EMAIL", "").strip().lower(),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD", ""),
        ADMIN_REGISTRATION_KEY=os.environ.get("ADMIN_REGISTRATION_KEY", ""),
        INTASEND_PAYMENT_LINK=os.environ.get("INTASEND_PAYMENT_LINK", ""),
        PAYPAL_ME_URL=os.environ.get("PAYPAL_ME_URL", ""),
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "false").lower() in {"1", "true", "yes"},
    )
    if test_config:
        app.config.update(test_config)
    if app.config["APP_ENV"] == "production" and not app.config.get("TESTING"):
        missing = [
            key for key, value in {
                "DATABASE_URL": configured_database_url,
                "SECRET_KEY": app.config.get("SECRET_KEY"),
                "ADMIN_EMAIL": app.config.get("ADMIN_EMAIL"),
                "ADMIN_PASSWORD": app.config.get("ADMIN_PASSWORD"),
            }.items() if not value
        ]
        if missing:
            raise RuntimeError(
                "Production configuration is missing required environment variables: "
                + ", ".join(missing)
            )
        if not app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql+psycopg://"):
            raise RuntimeError("Production DATABASE_URL must point to PostgreSQL.")
        if len(app.config["SECRET_KEY"]) < 32:
            raise RuntimeError("Production SECRET_KEY must contain at least 32 characters.")
        if len(app.config["ADMIN_PASSWORD"]) < 16:
            raise RuntimeError("Production ADMIN_PASSWORD must contain at least 16 characters.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", app.config["ADMIN_EMAIL"]):
            raise RuntimeError("Production ADMIN_EMAIL must be a valid email address.")
        if not app.config["SESSION_COOKIE_SECURE"]:
            raise RuntimeError("Production SESSION_COOKIE_SECURE must be enabled.")
        if app.config["DEMO_MODE"]:
            raise RuntimeError("DEMO_MODE must remain disabled in production.")
    elif not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = secrets.token_hex(32)
    os.makedirs(app.instance_path, exist_ok=True)
    db.init_app(app)

    seed_lock = Lock()

    @app.before_request
    def initialize_curriculum_content():
        if request.endpoint in {"static", "healthz"} or app.extensions.get(
            "curriculum_content_ready"
        ):
            return
        with seed_lock:
            if app.extensions.get("curriculum_content_ready"):
                return
            apply_additive_schema_updates()
            seed_curriculum_data()
            app.extensions["curriculum_content_ready"] = True

    login_manager.init_app(app)

    @app.template_filter("money")
    def money(value, currency="USD"):
        return f"{currency} {value:,.2f}"

    @app.template_filter("localtime")
    def localtime(value, zone_name):
        return value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone_name)).strftime(
            "%a, %b %d · %I:%M %p"
        )

    @app.get("/healthz")
    def healthz():
        return jsonify(status="ok")

    @app.route("/demo-view/<view>")
    def demo_view(view):
        if not app.config["DEMO_MODE"]:
            abort(404)
        if view not in {"public", "learner", "parent", "administrator"}:
            abort(404)
        session["demo_view"] = view
        if view == "public":
            if current_user.is_authenticated:
                logout_user()
            return redirect(url_for("index"))
        role = {"learner": "student", "parent": "parent", "administrator": "admin"}[view]
        demo_emails = {
            "student": "student@eliterevision.test",
            "parent": "parent@eliterevision.test",
            "admin": "admin@eliterevision.test",
        }
        demo_user = User.query.filter_by(email=demo_emails[role], role=role).first()
        if demo_user is None:
            flash("Demo accounts are not initialized. Run flask --app app init-db.", "error")
            return redirect(url_for("index"))
        login_user(demo_user)
        destination = "parent_report" if role == "parent" else "dashboard"
        return redirect(url_for(destination))

    def render_catalog(curriculum="", limit=None):
        seed_curriculum_data()
        published_courses = Course.query.filter_by(is_published=True).order_by(Course.id).all()
        courses_query = Course.query.filter_by(is_published=True)
        if curriculum in ("Cambridge International", "Kenya CBC"):
            courses_query = courses_query.filter_by(curriculum=curriculum)
        courses_query = courses_query.order_by(Course.id)
        if limit is not None:
            courses_query = courses_query.limit(limit)
        courses = courses_query.all()
        english_course = next(
            (course for course in published_courses
             if course.subject == "English" and course.curriculum == "Cambridge International"),
            next((course for course in published_courses if course.subject == "English"), None),
        )
        math_course = next(
            (course for course in published_courses
             if course.subject == "Mathematics" and course.curriculum == "Cambridge International"),
            next((course for course in published_courses if course.subject == "Mathematics"), None),
        )
        science_course = next(
            (course for course in published_courses if course.subject in {"Science", "Biology"}),
            english_course or math_course,
        )
        preview_subjects = [
            {"course": english_course, "percent": 83, "label": "English — Cambridge · Stage 6"},
            {"course": math_course, "percent": 71, "label": "Mathematics — Cambridge · Stage 6"},
        ]
        preview_topics = []
        for title, course in zip(
            ("Inference", "Vocabulary", "Retrieval", "Evidence"),
            (english_course, english_course, math_course, science_course),
        ):
            if course and course.lessons:
                preview_topics.append({
                    "title": title,
                    "course": course,
                    "lesson": course.lessons[0],
                })
        return render_template(
            "index.html",
            courses=courses,
            curriculum=curriculum,
            preview_subjects=preview_subjects,
            preview_topics=preview_topics,
        )

    @app.get("/")
    def index():
        return render_catalog(request.args.get("curriculum", ""), limit=6)

    @app.get("/cambridge")
    def cambridge_catalog():
        return render_catalog("Cambridge International")

    @app.get("/cbc")
    def cbc_catalog():
        return render_catalog("Kenya CBC")

    @app.get("/courses")
    def course_catalog():
        return render_catalog()

    @app.context_processor
    def template_context():
        return {
            "student_timezones": STUDENT_TIMEZONES,
            "current_subscription": (
                Subscription.query.filter_by(student_id=current_user.id).first()
                if current_user.is_authenticated and current_user.role in {"student", "parent"}
                else None
            ),
        }

    def roles_required(*roles):
        def decorator(view):
            @wraps(view)
            @login_required
            def wrapped(*args, **kwargs):
                if current_user.role not in roles:
                    abort(403)
                return view(*args, **kwargs)
            return wrapped
        return decorator

    def can_manage_course(course):
        return current_user.role == "admin" or (
            current_user.role == "tutor" and course.created_by_id == current_user.id
        )

    @app.get("/admin")
    @roles_required("admin")
    def admin_dashboard():
        return redirect(url_for("admin_courses"))

    @app.route("/examinations")
    @app.route("/exams")
    def examinations():
        seed_curriculum_data()
        courses = Course.query.filter_by(is_published=True).order_by(Course.id).all()
        return render_template("examinations.html", courses=courses)

    @app.route("/tutors")
    def tutors():
        seed_curriculum_data()
        available_tutors = Tutor.query.filter_by(verified=True, is_available=True).order_by(
            Tutor.full_name
        ).all()
        children = current_user.children if current_user.is_authenticated and current_user.role == "parent" else []
        upcoming_bookings = []
        if current_user.is_authenticated:
            student_ids = [current_user.id, *[child.id for child in children]]
            upcoming_bookings = TuitionBooking.query.filter(
                TuitionBooking.student_id.in_(student_ids),
                TuitionBooking.status == "confirmed",
                TuitionBooking.scheduled_utc >= datetime.now(timezone.utc).replace(tzinfo=None),
            ).order_by(TuitionBooking.scheduled_utc).all()
        return render_template(
            "tutors.html", tutors=available_tutors, children=children,
            upcoming_bookings=upcoming_bookings,
        )

    @app.route("/practice", methods=["GET", "POST"])
    def free_practice():
        seed_curriculum_data()
        valid_curricula = {"Cambridge International", "Kenya CBC"}
        result = None
        curriculum = (
            request.form.get("curriculum", "") if request.method == "POST"
            else request.args.get("curriculum", "")
        )
        if curriculum and curriculum not in valid_curricula:
            abort(400)

        if request.method == "POST":
            saved_ids = session.get("diagnostic_question_ids", [])
            saved_curriculum = session.get("diagnostic_curriculum")
            if not saved_ids or saved_curriculum != curriculum:
                flash("Start a diagnostic test before submitting answers.", "error")
                return redirect(url_for("free_practice", curriculum=curriculum))
            found = QuizQuestion.query.join(Course).filter(
                QuizQuestion.id.in_(saved_ids),
                Course.curriculum == curriculum,
                Course.is_published.is_(True),
            ).all()
            questions_by_id = {question.id: question for question in found}
            questions = [
                questions_by_id[question_id]
                for question_id in saved_ids
                if question_id in questions_by_id
            ]
            if len(questions) != 5:
                session.pop("diagnostic_question_ids", None)
                session.pop("diagnostic_curriculum", None)
                flash("This diagnostic test is no longer available. Please start again.", "error")
                return redirect(url_for("free_practice", curriculum=curriculum))
            answers = {
                question.id: request.form.get(f"question_{question.id}", "").upper()
                for question in questions
            }
            correct = sum(
                answers[question.id] == question.correct_option
                for question in questions
            )
            topic_scores = {}
            for question in questions:
                topic = question.lesson.title if question.lesson else question.course.subject
                score = topic_scores.setdefault(topic, {"correct": 0, "total": 0})
                score["total"] += 1
                score["correct"] += answers[question.id] == question.correct_option
            result = {
                "correct": correct,
                "total": len(questions),
                "score": round(correct * 100 / len(questions)),
                "topic_scores": [
                    {
                        "topic": topic,
                        "correct": score["correct"],
                        "total": score["total"],
                        "percent": round(score["correct"] * 100 / score["total"]),
                    }
                    for topic, score in topic_scores.items()
                ],
            }
            session.pop("diagnostic_question_ids", None)
            session.pop("diagnostic_curriculum", None)
            return render_template(
                "practice.html", curriculum=curriculum, questions=questions,
                answers=answers, result=result,
            )

        questions = []
        if curriculum:
            questions = QuizQuestion.query.join(Course).filter(
                Course.curriculum == curriculum,
                Course.is_published.is_(True),
            ).order_by(Course.id, QuizQuestion.id).limit(5).all()
            if len(questions) == 5:
                session["diagnostic_question_ids"] = [question.id for question in questions]
                session["diagnostic_curriculum"] = curriculum
        return render_template(
            "practice.html", curriculum=curriculum, questions=questions,
            answers={}, result=result,
        )

    @app.post("/tutors/book")
    @login_required
    def book_tutor():
        if current_user.role not in {"student", "parent"}:
            abort(403)
        tutor = Tutor.query.filter_by(
            id=request.form.get("tutor_id", type=int),
            verified=True, is_available=True,
        ).with_for_update().first_or_404()
        student = current_user
        if current_user.role == "parent":
            student = User.query.filter_by(
                id=request.form.get("student_id", type=int),
                parent_id=current_user.id,
                role="student",
            ).first()
            if student is None:
                flash("Choose a learner linked to your parent account.", "error")
                return redirect(url_for("tutors"))

        zone_name = request.form.get("student_timezone", "")
        try:
            if zone_name not in STUDENT_TIMEZONES:
                raise ZoneInfoNotFoundError(zone_name)
            local_zone = ZoneInfo(zone_name)
            local_start = datetime.fromisoformat(request.form.get("scheduled_local", ""))
            if local_start.tzinfo is not None:
                raise ValueError("Choose a local date and time.")
            localized_start = local_start.replace(tzinfo=local_zone, fold=0)
            scheduled_utc = localized_start.astimezone(timezone.utc).replace(tzinfo=None)
            if scheduled_utc.replace(tzinfo=timezone.utc).astimezone(local_zone).replace(tzinfo=None) != local_start:
                raise ValueError("That local time does not exist because the clocks change. Choose another time.")
        except (ValueError, ZoneInfoNotFoundError):
            flash("Choose a valid date, time, and time zone.", "error")
            return redirect(url_for("tutors"))
        if scheduled_utc <= datetime.now(timezone.utc).replace(tzinfo=None):
            flash("Choose a future session time.", "error")
            return redirect(url_for("tutors"))

        duration = request.form.get("duration_minutes", type=int)
        if duration not in (30, 60):
            flash("Choose a 30- or 60-minute session.", "error")
            return redirect(url_for("tutors"))
        end_time = scheduled_utc + timedelta(minutes=duration)
        other_bookings = TuitionBooking.query.filter_by(
            tutor_id=tutor.id, status="confirmed"
        ).all()
        if any(
            scheduled_utc < booking.scheduled_utc + timedelta(minutes=booking.duration_minutes)
            and end_time > booking.scheduled_utc
            for booking in other_bookings
        ):
            flash("That tutor already has a session at this time. Choose another time.", "error")
            return redirect(url_for("tutors"))

        if tutor.meeting_platform == "Jitsi":
            meeting_link = f"https://meet.jit.si/EliteRevision-{secrets.token_urlsafe(12)}"
        elif tutor.meeting_platform in {"Google Meet", "Zoom", "Custom"} and tutor.meeting_link:
            parsed_link = urlparse(tutor.meeting_link)
            allowed_hosts = {
                "Google Meet": {"meet.google.com"},
                "Zoom": {"zoom.us", "www.zoom.us"},
                "Custom": set(),
            }
            host_allowed = parsed_link.hostname in allowed_hosts.get(tutor.meeting_platform, set())
            if tutor.meeting_platform == "Custom":
                host_allowed = bool(parsed_link.hostname)
            if parsed_link.scheme != "https" or not host_allowed:
                flash("This tutor's classroom URL is invalid. Please contact support.", "error")
                return redirect(url_for("tutors"))
            meeting_link = tutor.meeting_link
        else:
            flash("This tutor has not configured a classroom link yet.", "error")
            return redirect(url_for("tutors"))
        booking = TuitionBooking(
            tutor_id=tutor.id,
            student_id=student.id,
            subject=tutor.subjects[0] if tutor.subjects else "Tuition",
            scheduled_utc=scheduled_utc,
            student_timezone=zone_name,
            duration_minutes=duration,
            status="confirmed",
            meeting_link=meeting_link,
        )
        db.session.add(booking)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That tutor has just been booked at this time. Choose another time.", "error")
            return redirect(url_for("tutors"))
        flash(f"Your session with {tutor.full_name} is confirmed.", "success")
        return redirect(url_for("tutors"))

    def save_course(form, creator):
        title = form.get("title", "").strip()
        curriculum = form.get("curriculum", "")
        level = form.get("level", "").strip()
        subject = form.get("subject", "").strip()
        if not title or not level or not subject:
            raise ValueError("Course title, level and subject are required.")
        if curriculum not in {"Cambridge International", "Kenya CBC"}:
            raise ValueError("Choose Cambridge International or Kenya CBC.")
        try:
            price_usd = Decimal(form.get("price_usd", "0"))
            price_kes = Decimal(form.get("price_kes", "0"))
            if price_usd < 0 or price_kes < 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            raise ValueError("Course prices must be valid, non-negative amounts.")
        course = Course(
            title=title[:160],
            curriculum=curriculum,
            level=level[:80],
            subject=subject[:80],
            price_usd=price_usd,
            price_kes=price_kes,
            is_published=creator.role == "admin" and form.get("is_published") == "on",
            created_by_id=creator.id,
        )
        db.session.add(course)
        db.session.commit()
        return course

    def managed_course_or_404(course_id):
        course = db.session.get(Course, course_id)
        if course is None:
            abort(404)
        if not can_manage_course(course):
            abort(403)
        return course

    @app.route("/admin/courses", methods=["GET", "POST"])
    @roles_required("admin")
    def admin_courses():
        if request.method == "POST":
            try:
                course = save_course(request.form, current_user)
            except ValueError as error:
                flash(str(error), "error")
            else:
                flash(f"{course.title} is ready for content.", "success")
                return redirect(url_for("admin_courses"))
        courses = Course.query.order_by(Course.title).all()
        return render_template("course_builder.html", courses=courses, builder_role="admin")

    @app.post("/admin/courses/<int:course_id>/publish")
    @roles_required("admin")
    def publish_course(course_id):
        course = db.session.get(Course, course_id)
        if course is None:
            abort(404)
        course.is_published = not course.is_published
        db.session.commit()
        flash(f"{course.title} is now {'published' if course.is_published else 'a draft'}.", "success")
        return redirect(url_for("admin_courses"))

    @app.route("/tutor/materials", methods=["GET", "POST"])
    @roles_required("tutor", "admin")
    def tutor_materials():
        if request.method == "POST":
            try:
                course = save_course(request.form, current_user)
            except ValueError as error:
                flash(str(error), "error")
            else:
                flash(f"{course.title} has been added to your materials.", "success")
                return redirect(url_for("tutor_materials"))
        query = Course.query.order_by(Course.title)
        if current_user.role == "tutor":
            query = query.filter_by(created_by_id=current_user.id)
        return render_template(
            "course_builder.html", courses=query.all(), builder_role="tutor"
        )

    @app.route("/tutor/profile", methods=["GET", "POST"])
    @roles_required("tutor")
    def tutor_profile():
        profile = Tutor.query.filter_by(user_id=current_user.id).first_or_404()
        if request.method == "POST":
            curriculum = request.form.get("curriculum", "")
            if curriculum not in {"Cambridge International", "Kenya CBC", "Both"}:
                flash("Choose the curriculum you teach.", "error")
                return redirect(url_for("tutor_profile"))
            subjects = [
                subject.strip()[:80] for subject in request.form.get("subjects", "").split(",")
                if subject.strip()
            ]
            try:
                rate_usd = Decimal(request.form.get("hourly_rate_usd", "0"))
                rate_kes = Decimal(request.form.get("hourly_rate_kes", "0"))
                if not rate_usd.is_finite() or not rate_kes.is_finite() or rate_usd < 0 or rate_kes < 0:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                flash("Enter valid, non-negative tutor rates.", "error")
                return redirect(url_for("tutor_profile"))
            platform = request.form.get("meeting_platform", "")
            meeting_link = request.form.get("meeting_link", "").strip()
            if not subjects or platform not in {"Jitsi", "Google Meet", "Zoom"}:
                flash("Add teaching subjects and choose a supported classroom platform.", "error")
                return redirect(url_for("tutor_profile"))
            if platform != "Jitsi":
                parsed_link = urlparse(meeting_link)
                allowed_hosts = {"meet.google.com"} if platform == "Google Meet" else {"zoom.us", "www.zoom.us"}
                if parsed_link.scheme != "https" or parsed_link.hostname not in allowed_hosts:
                    flash("Enter a valid secure Google Meet or Zoom classroom URL.", "error")
                    return redirect(url_for("tutor_profile"))
            credentials_changed = (
                profile.tsc_credentials != request.form.get("tsc_credentials", "").strip()
                or profile.cambridge_credentials != request.form.get("cambridge_credentials", "").strip()
            )
            profile.bio = request.form.get("bio", "").strip()[:2000]
            profile.tsc_credentials = request.form.get("tsc_credentials", "").strip()[:255]
            profile.cambridge_credentials = request.form.get("cambridge_credentials", "").strip()[:255]
            profile.curriculum = curriculum
            profile.subjects = subjects
            profile.hourly_rate_usd = rate_usd
            profile.hourly_rate_kes = rate_kes
            profile.timezone = request.form.get("timezone", "Africa/Nairobi")
            if profile.timezone not in STUDENT_TIMEZONES:
                flash("Choose a valid tutor time zone.", "error")
                return redirect(url_for("tutor_profile"))
            profile.meeting_platform = platform
            profile.meeting_link = meeting_link[:500] or None
            profile.is_available = request.form.get("is_available") == "on"
            if credentials_changed:
                profile.verified = False
            db.session.commit()
            flash(
                "Your credentials changed and your profile needs admin re-verification."
                if credentials_changed else "Your tutor profile has been updated.",
                "success",
            )
            return redirect(url_for("tutor_profile"))
        return render_template("tutor_profile.html", tutor=profile)

    @app.post("/content/course/<int:course_id>/lessons")
    @roles_required("admin", "tutor")
    def create_lesson(course_id):
        course = managed_course_or_404(course_id)
        title = request.form.get("title", "").strip()
        if not title:
            flash("Add a lesson title.", "error")
            return redirect(url_for("admin_courses" if current_user.role == "admin" else "tutor_materials"))
        objectives = [
            item.strip()[:300] for item in request.form.get("objectives", "").splitlines()
            if item.strip()
        ]
        upload = request.files.get("pdf_file")
        pdf_data = upload.read() if upload and upload.filename else None
        if pdf_data and (len(pdf_data) > 8 * 1024 * 1024 or not pdf_data.startswith(b"%PDF-")):
            flash("Revision packs must be valid PDF files under 8 MB.", "error")
            return redirect(url_for("admin_courses" if current_user.role == "admin" else "tutor_materials"))
        lesson_obj = Lesson(
            course_id=course.id,
            title=title[:160],
            objectives_json=objectives,
            notes_html=sanitize_rich_text(request.form.get("notes_html", "")),
            examples_html=sanitize_rich_text(request.form.get("examples_html", "")),
            pdf_data=pdf_data,
            pdf_filename=secure_filename(upload.filename)[:255] if pdf_data else None,
            order_index=(max((lesson.order_index for lesson in course.lessons), default=0) + 1),
        )
        db.session.add(lesson_obj)
        db.session.flush()
        lesson_obj.pdf_url = url_for(
            "lesson_resource", course_id=course.id, lesson_id=lesson_obj.id
        )
        db.session.commit()
        flash(f"Lesson “{lesson_obj.title}” added.", "success")
        return redirect(url_for("admin_courses" if current_user.role == "admin" else "tutor_materials"))

    @app.post("/content/lesson/<int:lesson_id>/questions")
    @roles_required("admin", "tutor")
    def create_question(lesson_id):
        lesson_obj = db.session.get(Lesson, lesson_id)
        if lesson_obj is None:
            abort(404)
        if not can_manage_course(lesson_obj.course):
            abort(403)
        correct_option = request.form.get("correct_option", "").upper()
        values = {
            "question_text": request.form.get("question_text", "").strip(),
            "option_a": request.form.get("option_a", "").strip(),
            "option_b": request.form.get("option_b", "").strip(),
            "option_c": request.form.get("option_c", "").strip(),
            "option_d": request.form.get("option_d", "").strip(),
        }
        if not all(values.values()) or correct_option not in {"A", "B", "C", "D"}:
            flash("Enter the question, all four options and its correct answer.", "error")
        else:
            db.session.add(QuizQuestion(
                course_id=lesson_obj.course_id,
                lesson_id=lesson_obj.id,
                correct_option=correct_option,
                explanation=sanitize_rich_text(request.form.get("explanation", "")),
                **values,
            ))
            db.session.commit()
            flash("Practice and examination question added.", "success")
        return redirect(url_for("admin_courses" if current_user.role == "admin" else "tutor_materials"))

    @app.get("/admin/tutors")
    @roles_required("admin")
    def admin_tutors():
        tutor_profiles = Tutor.query.order_by(Tutor.verified, Tutor.full_name).all()
        return render_template("admin_tutors.html", tutors=tutor_profiles)

    @app.post("/admin/tutors/<int:tutor_id>/verify")
    @roles_required("admin")
    def verify_tutor(tutor_id):
        tutor = db.session.get(Tutor, tutor_id)
        if tutor is None:
            abort(404)
        if not (tutor.tsc_credentials or tutor.cambridge_credentials):
            flash("Add and review teaching credentials before verifying this tutor.", "error")
            return redirect(url_for("admin_tutors"))
        tutor.verified = True
        tutor.verification_notes = request.form.get("verification_notes", "").strip()[:1000]
        db.session.commit()
        flash(f"{tutor.full_name}'s tutor profile is verified.", "success")
        return redirect(url_for("admin_tutors"))

    def new_student_link_code():
        code = secrets.token_urlsafe(24)
        while User.query.filter_by(student_link_code=code).first():
            code = secrets.token_urlsafe(24)
        return code

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            role = request.form.get("role", "student")
            timezone_name = request.form.get("timezone", "Africa/Nairobi")
            if (
                not name or len(name) > 120 or len(email) > 255
                or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
                or len(password) < 10
            ):
                flash(                "Enter your name, a valid email, and a password of at least 10 characters.", "error")
            elif User.query.filter_by(email=email).first():
                flash("An account with that email already exists.", "error")
            elif role not in {"student", "parent", "tutor", "admin"}:
                flash("Choose a supported account type.", "error")
            elif timezone_name not in STUDENT_TIMEZONES:
                flash("Choose a valid time zone.", "error")
            elif role == "admin" and (
                not app.config["ADMIN_REGISTRATION_KEY"]
                or not secrets.compare_digest(
                    request.form.get("admin_registration_key", ""),
                    app.config["ADMIN_REGISTRATION_KEY"],
                )
            ):
                flash("Administrator registration requires a valid invitation key.", "error")
            elif role == "tutor" and not (
                request.form.get("tsc_credentials", "").strip()
                or request.form.get("cambridge_credentials", "").strip()
            ):
                flash("Tutors must provide TSC or Cambridge teaching credentials.", "error")
            else:
                user = User(
                    full_name=name,
                    email=email,
                    role=role,
                    timezone=timezone_name,
                    student_link_code=new_student_link_code() if role == "student" else None,
                )
                user.set_password(password)
                db.session.add(user)
                db.session.flush()
                if role == "tutor":
                    curriculum = request.form.get("curriculum", "")
                    if curriculum not in {"Cambridge International", "Kenya CBC", "Both"}:
                        db.session.rollback()
                        flash("Choose the curriculum you teach.", "error")
                        return render_template("auth.html", mode="register")
                    subjects = [
                        subject.strip()[:80] for subject in request.form.get("subjects", "").split(",")
                        if subject.strip()
                    ]
                    meeting_platform = request.form.get("meeting_platform", "Jitsi")
                    meeting_link = request.form.get("meeting_link", "").strip()
                    if not subjects:
                        db.session.rollback()
                        flash("Add at least one subject you teach.", "error")
                        return render_template("auth.html", mode="register")
                    if meeting_platform not in {"Jitsi", "Google Meet", "Zoom"}:
                        db.session.rollback()
                        flash("Choose Jitsi, Google Meet or Zoom as your classroom platform.", "error")
                        return render_template("auth.html", mode="register")
                    if meeting_platform != "Jitsi":
                        parsed_link = urlparse(meeting_link)
                        allowed_hosts = (
                            {"meet.google.com"} if meeting_platform == "Google Meet"
                            else {"zoom.us", "www.zoom.us"}
                        )
                        if parsed_link.scheme != "https" or parsed_link.hostname not in allowed_hosts:
                            db.session.rollback()
                            flash("Enter a valid secure Google Meet or Zoom classroom URL.", "error")
                            return render_template("auth.html", mode="register")
                    try:
                        rate_usd = Decimal(request.form.get("hourly_rate_usd", "0"))
                        rate_kes = Decimal(request.form.get("hourly_rate_kes", "0"))
                        if not rate_usd.is_finite() or not rate_kes.is_finite() or rate_usd < 0 or rate_kes < 0:
                            raise InvalidOperation
                    except (InvalidOperation, ValueError):
                        db.session.rollback()
                        flash("Enter valid hourly rates in USD and KES.", "error")
                        return render_template("auth.html", mode="register")
                    db.session.add(Tutor(
                        user_id=user.id,
                        full_name=user.full_name,
                        bio=request.form.get("bio", "").strip()[:2000],
                        tsc_credentials=request.form.get("tsc_credentials", "").strip()[:255],
                        cambridge_credentials=request.form.get("cambridge_credentials", "").strip()[:255],
                        curriculum=curriculum,
                        subjects=subjects,
                        hourly_rate_usd=rate_usd,
                        hourly_rate_kes=rate_kes,
                        timezone=timezone_name,
                        meeting_platform=meeting_platform,
                        meeting_link=meeting_link[:500] or None,
                        is_available=request.form.get("is_available") == "on",
                        verified=False,
                    ))
                db.session.commit()
                login_user(user)
                flash(
                    "Tutor application received. Your profile will appear after admin verification."
                    if role == "tutor" else "Welcome to Elite Revision. Your account is ready.",
                    "success",
                )
                return redirect(url_for("tutor_materials" if role == "tutor" else "parent_report" if role == "parent" else "dashboard"))
        return render_template("auth.html", mode="register")

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        return redirect(url_for("register"), code=307 if request.method == "POST" else 302)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            user = User.query.filter_by(email=email).first()
            expected_role = request.args.get("role")
            role_matches = expected_role not in {"student", "parent"} or (
                user is not None and user.role == expected_role
            )
            if user and role_matches and user.check_password(request.form.get("password", "")):
                login_user(user)
                if user.role == "parent":
                    return redirect(url_for("parent_report"))
                next_url = request.args.get("next", "")
                if next_url.startswith("/") and not next_url.startswith("//"):
                    return redirect(next_url)
                return redirect(url_for("dashboard"))
            flash("Email or password was not recognised.", "error")
        return render_template("auth.html", mode="login")

    @app.route("/logout")
    @login_required
    def logout():
        logout_user()
        return redirect(url_for("index"))

    @app.post("/parent/link-student")
    @roles_required("parent")
    def link_student():
        code = request.form.get("student_link_code", "").strip()
        learner = User.query.filter_by(
            student_link_code=code, role="student"
        ).first()
        if not code or learner is None:
            flash("That learner link code was not found.", "error")
        elif learner.parent_id and learner.parent_id != current_user.id:
            flash("That learner is already linked to another parent account.", "error")
        elif learner.parent_id == current_user.id:
            flash("That learner is already linked to your account.", "info")
        else:
            learner.parent_id = current_user.id
            db.session.commit()
            flash(f"{learner.full_name} is now linked to your parent account.", "success")
        return redirect(url_for("parent_report"))

    @app.post("/parent/children")
    @roles_required("parent")
    def create_child_account():
        name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        timezone_name = request.form.get("timezone", "Africa/Nairobi")
        if (
            not name or len(name) > 120 or len(email) > 255
            or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
            or len(password) < 10
        ):
            flash("Enter the learner's name, email and a password of at least 10 characters.", "error")
        elif timezone_name not in STUDENT_TIMEZONES:
            flash("Choose a valid learner time zone.", "error")
        elif User.query.filter_by(email=email).first():
            flash("An account with that email already exists. Link the existing learner using their code.", "error")
        else:
            learner = User(
                full_name=name,
                email=email,
                role="student",
                parent_id=current_user.id,
                timezone=timezone_name,
                student_link_code=new_student_link_code(),
            )
            learner.set_password(password)
            db.session.add(learner)
            db.session.commit()
            flash(f"Account created for {learner.full_name}. Their learner link code is shown below.", "success")
        return redirect(url_for("parent_report"))

    @app.post("/account/student-link-code/regenerate")
    @roles_required("student")
    def regenerate_student_link_code():
        current_user.student_link_code = new_student_link_code()
        db.session.commit()
        flash("Your parent link code has been refreshed.", "success")
        return redirect(url_for("dashboard"))

    @app.get("/pricing")
    def pricing():
        return render_template("pricing.html", plans=PLANS)

    @app.route("/subscribe", methods=["GET", "POST"])
    @login_required
    def subscribe():
        if current_user.role not in {"student", "parent"}:
            abort(403)
        if request.method == "POST":
            billing_student = current_user
            if current_user.role == "parent":
                billing_student = User.query.filter_by(
                    id=request.form.get("student_id", type=int),
                    parent_id=current_user.id,
                    role="student",
                ).first()
                if billing_student is None:
                    flash("Choose a learner linked to your parent account.", "error")
                    return redirect(url_for("subscribe"))
            plan_key = request.form.get("plan_key", "")
            method = request.form.get("payment_method", "")
            currency = request.form.get("currency", "USD").upper()
            plan = PLANS.get(plan_key)
            if not plan:
                flash("Choose a valid learning plan.", "error")
                return redirect(url_for("subscribe"))
            if plan_key == "basic":
                subscription = Subscription.query.filter_by(student_id=billing_student.id).first()
                if subscription is None:
                    subscription = Subscription(student_id=billing_student.id)
                    db.session.add(subscription)
                subscription.status = "active"
                subscription.plan_key = plan_key
                subscription.plan_name = plan["name"]
                subscription.amount_usd = plan["price_usd"]
                subscription.amount_kes = plan["price_kes"]
                subscription.renews_at = None
                db.session.commit()
                flash("Your Basic plan is active.", "success")
                return redirect(url_for("dashboard"))
            if method == "mpesa":
                currency = "KES"
                transaction_code = request.form.get("transaction_code", "").strip().upper()
                if not re.fullmatch(r"[A-Z0-9]{6,20}", transaction_code):
                    flash("Enter the M-Pesa confirmation code from your receipt.", "error")
                    return redirect(url_for("subscribe"))
                if PaymentSubmission.query.filter_by(transaction_code=transaction_code).first():
                    flash("That M-Pesa confirmation code has already been submitted.", "error")
                    return redirect(url_for("subscribe"))
                checkout_url = None
            elif method in {"intasend", "paypal"}:
                if currency not in {"USD", "GBP", "EUR"}:
                    flash("Choose USD, GBP or EUR for online checkout.", "error")
                    return redirect(url_for("subscribe"))
                checkout_url = (
                    app.config["INTASEND_PAYMENT_LINK"]
                    if method == "intasend"
                    else app.config["PAYPAL_ME_URL"]
                )
                parsed = urlparse(checkout_url)
                allowed_provider = (
                    method == "intasend" and parsed.hostname and parsed.scheme == "https"
                ) or (
                    method == "paypal" and parsed.hostname in {"paypal.me", "www.paypal.me"}
                    and parsed.scheme == "https"
                )
                if not allowed_provider:
                    flash(f"{method.capitalize()} checkout is not configured for this site.", "error")
                    return redirect(url_for("subscribe"))
                if method == "paypal":
                    checkout_url = f"{checkout_url.rstrip('/')}/{plan['price_usd']}USD"
                transaction_code = None
            else:
                flash("Choose M-Pesa, card checkout or PayPal.", "error")
                return redirect(url_for("subscribe"))

            payment = PaymentSubmission(
                student_id=billing_student.id,
                plan_key=plan_key,
                plan_name=plan["name"],
                amount_usd=plan["price_usd"],
                amount_kes=plan["price_kes"],
                currency=currency,
                payment_method=method,
                transaction_code=transaction_code,
                checkout_url=checkout_url,
                status="pending",
            )
            db.session.add(payment)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash("This payment reference has already been submitted.", "error")
                return redirect(url_for("subscribe"))
            if checkout_url:
                return redirect(checkout_url)
            flash("M-Pesa payment submitted. Your plan activates as soon as an administrator approves it.", "success")
            return redirect(url_for("subscribe"))
        billing_children = current_user.children if current_user.role == "parent" else []
        billing_ids = [current_user.id, *[child.id for child in billing_children]]
        pending_payments = PaymentSubmission.query.filter(
            PaymentSubmission.student_id.in_(billing_ids),
            PaymentSubmission.status == "pending",
        ).order_by(PaymentSubmission.created_at.desc()).all()
        return render_template(
            "subscribe.html", plans=PLANS, pending_payments=pending_payments,
            billing_children=billing_children,
            intasend_configured=bool(app.config["INTASEND_PAYMENT_LINK"]),
            paypal_configured=bool(app.config["PAYPAL_ME_URL"]),
        )

    @app.get("/admin/payments")
    @roles_required("admin")
    def admin_payments():
        payments = PaymentSubmission.query.order_by(
            PaymentSubmission.status != "pending",
            PaymentSubmission.created_at.desc(),
        ).all()
        return render_template("admin_payments.html", payments=payments)

    @app.post("/admin/payments/<int:payment_id>/approve")
    @roles_required("admin")
    def approve_payment(payment_id):
        payment = db.session.get(PaymentSubmission, payment_id)
        if payment is None:
            abort(404)
        if payment.status != "pending":
            flash("This payment has already been reviewed.", "info")
            return redirect(url_for("admin_payments"))
        subscription = Subscription.query.filter_by(student_id=payment.student_id).first()
        if subscription is None:
            subscription = Subscription(student_id=payment.student_id)
            db.session.add(subscription)
        subscription.status = "active"
        subscription.plan_key = payment.plan_key
        subscription.plan_name = payment.plan_name
        subscription.amount_usd = payment.amount_usd
        subscription.amount_kes = payment.amount_kes
        subscription.renews_at = datetime.now(timezone.utc) + timedelta(days=30)
        payment.status = "approved"
        payment.reviewed_at = datetime.now(timezone.utc)
        payment.reviewer_id = current_user.id
        db.session.commit()
        flash(f"{payment.plan_name} is now active for {payment.student.full_name}.", "success")
        return redirect(url_for("admin_payments"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        if current_user.role == "student" and not current_user.student_link_code:
            current_user.student_link_code = new_student_link_code()
            db.session.commit()
        courses = current_user.enrolled_courses
        progress = {}
        for course in courses:
            lesson_ids = [lesson.id for lesson in course.lessons]
            completed = LessonProgress.query.filter(
                LessonProgress.student_id == current_user.id,
                LessonProgress.lesson_id.in_(lesson_ids or [-1]),
            ).count()
            progress[course.id] = (completed, len(lesson_ids))
        attempts = ExamAttempt.query.filter_by(student_id=current_user.id).order_by(
            ExamAttempt.completed_at.desc()
        ).limit(5).all()
        all_attempts = ExamAttempt.query.filter_by(student_id=current_user.id).all()
        average_score = (
            round(sum(attempt.score_percent for attempt in all_attempts) / len(all_attempts))
            if all_attempts else 0
        )
        completed_count = sum(completed for completed, _ in progress.values())
        total_topics = sum(total for _, total in progress.values())
        legacy_bookings = TutorBooking.query.filter_by(
            student_id=current_user.id, status="upcoming"
        ).order_by(TutorBooking.scheduled_utc).limit(3).all()
        tuition_bookings = TuitionBooking.query.filter_by(
            student_id=current_user.id, status="confirmed"
        ).filter(
            TuitionBooking.scheduled_utc >= datetime.now(timezone.utc).replace(tzinfo=None)
        ).order_by(TuitionBooking.scheduled_utc).limit(3).all()
        bookings = sorted(
            [*legacy_bookings, *tuition_bookings],
            key=lambda booking: booking.scheduled_utc,
        )[:3]
        lesson_ids = [lesson.id for course in courses for lesson in course.lessons]
        latest_scores = {}
        if lesson_ids:
            lesson_attempts = ExamAttempt.query.filter(
                ExamAttempt.student_id == current_user.id,
                ExamAttempt.lesson_id.in_(lesson_ids),
            ).order_by(ExamAttempt.completed_at.desc()).all()
            for attempt in lesson_attempts:
                latest_scores.setdefault(attempt.lesson_id, attempt.score_percent)
        recommended = [
            {"lesson": lesson, "course": lesson.course, "score": latest_scores[lesson.id]}
            for course in courses for lesson in course.lessons
            if lesson.id in latest_scores and latest_scores[lesson.id] < 60
        ]
        fallback_recommended = []
        if not recommended:
            fallback_labels = ("Inference", "Vocabulary", "Retrieval", "Evidence")
            available_lessons = []
            seen_lesson_ids = set()
            for course in courses:
                for lesson in course.lessons:
                    if lesson.id not in seen_lesson_ids:
                        seen_lesson_ids.add(lesson.id)
                        available_lessons.append((lesson, course))
            fallback_recommended = [
                {"title": label, "lesson": lesson, "course": course}
                for label, (lesson, course) in zip(fallback_labels, available_lessons)
            ]
        subscriptions = Subscription.query.filter_by(student_id=current_user.id).first()
        subject_progress = [
            {
                "course": course,
                "completed": progress[course.id][0],
                "total": progress[course.id][1],
                "percent": round(
                    progress[course.id][0] * 100 / progress[course.id][1]
                ) if progress[course.id][1] else 0,
            }
            for course in courses
        ]
        available_courses = Course.query.filter_by(is_published=True).all()
        track_labels = []
        curriculum_labels = []
        level_labels = []
        for course in courses:
            curriculum_label = (
                "CAMBRIDGE" if course.curriculum == "Cambridge International" else "KENYA CBC"
            )
            if curriculum_label not in curriculum_labels:
                curriculum_labels.append(curriculum_label)
            if course.level.upper() not in level_labels:
                level_labels.append(course.level.upper())
            track_label = f"{curriculum_label} · {course.level.upper()}"
            if track_label not in track_labels:
                track_labels.append(track_label)
        dashboard_eyebrow = "LEARNER DASHBOARD"
        if len(curriculum_labels) == 1:
            dashboard_eyebrow += " · " + curriculum_labels[0]
            if level_labels:
                dashboard_eyebrow += " · " + " · ".join(level_labels[:2])
        elif track_labels:
            dashboard_eyebrow += " · " + " · ".join(track_labels[:2])
        plan_name = (
            "Diaspora Tuition Plan"
            if subscriptions and subscriptions.plan_key == "diaspora"
            else subscriptions.plan_name if subscriptions else "Basic plan"
        )
        return render_template(
            "dashboard.html", courses=courses, progress=progress, attempts=attempts,
            average_score=average_score, completed_count=completed_count,
            total_topics=total_topics,
            bookings=bookings, available_courses=available_courses,
            subject_progress=subject_progress, recommended=recommended,
            fallback_recommended=fallback_recommended,
            tests_taken=len(all_attempts), areas_to_revise=len(recommended),
            study_streak=current_user.study_streak_days,
            streak_days=current_user.study_streak_days,
            plan_name=plan_name,
            learner=current_user,
            dashboard_eyebrow=dashboard_eyebrow,
            subscription=subscriptions,
        )

    @app.post("/course/<int:course_id>/enroll")
    @login_required
    def enroll(course_id):
        course = Course.query.filter_by(id=course_id, is_published=True).first_or_404()
        if current_user.role != "student":
            abort(403)
        if course not in current_user.enrolled_courses:
            current_user.enrolled_courses.append(course)
            db.session.commit()
            flash(f"You are enrolled in {course.title}.", "success")
        return redirect(url_for("dashboard"))

    def get_enrolled_course(course_id):
        course = Course.query.filter_by(id=course_id, is_published=True).first_or_404()
        if current_user.role == "student" and course not in current_user.enrolled_courses:
            abort(403)
        if current_user.role == "tutor" and not can_manage_course(course):
            abort(403)
        if current_user.role not in {"student", "admin", "tutor"}:
            abort(403)
        return course

    def render_lesson_page(course, lesson_obj, preview=False):
        questions = QuizQuestion.query.filter_by(
            course_id=course.id, lesson_id=lesson_obj.id
        ).all()
        completed = False
        if not preview and current_user.is_authenticated and current_user.role == "student":
            completed = LessonProgress.query.filter_by(
                student_id=current_user.id, lesson_id=lesson_obj.id
            ).first() is not None
        return render_template(
            "lesson.html", course=course, lesson=lesson_obj, questions=questions,
            result=None, completed=completed, preview=preview,
            resource_url=(
                url_for("preview_resource", course_id=course.id, lesson_id=lesson_obj.id)
                if preview else lesson_obj.pdf_url
            ),
        )

    @app.get("/course/<int:course_id>/preview/<int:lesson_id>")
    def preview_lesson(course_id, lesson_id):
        course = Course.query.filter_by(id=course_id, is_published=True).first_or_404()
        lesson_obj = Lesson.query.filter_by(
            id=lesson_id, course_id=course.id, order_index=1
        ).first_or_404()
        return render_lesson_page(course, lesson_obj, preview=True)

    @app.get("/course/<int:course_id>/preview/<int:lesson_id>/resources.pdf")
    def preview_resource(course_id, lesson_id):
        course = Course.query.filter_by(id=course_id, is_published=True).first_or_404()
        lesson_obj = Lesson.query.filter_by(
            id=lesson_id, course_id=course.id, order_index=1
        ).first_or_404()
        return send_file(
            BytesIO(lesson_obj.pdf_data or build_lesson_pdf(lesson_obj, course)),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=lesson_obj.pdf_filename or f"elite-revision-preview-{course.id}.pdf",
        )

    @app.route("/course/<int:course_id>/lesson/<int:lesson_id>", methods=["GET", "POST"])
    @login_required
    def lesson(course_id, lesson_id):
        course = get_enrolled_course(course_id)
        lesson_obj = Lesson.query.filter_by(id=lesson_id, course_id=course.id).first_or_404()
        questions = QuizQuestion.query.filter_by(
            course_id=course.id, lesson_id=lesson_obj.id
        ).all()
        result = None
        if request.method == "POST":
            if current_user.role != "student":
                abort(403)
            correct = sum(
                request.form.get(f"question_{question.id}") == question.correct_option
                for question in questions
            )
            result = {
                "correct": correct,
                "total": len(questions),
                "questions": questions,
                "answers": request.form,
            }
            if questions:
                db.session.add(ExamAttempt(
                    student_id=current_user.id,
                    course_id=course.id,
                    lesson_id=lesson_obj.id,
                    score_percent=round(correct * 100 / len(questions), 2),
                    total_questions=len(questions),
                ))
                db.session.commit()
        return render_template(
            "lesson.html", course=course, lesson=lesson_obj, questions=questions,
            result=result, completed=LessonProgress.query.filter_by(
                student_id=current_user.id, lesson_id=lesson_obj.id
            ).first() is not None,
            preview=False, resource_url=lesson_obj.pdf_url,
        )

    @app.post("/lesson/<int:lesson_id>/complete")
    @login_required
    def complete_lesson(lesson_id):
        if current_user.role != "student":
            abort(403)
        lesson_obj = db.session.get(Lesson, lesson_id)
        if lesson_obj is None:
            abort(404)
        get_enrolled_course(lesson_obj.course_id)
        if not LessonProgress.query.filter_by(
            student_id=current_user.id, lesson_id=lesson_obj.id
        ).first():
            db.session.add(LessonProgress(student_id=current_user.id, lesson_id=lesson_obj.id))
            db.session.commit()
            flash("Lesson marked complete. Keep up the great work!", "success")
        return redirect(url_for("lesson", course_id=lesson_obj.course_id, lesson_id=lesson_obj.id))

    @app.get("/course/<int:course_id>/lesson/<int:lesson_id>/resources.pdf")
    @login_required
    def lesson_resource(course_id, lesson_id):
        course = get_enrolled_course(course_id)
        lesson_obj = Lesson.query.filter_by(id=lesson_id, course_id=course.id).first_or_404()
        return send_file(
            BytesIO(lesson_obj.pdf_data or build_lesson_pdf(lesson_obj, course)),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=lesson_obj.pdf_filename or f"elite-revision-course-{course.id}-lesson-{lesson_obj.id}.pdf",
        )

    @app.route("/course/<int:course_id>/exam", methods=["GET", "POST"])
    @login_required
    def exam(course_id):
        if current_user.role not in {"student", "admin", "tutor"}:
            abort(403)
        course = get_enrolled_course(course_id)
        questions = QuizQuestion.query.filter_by(course_id=course.id).order_by(
            QuizQuestion.id
        ).limit(10).all()
        if not questions:
            flash("There are no exam questions for this course yet.", "error")
            return redirect(url_for("dashboard"))
        result = None
        if request.method == "POST":
            if current_user.role != "student":
                abort(403)
            started = session.pop(f"exam_started_{course.id}", None)
            expired = not started or datetime.now(timezone.utc).timestamp() - started > (
                app.config["EXAM_DURATION_SECONDS"] + 60
            )
            correct = 0 if expired else sum(
                request.form.get(f"question_{question.id}") == question.correct_option
                for question in questions
            )
            score = round(correct * 100 / len(questions), 2)
            db.session.add(ExamAttempt(
                student_id=current_user.id, course_id=course.id,
                score_percent=score, total_questions=len(questions),
            ))
            db.session.commit()
            result = {
                "correct": correct, "total": len(questions), "score": score,
                "expired": expired, "questions": questions, "answers": request.form,
            }
        else:
            session[f"exam_started_{course.id}"] = datetime.now(timezone.utc).timestamp()
        return render_template(
            "exam.html", course=course, questions=questions, result=result,
            duration=app.config["EXAM_DURATION_SECONDS"],
        )

    @app.route("/parent")
    @login_required
    def parent_report():
        if current_user.role not in ("parent", "admin"):
            abort(403)
        children = current_user.children if current_user.role == "parent" else User.query.filter_by(role="student").all()
        child_reports = []
        for child in children:
            attempts = ExamAttempt.query.filter_by(student_id=child.id).all()
            avg = round(sum(item.score_percent for item in attempts) / len(attempts)) if attempts else 0
            completed = LessonProgress.query.filter_by(student_id=child.id).count()
            by_subject = {}
            for attempt in attempts:
                subject = attempt.course.subject
                by_subject.setdefault(subject, []).append(attempt.score_percent)
            subjects = [
                {"name": name, "score": round(sum(scores) / len(scores))}
                for name, scores in by_subject.items()
            ]
            subscription = Subscription.query.filter_by(student_id=child.id).first()
            child_reports.append({
                "user": child, "average": avg, "completed": completed,
                "attempts": attempts, "subjects": subjects, "subscription": subscription,
            })
        return render_template("parent.html", child_reports=child_reports)

    def apply_additive_schema_updates():
        db.create_all()
        inspector = sqlalchemy_inspect(db.engine)
        binary_type = "BYTEA" if db.engine.dialect.name == "postgresql" else "BLOB"
        additions = {
            "users": {
                "study_streak_days": "INTEGER NOT NULL DEFAULT 0",
                "student_link_code": "VARCHAR(64)",
            },
            "exam_attempts": {"lesson_id": "INTEGER"},
            "courses": {"created_by_id": "INTEGER REFERENCES users(id)"},
            "lessons": {
                "pdf_data": binary_type,
                "pdf_filename": "VARCHAR(255)",
            },
            "tutors": {
                "tsc_credentials": "VARCHAR(255) NOT NULL DEFAULT ''",
                "cambridge_credentials": "VARCHAR(255) NOT NULL DEFAULT ''",
                "verification_notes": "TEXT",
                "rating": "FLOAT NOT NULL DEFAULT 4.8",
                "review_count": "INTEGER NOT NULL DEFAULT 0",
                "availability_summary": "VARCHAR(255) NOT NULL DEFAULT ''",
            },
            "subscriptions": {
                "plan_key": "VARCHAR(40) NOT NULL DEFAULT 'basic'",
                "amount_usd": "NUMERIC(8, 2) NOT NULL DEFAULT 0",
                "amount_kes": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
            },
        }
        with db.engine.begin() as connection:
            for table, columns in additions.items():
                existing = {column["name"] for column in inspector.get_columns(table)}
                for column, definition in columns.items():
                    if column not in existing:
                        connection.exec_driver_sql(
                            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                        )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_student_link_code "
                "ON users (student_link_code)"
            )

    @app.cli.command("init-db")
    def init_db_command():
        """Create or upgrade application tables without sample users by default."""
        apply_additive_schema_updates()
        seed_curriculum_data()
        if app.config["DEMO_MODE"]:
            seed_demo_data()
            print("Database ready. Demo data loaded.")
        else:
            ensure_configured_admin()
            print("Database ready. Demo data was not loaded (DEMO_MODE is disabled).")

    @app.cli.command("seed-demo")
    def seed_demo_command():
        """Seed demo accounts only when demo mode is explicitly enabled."""
        if not app.config["DEMO_MODE"]:
            raise click.ClickException("Set DEMO_MODE=true before seeding demo data.")
        apply_additive_schema_updates()
        seed_demo_data()
        print("Demo data loaded. Change demo credentials before production use.")

    @app.cli.command("create-admin")
    @click.option("--email", prompt="Administrator email")
    @click.option("--full-name", prompt="Administrator name")
    @click.password_option()
    def create_admin_command(email, full_name, password):
        """Create an administrator account without public self-registration."""
        normalized_email = email.strip().lower()
        if not full_name.strip() or len(password) < 10:
            raise click.ClickException("Provide a name and a password of at least 10 characters.")
        if User.query.filter_by(email=normalized_email).first():
            raise click.ClickException("An account already exists for that email.")
        administrator = User(
            full_name=full_name.strip(),
            email=normalized_email,
            role="admin",
        )
        administrator.set_password(password)
        db.session.add(administrator)
        db.session.commit()
        click.echo(f"Administrator account created for {normalized_email}.")

    def ensure_configured_admin():
        email = app.config["ADMIN_EMAIL"]
        password = app.config["ADMIN_PASSWORD"]
        if not email and not password:
            return
        if not email or not password:
            raise click.ClickException("Set both ADMIN_EMAIL and ADMIN_PASSWORD to bootstrap the admin.")
        admin = User.query.filter_by(email=email).first()
        if admin:
            if admin.role != "admin":
                raise click.ClickException(
                    "ADMIN_EMAIL already belongs to a non-administrator account."
                )
            return
        display_name = email.split("@", 1)[0].replace(".", " ").replace("_", " ").title()
        administrator = User(full_name=display_name[:120], email=email, role="admin")
        administrator.set_password(password)
        db.session.add(administrator)
        db.session.commit()

    return app


def _curriculum_question(text, options, correct, explanation):
    return {
        "text": text,
        "options": options,
        "correct": correct,
        "explanation": explanation,
    }


CURRICULUM_COURSES = [
    {
        "title": "Stage 6 English: Comprehension & Reading Skills",
        "aliases": ["English Language"],
        "curriculum": "Cambridge International",
        "level": "Stage 6",
        "subject": "English",
        "price_usd": 12,
        "price_kes": 1500,
        "lessons": [
            {
                "title": "Inference",
                "objectives": [
                    "Infer a character's feelings from actions and dialogue.",
                    "Support an inference with a precise clue from the passage.",
                ],
                "notes": (
                    "<p><strong>Inference</strong> means combining a clue in the text "
                    "with what you already know. A writer may not name a feeling "
                    "directly; actions, word choice and dialogue help the reader work "
                    "it out.</p><blockquote>Passage: Nia stood at the classroom door, "
                    "turning the folded note over in her hands. When the bell rang, "
                    "she took a deep breath and stepped inside.</blockquote>"
                    "<p>Look for a cluster of clues rather than guessing from one word. "
                    "Then explain how the clue supports your idea.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> Nia may feel nervous. The "
                    "evidence is that she turns the note over repeatedly and takes a "
                    "deep breath before entering. Those deliberate actions suggest "
                    "uncertainty, although the passage never uses the word "
                    "<em>nervous</em>.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "Nia turns the note over and takes a deep breath. What is the strongest inference?",
                        ("She feels nervous about going in.", "She has lost the note.", "She is angry with the bell.", "She has finished her lesson."),
                        "A",
                        "The repeated handling of the note and the deep breath are clues of hesitation. Together they support the inference that Nia feels nervous; the passage does not say she lost anything.",
                    ),
                    _curriculum_question(
                        "Which detail most strongly supports the inference that Nia is unsure?",
                        ("The classroom has a door.", "She turns the note over in her hands.", "The bell rings.", "She is called Nia."),
                        "B",
                        "Turning the note over repeatedly is a deliberate action that suggests hesitation. The other details establish the setting or sequence but reveal less about her feelings.",
                    ),
                    _curriculum_question(
                        "A character 'gripped the rail as the bridge swayed'. What can you infer?",
                        ("The character feels unsafe.", "The character is bored.", "The bridge is made of wood.", "The character is late."),
                        "A",
                        "Gripping a rail while a bridge sways is a protective response. It supports the inference that the character feels unsafe, but it does not identify the bridge material or the character's schedule.",
                    ),
                ],
            },
            {
                "title": "Vocabulary in Context",
                "objectives": [
                    "Use nearby words and sentence clues to infer a word's meaning.",
                    "Check that a possible meaning fits the whole passage.",
                ],
                "notes": (
                    "<p>When a word is unfamiliar, read the whole sentence and the "
                    "sentences around it. Contrast words, examples and a character's "
                    "reaction often act as context clues. Replace the unfamiliar word "
                    "with a possible meaning and check whether the sentence still "
                    "makes sense.</p><blockquote>The path was <em>treacherous</em>: "
                    "loose stones slid underfoot, and the rain had hidden the steep "
                    "drop beside it.</blockquote>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> The loose stones and hidden "
                    "drop make the path dangerous. Therefore <em>treacherous</em> "
                    "means unsafe or hazardous in this sentence, not merely long or "
                    "quiet.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "In the passage, what does 'treacherous' most nearly mean?",
                        ("Dangerous and unreliable.", "Short and easy.", "Brightly coloured.", "Quiet and empty."),
                        "A",
                        "Loose stones and a hidden drop create danger. These clues show that treacherous means dangerous or unsafe here.",
                    ),
                    _curriculum_question(
                        "The room was 'dim', so Musa switched on a lamp. What does 'dim' mean?",
                        ("Not very bright.", "Very noisy.", "Extremely warm.", "Full of people."),
                        "A",
                        "Switching on a lamp is a response to low light. The action provides the clue that dim means not very bright.",
                    ),
                ],
            },
            {
                "title": "Information Retrieval",
                "objectives": [
                    "Scan a passage for names, dates, places and stated facts.",
                    "Select only the detail that answers the question.",
                ],
                "notes": (
                    "<p><strong>Retrieval</strong> is finding information that the "
                    "writer states directly. Read the question first, identify its "
                    "key words, then scan for matching names, numbers or phrases. "
                    "Keep your answer focused; do not add an inference when a fact "
                    "is requested.</p><blockquote>The school garden club meets on "
                    "Wednesdays at 3:30 p.m. behind the library. Members bring a "
                    "small notebook to record plant growth.</blockquote>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> Asked where the club meets? "
                    "Scan for the place phrase: <em>behind the library</em>. The time "
                    "and notebook are useful facts, but they do not answer where.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "When does the school garden club meet?",
                        ("On Wednesdays at 3:30 p.m.", "Every Friday morning.", "Behind the library.", "At the end of term."),
                        "A",
                        "The passage states that the club meets on Wednesdays at 3:30 p.m. 'Behind the library' is the location, not the time.",
                    ),
                    _curriculum_question(
                        "What do members bring to record plant growth?",
                        ("A watering can.", "A small notebook.", "A camera.", "A seed catalogue."),
                        "B",
                        "The final sentence says members bring a small notebook to record plant growth. The other objects are not mentioned.",
                    ),
                    _curriculum_question(
                        "Where does the garden club meet?",
                        ("In the science laboratory.", "Beside the main gate.", "Behind the library.", "At the sports field."),
                        "C",
                        "The passage directly gives the location as behind the library. This is a retrieval question, so use the stated phrase rather than infer a different place.",
                    ),
                ],
            },
            {
                "title": "Textual Evidence",
                "objectives": [
                    "Choose a short quotation that proves an answer.",
                    "Explain the link between evidence and an idea.",
                ],
                "notes": (
                    "<p>Strong reading answers connect an idea to <strong>textual "
                    "evidence</strong>. Select the shortest phrase that clearly "
                    "supports your point, put it in quotation marks, and explain "
                    "what it shows. A quotation by itself is not a full explanation.</p>"
                    "<blockquote>At dawn, Kito swept the steps, filled the birds' "
                    "water bowl and left a handful of seed on the wall.</blockquote>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> Kito is considerate towards "
                    "the birds. The phrase <em>filled the birds' water bowl</em> is "
                    "useful evidence because it shows him caring for their needs.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "Which quotation best supports the idea that Kito cares for the birds?",
                        ("At dawn", "swept the steps", "filled the birds' water bowl", "on the wall"),
                        "C",
                        "The action of filling the birds' water bowl directly shows care for them. The other phrases describe time, another task or location.",
                    ),
                    _curriculum_question(
                        "Which is the strongest way to support an answer about a character?",
                        ("Give a relevant short quotation and explain its meaning.", "Copy the whole passage without comment.", "Guess what the character might do later.", "List unrelated adjectives."),
                        "A",
                        "A focused quotation provides evidence, and an explanation links that evidence to the idea. Copying everything or guessing does not show how the text supports the answer.",
                    ),
                ],
            },
        ],
    },
    {
        "title": "Stage 6 Mathematics: Fractions, Ratios & Geometry",
        "aliases": ["Fractions"],
        "curriculum": "Cambridge International",
        "level": "Stage 6",
        "subject": "Mathematics",
        "price_usd": 12,
        "price_kes": 1500,
        "lessons": [
            {
                "title": "Understanding fractions: Equivalent & Improper Fractions",
                "objectives": [
                    "Find equivalent fractions by scaling numerator and denominator equally.",
                    "Convert between mixed numbers and improper fractions.",
                ],
                "notes": (
                    "<p>Equivalent fractions name the same amount. Multiply or divide "
                    "the numerator and denominator by the same non-zero number. To "
                    "convert a mixed number to an improper fraction, multiply the "
                    "whole number by the denominator, then add the numerator.</p>"
                    "<p>For addition or subtraction, first write fractions with a "
                    "common denominator. Simplify the final answer when possible.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> Convert 2 3/5 to an "
                    "improper fraction: (2 × 5 + 3)/5 = 13/5. To add 1/2 + 1/4, "
                    "rewrite 1/2 as 2/4, then 2/4 + 1/4 = 3/4.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "What is 1/2 + 1/4?",
                        ("2/6", "3/4", "1/6", "1/8"),
                        "B",
                        "Use a common denominator of 4: 1/2 becomes 2/4. Add the numerators, 2 + 1 = 3, and keep the denominator 4, giving 3/4.",
                    ),
                    _curriculum_question(
                        "Which fraction is equivalent to 2/3?",
                        ("4/6", "3/5", "2/6", "5/6"),
                        "A",
                        "Multiply both parts by 2: (2 × 2)/(3 × 2) = 4/6. The value stays the same because numerator and denominator were scaled equally.",
                    ),
                    _curriculum_question(
                        "Convert 2 3/5 to an improper fraction.",
                        ("10/5", "11/5", "13/5", "15/5"),
                        "C",
                        "Multiply the whole number by the denominator: 2 × 5 = 10. Add the numerator: 10 + 3 = 13, then keep the denominator 5. The result is 13/5.",
                    ),
                    _curriculum_question(
                        "Simplify 6/8 to its lowest terms.",
                        ("2/3", "3/4", "4/5", "1/2"),
                        "B",
                        "The highest common factor of 6 and 8 is 2. Divide both by 2: 6/8 = 3/4.",
                    ),
                ],
            },
            {
                "title": "Percentages & Ratios",
                "objectives": [
                    "Convert percentages to fractions and find a percentage of an amount.",
                    "Simplify and use ratios while preserving order.",
                ],
                "notes": (
                    "<p>A percentage is a number of parts per hundred. To find a "
                    "percentage of an amount, convert the percentage to a fraction "
                    "or decimal and multiply. A ratio compares quantities in a "
                    "given order; simplify it by dividing every part by the same "
                    "common factor.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> 25% of 80 = 0.25 × 80 = 20. "
                    "For a ratio 12:18, divide both terms by 6 to get 2:3. The "
                    "order remains important.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "What is 25% of 80?",
                        ("15", "20", "25", "40"),
                        "B",
                        "25% is one quarter. One quarter of 80 is 80 ÷ 4 = 20.",
                    ),
                    _curriculum_question(
                        "Simplify the ratio 12:18.",
                        ("2:3", "3:2", "6:9", "4:9"),
                        "A",
                        "The greatest common factor is 6. Divide both terms by 6: 12:18 becomes 2:3.",
                    ),
                    _curriculum_question(
                        "A KSh 500 book is reduced by 10%. What is the sale price?",
                        ("KSh 450", "KSh 490", "KSh 500", "KSh 550"),
                        "A",
                        "10% of 500 is 50. Subtract the discount from the original price: 500 − 50 = KSh 450.",
                    ),
                ],
            },
            {
                "title": "Angles & Area",
                "objectives": [
                    "Use straight-line and triangle angle facts.",
                    "Calculate rectangle and triangle areas using correct units.",
                ],
                "notes": (
                    "<p>Angles on a straight line total 180°, and angles in a "
                    "triangle total 180°. Rectangle area is length × width. Triangle "
                    "area is one half × base × perpendicular height. Area is written "
                    "in square units.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> A triangle with base 8 cm "
                    "and perpendicular height 5 cm has area ½ × 8 × 5 = 20 cm². "
                    "The half is essential because a triangle is half of a matching "
                    "parallelogram.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "Two angles on a straight line are 125° and x°. Find x.",
                        ("45°", "55°", "65°", "125°"),
                        "B",
                        "Angles on a straight line sum to 180°. Therefore x = 180° − 125° = 55°.",
                    ),
                    _curriculum_question(
                        "A rectangle is 9 cm long and 4 cm wide. What is its area?",
                        ("13 cm²", "26 cm²", "36 cm²", "72 cm²"),
                        "C",
                        "Area = length × width = 9 × 4 = 36. Since this is area, the unit is square centimetres (cm²).",
                    ),
                    _curriculum_question(
                        "A triangle has base 10 cm and height 6 cm. Find its area.",
                        ("16 cm²", "30 cm²", "60 cm²", "120 cm²"),
                        "B",
                        "Triangle area = ½ × base × perpendicular height = ½ × 10 × 6 = 30 cm².",
                    ),
                ],
            },
        ],
    },
    {
        "title": "Lower Secondary Combined Science: Cells, Matter & Forces",
        "aliases": ["Forces and Materials", "IGCSE Biology"],
        "curriculum": "Cambridge International",
        "level": "Lower Secondary (KS3)",
        "subject": "Combined Science",
        "price_usd": 15,
        "price_kes": 1850,
        "lessons": [
            {
                "title": "Cells & Microorganisms",
                "objectives": [
                    "Identify key structures shared by plant and animal cells.",
                    "Explain how microorganisms can be useful or harmful.",
                ],
                "notes": (
                    "<p>Cells are the basic units of living organisms. Both plant "
                    "and animal cells have a cell membrane, cytoplasm and nucleus. "
                    "Plant cells also have a cellulose cell wall, chloroplasts in "
                    "many green tissues, and a large permanent vacuole.</p>"
                    "<p>Microorganisms include bacteria, microscopic fungi and "
                    "protoctists. Some decompose waste or help make food; others "
                    "cause disease. Good evidence distinguishes the organism from "
                    "its effect.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> A leaf cell contains "
                    "chloroplasts that absorb light for photosynthesis. A cheek cell "
                    "has no cell wall or chloroplasts, but both cells have a nucleus "
                    "and cell membrane.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "Which structure controls what enters and leaves a cell?",
                        ("Cell membrane", "Ribosome", "Vacuole", "Cell wall"),
                        "A",
                        "The cell membrane forms a selective boundary and controls exchange with the surroundings. The cell wall supports a plant cell but is not the selectively controlling boundary.",
                    ),
                    _curriculum_question(
                        "Which structure is found in a typical plant cell but not an animal cell?",
                        ("Nucleus", "Cytoplasm", "Cellulose cell wall", "Cell membrane"),
                        "C",
                        "Plant cells have a cellulose cell wall outside the membrane. Both plant and animal cells have nuclei, cytoplasm and cell membranes.",
                    ),
                    _curriculum_question(
                        "How do decomposer microorganisms help an ecosystem?",
                        ("They recycle nutrients from dead material.", "They stop all plant growth.", "They turn sunlight directly into soil.", "They remove every predator."),
                        "A",
                        "Decomposers break down dead organisms and waste, returning nutrients to the environment where plants can use them.",
                    ),
                    _curriculum_question(
                        "Which action most reduces the spread of many harmful microbes?",
                        ("Washing hands with soap.", "Sharing drinking cups.", "Leaving food uncovered.", "Using the same tissue repeatedly."),
                        "A",
                        "Soap and water remove many microbes from hands and reduce transfer to surfaces, food and other people.",
                    ),
                ],
            },
            {
                "title": "States of Matter & Particles",
                "objectives": [
                    "Describe particle arrangement and movement in solids, liquids and gases.",
                    "Explain melting, evaporation and condensation using energy transfer.",
                ],
                "notes": (
                    "<p>In a solid, particles are close together and vibrate around "
                    "fixed positions. In a liquid, particles remain close but move "
                    "past one another. In a gas, particles are far apart and move "
                    "rapidly in random directions.</p><p>Heating transfers energy "
                    "to particles. During a change of state, energy changes the "
                    "arrangement or separation of particles; the temperature may "
                    "stay constant until the change is complete.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> When liquid water evaporates, "
                    "some faster-moving surface particles escape into the air. "
                    "Evaporation can happen below the boiling point.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "How are particles arranged in a solid?",
                        ("Far apart and moving freely.", "Close together, vibrating in fixed positions.", "Close together and flowing past one another.", "Not made of particles."),
                        "B",
                        "Solid particles are closely packed and cannot move from place to place; they vibrate around fixed positions.",
                    ),
                    _curriculum_question(
                        "What happens during evaporation?",
                        ("Some surface particles escape from a liquid into a gas.", "A gas becomes a solid instantly.", "All liquid particles stop moving.", "The liquid must always reach 100°C."),
                        "A",
                        "Evaporation occurs when higher-energy particles at a liquid's surface escape into the gas state. It can occur below the boiling point.",
                    ),
                    _curriculum_question(
                        "What is condensation?",
                        ("A solid changing directly to a gas.", "A gas changing into a liquid.", "A liquid changing into a solid.", "A liquid changing into a gas."),
                        "B",
                        "Condensation is the change from gas to liquid. It happens when particles lose energy and come closer together.",
                    ),
                ],
            },
            {
                "title": "Forces & Energy",
                "objectives": [
                    "Recognise balanced and unbalanced forces.",
                    "Describe energy transfers and calculate work from force and distance.",
                ],
                "notes": (
                    "<p>A force is a push or pull measured in newtons (N). Balanced "
                    "forces do not change an object's motion; an unbalanced resultant "
                    "force can change speed or direction. Friction opposes motion "
                    "between surfaces, while gravity attracts masses.</p>"
                    "<p>Energy is transferred between stores. Work done = force × "
                    "distance moved in the direction of the force, measured in joules.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> A 5 N force moves a box 3 m "
                    "in the force's direction. Work done = 5 × 3 = 15 J. If opposing "
                    "forces balance the push, the box's motion does not change.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "Which force pulls objects towards Earth?",
                        ("Friction", "Gravity", "Magnetism", "Tension"),
                        "B",
                        "Gravity is the attractive force between masses. Near Earth, it pulls objects towards the planet's centre.",
                    ),
                    _curriculum_question(
                        "A 5 N force moves an object 3 m. How much work is done?",
                        ("8 J", "15 J", "2 J", "30 J"),
                        "B",
                        "Work done = force × distance in the direction of the force = 5 N × 3 m = 15 joules.",
                    ),
                    _curriculum_question(
                        "What is the unit of force?",
                        ("Joule", "Newton", "Watt", "Metre"),
                        "B",
                        "Force is measured in newtons (N). A joule measures energy or work, and a watt measures power.",
                    ),
                ],
            },
        ],
    },
    {
        "title": "Grade 6 Mathematics & Integrated Science",
        "aliases": ["Numbers and Operations"],
        "curriculum": "Kenya CBC",
        "level": "Grade 6",
        "subject": "Mathematics & Integrated Science",
        "price_usd": 10,
        "price_kes": 1250,
        "lessons": [
            {
                "title": "Numbers & Fractions",
                "objectives": [
                    "Compare and order fractions using equivalent fractions.",
                    "Solve everyday problems with fractions and decimals.",
                ],
                "notes": (
                    "<p><strong>KICD strand — Numbers:</strong> A fraction describes "
                    "equal parts of a whole or a group. To compare fractions, make "
                    "equivalent fractions with a common denominator. For example, "
                    "3/4 = 6/8, so 3/4 is greater than 5/8.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> A farmer uses 2/5 of a "
                    "25-litre container. Calculate 25 ÷ 5 = 5 litres for one fifth, "
                    "then 2 × 5 = 10 litres for two fifths.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "Which fraction is greater: 3/4 or 5/8?",
                        ("3/4", "5/8", "They are equal.", "It cannot be determined."),
                        "A",
                        "Write 3/4 as 6/8. Since 6/8 is greater than 5/8, 3/4 is the greater fraction.",
                    ),
                    _curriculum_question(
                        "A 25-litre container is 2/5 full. How much water is in it?",
                        ("5 litres", "10 litres", "15 litres", "20 litres"),
                        "B",
                        "Find one fifth: 25 ÷ 5 = 5 litres. Two fifths is 2 × 5 = 10 litres.",
                    ),
                    _curriculum_question(
                        "What is 0.6 written as a fraction in simplest form?",
                        ("6/100", "3/5", "1/6", "6/5"),
                        "B",
                        "0.6 is 6/10. Divide numerator and denominator by 2 to get 3/5.",
                    ),
                    _curriculum_question(
                        "Calculate 2 1/4 + 1 1/2.",
                        ("3 1/4", "3 3/4", "2 3/4", "4"),
                        "B",
                        "Rewrite 1 1/2 as 1 2/4. Add whole numbers 2 + 1 = 3 and fractions 1/4 + 2/4 = 3/4, giving 3 3/4.",
                    ),
                ],
            },
            {
                "title": "Measurement & Geometry",
                "objectives": [
                    "Convert common metric units before calculating.",
                    "Find perimeter and area of rectangles and recognise right angles.",
                ],
                "notes": (
                    "<p><strong>KICD strand — Measurement and Geometry:</strong> "
                    "Convert lengths to the same unit before adding or comparing. "
                    "Perimeter is the total distance around a shape. Rectangle area "
                    "is length × width, expressed in square units. A right angle is "
                    "90°.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> A 7 m by 4 m garden has "
                    "perimeter 7 + 4 + 7 + 4 = 22 m and area 7 × 4 = 28 m². "
                    "Perimeter and area answer different questions.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "What is the perimeter of a rectangle 7 m long and 4 m wide?",
                        ("11 m", "22 m", "28 m", "44 m"),
                        "B",
                        "Perimeter = 2 × (length + width) = 2 × (7 + 4) = 22 m.",
                    ),
                    _curriculum_question(
                        "A floor is 6 m long and 5 m wide. What is its area?",
                        ("11 m²", "22 m²", "30 m²", "60 m²"),
                        "C",
                        "Area of a rectangle = length × width = 6 × 5 = 30 square metres.",
                    ),
                    _curriculum_question(
                        "How many centimetres are in 2.5 metres?",
                        ("25 cm", "205 cm", "250 cm", "2,500 cm"),
                        "C",
                        "One metre is 100 centimetres. Therefore 2.5 × 100 = 250 cm.",
                    ),
                ],
            },
            {
                "title": "Living Things & Environment",
                "objectives": [
                    "Describe how organisms depend on their environment.",
                    "Identify a producer and trace a simple food chain.",
                ],
                "notes": (
                    "<p><strong>KICD strand — Living Things and Environment:</strong> "
                    "A habitat supplies organisms with food, water, air and shelter. "
                    "Green plants are producers because they make food using light. "
                    "Consumers obtain energy by eating plants or other animals. "
                    "Healthy environments conserve resources and reduce pollution.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> In grass → grasshopper → "
                    "frog, grass is the producer, the grasshopper is the primary "
                    "consumer and the frog is a secondary consumer. The arrows show "
                    "the direction of energy transfer.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "In the food chain grass → grasshopper → frog, which organism is the producer?",
                        ("Grass", "Grasshopper", "Frog", "All three equally"),
                        "A",
                        "Grass makes its own food using light, so it is the producer. The grasshopper and frog are consumers.",
                    ),
                    _curriculum_question(
                        "Which practice best helps conserve a local water source?",
                        ("Dumping oil into drains.", "Planting vegetation along the bank.", "Removing all nearby plants.", "Leaving litter on the shore."),
                        "B",
                        "Vegetation can reduce soil erosion and help filter runoff. Dumping oil or litter pollutes the water, while removing plants can increase erosion.",
                    ),
                    _curriculum_question(
                        "What does a habitat provide to an organism?",
                        ("Only sunlight.", "Food, water, air and shelter.", "Only other animals.", "A place without resources."),
                        "B",
                        "A habitat provides the resources an organism needs to survive, including food, water, air and shelter.",
                    ),
                ],
            },
        ],
    },
    {
        "title": "Grade 8 Junior School Mathematics & Pre-Technical Studies",
        "aliases": ["Living Things"],
        "curriculum": "Kenya CBC",
        "level": "Grade 8",
        "subject": "Mathematics & Pre-Technical Studies",
        "price_usd": 12,
        "price_kes": 1500,
        "lessons": [
            {
                "title": "Algebraic Expressions",
                "objectives": [
                    "Collect like terms and substitute values into expressions.",
                    "Form an expression from a short real-world situation.",
                ],
                "notes": (
                    "<p>In an algebraic expression, letters represent numbers. "
                    "Like terms have the same variable part and powers: 3x and 5x "
                    "are like terms, but 3x and 3y are not. Collect like terms by "
                    "adding or subtracting their coefficients.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> Simplify 4x + 3 − 2x + 5. "
                    "Collect variable terms: 4x − 2x = 2x. Collect constants: "
                    "3 + 5 = 8. The simplified expression is 2x + 8.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "Simplify 4x + 3 − 2x + 5.",
                        ("2x + 8", "6x + 8", "2x + 2", "8x"),
                        "A",
                        "Collect like terms: 4x − 2x = 2x and 3 + 5 = 8. The result is 2x + 8.",
                    ),
                    _curriculum_question(
                        "Find 3a + 2 when a = 4.",
                        ("10", "12", "14", "18"),
                        "C",
                        "Substitute a = 4: 3 × 4 + 2 = 12 + 2 = 14.",
                    ),
                    _curriculum_question(
                        "Which expression represents 'five less than twice n'?",
                        ("5 − 2n", "2n − 5", "2(n − 5)", "n + 10"),
                        "B",
                        "Twice n is 2n. Five less than that means subtract 5, giving 2n − 5.",
                    ),
                    _curriculum_question(
                        "Expand 3(y + 2).",
                        ("3y + 2", "3y + 6", "y + 6", "6y"),
                        "B",
                        "Multiply each term inside the brackets by 3: 3 × y + 3 × 2 = 3y + 6.",
                    ),
                ],
            },
            {
                "title": "Pythagorean Theorem",
                "objectives": [
                    "Identify the hypotenuse in a right-angled triangle.",
                    "Use a² + b² = c² to find a missing side.",
                ],
                "notes": (
                    "<p>In a right-angled triangle, the side opposite the 90° angle "
                    "is the hypotenuse and is the longest side. The Pythagorean "
                    "theorem states a² + b² = c², where c is the hypotenuse. "
                    "Substitute the two known side lengths, solve, then check "
                    "whether the answer is sensible.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> If the shorter sides are "
                    "6 cm and 8 cm, c² = 6² + 8² = 36 + 64 = 100. Therefore "
                    "c = √100 = 10 cm.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "A right triangle has shorter sides 6 cm and 8 cm. Find the hypotenuse.",
                        ("9 cm", "10 cm", "12 cm", "14 cm"),
                        "B",
                        "Apply a² + b² = c²: 6² + 8² = 36 + 64 = 100. Take the positive square root, so c = 10 cm.",
                    ),
                    _curriculum_question(
                        "Which side is the hypotenuse?",
                        ("The side opposite the right angle.", "The shortest side.", "Any side touching the right angle.", "The side next to the smallest angle."),
                        "A",
                        "The hypotenuse is defined as the side opposite the 90° angle. It is also the longest side of a right-angled triangle.",
                    ),
                    _curriculum_question(
                        "A right triangle has hypotenuse 13 cm and one shorter side 5 cm. Find the other side.",
                        ("8 cm", "10 cm", "12 cm", "18 cm"),
                        "C",
                        "Let the missing side be b. Then b² = 13² − 5² = 169 − 25 = 144, so b = 12 cm.",
                    ),
                ],
            },
            {
                "title": "Basic Electronics & Technical Drawing",
                "objectives": [
                    "Recognise the purpose of a cell, switch and load in a circuit.",
                    "Read simple technical drawings and use clear line conventions.",
                ],
                "notes": (
                    "<p>A simple electric circuit needs a source of electrical "
                    "energy, conducting wires and a load such as a lamp. A switch "
                    "opens or closes the path. A complete closed circuit allows "
                    "current to flow; a gap stops it.</p><p>Technical drawings "
                    "communicate shape and size. Use a ruler, label dimensions "
                    "clearly and distinguish visible object lines from construction "
                    "lines.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> If a lamp does not light, "
                    "trace the circuit from one battery terminal through the wires "
                    "and lamp to the other terminal. An open switch or loose "
                    "connection breaks the complete path.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "What happens when a switch opens a simple circuit?",
                        ("The path is broken and the lamp goes off.", "The battery becomes larger.", "Current increases without limit.", "The wires become insulators."),
                        "A",
                        "An open switch creates a gap in the conducting path, so current cannot complete the circuit and the lamp goes off.",
                    ),
                    _curriculum_question(
                        "Which component supplies energy in a simple battery circuit?",
                        ("Cell or battery.", "Switch.", "Connecting wire.", "Lamp."),
                        "A",
                        "The cell or battery is the source of electrical energy. The switch controls the path, the wires conduct, and the lamp is the load.",
                    ),
                    _curriculum_question(
                        "What is the main purpose of a dimension line on a technical drawing?",
                        ("Show a measured size.", "Shade the object.", "Indicate the drawing's colour.", "Replace the outline."),
                        "A",
                        "A dimension line, with a value and suitable end marks, communicates a measured size of the object.",
                    ),
                ],
            },
        ],
    },
    {
        "title": "Grade 9 KJSEA Comprehensive Revision Pack",
        "aliases": ["Senior School Integrated Science"],
        "curriculum": "Kenya CBC",
        "level": "Grade 9 · KJSEA Readiness",
        "subject": "KJSEA Comprehensive Revision",
        "price_usd": 16,
        "price_kes": 2000,
        "lessons": [
            {
                "title": "KJSEA Mathematics Readiness",
                "objectives": [
                    "Apply number, ratio and percentage skills in multi-step problems.",
                    "Show a clear method and check the reasonableness of an answer.",
                ],
                "notes": (
                    "<p>This readiness strand combines number fluency with "
                    "problem-solving. Read the full context, identify the operation "
                    "needed, write down intermediate steps and estimate before "
                    "calculating. For a percentage change, find the change first "
                    "and compare it with the original amount.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> A bag costs KSh 1,200 and "
                    "is discounted by 15%. The discount is 0.15 × 1,200 = 180. "
                    "The sale price is 1,200 − 180 = KSh 1,020.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "A KSh 1,200 bag is discounted by 15%. What is the sale price?",
                        ("KSh 180", "KSh 1,020", "KSh 1,085", "KSh 1,380"),
                        "B",
                        "The discount is 15% × 1,200 = KSh 180. Subtract it from the original price: 1,200 − 180 = KSh 1,020.",
                    ),
                    _curriculum_question(
                        "Simplify the ratio 24:36.",
                        ("2:3", "3:2", "4:9", "12:18"),
                        "A",
                        "The highest common factor is 12. Divide both terms by 12: 24:36 = 2:3.",
                    ),
                    _curriculum_question(
                        "A learner scores 42 marks out of 60. What percentage is this?",
                        ("60%", "65%", "70%", "75%"),
                        "C",
                        "Compute 42 ÷ 60 × 100 = 70%. As a check, 70% of 60 is 42.",
                    ),
                    _curriculum_question(
                        "What is 3/5 of 45?",
                        ("15", "24", "27", "30"),
                        "C",
                        "One fifth of 45 is 45 ÷ 5 = 9. Multiply by 3: 3 × 9 = 27.",
                    ),
                ],
            },
            {
                "title": "KJSEA English Comprehension",
                "objectives": [
                    "Infer meaning from a passage and select precise textual evidence.",
                    "Identify the main idea and vocabulary in context.",
                ],
                "notes": (
                    "<p>For comprehension, distinguish facts stated directly from "
                    "ideas you infer. Use a short quotation to support an inference "
                    "and explain the link. Context clues help reveal vocabulary "
                    "meaning; the main idea is broader than one interesting detail.</p>"
                    "<blockquote>Before sunrise, Asha checked the water tank, closed "
                    "the tap firmly and marked the level in her notebook. The "
                    "village had received little rain for weeks.</blockquote>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> Asha is careful about "
                    "conserving water. The evidence is that she closes the tap "
                    "firmly and records the tank level, actions that help monitor "
                    "limited water.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "What can you infer about Asha from her actions?",
                        ("She is monitoring and conserving water.", "She is preparing to paint the tank.", "She has forgotten where the tap is.", "She expects heavy rain that morning."),
                        "A",
                        "Checking the tank, closing the tap and recording the level are purposeful actions to monitor and conserve water, especially after little rain.",
                    ),
                    _curriculum_question(
                        "Which detail best supports the inference that water is scarce?",
                        ("Before sunrise.", "The village had received little rain for weeks.", "Her notebook was marked.", "Asha checked the tank."),
                        "B",
                        "The passage directly says the village had received little rain for weeks. This is the clearest evidence of water scarcity.",
                    ),
                    _curriculum_question(
                        "In this passage, what does 'firmly' suggest about how Asha closes the tap?",
                        ("Securely, so it does not drip.", "Carelessly, without looking.", "Very slowly because it is broken.", "Only after the tank is empty."),
                        "A",
                        "The context is water conservation. Closing the tap securely prevents waste, which best fits the word firmly here.",
                    ),
                ],
            },
            {
                "title": "KJSEA Integrated Science Readiness",
                "objectives": [
                    "Explain a simple ecosystem relationship and a basic body process.",
                    "Use scientific evidence and safety practices in practical work.",
                ],
                "notes": (
                    "<p>Integrated Science connects living systems, materials, "
                    "energy and the environment. In a food chain, arrows show the "
                    "direction energy moves. A fair investigation changes one "
                    "factor at a time, measures results consistently and follows "
                    "safety guidance.</p><p>For health topics, explain the role of "
                    "organs or nutrients accurately and avoid unsupported claims.</p>"
                ),
                "examples": (
                    "<p><strong>Worked example:</strong> In maize → mouse → owl, "
                    "maize is the producer. The mouse receives energy by eating "
                    "the maize, and the owl receives energy by eating the mouse.</p>"
                ),
                "questions": [
                    _curriculum_question(
                        "In maize → mouse → owl, what does the arrow show?",
                        ("The direction of energy transfer.", "The largest organism.", "The direction of animal movement only.", "The age of each organism."),
                        "A",
                        "Food-chain arrows point from the food to the organism that eats it, showing the direction energy is transferred.",
                    ),
                    _curriculum_question(
                        "Which change makes an investigation fair when testing how light affects plant growth?",
                        ("Change only the amount of light and keep other conditions similar.", "Use a different plant species for every light level.", "Change light, water and soil at once.", "Measure each plant at a different time."),
                        "A",
                        "A fair test changes the independent variable (light) while keeping other conditions controlled so results can be compared.",
                    ),
                    _curriculum_question(
                        "Why should safety instructions be followed during a practical?",
                        ("To reduce the risk of harm and use equipment correctly.", "To make results fit a prediction.", "To avoid recording observations.", "To make every experiment take longer."),
                        "A",
                        "Safety guidance reduces risk to learners and helps ensure equipment and materials are handled appropriately.",
                    ),
                ],
            },
        ],
    },
]


SEEDED_TUTORS = [
    {
        "name": "David Tutor",
        "bio": "Cambridge mathematics and science teacher who builds confidence through clear explanations and patient, structured practice.",
        "tsc": "TSC profile: ER-TSC-1042",
        "cambridge": "Cambridge Lower Secondary teaching certificate",
        "curriculum": "Cambridge International",
        "subjects": ["Mathematics", "Combined Science"],
        "usd": 25,
        "kes": 3200,
        "timezone": "Africa/Nairobi",
        "availability": "Mon–Thu · 16:00–19:00 EAT",
        "rating": 4.9,
        "reviews": 38,
    },
    {
        "name": "Njeri Mwangi",
        "bio": "Kenya CBC educator making English and mathematics accessible with practical examples linked to everyday life.",
        "tsc": "TSC profile: ER-TSC-2086",
        "cambridge": "Cambridge Primary English workshop",
        "curriculum": "Kenya CBC",
        "subjects": ["English", "Mathematics"],
        "usd": 20,
        "kes": 2600,
        "timezone": "Europe/London",
        "availability": "Tue–Sat · 17:00–20:00 GMT/BST",
        "rating": 4.8,
        "reviews": 31,
    },
    {
        "name": "Peter Otieno",
        "bio": "Experienced integrated science tutor who helps learners connect classroom concepts to the world around them.",
        "tsc": "TSC profile: ER-TSC-3175",
        "cambridge": "Cambridge International science training",
        "curriculum": "Both",
        "subjects": ["Integrated Science", "Biology"],
        "usd": 28,
        "kes": 3600,
        "timezone": "America/New_York",
        "availability": "Mon–Fri · 16:00–19:00 EST",
        "rating": 4.9,
        "reviews": 26,
    },
    {
        "name": "Faith Wambui",
        "bio": "Junior School mathematics and pre-technical studies coach focused on problem-solving, design and steady progress.",
        "tsc": "TSC profile: ER-TSC-4251",
        "cambridge": "Cambridge Lower Secondary mathematics training",
        "curriculum": "Both",
        "subjects": ["Mathematics", "Pre-Technical Studies"],
        "usd": 22,
        "kes": 2850,
        "timezone": "Asia/Dubai",
        "availability": "Sun–Thu · 16:00–19:00 GST",
        "rating": 4.7,
        "reviews": 19,
    },
]


def seed_curriculum_data():
    """Idempotently fill missing curriculum courses, lessons, questions and tutors."""
    if db.engine.dialect.name == "postgresql":
        db.session.execute(text("SELECT pg_advisory_xact_lock(734829105)"))
    for spec in CURRICULUM_COURSES:
        course = Course.query.filter_by(
            title=spec["title"], curriculum=spec["curriculum"]
        ).first()
        if course is None:
            for alias in spec["aliases"]:
                course = Course.query.filter_by(
                    title=alias, curriculum=spec["curriculum"]
                ).first()
                if course:
                    course.title = spec["title"]
                    break
        if course is None:
            course = Course(
                title=spec["title"],
                curriculum=spec["curriculum"],
                level=spec["level"],
                subject=spec["subject"],
                price_usd=spec["price_usd"],
                price_kes=spec["price_kes"],
                is_published=True,
            )
            db.session.add(course)
            db.session.flush()
        course.level = spec["level"]
        course.subject = spec["subject"]
        course.price_usd = spec["price_usd"]
        course.price_kes = spec["price_kes"]
        course.is_published = True

        for index, lesson_spec in enumerate(spec["lessons"], start=1):
            lesson_obj = Lesson.query.filter_by(
                course_id=course.id, title=lesson_spec["title"]
            ).first()
            if lesson_obj is None:
                # Upgrade the old one-lesson starter record in place.
                starter = Lesson.query.filter_by(
                    course_id=course.id, order_index=index
                ).first()
                if starter and (
                    starter.title.startswith("Getting started with ")
                    or starter.title == "Understanding fractions"
                ):
                    lesson_obj = starter
                    lesson_obj.title = lesson_spec["title"]
                else:
                    lesson_obj = Lesson(course_id=course.id, title=lesson_spec["title"])
                    db.session.add(lesson_obj)
                    db.session.flush()
            lesson_obj.order_index = index
            lesson_obj.objectives_json = list(lesson_spec["objectives"])
            lesson_obj.notes_html = lesson_spec["notes"]
            lesson_obj.examples_html = lesson_spec["examples"]
            lesson_obj.pdf_url = f"/course/{course.id}/lesson/{lesson_obj.id}/resources.pdf"
            lesson_obj.pdf_filename = secure_filename(
                f"elite-revision-{course.id}-{lesson_obj.title}.pdf"
            )

            for question_spec in lesson_spec["questions"]:
                question = QuizQuestion.query.filter_by(
                    course_id=course.id,
                    question_text=question_spec["text"],
                ).first()
                options = question_spec["options"]
                if question is None:
                    question = QuizQuestion(
                        course_id=course.id,
                        lesson_id=lesson_obj.id,
                        question_text=question_spec["text"],
                        option_a=options[0],
                        option_b=options[1],
                        option_c=options[2],
                        option_d=options[3],
                        correct_option=question_spec["correct"],
                        explanation=question_spec["explanation"],
                    )
                    db.session.add(question)
                else:
                    question.lesson_id = lesson_obj.id
                    question.option_a, question.option_b = options[:2]
                    question.option_c, question.option_d = options[2:]
                    question.correct_option = question_spec["correct"]
                    question.explanation = question_spec["explanation"]

    db.session.flush()
    for tutor_spec in SEEDED_TUTORS:
        tutor = Tutor.query.filter_by(full_name=tutor_spec["name"]).first()
        if tutor is None:
            associated_user = User.query.filter_by(
                full_name=tutor_spec["name"], role="tutor"
            ).first()
            tutor = Tutor(
                user_id=associated_user.id if associated_user else None,
                full_name=tutor_spec["name"],
                bio=tutor_spec["bio"],
                tsc_credentials=tutor_spec["tsc"],
                cambridge_credentials=tutor_spec["cambridge"],
                verified=True,
                curriculum=tutor_spec["curriculum"],
                subjects=tutor_spec["subjects"],
                hourly_rate_usd=tutor_spec["usd"],
                hourly_rate_kes=tutor_spec["kes"],
                timezone=tutor_spec["timezone"],
                rating=tutor_spec["rating"],
                review_count=tutor_spec["reviews"],
                availability_summary=tutor_spec["availability"],
                meeting_platform="Jitsi",
                is_available=True,
            )
            db.session.add(tutor)
        else:
            tutor.tsc_credentials = tutor.tsc_credentials or tutor_spec["tsc"]
            tutor.cambridge_credentials = (
                tutor.cambridge_credentials or tutor_spec["cambridge"]
            )
            tutor.rating = tutor.rating or tutor_spec["rating"]
            tutor.review_count = tutor.review_count or tutor_spec["reviews"]
            tutor.availability_summary = (
                tutor.availability_summary or tutor_spec["availability"]
            )
            if tutor.user_id is None:
                associated_user = User.query.filter_by(
                    full_name=tutor_spec["name"], role="tutor"
                ).first()
                if associated_user:
                    tutor.user_id = associated_user.id

    db.session.commit()


def seed_catalog_courses():
    """Backward-compatible entry point for callers that used the catalog seeder."""
    seed_curriculum_data()


def seed_demo_data():
    accounts = [
        ("Amani Learner", "student@eliterevision.test", "student", None),
        ("Grace Parent", "parent@eliterevision.test", "parent", None),
        ("David Tutor", "tutor@eliterevision.test", "tutor", None),
        ("Admin User", "admin@eliterevision.test", "admin", None),
    ]
    users = {}
    for name, email, role, parent_id in accounts:
        user = User.query.filter_by(email=email).first()
        if user is None:
            user = User(full_name=name, email=email, role=role, parent_id=parent_id)
            user.set_password("Learn123!")
            db.session.add(user)
        users[role] = user
    db.session.flush()
    student, parent, tutor = users["student"], users["parent"], users["tutor"]
    student.parent_id = parent.id
    student.study_streak_days = 6
    if not student.student_link_code:
        student.student_link_code = secrets.token_urlsafe(24)
    seed_curriculum_data()
    math_course = Course.query.filter_by(
        title="Stage 6 Mathematics: Fractions, Ratios & Geometry"
    ).one()
    english_course = Course.query.filter_by(
        title="Stage 6 English: Comprehension & Reading Skills"
    ).one()
    for course in (math_course, english_course):
        if course not in student.enrolled_courses:
            student.enrolled_courses.append(course)
    if not Subscription.query.filter_by(student_id=student.id).first():
        db.session.add(Subscription(
            student_id=student.id, status="active",
            plan_name="Basic plan",
            renews_at=datetime.now(timezone.utc) + timedelta(days=24),
        ))
    if not TutorSlot.query.filter_by(tutor_id=tutor.id).first():
        slot = TutorSlot(
            tutor_id=tutor.id, subject="Mathematics",
            scheduled_utc=datetime.now(timezone.utc) + timedelta(days=2),
            meeting_link="https://meet.example.com/elite-revision-demo",
        )
        db.session.add(slot)
        db.session.flush()
        db.session.add(TutorBooking(
            slot_id=slot.id, tutor_id=tutor.id, student_id=student.id,
            subject=slot.subject, scheduled_utc=slot.scheduled_utc,
            meeting_link=slot.meeting_link, status="upcoming",
        ))
    first_math_lesson = math_course.lessons[0]
    if not ExamAttempt.query.filter_by(
        student_id=student.id, lesson_id=first_math_lesson.id
    ).first():
        db.session.add(ExamAttempt(
            student_id=student.id,
            course_id=math_course.id,
            lesson_id=first_math_lesson.id,
            score_percent=40,
            total_questions=10,
        ))
    db.session.commit()


app = create_app()

if __name__ == "__main__":
    with app.app_context():
        if app.config["DEMO_MODE"] and os.environ.get("SEED_DEMO_DATA") == "1":
            db.create_all()
            seed_demo_data()
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
