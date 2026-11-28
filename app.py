import os
import re
import secrets
import click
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
from sqlalchemy import UniqueConstraint, inspect as sqlalchemy_inspect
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
        if Course.query.count() == 0:
            seed_catalog_courses()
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
        if Course.query.count() == 0:
            seed_catalog_courses()
        courses = Course.query.filter_by(is_published=True).order_by(Course.id).all()
        return render_template("examinations.html", courses=courses)

    @app.route("/tutors")
    def tutors():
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
        if Course.query.count() == 0:
            seed_catalog_courses()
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


def seed_catalog_courses():
    if Course.query.count() != 0:
        return
    course_data = [
        ("Fractions", "Cambridge International", "Key Stage 2", "Mathematics", 12, 1500),
        ("English Language", "Cambridge International", "Stage 6", "English", 12, 1500),
        ("IGCSE Biology", "Cambridge International", "IGCSE", "Biology", 18, 2300),
        ("Numbers and Operations", "Kenya CBC", "Grade 6", "Mathematics", 10, 1250),
        ("Living Things", "Kenya CBC", "Grade 8", "Science", 12, 1500),
        ("Senior School Integrated Science", "Kenya CBC", "Senior School", "Science", 16, 2000),
    ]
    question_bank = {
        "Mathematics": [
            ("What is 1/2 + 1/4?", ("2/6", "3/4", "1/6", "1/8"), "B", "Use a common denominator of 4."),
            ("Which fraction is equivalent to 2/3?", ("4/6", "3/5", "2/6", "5/6"), "A", "Multiply the numerator and denominator by 2."),
            ("Simplify 6/8.", ("2/3", "3/4", "4/5", "1/2"), "B", "Divide both values by 2."),
        ],
        "English": [
            ("Which word is a synonym for observe?", ("Notice", "Forget", "Hide", "Divide"), "A", "Notice means to see or become aware of something."),
            ("What is the purpose of a topic sentence?", ("State the main idea", "End a story", "List every detail", "Ask a question"), "A", "A topic sentence introduces the paragraph's main idea."),
            ("Which punctuation mark ends a direct question?", ("Comma", "Full stop", "Question mark", "Colon"), "C", "A direct question ends with a question mark."),
        ],
        "Biology": [
            ("Which structure controls what enters a cell?", ("Cell membrane", "Ribosome", "Vacuole", "Cell wall"), "A", "The cell membrane regulates movement into and out of a cell."),
            ("Which process releases energy from glucose?", ("Respiration", "Photosynthesis", "Diffusion", "Transpiration"), "A", "Cellular respiration releases usable energy from glucose."),
            ("Which molecule carries inherited information?", ("DNA", "Starch", "Water", "Cellulose"), "A", "DNA stores genetic information."),
        ],
        "Science": [
            ("Which force pulls objects toward Earth?", ("Friction", "Gravity", "Magnetism", "Tension"), "B", "Gravity attracts objects with mass."),
            ("Which material is a good electrical conductor?", ("Rubber", "Glass", "Copper", "Wood"), "C", "Copper allows electric charge to flow."),
            ("What is the unit of force?", ("Joule", "Newton", "Watt", "Metre"), "B", "Force is measured in newtons."),
        ],
    }
    for title, curriculum, level, subject, price_usd, price_kes in course_data:
        course = Course(
            title=title,
            curriculum=curriculum,
            level=level,
            subject=subject,
            price_usd=price_usd,
            price_kes=price_kes,
            is_published=True,
        )
        db.session.add(course)
        db.session.flush()
        lesson_obj = Lesson(
            course_id=course.id,
            title=(
                "Understanding fractions" if title == "Fractions"
                else f"Getting started with {subject.lower()}"
            ),
            order_index=1,
            objectives_json=[
                f"Explain key {subject.lower()} ideas using accurate vocabulary.",
                f"Apply {subject.lower()} knowledge to a practical example.",
            ],
            notes_html=(
                f"<p>Explore the core ideas in <strong>{escape(subject.lower())}</strong>. "
                "Look for patterns, use evidence, and explain each step in your reasoning.</p>"
            ),
            examples_html=(
                f"<p><strong>Worked example:</strong> Connect the key idea to a familiar "
                f"{escape(subject.lower())} problem, choose a method, and check the result.</p>"
            ),
            pdf_url=None,
        )
        db.session.add(lesson_obj)
        db.session.flush()
        lesson_obj.pdf_url = (
            f"/course/{course.id}/lesson/{lesson_obj.id}/resources.pdf"
        )
        for question_text, options, correct, explanation in question_bank[subject]:
            db.session.add(QuizQuestion(
                course_id=course.id,
                lesson_id=lesson_obj.id,
                question_text=question_text,
                option_a=options[0],
                option_b=options[1],
                option_c=options[2],
                option_d=options[3],
                correct_option=correct,
                explanation=explanation,
            ))
    db.session.commit()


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
    courses_data = [
        ("Fractions", "Cambridge International", "Key Stage 2", "Mathematics", 12, 1500),
        ("English Language", "Cambridge International", "Stage 6", "English", 12, 1500),
        ("Forces and Materials", "Cambridge International", "Key Stage 3", "Science", 15, 1850),
        ("Numbers and Operations", "Kenya CBC", "Grade 6", "Mathematics", 10, 1250),
        ("Living Things", "Kenya CBC", "Grade 6", "Science", 10, 1250),
    ]
    math_questions = [
        ("What is 1/2 + 1/4?", "2/6", "3/4", "1/6", "1/8", "B", "Use a common denominator of 4: 2/4 + 1/4 = 3/4."),
        ("Which fraction is equivalent to 2/3?", "4/6", "3/5", "2/6", "5/6", "A", "Multiply the numerator and denominator by 2."),
        ("What is 3/4 of 20?", "12", "15", "16", "18", "B", "One quarter of 20 is 5, so three quarters is 15."),
        ("Simplify 6/8.", "2/3", "3/4", "4/5", "1/2", "B", "Divide numerator and denominator by 2."),
        ("Which is the greatest fraction?", "1/3", "3/8", "1/2", "2/5", "C", "With a common denominator of 120, 1/2 is 60/120."),
        ("What is 2/5 + 1/5?", "3/10", "3/5", "2/10", "1/5", "B", "The denominators match, so add the numerators."),
        ("Write 0.25 as a fraction in simplest form.", "1/2", "1/4", "2/5", "1/5", "B", "0.25 is 25/100, which simplifies to 1/4."),
        ("What is 5/6 - 1/3?", "4/3", "1/2", "2/3", "1/3", "B", "Rewrite 1/3 as 2/6, then subtract."),
        ("Which fraction is closest to 1?", "3/4", "5/6", "2/3", "1/2", "B", "5/6 is only 1/6 away from 1."),
        ("A pizza has 8 equal slices. What fraction is 3 slices?", "3/8", "5/8", "3/5", "8/3", "A", "Three of eight equal pieces is 3/8."),
    ]
    science_questions = [
        ("Which force pulls objects toward Earth?", "Friction", "Gravity", "Magnetism", "Tension", "B", "Gravity attracts objects with mass toward one another."),
        ("Which material is a good electrical conductor?", "Rubber", "Glass", "Copper", "Wood", "C", "Copper allows electric charge to flow easily."),
        ("What is the unit of force?", "Joule", "Newton", "Watt", "Metre", "B", "Force is measured in newtons (N)."),
    ]
    english_questions = [
        ("Which word is a synonym for 'observe'?", "Notice", "Forget", "Hide", "Divide", "A", "'Notice' means to see or become aware of something."),
        ("What is the main purpose of a topic sentence?", "Introduce the paragraph's main idea", "End a story", "List every detail", "Ask a question", "A", "A topic sentence introduces the central idea of a paragraph."),
        ("Which punctuation mark ends a direct question?", "Comma", "Full stop", "Question mark", "Colon", "C", "A direct question ends with a question mark."),
        ("Choose the correctly spelled word.", "Neccessary", "Necessary", "Necesary", "Necassary", "B", "Necessary is spelled with one c and two s characters."),
        ("What is the past tense of 'write'?", "Writed", "Written", "Wrote", "Writing", "C", "The simple past tense of write is wrote."),
    ]
    for title, curriculum, level, subject, usd, kes in courses_data:
        course = Course.query.filter_by(title=title, curriculum=curriculum).first()
        if course is None:
            course = Course(
                title=title, curriculum=curriculum, level=level, subject=subject,
                price_usd=usd, price_kes=kes, is_published=True,
            )
            db.session.add(course)
            db.session.flush()
        if not course.lessons:
            lesson_title = "Understanding fractions" if title == "Fractions" else f"Getting started with {subject.lower()}"
            lesson_obj = Lesson(
                course_id=course.id, title=lesson_title, order_index=1,
                objectives_json=[
                    "Recognise and represent key ideas using clear examples",
                    "Apply what you learn to a real-world problem",
                    "Explain your thinking using correct subject vocabulary",
                ],
                notes_html=(
                    "<p>A <strong>fraction</strong> represents equal parts of a whole. "
                    "The numerator tells us how many parts we have; the denominator "
                    "tells us how many equal parts make the whole.</p>"
                    "<p>Equivalent fractions name the same amount. Multiply or divide "
                    "both the numerator and denominator by the same non-zero number.</p>"
                    if subject == "Mathematics" else
                    "<p>Science helps us explain the world through careful observation, "
                    "questions and evidence. Record what you notice and look for patterns.</p>"
                ),
                examples_html=(
                    "<p><strong>Worked example:</strong> Identify what you know, choose a method, "
                    "and explain how your answer follows from the evidence.</p>"
                    if subject == "English" else
                    "<p><strong>Example:</strong> To add 1/2 and 1/4, rewrite 1/2 as "
                    "2/4. Then 2/4 + 1/4 = <strong>3/4</strong>.</p>"
                    if subject == "Mathematics" else
                    "<p><strong>Example:</strong> A toy car slows on a rough surface "
                    "because friction opposes its motion.</p>"
                ),
                pdf_url=None,
            )
            db.session.add(lesson_obj)
            db.session.flush()
            lesson_obj.pdf_url = (
                f"/course/{course.id}/lesson/{lesson_obj.id}/resources.pdf"
            )
            questions_data = (
                math_questions if title == "Fractions" else
                english_questions if subject == "English" else
                science_questions if subject == "Science" else
                math_questions[:5]
            )
            for qtext, a, b, c, d, correct, explanation in questions_data:
                db.session.add(QuizQuestion(
                    course_id=course.id, lesson_id=lesson_obj.id,
                    question_text=qtext, option_a=a, option_b=b, option_c=c,
                    option_d=d, correct_option=correct, explanation=explanation,
                ))
    for course_title in ("Fractions", "English Language"):
        course = Course.query.filter_by(title=course_title).first()
        if course and course not in student.enrolled_courses:
            student.enrolled_courses.append(course)
    if not Subscription.query.filter_by(student_id=student.id).first():
        db.session.add(Subscription(
            student_id=student.id, status="active",
            plan_name="Basic plan",
            renews_at=datetime.now(timezone.utc) + timedelta(days=24),
        ))
    if not Tutor.query.filter_by(user_id=tutor.id).first():
        db.session.add(Tutor(
            user_id=tutor.id,
            full_name=tutor.full_name,
            bio="Verified Cambridge teacher helping learners build confidence in mathematics and science.",
            verified=True,
            curriculum="Cambridge International",
            subjects=["Mathematics", "Science"],
            hourly_rate_usd=25,
            hourly_rate_kes=3200,
            timezone="Africa/Nairobi",
            meeting_platform="Jitsi",
            is_available=True,
        ))
    if not Tutor.query.filter_by(full_name="Njeri Mwangi").first():
        db.session.add(Tutor(
            full_name="Njeri Mwangi",
            bio="Kenya CBC specialist who makes English and mathematics click for every learner.",
            verified=True,
            curriculum="Kenya CBC",
            subjects=["English", "Mathematics"],
            hourly_rate_usd=20,
            hourly_rate_kes=2600,
            timezone="Africa/Nairobi",
            meeting_platform="Jitsi",
            is_available=True,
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
    fractions = Course.query.filter_by(title="Fractions").first()
    if fractions and fractions.lessons and not ExamAttempt.query.filter_by(
        student_id=student.id, lesson_id=fractions.lessons[0].id
    ).first():
        db.session.add(ExamAttempt(
            student_id=student.id,
            course_id=fractions.id,
            lesson_id=fractions.lessons[0].id,
            score_percent=40,
            total_questions=5,
        ))
    db.session.commit()


app = create_app()

if __name__ == "__main__":
    with app.app_context():
        if app.config["DEMO_MODE"] and os.environ.get("SEED_DEMO_DATA") == "1":
            db.create_all()
            seed_demo_data()
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
