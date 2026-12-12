import os
import re
import secrets
import mimetypes
import json
import hmac
import hashlib
import click
import boto3
import requests
from pypdf import PdfReader, PdfWriter
from threading import Lock
from functools import wraps
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html import escape, unescape
from html.parser import HTMLParser
from io import BytesIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import parse_qs, quote_plus, urlparse

from flask import Flask, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, session, url_for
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
from reportlab.pdfgen import canvas
from sqlalchemy import UniqueConstraint, and_, inspect as sqlalchemy_inspect, or_, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import selectinload
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from botocore.exceptions import ClientError

mimetypes.add_type(
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".docx",
)
mimetypes.add_type("application/msword", ".doc")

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
SCHOOL_TIERS = {
    "Starter School": {"price_usd": 0, "price_kes": 0, "student_limit": 250},
    "Campus Pro": {"price_usd": 99, "price_kes": 12500, "student_limit": 1500},
    "Enterprise": {"price_usd": 299, "price_kes": 38000, "student_limit": 10000},
}
SCHOOL_BILLING_PERIODS = {
    "termly": {"label": "Termly (3 months)", "months": 3},
    "annual": {"label": "Annual (12 months)", "months": 12},
}
RESOURCE_TYPES = {
    "study_notes": "Study notes",
    "video_tutorial": "Video tutorial",
    "topical_test": "Topical practice test",
    "pdf_notes": "PDF notes",
    "past_paper": "Past paper & marking scheme",
}
CURRICULUM_TAXONOMY = {
    "Cambridge International": {
        "Primary (Stages 1–6)": [
            "Mathematics", "English", "Combined Science", "Biology", "Chemistry",
            "Physics", "ICT", "Business Studies", "Geography",
        ],
        "Lower Secondary / Checkpoint (Stages 7–9)": [
            "Mathematics", "English", "Combined Science", "Biology", "Chemistry",
            "Physics", "ICT", "Business Studies", "Geography",
        ],
        "IGCSE (Grades 10–11)": [
            "Mathematics", "English", "Combined Science", "Biology", "Chemistry",
            "Physics", "ICT", "Business Studies", "Geography",
        ],
        "AS & A-Level (Grades 12–13)": [
            "Mathematics", "English", "Biology", "Chemistry", "Physics", "ICT",
            "Business Studies", "Geography",
        ],
    },
    "Kenya CBC": {
        "Lower Primary (Grades 1–3)": [
            "Mathematics", "English", "Kiswahili", "Integrated Science",
            "Pre-Technical Studies", "Agriculture & Nutrition", "Social Studies",
            "Computer Science",
        ],
        "Upper Primary / KPSEA (Grades 4–6)": [
            "Mathematics", "English", "Kiswahili", "Integrated Science",
            "Pre-Technical Studies", "Agriculture & Nutrition", "Social Studies",
            "Computer Science",
        ],
        "Junior School / KJSEA (Grades 7–9)": [
            "Mathematics", "English", "Kiswahili", "Integrated Science",
            "Pre-Technical Studies", "Agriculture & Nutrition", "Social Studies",
            "Computer Science",
        ],
        "Senior School (Grades 10–12)": [
            "Mathematics", "English", "Kiswahili", "Integrated Science",
            "Pre-Technical Studies", "Agriculture & Nutrition", "Social Studies",
            "Computer Science", "STEM", "Social Sciences", "Arts & Sports",
        ],
    },
}
RESOURCE_STARTERS = {
    "Mathematics": {
        "notes": "Mathematics develops number sense, patterns, measurement and logical problem-solving. Show each step so another learner can follow the method.",
        "example": "To compare 3/4 and 5/8, write 3/4 as 6/8. Since 6/8 > 5/8, three quarters is greater.",
        "question": ("Which fraction is greater: 3/4 or 5/8?", ("3/4", "5/8", "They are equal", "Not enough information"), "A", "Convert 3/4 to 6/8; 6/8 is greater than 5/8."),
    },
    "English": {
        "notes": "Read actively: identify the main idea, notice precise vocabulary and support interpretations with evidence from the text.",
        "example": "If a character quietly returns a lost wallet, that action is evidence that the character may be honest and considerate.",
        "question": ("Which is the strongest support for an inference about a character?", ("A relevant action from the passage", "A guess about the ending", "An unrelated detail", "The page number"), "A", "An inference should be based on a relevant clue the writer provides."),
    },
    "Kiswahili": {
        "notes": "Build Kiswahili fluency by reading for meaning, recognising word classes and using agreement markers correctly in a sentence.",
        "example": "In 'Watoto wanasoma', 'watoto' is the plural subject and 'wanasoma' agrees with the wa- subject marker.",
        "question": ("Which prefix marks the subject in 'Watoto wanasoma'?", ("wa-", "ki-", "u-", "li-"), "A", "The wa- subject marker agrees with the plural human subject watoto."),
    },
    "Combined Science": {
        "notes": "Use observations and models to explain living systems, materials, forces and energy. Keep a variable fair when planning an investigation.",
        "example": "A plant kept without light grows pale because it cannot make enough chlorophyll for normal photosynthesis.",
        "question": ("Which variable should be changed to test how light affects plant growth?", ("Light exposure", "Plant species and water together", "The measuring tool each day", "All conditions at once"), "A", "Change the independent variable, light exposure, while keeping other conditions similar."),
    },
    "Integrated Science": {
        "notes": "Integrated Science connects living things, health, energy and the environment. Explain a claim with observations or a reliable scientific model.",
        "example": "In grass → grasshopper → frog, the arrows show energy moving from food to the organism that eats it.",
        "question": ("What do the arrows in a food chain show?", ("Direction of energy transfer", "The age of organisms", "The size of habitats", "The direction of wind"), "A", "Arrows point from the food source to the consumer, showing energy transfer."),
    },
    "Biology": {
        "notes": "Biology studies living organisms and their interactions. Link structure to function and use evidence when explaining a biological process.",
        "example": "Root hair cells have a large surface area, helping them absorb water and mineral ions from soil.",
        "question": ("Which cell feature helps a root hair cell absorb water efficiently?", ("Large surface area", "No cell membrane", "No cytoplasm", "A thick wax coating"), "A", "The long projection increases surface area available for absorption."),
    },
    "Chemistry": {
        "notes": "Chemistry explains substances through particles, elements, compounds and reactions. Balance observations with particle models and measured quantities.",
        "example": "Water is a compound: each molecule has two hydrogen atoms chemically joined to one oxygen atom.",
        "question": ("What is a compound?", ("Different elements chemically joined", "A single type of atom only", "A mixture separated by sorting", "A physical state"), "A", "A compound contains atoms of different elements chemically bonded in a fixed ratio."),
    },
    "Physics": {
        "notes": "Physics models motion, forces, energy, waves and electricity. State units and identify which quantities are measured before calculating.",
        "example": "A 6 N force moves an object 2 m in its direction: work done = force × distance = 12 J.",
        "question": ("What is the SI unit of force?", ("Newton", "Joule", "Watt", "Metre"), "A", "Force is measured in newtons (N); joules measure work or energy."),
    },
    "ICT": {
        "notes": "ICT combines digital systems, data, communication and responsible technology use. Check sources, protect personal information and explain how a process works.",
        "example": "A strong password combines length and uniqueness; a password manager can store it securely rather than reusing it.",
        "question": ("Which action best protects an online account?", ("Use a unique long password and multi-factor authentication", "Reuse a short password", "Share a one-time code", "Post recovery answers publicly"), "A", "Unique passwords and multi-factor authentication reduce the risk of account takeover."),
    },
    "Business Studies": {
        "notes": "Business Studies examines how people organise resources to meet needs. Distinguish revenue, costs and profit when interpreting a business situation.",
        "example": "If sales revenue is KSh 8,000 and total costs are KSh 5,500, profit = 8,000 − 5,500 = KSh 2,500.",
        "question": ("A business earns KSh 8,000 and spends KSh 5,500. What is its profit?", ("KSh 2,500", "KSh 5,500", "KSh 8,000", "KSh 13,500"), "A", "Profit equals revenue minus costs: KSh 8,000 − KSh 5,500 = KSh 2,500."),
    },
    "Geography": {
        "notes": "Geography studies places, environments and people. Use map keys, direction, scale and evidence to explain patterns and connections.",
        "example": "On a map with a scale of 1 cm to 2 km, a 4 cm route represents 8 km on the ground.",
        "question": ("A map scale is 1 cm : 2 km. What ground distance does 4 cm represent?", ("8 km", "6 km", "4 km", "2 km"), "A", "Multiply 4 cm by 2 km per centimetre to get 8 km."),
    },
    "Pre-Technical Studies": {
        "notes": "Pre-Technical Studies uses design, tools, materials and simple systems to solve practical problems safely and clearly.",
        "example": "A closed circuit provides a complete conducting path from one cell terminal, through a load, and back to the other terminal.",
        "question": ("What happens when a switch opens a simple circuit?", ("The conducting path is broken", "The cell changes into a wire", "The lamp creates extra cells", "Current has no path to follow but still flows"), "A", "An open switch makes a gap, so the circuit is incomplete and current stops."),
    },
    "Agriculture & Nutrition": {
        "notes": "Agriculture and Nutrition connects food production, soil, plants, animal care and healthy diets with sustainable use of resources.",
        "example": "Seeds need suitable moisture, oxygen and warmth to germinate; light is usually needed after the shoot emerges.",
        "question": ("Which conditions are commonly needed for seed germination?", ("Moisture, oxygen and warmth", "Salt, darkness and no air", "Only direct sunlight", "Freezing temperatures"), "A", "Water, oxygen and a suitable temperature enable the processes needed for germination."),
    },
    "Social Studies": {
        "notes": "Social Studies explores people, communities, history, citizenship and environments. Use sources respectfully and compare perspectives before drawing conclusions.",
        "example": "A map key explains the symbols used to represent roads, rivers and public services.",
        "question": ("What does a map key help a reader understand?", ("The meaning of map symbols", "The map's paper weight", "The weather next year", "A country's population exactly"), "A", "A key or legend explains the symbols used on a map."),
    },
    "Computer Science": {
        "notes": "Computer Science develops computational thinking through algorithms, data representation, programming and testing.",
        "example": "A loop repeats a set of instructions; a condition can decide whether the loop continues.",
        "question": ("What is an algorithm?", ("A finite, ordered set of steps for a task", "A computer screen", "A type of battery", "An untested guess"), "A", "An algorithm gives clear steps that can be followed to solve a problem."),
    },
    "STEM": {
        "notes": "The STEM pathway combines science, technology, engineering and mathematics to investigate questions and design tested solutions.",
        "example": "A prototype can be tested against a measurable requirement, such as lifting a 500 g load safely.",
        "question": ("What is a useful first step when evaluating a prototype?", ("Compare test results with the design requirements", "Assume it works without testing", "Change every variable at once", "Ignore user safety"), "A", "Testing against clear requirements gives evidence about whether the prototype meets its purpose."),
    },
    "Social Sciences": {
        "notes": "Social Sciences examine people, institutions and societies using evidence, respectful discussion and more than one perspective.",
        "example": "A survey about transport can be grouped by age or location to reveal patterns, while protecting respondents' privacy.",
        "question": ("Why compare more than one source when studying a social issue?", ("To check evidence and recognise different perspectives", "To avoid considering evidence", "To guarantee every source agrees", "To reveal private data"), "A", "Comparing credible sources helps identify agreement, limitations and differing perspectives."),
    },
    "Arts & Sports": {
        "notes": "Arts and Sports develop creativity, expression, movement and collaboration. Set a clear goal, practise safely and reflect on progress.",
        "example": "A performer can improve timing by practising a short sequence slowly, then increasing speed while maintaining accuracy.",
        "question": ("What is a helpful way to improve a performance skill?", ("Practise a focused sequence and reflect on feedback", "Skip warm-ups and repeat mistakes", "Avoid setting a goal", "Compare unrelated skills only"), "A", "Focused practice and useful feedback help a learner identify and improve specific skills."),
    },
}


def infer_academic_band(curriculum, level):
    normalized = (level or "").casefold()
    bands = CURRICULUM_TAXONOMY.get(curriculum, {})
    if curriculum == "Cambridge International":
        if "a-level" in normalized or "a level" in normalized or "grade 12" in normalized or "grade 13" in normalized:
            return "AS & A-Level (Grades 12–13)"
        if "igcse" in normalized or "grade 10" in normalized or "grade 11" in normalized:
            return "IGCSE (Grades 10–11)"
        if "lower secondary" in normalized or "checkpoint" in normalized or "ks3" in normalized:
            return "Lower Secondary / Checkpoint (Stages 7–9)"
        return "Primary (Stages 1–6)"
    if curriculum == "Kenya CBC":
        match = re.search(r"(?:grade|form)\s*(\d+)", normalized)
        if match:
            grade = int(match.group(1))
            if grade <= 3:
                return "Lower Primary (Grades 1–3)"
            if grade <= 6:
                return "Upper Primary / KPSEA (Grades 4–6)"
            if grade <= 9:
                return "Junior School / KJSEA (Grades 7–9)"
            return "Senior School (Grades 10–12)"
        if "senior" in normalized or "stem" in normalized or "kjsea" in normalized:
            return "Senior School (Grades 10–12)" if "senior" in normalized else "Junior School / KJSEA (Grades 7–9)"
        return "Upper Primary / KPSEA (Grades 4–6)"
    return next(iter(bands), None)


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


def build_resource_pdf(resource):
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.7 * inch,
        leftMargin=0.7 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.65 * inch,
        title=resource.title,
    )
    story = [
        Paragraph("ELITE REVISION · ORIGINAL REVISION MATERIAL", styles["Title"]),
        Spacer(1, 0.18 * inch),
        Paragraph(escape(resource.title), styles["Heading1"]),
        Paragraph(
            escape(f"{resource.curriculum} · {resource.level} · {resource.subject}"),
            styles["Heading2"],
        ),
    ]
    plain_text = re.sub(r"</(?:p|li|h[1-4]|blockquote)>", "\n", resource.content_html or "")
    plain_text = re.sub(r"<[^>]+>", " ", unescape(plain_text))
    for paragraph in (part.strip() for part in plain_text.splitlines()):
        if paragraph:
            safe_text = escape(paragraph.encode("latin-1", "replace").decode("latin-1"))
            story.extend((Paragraph(safe_text, styles["BodyText"]), Spacer(1, 0.08 * inch)))
    document.build(story)
    return buffer.getvalue()


def build_school_report_pdf(learner, school, attempts, submissions, average_score, period_label):
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.7 * inch,
        leftMargin=0.7 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.65 * inch,
        title=f"{learner.full_name} - Termly Progress Report",
    )
    school_name = school.name if school else "Elite Revision"
    story = [
        Paragraph("ELITE REVISION · TERM PROGRESS REPORT", styles["Title"]),
        Spacer(1, 0.15 * inch),
        Paragraph(escape(school_name), styles["Heading1"]),
        Paragraph(escape(learner.full_name), styles["Heading2"]),
        Paragraph(escape(period_label), styles["BodyText"]),
        Paragraph(
            escape(
                f"Class: {learner.class_stream or 'Learner'} · "
                f"Exam practice average: {average_score}% · "
                f"Exam attempts: {len(attempts)} · Assignments: {len(submissions)}"
            ),
            styles["BodyText"],
        ),
        Spacer(1, 0.18 * inch),
        Paragraph("Exam history", styles["Heading2"]),
    ]
    for attempt in attempts:
        detail = (
            f"{attempt.course.subject} · {attempt.course.title}"
            + (f" · {attempt.lesson.title}" if attempt.lesson else "")
            + f" · {attempt.score_percent:g}% · "
            + attempt.completed_at.strftime("%Y-%m-%d")
        )
        story.append(Paragraph(escape(detail), styles["BodyText"]))
    if not attempts:
        story.append(Paragraph("No exam attempts recorded in this period.", styles["BodyText"]))
    story.extend((Spacer(1, 0.15 * inch), Paragraph("School assignments", styles["Heading2"])))
    for submission in submissions:
        detail = (
            f"{submission.assignment.title} · {submission.assignment.school_class.name}"
            + f" · {submission.score_percent if submission.score_percent is not None else 'Not graded'}"
            + ("% · " if submission.score_percent is not None else " · ")
            + submission.submitted_at.strftime("%Y-%m-%d")
        )
        story.append(Paragraph(escape(detail), styles["BodyText"]))
    if not submissions:
        story.append(Paragraph("No school assessments submitted in this period.", styles["BodyText"]))
    document.build(story)
    return buffer.getvalue()


def normalize_video_embed_url(value):
    parsed = urlparse((value or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        raise ValueError("Video links must use HTTPS.")
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        video_id = (
            parse_qs(parsed.query).get("v", [""])[0]
            if parsed.path == "/watch"
            else parsed.path.split("/")[-1]
            if parsed.path.startswith(("/embed/", "/shorts/"))
            else ""
        )
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            raise ValueError("Use a direct YouTube video link, not a search or channel page.")
        return f"https://www.youtube-nocookie.com/embed/{video_id}"
    if host in {"youtu.be", "www.youtu.be"}:
        video_id = parsed.path.strip("/")
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            raise ValueError("Enter a valid YouTube video link.")
        return f"https://www.youtube-nocookie.com/embed/{video_id}"
    if host in {"vimeo.com", "www.vimeo.com", "player.vimeo.com"}:
        video_id = parsed.path.rstrip("/").split("/")[-1]
        if not video_id.isdigit():
            raise ValueError("Enter a direct Vimeo video link.")
        return f"https://player.vimeo.com/video/{video_id}"
    if host and parsed.path.lower().endswith(".mp4"):
        return value.strip()
    raise ValueError("Use a direct YouTube, Vimeo, or HTTPS MP4 video link.")


def normalize_kenyan_phone(phone):
    value = (phone or "").strip().replace(" ", "").replace("-", "")
    if value.startswith("+"):
        value = value[1:]
    if re.fullmatch(r"0[17]\d{8}", value):
        return "254" + value[1:]
    if re.fullmatch(r"254[17]\d{8}", value):
        return value
    raise ValueError(
        "Enter a valid Kenyan Safaricom/Airtel number "
        "(07..., 01..., +2547..., or 2547...)."
    )


def watermark_pdf(pdf_bytes, watermark_text):
    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        writer = PdfWriter(clone_from=reader)
        for page in writer.pages:
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
            overlay_buffer = BytesIO()
            overlay = canvas.Canvas(overlay_buffer, pagesize=(width, height))
            overlay.saveState()
            overlay.setFillColorRGB(0.25, 0.25, 0.25)
            overlay.setFillAlpha(0.14)
            overlay.setFont("Helvetica-Bold", 24)
            overlay.translate(width / 2, height / 2)
            overlay.rotate(35)
            overlay.drawCentredString(0, 0, watermark_text)
            overlay.restoreState()
            overlay.setFillColorRGB(0.15, 0.15, 0.15)
            overlay.setFont("Helvetica", 8)
            overlay.drawString(18, 14, watermark_text)
            overlay.save()
            overlay_buffer.seek(0)
            page.merge_page(PdfReader(overlay_buffer).pages[0])
        output = BytesIO()
        writer.write(output)
        output.seek(0)
        return output
    except Exception as exc:
        current_app.logger.warning(
            "Unable to watermark PDF; streaming original bytes: %s", exc
        )
        return BytesIO(pdf_bytes)


def resource_page_count(pdf_bytes):
    try:
        return len(PdfReader(BytesIO(pdf_bytes)).pages)
    except Exception as exc:
        current_app.logger.warning("Unable to read PDF page count: %s", exc)
        return 0


def billing_period_days(period):
    return {
        "monthly": 30,
        "termly": 90,
        "annual": 365,
    }.get(period, 30)


def generate_api_ref(prefix, entity_id):
    return f"ER-{prefix}-{entity_id}-{secrets.token_hex(4).upper()}"


def normalize_intro_video_url(value):
    normalized = normalize_video_embed_url(value)
    host = (urlparse(normalized).hostname or "").lower()
    if host not in {"www.youtube-nocookie.com", "player.vimeo.com"}:
        raise ValueError("Use a direct YouTube or Vimeo intro video link.")
    return normalized


class Enrollment(db.Model):
    __tablename__ = "enrollments"
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), primary_key=True)
    enrolled_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


class School(db.Model):
    __tablename__ = "schools"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    code = db.Column(db.String(32), unique=True, nullable=False, index=True)
    curriculum_focus = db.Column(db.String(80), nullable=False)
    country = db.Column(db.String(80), nullable=False, default="Kenya")
    subscription_tier = db.Column(db.String(40), nullable=False, default="Starter School")
    subscription_period = db.Column(db.String(20), nullable=False, default="termly")
    student_limit = db.Column(db.Integer, nullable=False, default=250)
    max_seats = db.Column(db.Integer, nullable=False, default=250)
    subscription_expires_at = db.Column(db.DateTime)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    created_by_id = db.Column(
        db.Integer, db.ForeignKey("users.id", use_alter=True, name="fk_school_created_by")
    )
    members = db.relationship(
        "User", foreign_keys="User.school_id", back_populates="school"
    )
    created_by = db.relationship("User", foreign_keys=[created_by_id])


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="student")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    curriculum = db.Column(db.String(40))
    grade_level = db.Column(db.String(80))
    exam_centre_access = db.Column(db.Boolean, nullable=False, default=False)
    timezone = db.Column(db.String(64), nullable=False, default="Africa/Nairobi")
    study_streak_days = db.Column(db.Integer, nullable=False, default=0)
    student_link_code = db.Column(db.String(64), unique=True, index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), index=True)
    class_stream = db.Column(db.String(100))
    subject_specialization = db.Column(db.String(160))
    parent = db.relationship("User", remote_side=[id], backref="children")
    school = db.relationship("School", foreign_keys=[school_id], back_populates="members")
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


def sync_configured_admin():
    email = str(current_app.config.get("ADMIN_EMAIL") or "").strip().lower()
    password = current_app.config.get("ADMIN_PASSWORD") or ""
    if not email and not password:
        return
    if not email or not password:
        raise RuntimeError("Set both ADMIN_EMAIL and ADMIN_PASSWORD to bootstrap the admin.")

    administrator = User.query.filter_by(email=email).first()
    if administrator is None:
        display_name = email.split("@", 1)[0].replace(".", " ").replace("_", " ").title()
        administrator = User(
            full_name=display_name[:120],
            email=email,
            role="admin",
        )
        db.session.add(administrator)
    administrator.role = "admin"
    administrator.set_password(password)
    db.session.commit()


class Course(db.Model):
    __tablename__ = "courses"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    slug = db.Column(db.String(160), unique=True, index=True)
    curriculum = db.Column(db.String(40), nullable=False)
    level = db.Column(db.String(80), nullable=False)
    subject = db.Column(db.String(80), nullable=False)
    summary = db.Column(db.Text, nullable=False, default="")
    exam_mode = db.Column(db.Boolean, nullable=False, default=False)
    is_archived = db.Column(db.Boolean, nullable=False, default=False)
    price_usd = db.Column(db.Numeric(8, 2), nullable=False, default=0)
    price_kes = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    is_published = db.Column(db.Boolean, nullable=False, default=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), index=True)
    academic_band = db.Column(db.String(100))
    creator = db.relationship("User", foreign_keys=[created_by_id])
    school = db.relationship("School")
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
    video_url = db.Column(db.String(1000))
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
    billing_period = db.Column(db.String(20), nullable=False, default="monthly")
    renews_at = db.Column(db.DateTime)


class Tutor(db.Model):
    __tablename__ = "tutors"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True)
    full_name = db.Column(db.String(120), nullable=False)
    bio = db.Column(db.Text, nullable=False, default="")
    tsc_credentials = db.Column(db.String(255), nullable=False, default="")
    cambridge_credentials = db.Column(db.String(255), nullable=False, default="")
    cv_object_key = db.Column(db.String(500))
    certificate_object_key = db.Column(db.String(500))
    commitment_fee_status = db.Column(
        db.String(20), nullable=False, default="unpaid"
    )
    commitment_fee_reference = db.Column(db.String(120))
    commitment_fee_amount = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    tsc_number = db.Column(db.String(80))
    intro_video_url = db.Column(db.String(500))
    cv_screened = db.Column(db.Boolean, nullable=False, default=False)
    tsc_academic_verified = db.Column(db.Boolean, nullable=False, default=False)
    fee_verified = db.Column(db.Boolean, nullable=False, default=False)
    verification_notes = db.Column(db.Text)
    verified = db.Column(db.Boolean, nullable=False, default=False)
    verification_status = db.Column(
        db.String(20), nullable=False, default="pending"
    )
    curriculum = db.Column(db.String(80), nullable=False)
    subjects = db.Column(db.JSON, nullable=False, default=list)
    hourly_rate_usd = db.Column(db.Numeric(8, 2), nullable=False)
    hourly_rate_kes = db.Column(db.Numeric(10, 2), nullable=False)
    group_rate_usd = db.Column(db.Numeric(8, 2), nullable=False, default=0)
    group_rate_kes = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    timezone = db.Column(db.String(64), nullable=False, default="Africa/Nairobi")
    rating = db.Column(db.Float, nullable=False, default=4.8)
    review_count = db.Column(db.Integer, nullable=False, default=0)
    availability_summary = db.Column(db.String(255), nullable=False, default="")
    payout_method = db.Column(db.String(20), nullable=False, default="M-Pesa")
    payout_account = db.Column(db.String(160))
    meeting_platform = db.Column(db.String(30), nullable=False, default="Jitsi")
    meeting_link = db.Column(db.String(500))
    is_available = db.Column(db.Boolean, nullable=False, default=True)
    user = db.relationship("User")
    bookings = db.relationship("TuitionBooking", back_populates="tutor")
    group_sessions = db.relationship("TutorGroupSession", back_populates="tutor")
    reviews = db.relationship(
        "TutorReview",
        back_populates="tutor",
        cascade="all, delete-orphan",
        order_by="TutorReview.created_at.desc()",
    )
    __table_args__ = (
        db.CheckConstraint(
            "commitment_fee_status IN ('unpaid', 'pending', 'paid')",
            name="ck_tutors_commitment_fee_status",
        ),
    )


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
    tutor = db.relationship("Tutor", back_populates="bookings")
    student = db.relationship("User")
    review = db.relationship(
        "TutorReview", back_populates="booking", uselist=False
    )
    __table_args__ = (
        UniqueConstraint("tutor_id", "scheduled_utc", name="uq_tutor_booking_time"),
    )


class TutorReview(db.Model):
    __tablename__ = "tutor_reviews"
    id = db.Column(db.Integer, primary_key=True)
    tutor_id = db.Column(db.Integer, db.ForeignKey("tutors.id"), nullable=False)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    booking_id = db.Column(
        db.Integer, db.ForeignKey("tuition_bookings.id"), nullable=False, unique=True
    )
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    tutor = db.relationship("Tutor", back_populates="reviews")
    reviewer = db.relationship("User")
    booking = db.relationship("TuitionBooking", back_populates="review")
    __table_args__ = (
        db.CheckConstraint(
            "rating >= 1 AND rating <= 5",
            name="ck_tutor_reviews_rating",
        ),
    )


class TutorGroupSession(db.Model):
    __tablename__ = "tutor_group_sessions"
    id = db.Column(db.Integer, primary_key=True)
    tutor_id = db.Column(db.Integer, db.ForeignKey("tutors.id"), nullable=False, index=True)
    subject = db.Column(db.String(80), nullable=False)
    scheduled_utc = db.Column(db.DateTime, nullable=False, index=True)
    tutor_timezone = db.Column(db.String(64), nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False, default=60)
    capacity = db.Column(db.Integer, nullable=False, default=8)
    meeting_link = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="open")
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    tutor = db.relationship("Tutor", back_populates="group_sessions")
    bookings = db.relationship(
        "GroupTuitionBooking", back_populates="group_session", cascade="all, delete-orphan"
    )
    __table_args__ = (
        UniqueConstraint("tutor_id", "scheduled_utc", name="uq_tutor_group_session_time"),
    )


class GroupTuitionBooking(db.Model):
    __tablename__ = "group_tuition_bookings"
    id = db.Column(db.Integer, primary_key=True)
    group_session_id = db.Column(
        db.Integer, db.ForeignKey("tutor_group_sessions.id"), nullable=False, index=True
    )
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    student_timezone = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="confirmed")
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    group_session = db.relationship("TutorGroupSession", back_populates="bookings")
    student = db.relationship("User")
    __table_args__ = (
        UniqueConstraint("group_session_id", "student_id", name="uq_group_session_student"),
    )


class ResourceItem(db.Model):
    __tablename__ = "resource_items"
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), index=True)
    lesson_id = db.Column(db.Integer, db.ForeignKey("lessons.id"), index=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    curriculum = db.Column(db.String(40), nullable=False, index=True)
    level = db.Column(db.String(100), nullable=False, index=True)
    subject = db.Column(db.String(100), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    resource_type = db.Column(db.String(30), nullable=False, index=True)
    description = db.Column(db.String(500), nullable=False, default="")
    content_html = db.Column(db.Text, nullable=False, default="")
    video_url = db.Column(db.String(1000))
    practice_json = db.Column(db.JSON)
    pdf_data = db.Column(db.LargeBinary)
    pdf_filename = db.Column(db.String(255))
    file_path = db.Column(db.String(500))
    access_mode = db.Column(db.String(20), nullable=False, default="free")
    price_kes = db.Column(db.Integer, nullable=False, default=0)
    price_usd = db.Column(db.Numeric(8, 2), nullable=False, default=0)
    tutor_share_pct = db.Column(db.Integer, nullable=False, default=70)
    preview_r2_key = db.Column(db.String(500))
    watermark_enabled = db.Column(db.Boolean, nullable=False, default=True)
    max_downloads_per_purchase = db.Column(db.Integer, nullable=False, default=5)
    page_count = db.Column(db.Integer, nullable=False, default=0)
    grade_level = db.Column(db.String(100))
    sales_count = db.Column(db.Integer, nullable=False, default=0)
    is_published = db.Column(db.Boolean, nullable=False, default=False)
    is_free = db.Column(db.Boolean, nullable=False, default=True)
    view_count = db.Column(db.Integer, nullable=False, default=0)
    completion_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    course = db.relationship("Course")
    lesson = db.relationship("Lesson")
    author = db.relationship("User")
    usages = db.relationship("ResourceUsage", back_populates="resource", cascade="all, delete-orphan")
    purchases = db.relationship(
        "ResourcePurchase",
        back_populates="resource",
        cascade="all, delete-orphan",
    )
    __table_args__ = (
        UniqueConstraint("course_id", "lesson_id", "resource_type", "title", name="uq_seed_resource_item"),
    )


class ResourcePurchase(db.Model):
    __tablename__ = "resource_purchases"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    resource_id = db.Column(
        db.Integer, db.ForeignKey("resource_items.id"), nullable=False
    )
    billing_record_id = db.Column(
        db.Integer, db.ForeignKey("payment_submissions.id"), nullable=False
    )
    amount_paid = db.Column(db.Numeric(10, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    tutor_share_amount = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    platform_fee_amount = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    download_count = db.Column(db.Integer, nullable=False, default=0)
    max_downloads = db.Column(db.Integer, nullable=False, default=5)
    last_downloaded_at = db.Column(db.DateTime)
    purchased_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    user = db.relationship("User")
    resource = db.relationship("ResourceItem", back_populates="purchases")
    billing_record = db.relationship("PaymentSubmission")
    __table_args__ = (
        UniqueConstraint(
            "user_id", "resource_id", name="uq_resource_purchase_user_resource"
        ),
    )


class ResourceSaleLedger(db.Model):
    __tablename__ = "resource_sale_ledgers"
    id = db.Column(db.Integer, primary_key=True)
    resource_id = db.Column(
        db.Integer, db.ForeignKey("resource_items.id"), nullable=False
    )
    tutor_id = db.Column(db.Integer, db.ForeignKey("tutors.id"), nullable=False)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    purchase_id = db.Column(
        db.Integer, db.ForeignKey("resource_purchases.id"), nullable=False, unique=True
    )
    amount_kes = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    amount_usd = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    platform_fee_kes = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    platform_fee_usd = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False, default="accrued")
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    resource = db.relationship("ResourceItem")
    tutor = db.relationship("Tutor")
    buyer = db.relationship("User")
    purchase = db.relationship("ResourcePurchase")


class ResourceUsage(db.Model):
    __tablename__ = "resource_usages"
    id = db.Column(db.Integer, primary_key=True)
    resource_id = db.Column(db.Integer, db.ForeignKey("resource_items.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    completed_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    royalty_usd = db.Column(db.Numeric(8, 2), nullable=False, default=0)
    royalty_kes = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    resource = db.relationship("ResourceItem", back_populates="usages")
    user = db.relationship("User")
    __table_args__ = (
        UniqueConstraint("resource_id", "user_id", name="uq_resource_completion_per_user"),
    )


class TutorPayout(db.Model):
    __tablename__ = "tutor_payouts"
    id = db.Column(db.Integer, primary_key=True)
    tutor_id = db.Column(db.Integer, db.ForeignKey("tutors.id"), nullable=False)
    amount_usd = db.Column(db.Numeric(8, 2), nullable=False)
    amount_kes = db.Column(db.Numeric(10, 2), nullable=False)
    method = db.Column(db.String(20), nullable=False)
    destination = db.Column(db.String(160), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")
    requested_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    processed_at = db.Column(db.DateTime)
    tutor = db.relationship("Tutor")


class SchoolClass(db.Model):
    __tablename__ = "school_classes"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    grade = db.Column(db.String(40), nullable=False)
    curriculum = db.Column(db.String(40), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    school = db.relationship("School")
    teacher = db.relationship("User")
    __table_args__ = (
        UniqueConstraint("school_id", "name", name="uq_school_class_name"),
    )


class ClassMembership(db.Model):
    __tablename__ = "class_memberships"
    id = db.Column(db.Integer, primary_key=True)
    class_id = db.Column(
        db.Integer, db.ForeignKey("school_classes.id"), nullable=False, index=True
    )
    learner_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    joined_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    school_class = db.relationship("SchoolClass", backref="memberships")
    learner = db.relationship("User", backref="class_memberships")
    __table_args__ = (
        UniqueConstraint("class_id", "learner_id", name="uq_class_membership"),
    )


class SchoolAssignment(db.Model):
    __tablename__ = "school_assignments"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("school_classes.id"), nullable=False, index=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"))
    resource_id = db.Column(
        db.Integer, db.ForeignKey("resource_items.id", ondelete="SET NULL"), index=True
    )
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    title = db.Column(db.String(180), nullable=False)
    instructions = db.Column(db.Text, nullable=False, default="")
    questions_json = db.Column(db.JSON, nullable=False, default=list)
    due_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    school = db.relationship("School")
    school_class = db.relationship("SchoolClass")
    course = db.relationship("Course")
    resource = db.relationship("ResourceItem")
    created_by = db.relationship("User")


class AssignmentSubmission(db.Model):
    __tablename__ = "assignment_submissions"
    id = db.Column(db.Integer, primary_key=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey("school_assignments.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    score_percent = db.Column(db.Float)
    submitted_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    assignment = db.relationship("SchoolAssignment")
    student = db.relationship("User")
    __table_args__ = (
        UniqueConstraint("assignment_id", "student_id", name="uq_school_assignment_submission"),
    )


class SchoolPayment(db.Model):
    __tablename__ = "school_payments"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    subscription_tier = db.Column(db.String(40), nullable=False)
    billing_period = db.Column(db.String(20), nullable=False, default="termly")
    amount_usd = db.Column(db.Numeric(8, 2), nullable=False)
    amount_kes = db.Column(db.Numeric(10, 2), nullable=False)
    method = db.Column(db.String(20), nullable=False)
    transaction_code = db.Column(db.String(30), unique=True)
    provider = db.Column(db.String(40), nullable=False, default="manual")
    api_ref = db.Column(db.String(80), unique=True, index=True)
    invoice_id = db.Column(db.String(160), unique=True, index=True)
    checkout_request_id = db.Column(db.String(160), unique=True, index=True)
    mpesa_receipt = db.Column(db.String(80))
    phone_number = db.Column(db.String(15))
    raw_payload = db.Column(db.Text)
    paid_at = db.Column(db.DateTime)
    failed_reason = db.Column(db.Text)
    billing_period = db.Column(db.String(20), nullable=False, default="termly")
    checkout_url = db.Column(db.String(1000))
    status = db.Column(db.String(20), nullable=False, default="pending")
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    reviewed_at = db.Column(db.DateTime)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    admin_notes = db.Column(db.Text, nullable=False, default="")
    school = db.relationship("School")
    reviewer = db.relationship("User")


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
    provider = db.Column(db.String(40), nullable=False, default="manual")
    api_ref = db.Column(db.String(80), unique=True, index=True)
    invoice_id = db.Column(db.String(160), unique=True, index=True)
    checkout_request_id = db.Column(db.String(160), unique=True, index=True)
    mpesa_receipt = db.Column(db.String(80))
    phone_number = db.Column(db.String(15))
    raw_payload = db.Column(db.Text)
    paid_at = db.Column(db.DateTime)
    failed_reason = db.Column(db.Text)
    billing_period = db.Column(db.String(20), nullable=False, default="monthly")
    checkout_url = db.Column(db.String(1000))
    status = db.Column(db.String(20), nullable=False, default="pending")
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    reviewed_at = db.Column(db.DateTime)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    admin_notes = db.Column(db.Text, nullable=False, default="")
    student = db.relationship("User", foreign_keys=[student_id])
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def additive_column_definition(definition, dialect_name):
    if dialect_name == "postgresql":
        return re.sub(r"\bDATETIME\b", "TIMESTAMP", definition)
    return definition


def activate_parent_subscription(payment):
    subscription = Subscription.query.filter_by(
        student_id=payment.student_id
    ).first()
    if subscription is None:
        subscription = Subscription(student_id=payment.student_id)
        db.session.add(subscription)
    now = datetime.now(timezone.utc)
    current_expiry = subscription.renews_at
    if current_expiry and current_expiry.tzinfo is None:
        current_expiry = current_expiry.replace(tzinfo=timezone.utc)
    base = current_expiry if current_expiry and current_expiry > now else now
    subscription.status = "active"
    subscription.plan_key = payment.plan_key
    subscription.plan_name = payment.plan_name
    subscription.amount_usd = payment.amount_usd
    subscription.amount_kes = payment.amount_kes
    subscription.billing_period = payment.billing_period
    subscription.renews_at = base + timedelta(
        days=billing_period_days(payment.billing_period)
    )


def activate_school_subscription(payment):
    school = db.session.get(School, payment.school_id)
    if school is None:
        raise RuntimeError("The linked school does not exist.")
    tier = SCHOOL_TIERS[payment.subscription_tier]
    now = datetime.now(timezone.utc)
    current_expiry = school.subscription_expires_at
    if current_expiry and current_expiry.tzinfo is None:
        current_expiry = current_expiry.replace(tzinfo=timezone.utc)
    base = current_expiry if current_expiry and current_expiry > now else now
    school.subscription_tier = payment.subscription_tier
    school.subscription_period = payment.billing_period
    school.student_limit = tier["student_limit"]
    school.max_seats = tier["student_limit"]
    school.is_active = True
    school.subscription_expires_at = base + timedelta(
        days=billing_period_days(payment.billing_period)
    )


def fulfill_resource_purchase(payment):
    match = re.fullmatch(
        r"ER-RES-(\d+)-(\d+)-[A-Z0-9]+",
        payment.api_ref or "",
    )
    if match is None:
        return False
    resource_id, buyer_id = (int(value) for value in match.groups())
    if buyer_id != payment.student_id:
        raise RuntimeError("Resource payment buyer does not match the billing record.")
    resource = db.session.get(ResourceItem, resource_id)
    if resource is None or resource.access_mode != "paid_single":
        raise RuntimeError("The paid resource is no longer available.")
    purchase = ResourcePurchase.query.filter_by(
        user_id=buyer_id,
        resource_id=resource.id,
    ).first()
    if purchase is not None:
        return False

    amount_paid = (
        payment.amount_kes
        if payment.currency == "KES"
        else payment.amount_usd
    )
    amount_paid = Decimal(str(amount_paid))
    author = db.session.get(User, resource.author_id)
    tutor = (
        Tutor.query.filter_by(user_id=author.id, verified=True).first()
        if author and author.role == "tutor"
        else None
    )
    share_pct = (
        Decimal(str(resource.tutor_share_pct))
        if tutor and resource.tutor_share_pct > 0
        else Decimal("0")
    )
    tutor_share = (amount_paid * share_pct / Decimal("100")).quantize(
        Decimal("0.01")
    )
    platform_fee = (amount_paid - tutor_share).quantize(Decimal("0.01"))
    purchase = ResourcePurchase(
        user_id=buyer_id,
        resource_id=resource.id,
        billing_record_id=payment.id,
        amount_paid=amount_paid,
        currency=payment.currency,
        tutor_share_amount=tutor_share,
        platform_fee_amount=platform_fee,
        max_downloads=resource.max_downloads_per_purchase,
    )
    db.session.add(purchase)
    db.session.flush()
    resource.sales_count += 1
    if tutor:
        db.session.add(ResourceSaleLedger(
            resource_id=resource.id,
            tutor_id=tutor.id,
            buyer_id=buyer_id,
            purchase_id=purchase.id,
            amount_kes=tutor_share if payment.currency == "KES" else Decimal("0"),
            amount_usd=tutor_share if payment.currency == "USD" else Decimal("0"),
            platform_fee_kes=(
                platform_fee if payment.currency == "KES" else Decimal("0")
            ),
            platform_fee_usd=(
                platform_fee if payment.currency == "USD" else Decimal("0")
            ),
        ))
    return True


def intasend_api_configured():
    return bool(
        current_app.config.get("INTASEND_PUBLISHABLE_KEY")
        and current_app.config.get("INTASEND_SECRET_KEY")
    )


def intasend_headers():
    return {
        "Authorization": (
            f"Bearer {current_app.config['INTASEND_SECRET_KEY']}"
        ),
        "X-IntaSend-Public-Key": (
            current_app.config["INTASEND_PUBLISHABLE_KEY"]
        ),
        "Content-Type": "application/json",
    }


def initiate_intasend_mpesa(api_ref, phone_number, amount, narrative):
    response = requests.post(
        "https://api.intasend.com/api/v1/payment/mpesa-stk-push/",
        headers=intasend_headers(),
        json={
            "api_ref": api_ref,
            "phone_number": phone_number,
            "amount": str(amount),
            "currency": "KES",
            "narrative": narrative,
            "test_mode": current_app.config["INTASEND_TEST_MODE"],
        },
        timeout=15,
    )
    response.raise_for_status()
    data = response.json()
    invoice_id = data.get("invoice_id") or data.get("id")
    if not invoice_id:
        raise ValueError("IntaSend did not return an invoice_id.")
    return {
        "invoice_id": str(invoice_id),
        "checkout_request_id": str(
            data.get("checkout_request_id")
            or data.get("checkout_request")
            or ""
        ) or None,
        "checkout_url": data.get("checkout_url"),
    }


def initiate_intasend_card(
    api_ref, amount, narrative, redirect_url, currency="KES"
):
    response = requests.post(
        "https://api.intasend.com/api/v1/payment/initiate/",
        headers=intasend_headers(),
        json={
            "api_ref": api_ref,
            "amount": str(amount),
            "currency": currency,
            "narrative": narrative,
            "redirect_url": redirect_url,
            "test_mode": current_app.config["INTASEND_TEST_MODE"],
        },
        timeout=15,
    )
    response.raise_for_status()
    data = response.json()
    invoice_id = data.get("invoice_id") or data.get("id")
    checkout_url = data.get("checkout_url") or data.get("url")
    if not invoice_id or not checkout_url:
        raise ValueError("IntaSend did not return a checkout URL.")
    return {
        "invoice_id": str(invoice_id),
        "checkout_request_id": str(
            data.get("checkout_request_id") or ""
        ) or None,
        "checkout_url": checkout_url,
    }


def save_material_file(uploaded):
    original_name = secure_filename(uploaded.filename or "")
    extension = os.path.splitext(original_name)[1].lower()
    allowed_signatures = {
        ".pdf": lambda data: data.startswith(b"%PDF-"),
        ".doc": lambda data: data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
        ".docx": lambda data: data.startswith(b"PK\x03\x04"),
    }
    if not original_name or extension not in allowed_signatures:
        raise ValueError("Choose a PDF, DOC or DOCX file.")
    data = uploaded.read(current_app.config["MATERIAL_UPLOAD_MAX_BYTES"] + 1)
    if len(data) > current_app.config["MATERIAL_UPLOAD_MAX_BYTES"]:
        raise ValueError("The uploaded file must be no larger than 8 MB.")
    if not data or not allowed_signatures[extension](data):
        raise ValueError("The uploaded file does not match its file type.")

    stored_name = f"{secrets.token_hex(16)}_{original_name[:180]}"
    mimetype = mimetypes.guess_type(original_name)[0] or "application/octet-stream"
    content_disposition = f'attachment; filename="{original_name}"'
    if current_app.config["R2_ENABLED"]:
        object_key = f"materials/{stored_name}"
        current_app.config["R2_CLIENT"].put_object(
            Bucket=current_app.config["R2_BUCKET_NAME"],
            Key=object_key,
            Body=BytesIO(data),
            ContentType=mimetype,
            ContentDisposition=content_disposition,
        )
        return object_key, original_name[:255]

    upload_folder = current_app.config["MATERIAL_UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)
    absolute_path = os.path.join(upload_folder, stored_name)
    with open(absolute_path, "xb") as destination:
        destination.write(data)
    relative_path = os.path.relpath(
        absolute_path, current_app.static_folder
    ).replace(os.sep, "/")
    return relative_path, original_name[:255]


def save_resource_file(uploaded):
    original_name = secure_filename(uploaded.filename or "")
    extension = os.path.splitext(original_name)[1].lower()
    allowed_signatures = {
        ".pdf": lambda data: data.startswith(b"%PDF-"),
        ".doc": lambda data: data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
        ".docx": lambda data: data.startswith(b"PK\x03\x04"),
        ".zip": lambda data: data.startswith(b"PK\x03\x04"),
    }
    if not original_name or extension not in allowed_signatures:
        raise ValueError("Choose a PDF, DOC, DOCX or ZIP resource.")
    data = uploaded.read(current_app.config["MATERIAL_UPLOAD_MAX_BYTES"] + 1)
    if len(data) > current_app.config["MATERIAL_UPLOAD_MAX_BYTES"]:
        raise ValueError("The resource must be no larger than 8 MB.")
    if not data or not allowed_signatures[extension](data):
        raise ValueError("The uploaded resource does not match its file type.")

    stored_name = f"{secrets.token_hex(16)}_{original_name[:180]}"
    mimetype = mimetypes.guess_type(original_name)[0] or "application/octet-stream"
    if current_app.config["R2_ENABLED"]:
        object_key = f"materials/{stored_name}"
        current_app.config["R2_CLIENT"].put_object(
            Bucket=current_app.config["R2_BUCKET_NAME"],
            Key=object_key,
            Body=BytesIO(data),
            ContentType=mimetype,
            ContentDisposition=f'attachment; filename="{original_name}"',
        )
        return object_key, original_name[:255]

    upload_folder = current_app.config["MATERIAL_UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)
    absolute_path = os.path.join(upload_folder, stored_name)
    with open(absolute_path, "xb") as destination:
        destination.write(data)
    relative_path = os.path.relpath(
        absolute_path, current_app.static_folder
    ).replace(os.sep, "/")
    return relative_path, original_name[:255]


def fetch_resource_bytes(file_path):
    if current_app.config["R2_ENABLED"]:
        response = current_app.config["R2_CLIENT"].get_object(
            Bucket=current_app.config["R2_BUCKET_NAME"],
            Key=material_r2_key(file_path),
        )
        return response["Body"].read()
    upload_root = os.path.realpath(
        current_app.config["MATERIAL_UPLOAD_FOLDER"]
    )
    absolute_path = os.path.realpath(
        os.path.join(current_app.static_folder, file_path)
    )
    if os.path.commonpath((upload_root, absolute_path)) != upload_root:
        raise ValueError("Refusing to read a material file outside the upload directory.")
    with open(absolute_path, "rb") as source:
        return source.read()


def delete_material_file(file_path):
    if not file_path:
        return
    if current_app.config["R2_ENABLED"]:
        try:
            current_app.config["R2_CLIENT"].delete_object(
                Bucket=current_app.config["R2_BUCKET_NAME"],
                Key=material_r2_key(file_path),
            )
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code")
            if error_code not in {"NoSuchKey", "NoSuchObject", "404", "NotFound"}:
                raise
        return

    upload_root = os.path.realpath(current_app.config["MATERIAL_UPLOAD_FOLDER"])
    absolute_path = os.path.realpath(
        os.path.join(current_app.static_folder, file_path)
    )
    if os.path.commonpath((upload_root, absolute_path)) != upload_root:
        raise ValueError("Refusing to remove a material file outside the upload directory.")
    if os.path.isfile(absolute_path):
        os.remove(absolute_path)


def serve_material_file(file_path, filename, mimetype):
    if current_app.config["R2_ENABLED"]:
        safe_filename = secure_filename(filename) or "learning-material"
        presigned_url = current_app.config["R2_CLIENT"].generate_presigned_url(
            "get_object",
            Params={
                "Bucket": current_app.config["R2_BUCKET_NAME"],
                "Key": material_r2_key(file_path),
                "ResponseContentDisposition": (
                    f'attachment; filename="{safe_filename}"'
                ),
            },
            ExpiresIn=300,
        )
        return redirect(presigned_url)
    response = send_from_directory(
        current_app.static_folder,
        file_path,
        mimetype=mimetype,
        as_attachment=True,
        download_name=filename,
    )
    response.direct_passthrough = False
    response.get_data()
    response.close()
    return response


def save_tutor_document(uploaded):
    original_name = secure_filename(uploaded.filename or "")
    extension = os.path.splitext(original_name)[1].lower()
    allowed_signatures = {
        ".pdf": lambda data: data.startswith(b"%PDF-"),
        ".doc": lambda data: data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
        ".docx": lambda data: data.startswith(b"PK\x03\x04"),
    }
    if not original_name or extension not in allowed_signatures:
        raise ValueError("Choose a PDF, DOC or DOCX document.")
    data = uploaded.read(current_app.config["MATERIAL_UPLOAD_MAX_BYTES"] + 1)
    if len(data) > current_app.config["MATERIAL_UPLOAD_MAX_BYTES"]:
        raise ValueError("The document must be no larger than 8 MB.")
    if not data or not allowed_signatures[extension](data):
        raise ValueError("The uploaded document does not match its file type.")

    stored_name = f"{secrets.token_hex(16)}_{original_name[:180]}"
    mimetype = mimetypes.guess_type(original_name)[0] or "application/octet-stream"
    if current_app.config["R2_ENABLED"]:
        object_key = f"tutor-docs/{stored_name}"
        current_app.config["R2_CLIENT"].put_object(
            Bucket=current_app.config["R2_BUCKET_NAME"],
            Key=object_key,
            Body=BytesIO(data),
            ContentType=mimetype,
            ContentDisposition=f'attachment; filename="{original_name}"',
        )
        return object_key

    upload_folder = current_app.config["TUTOR_DOCUMENT_UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)
    absolute_path = os.path.join(upload_folder, stored_name)
    with open(absolute_path, "xb") as destination:
        destination.write(data)
    return os.path.relpath(
        absolute_path, current_app.static_folder
    ).replace(os.sep, "/")


def delete_tutor_document(file_path):
    if not file_path:
        return
    if current_app.config["R2_ENABLED"]:
        try:
            current_app.config["R2_CLIENT"].delete_object(
                Bucket=current_app.config["R2_BUCKET_NAME"],
                Key=tutor_document_r2_key(file_path),
            )
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code")
            if error_code not in {"NoSuchKey", "NoSuchObject", "404", "NotFound"}:
                raise
        return

    upload_root = os.path.realpath(
        current_app.config["TUTOR_DOCUMENT_UPLOAD_FOLDER"]
    )
    absolute_path = os.path.realpath(
        os.path.join(current_app.static_folder, file_path)
    )
    if os.path.commonpath((upload_root, absolute_path)) != upload_root:
        raise ValueError("Refusing to remove a tutor document outside the upload directory.")
    if os.path.isfile(absolute_path):
        os.remove(absolute_path)


def serve_tutor_document(file_path, filename):
    if current_app.config["R2_ENABLED"]:
        safe_filename = secure_filename(filename) or "tutor-document"
        presigned_url = current_app.config["R2_CLIENT"].generate_presigned_url(
            "get_object",
            Params={
                "Bucket": current_app.config["R2_BUCKET_NAME"],
                "Key": tutor_document_r2_key(file_path),
                "ResponseContentDisposition": (
                    f'attachment; filename="{safe_filename}"'
                ),
            },
            ExpiresIn=300,
        )
        return redirect(presigned_url)
    return send_from_directory(
        current_app.static_folder,
        file_path,
        mimetype=mimetypes.guess_type(filename)[0] or "application/octet-stream",
        as_attachment=True,
        download_name=filename,
    )


def material_r2_key(file_path):
    normalized_path = file_path.replace("\\", "/").lstrip("/")
    for prefix in (
        "static/uploads/materials/",
        "uploads/materials/",
    ):
        if normalized_path.startswith(prefix):
            return f"materials/{normalized_path[len(prefix):]}"
    return normalized_path


def tutor_document_r2_key(file_path):
    normalized_path = file_path.replace("\\", "/").lstrip("/")
    for prefix in (
        "static/uploads/tutor-docs/",
        "uploads/tutor-docs/",
    ):
        if normalized_path.startswith(prefix):
            return f"tutor-docs/{normalized_path[len(prefix):]}"
    return normalized_path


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
        INTASEND_PUBLISHABLE_KEY=os.environ.get(
            "INTASEND_PUBLISHABLE_KEY", ""
        ),
        INTASEND_SECRET_KEY=os.environ.get("INTASEND_SECRET_KEY", ""),
        INTASEND_WEBHOOK_CHALLENGE=os.environ.get(
            "INTASEND_WEBHOOK_CHALLENGE", ""
        ),
        INTASEND_TEST_MODE=os.environ.get(
            "INTASEND_TEST_MODE", "false"
        ).lower() in {"1", "true", "yes"},
        PAYPAL_ME_URL=os.environ.get("PAYPAL_ME_URL", ""),
        CONTENT_ROYALTY_USD=Decimal(os.environ.get("CONTENT_ROYALTY_USD", "0.05")),
        CONTENT_ROYALTY_KES=Decimal(os.environ.get("CONTENT_ROYALTY_KES", "6")),
        RESOURCE_TUTOR_SHARE_PCT=int(
            os.environ.get("RESOURCE_TUTOR_SHARE_PCT", "70")
        ),
        R2_ACCOUNT_ID=os.environ.get("R2_ACCOUNT_ID", "").strip(),
        R2_ACCESS_KEY_ID=os.environ.get("R2_ACCESS_KEY_ID", "").strip(),
        R2_SECRET_ACCESS_KEY=os.environ.get("R2_SECRET_ACCESS_KEY", "").strip(),
        R2_BUCKET_NAME=os.environ.get("R2_BUCKET_NAME", "").strip(),
        R2_CLIENT=None,
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        MATERIAL_UPLOAD_MAX_BYTES=8 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "false").lower() in {"1", "true", "yes"},
    )
    if test_config:
        app.config.update(test_config)
    app.config["CSRF_ENABLED"] = not app.config.get("TESTING", False)
    app.config["R2_ENABLED"] = all(
        app.config.get(key)
        for key in (
            "R2_ACCOUNT_ID",
            "R2_ACCESS_KEY_ID",
            "R2_SECRET_ACCESS_KEY",
            "R2_BUCKET_NAME",
        )
    )
    if app.config["R2_ENABLED"] and app.config["R2_CLIENT"] is None:
        app.config["R2_CLIENT"] = boto3.client(
            "s3",
            endpoint_url=(
                f"https://{app.config['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com"
            ),
            aws_access_key_id=app.config["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=app.config["R2_SECRET_ACCESS_KEY"],
            region_name="auto",
        )
    app.config.setdefault(
        "MATERIAL_UPLOAD_FOLDER",
        os.path.join(app.static_folder, "uploads", "materials"),
    )
    app.config.setdefault(
        "TUTOR_DOCUMENT_UPLOAD_FOLDER",
        os.path.join(app.static_folder, "uploads", "tutor-docs"),
    )
    if any(
        not Decimal(str(app.config[key])).is_finite()
        or Decimal(str(app.config[key])) < 0
        for key in ("CONTENT_ROYALTY_USD", "CONTENT_ROYALTY_KES")
    ):
        raise RuntimeError("Content royalty rates must be finite, non-negative amounts.")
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
        if request.path.startswith(
            ("/static/uploads/materials/", "/static/uploads/tutor-docs/")
        ):
            abort(404)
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
        courses_query = Course.query.filter_by(is_published=True)
        if curriculum in ("Cambridge International", "Kenya CBC"):
            courses_query = courses_query.filter_by(curriculum=curriculum)
        courses_query = courses_query.order_by(Course.id)
        if limit is not None:
            courses_query = courses_query.limit(limit)
        courses = courses_query.all()
        if request.endpoint == "index":
            return render_template("index.html")
        return render_template(
            "course_catalog.html",
            courses=courses,
            curriculum=curriculum,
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
            "csrf_token": generate_csrf_token,
        }

    @app.context_processor
    def admin_navigation_context():
        if (
            not current_user.is_authenticated
            or current_user.role not in {"admin", "system_admin"}
        ):
            return {}
        return {
            "admin_counts": {
                "pending_payments": PaymentSubmission.query.filter_by(
                    status="pending"
                ).count(),
                "unverified_tutors": Tutor.query.filter(
                    Tutor.verification_status != "verified"
                ).count(),
                "pending_school_approvals": SchoolPayment.query.filter(
                    SchoolPayment.status.in_(["pending", "awaiting_checkout"])
                ).count(),
                "pending_payouts": TutorPayout.query.filter_by(
                    status="pending"
                ).count(),
                "pending_resources": ResourceItem.query.join(
                    User, ResourceItem.author_id == User.id
                ).filter(
                    ResourceItem.is_published.is_(False),
                    User.role == "tutor",
                ).count(),
            }
        }

    def roles_required(*roles):
        def decorator(view):
            @wraps(view)
            @login_required
            def wrapped(*args, **kwargs):
                if (
                    current_user.role not in roles
                    and not (
                        current_user.role == "system_admin"
                        and "admin" in roles
                    )
                ):
                    abort(403)
                return view(*args, **kwargs)
            return wrapped
        return decorator

    def generate_csrf_token():
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    def csrf_protected(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if (
                request.method == "POST"
                and
                app.config["CSRF_ENABLED"]
                and request.form.get("_csrf_token")
                != session.get("_csrf_token")
            ):
                abort(400, description="Invalid or missing CSRF token.")
            return view(*args, **kwargs)
        return wrapped

    def can_manage_course(course):
        return current_user.role in {"admin", "system_admin"} or (
            current_user.role == "tutor" and course.created_by_id == current_user.id
        )

    def has_full_library_access(user):
        if not user.is_authenticated:
            return False
        if user.school and user.school.is_active and user.school.subscription_tier in {
            "Campus Pro", "Enterprise",
        }:
            return True
        subscription = Subscription.query.filter_by(
            student_id=user.id, status="active"
        ).order_by(Subscription.id.desc()).first()
        return bool(
            subscription
            and subscription.plan_key in {"standard", "diaspora"}
            and (not subscription.renews_at or subscription.renews_at > datetime.now(timezone.utc))
        )

    def resource_visible_to_user(resource):
        access_mode = resource.access_mode
        if access_mode == "free" and not resource.is_free:
            access_mode = "subscription"
        if access_mode == "free":
            return True
        if not current_user.is_authenticated:
            return False
        if (
            current_user.role in {"admin", "system_admin"}
            or resource.author_id == current_user.id
        ):
            return True
        if access_mode == "subscription":
            return has_full_library_access(current_user)
        if access_mode == "paid_single":
            return resource_purchase_for_user(resource) is not None
        return False

    def resource_purchase_for_user(resource):
        if not current_user.is_authenticated:
            return None
        user_ids = [current_user.id]
        if current_user.role == "parent":
            user_ids.extend(child.id for child in current_user.children)
        return ResourcePurchase.query.filter(
            ResourcePurchase.resource_id == resource.id,
            ResourcePurchase.user_id.in_(user_ids),
        ).first()

    @app.get("/resources")
    def resource_library():
        curriculum = request.args.get("curriculum", "")
        level = request.args.get("level", "")
        subject = request.args.get("subject", "")
        resource_type = request.args.get("type", "")
        search = request.args.get("search", "").strip()
        access_mode = request.args.get("access", "")
        if curriculum and curriculum not in CURRICULUM_TAXONOMY:
            abort(400)
        if resource_type and resource_type not in RESOURCE_TYPES:
            abort(400)
        if level and curriculum and level not in CURRICULUM_TAXONOMY[curriculum]:
            abort(400)
        if subject and curriculum:
            valid_subjects = {
                item for subjects in CURRICULUM_TAXONOMY[curriculum].values()
                for item in subjects
            }
            if subject not in valid_subjects:
                abort(400)
        query = ResourceItem.query.filter_by(is_published=True)
        if search:
            query = query.filter(or_(
                ResourceItem.title.ilike(f"%{search}%"),
                ResourceItem.description.ilike(f"%{search}%"),
            ))
        if curriculum:
            query = query.filter_by(curriculum=curriculum)
        if level:
            query = query.filter_by(level=level)
        if subject:
            query = query.filter_by(subject=subject)
        if resource_type:
            query = query.filter_by(resource_type=resource_type)
        if access_mode == "free":
            query = query.filter(
                or_(
                    ResourceItem.access_mode == "free",
                    ResourceItem.is_free.is_(True),
                )
            )
        elif access_mode == "subscription":
            query = query.filter(
                or_(
                    ResourceItem.access_mode == "subscription",
                    and_(
                        ResourceItem.access_mode == "free",
                        ResourceItem.is_free.is_(False),
                    ),
                )
            )
        elif access_mode == "paid":
            query = query.filter_by(access_mode="paid_single")
        pagination = query.order_by(
            ResourceItem.is_free.desc(), ResourceItem.curriculum,
            ResourceItem.level, ResourceItem.subject, ResourceItem.title,
        ).paginate(page=max(1, request.args.get("page", 1, type=int)), per_page=48, error_out=False)
        levels = list(CURRICULUM_TAXONOMY.get(curriculum, {}).keys())
        subjects = sorted({
            item for values in CURRICULUM_TAXONOMY.get(curriculum, {}).values()
            for item in values
        })
        return render_template(
            "resource_library.html",
            resources=pagination.items,
            pagination=pagination,
            curriculum=curriculum,
            level=level,
            subject=subject,
            resource_type=resource_type,
            search=search,
            access_mode=access_mode,
            levels=levels,
            subjects=subjects,
            resource_types=RESOURCE_TYPES,
            taxonomy=CURRICULUM_TAXONOMY,
            tutor_lessons=visible_tutor_lessons(),
        )

    @app.get("/resources/<int:resource_id>")
    def resource_detail(resource_id):
        resource = db.session.get(ResourceItem, resource_id)
        if resource is None or not resource.is_published:
            abort(404)
        unlocked = resource_visible_to_user(resource)
        purchase = resource_purchase_for_user(resource)
        if unlocked:
            resource.view_count += 1
            db.session.commit()
        return render_template(
            "resource_detail.html",
            resource=resource,
            unlocked=unlocked,
            purchase=purchase,
            practice_result=session.pop(f"resource_practice_{resource.id}", None),
            video_embed_url=(
                resource.video_url
                if resource.video_url and (
                    resource.video_url.startswith(
                        ("https://www.youtube-nocookie.com/embed/", "https://player.vimeo.com/video/")
                    )
                    or resource.video_url.lower().endswith(".mp4")
                )
                else None
            ),
        )

    @app.post("/resources/<int:resource_id>/practice")
    def practice_resource(resource_id):
        resource = db.session.get(ResourceItem, resource_id)
        if (
            resource is None or not resource.is_published
            or resource.resource_type != "topical_test"
            or not resource_visible_to_user(resource)
            or not resource.practice_json
        ):
            abort(404)
        answer = request.form.get("answer", "")
        question = resource.practice_json
        session[f"resource_practice_{resource.id}"] = {
            "correct": answer == question["correct"],
            "answer": answer,
            "explanation": question.get("explanation", ""),
        }
        return redirect(url_for("resource_detail", resource_id=resource.id))

    @app.post("/resources/<int:resource_id>/complete")
    @roles_required("student")
    def complete_resource(resource_id):
        resource = db.session.get(ResourceItem, resource_id)
        if resource is None or not resource.is_published:
            abort(404)
        if not resource_visible_to_user(resource):
            flash("This complete revision resource is included with a Standard or Diaspora plan.", "info")
            return redirect(url_for("pricing"))
        prior = ResourceUsage.query.filter_by(
            resource_id=resource.id, user_id=current_user.id
        ).first()
        if prior is None:
            royalty_usd = (
                Decimal(str(current_app.config["CONTENT_ROYALTY_USD"]))
                if resource.author_id else Decimal("0")
            )
            royalty_kes = (
                Decimal(str(current_app.config["CONTENT_ROYALTY_KES"]))
                if resource.author_id else Decimal("0")
            )
            db.session.add(ResourceUsage(
                resource_id=resource.id,
                user_id=current_user.id,
                royalty_usd=royalty_usd,
                royalty_kes=royalty_kes,
            ))
            resource.completion_count += 1
            db.session.commit()
        flash("Revision activity saved to your progress.", "success")
        return redirect(url_for("resource_detail", resource_id=resource.id))

    @app.get("/resources/<int:resource_id>/download")
    def download_resource(resource_id):
        resource = db.session.get(ResourceItem, resource_id)
        if resource is None or not resource.is_published:
            abort(404)
        if not resource_visible_to_user(resource):
            flash("Upgrade to unlock the complete downloadable revision pack.", "info")
            return redirect(url_for("pricing"))
        if (
            resource.access_mode == "free"
            and not current_user.is_authenticated
            and resource.watermark_enabled
        ):
            return redirect(url_for("login", next=request.url))
        purchase = resource_purchase_for_user(resource)
        if (
            resource.access_mode == "paid_single"
            and purchase
            and purchase.max_downloads > 0
            and purchase.download_count >= purchase.max_downloads
        ):
            abort(
                403,
                description=(
                    f"Download limit ({purchase.max_downloads}/"
                    f"{purchase.max_downloads}) reached. Contact support "
                    "if you switched devices."
                ),
            )

        filename = resource.pdf_filename or secure_filename(f"{resource.title}.pdf")
        mimetype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        if resource.file_path:
            if (
                mimetype != "application/pdf"
                or not resource.watermark_enabled
            ):
                return serve_material_file(resource.file_path, filename, mimetype)
            pdf_bytes = fetch_resource_bytes(resource.file_path)
        elif resource.pdf_data:
            pdf_bytes = resource.pdf_data
        elif resource.lesson and resource.course:
            pdf_bytes = build_lesson_pdf(resource.lesson, resource.course)
        else:
            pdf_bytes = build_resource_pdf(resource)

        if resource.watermark_enabled:
            next_count = purchase.download_count + 1 if purchase else 1
            max_downloads = purchase.max_downloads if purchase else 5
            licensed_user = purchase.user if purchase else current_user
            watermark_text = (
                f"Licensed to {licensed_user.full_name} ({licensed_user.email}) "
                f"• Ref #{purchase.id if purchase else 'FREE'} "
                f"• Download {next_count}/{max_downloads} • Elite Revision"
            )
            pdf_stream = watermark_pdf(pdf_bytes, watermark_text)
        else:
            pdf_stream = BytesIO(pdf_bytes)

        if purchase:
            purchase.download_count += 1
            purchase.last_downloaded_at = datetime.now(timezone.utc)
            db.session.commit()
        response = send_file(
            pdf_stream,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=filename,
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/resources/<int:resource_id>/preview")
    def resource_preview(resource_id):
        resource = db.session.get(ResourceItem, resource_id)
        if resource is None or not resource.is_published:
            abort(404)
        if not resource.preview_r2_key:
            abort(404)
        filename = (
            resource.pdf_filename
            or secure_filename(f"{resource.title}-preview.pdf")
        )
        return serve_material_file(
            resource.preview_r2_key,
            filename,
            "application/pdf",
        )

    @app.post("/resources/<int:resource_id>/checkout")
    @login_required
    @csrf_protected
    def resource_checkout(resource_id):
        resource = db.session.get(ResourceItem, resource_id)
        if (
            resource is None
            or not resource.is_published
            or resource.access_mode != "paid_single"
        ):
            abort(404)
        buyer = current_user
        if current_user.role == "parent":
            buyer = User.query.filter_by(
                id=request.form.get("student_id", type=int),
                parent_id=current_user.id,
                role="student",
            ).first()
            if buyer is None:
                return jsonify({"error": "Choose a linked learner."}), 400
        if current_user.role not in {
            "student", "parent", "tutor", "school_teacher"
        }:
            abort(403)
        if ResourcePurchase.query.filter_by(
            user_id=buyer.id, resource_id=resource.id
        ).first():
            return jsonify({"error": "This resource is already purchased."}), 409

        method = request.form.get("method", "")
        currency = request.form.get("currency", "KES").upper()
        if method not in {"mpesa", "card"} or currency not in {"KES", "USD"}:
            return jsonify({"error": "Choose M-Pesa or card and KES/USD."}), 400
        if method == "mpesa" and currency != "KES":
            return jsonify({"error": "M-Pesa payments must use KES."}), 400
        amount_kes = Decimal(str(resource.price_kes or 0))
        amount_usd = Decimal(str(resource.price_usd or 0))
        if (
            (currency == "KES" and amount_kes <= 0)
            or (currency == "USD" and amount_usd <= 0)
        ):
            return jsonify({"error": "This resource has no price in that currency."}), 400
        phone_number = None
        if method == "mpesa":
            try:
                phone_number = normalize_kenyan_phone(
                    request.form.get("phone_number", "")
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        api_ref = (
            f"ER-RES-{resource.id}-{buyer.id}-"
            f"{secrets.token_hex(3).upper()}"
        )
        while PaymentSubmission.query.filter_by(api_ref=api_ref).first():
            api_ref = (
                f"ER-RES-{resource.id}-{buyer.id}-"
                f"{secrets.token_hex(3).upper()}"
            )
        payment = PaymentSubmission(
            student_id=buyer.id,
            plan_key="resource",
            plan_name=resource.title,
            amount_usd=amount_usd,
            amount_kes=amount_kes,
            currency=currency,
            payment_method="M-Pesa" if method == "mpesa" else "Card",
            provider="intasend_mpesa" if method == "mpesa" else "intasend_card",
            api_ref=api_ref,
            phone_number=phone_number,
            billing_period="one_time",
            status="pending",
        )
        db.session.add(payment)
        db.session.commit()

        if not intasend_api_configured():
            checkout_url = current_app.config.get("INTASEND_PAYMENT_LINK")
            if not checkout_url:
                payment.status = "failed"
                payment.failed_reason = "IntaSend is not configured."
                db.session.commit()
                return jsonify({"error": payment.failed_reason}), 503
            payment.checkout_url = checkout_url
            db.session.commit()
            return jsonify({
                "api_ref": api_ref,
                "status": "pending",
                "redirect_url": checkout_url,
            })

        try:
            amount = amount_kes if currency == "KES" else amount_usd
            if method == "mpesa":
                gateway = initiate_intasend_mpesa(
                    api_ref,
                    phone_number,
                    amount_kes,
                    f"Elite Revision resource - {resource.title}",
                )
            else:
                gateway = initiate_intasend_card(
                    api_ref,
                    amount,
                    f"Elite Revision resource - {resource.title}",
                    url_for("resource_detail", resource_id=resource.id, _external=True),
                    currency,
                )
        except (requests.RequestException, ValueError) as exc:
            payment.status = "failed"
            payment.failed_reason = str(exc)
            db.session.commit()
            return jsonify({"error": str(exc)}), 502
        payment.invoice_id = gateway["invoice_id"]
        payment.checkout_request_id = gateway.get("checkout_request_id")
        payment.checkout_url = gateway.get("checkout_url")
        db.session.commit()
        response = {
            "api_ref": api_ref,
            "invoice_id": payment.invoice_id,
            "status": "pending",
        }
        if payment.checkout_url:
            response["redirect_url"] = payment.checkout_url
        return jsonify(response)

    @app.get("/materials/<int:resource_id>/download")
    @login_required
    def download_material(resource_id):
        resource = ResourceItem.query.filter_by(
            id=resource_id, is_published=True
        ).first_or_404()
        is_author = (
            current_user.role == "tutor"
            and resource.author_id == current_user.id
        )
        if current_user.role == "student":
            if not resource_visible_to_user(resource):
                flash("Upgrade to unlock this complete downloadable revision pack.", "info")
                return redirect(url_for("pricing"))
        elif current_user.role != "admin" and not is_author:
            abort(403)
        if not resource.file_path:
            abort(404)
        filename = resource.pdf_filename or "learning-material"
        mimetype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return serve_material_file(resource.file_path, filename, mimetype)

    def visible_tutor_lessons():
        course_scope = Course.school_id.is_(None)
        if current_user.is_authenticated and current_user.school_id:
            course_scope = or_(
                Course.school_id.is_(None),
                Course.school_id == current_user.school_id,
            )
        courses = Course.query.options(selectinload(Course.lessons)).filter(
            Course.is_published.is_(True), course_scope
        ).order_by(Course.curriculum, Course.level, Course.title).all()
        return [lesson for course in courses for lesson in course.lessons]

    @app.route("/tutor/studio", methods=["GET", "POST"])
    @roles_required("tutor")
    def tutor_studio():
        tutor = Tutor.query.filter_by(user_id=current_user.id).first()
        if not tutor or not tutor.verified:
            flash("A verified tutor profile is required before publishing materials.", "error")
            return redirect(url_for("tutor_profile"))
        if request.method == "POST":
            action = request.form.get("action", "publish")
            if action == "create_group":
                subject = request.form.get("group_subject", "")
                zone_name = tutor.timezone
                try:
                    zone = ZoneInfo(zone_name)
                    local_start = datetime.fromisoformat(request.form.get("scheduled_local", ""))
                    if local_start.tzinfo is not None:
                        raise ValueError
                    scheduled_utc = local_start.replace(tzinfo=zone, fold=0).astimezone(
                        timezone.utc
                    ).replace(tzinfo=None)
                    if (
                        scheduled_utc.replace(tzinfo=timezone.utc).astimezone(zone).replace(tzinfo=None)
                        != local_start
                    ):
                        raise ValueError
                except (ValueError, ZoneInfoNotFoundError):
                    flash("Choose a valid local date and time for your group session.", "error")
                    return redirect(url_for("tutor_studio"))
                duration = request.form.get("duration_minutes", type=int)
                capacity = request.form.get("capacity", type=int)
                if (
                    subject not in (tutor.subjects or [])
                    or duration not in {30, 60}
                    or capacity is None or capacity < 2 or capacity > 50
                ):
                    flash("Choose one of your subjects, a 30- or 60-minute duration and capacity from 2 to 50.", "error")
                    return redirect(url_for("tutor_studio"))
                if (
                    Decimal(tutor.group_rate_usd or 0) <= 0
                    and Decimal(tutor.group_rate_kes or 0) <= 0
                ):
                    flash("Set a positive group tuition rate in your tutor profile first.", "error")
                    return redirect(url_for("tutor_profile"))
                if scheduled_utc <= datetime.now(timezone.utc).replace(tzinfo=None):
                    flash("Choose a future group session time.", "error")
                    return redirect(url_for("tutor_studio"))
                end_time = scheduled_utc + timedelta(minutes=duration)
                one_to_one = TuitionBooking.query.filter_by(
                    tutor_id=tutor.id, status="confirmed"
                ).all()
                existing_groups = TutorGroupSession.query.filter_by(
                    tutor_id=tutor.id, status="open"
                ).all()
                if any(
                    scheduled_utc < booking.scheduled_utc + timedelta(minutes=booking.duration_minutes)
                    and end_time > booking.scheduled_utc
                    for booking in one_to_one
                ) or any(
                    scheduled_utc < group.scheduled_utc + timedelta(minutes=group.duration_minutes)
                    and end_time > group.scheduled_utc
                    for group in existing_groups
                ):
                    flash("That time overlaps another tutor session. Choose another time.", "error")
                    return redirect(url_for("tutor_studio"))
                if tutor.meeting_platform == "Jitsi":
                    meeting_link = f"https://meet.jit.si/EliteRevision-Group-{secrets.token_urlsafe(10)}"
                elif tutor.meeting_platform in {"Google Meet", "Zoom"} and tutor.meeting_link:
                    parsed_link = urlparse(tutor.meeting_link)
                    allowed_hosts = (
                        {"meet.google.com"} if tutor.meeting_platform == "Google Meet"
                        else {"zoom.us", "www.zoom.us"}
                    )
                    if parsed_link.scheme != "https" or parsed_link.hostname not in allowed_hosts:
                        flash("Your classroom link is invalid. Update your tutor profile first.", "error")
                        return redirect(url_for("tutor_profile"))
                    meeting_link = tutor.meeting_link
                else:
                    flash("Configure a classroom link in your tutor profile first.", "error")
                    return redirect(url_for("tutor_profile"))
                db.session.add(TutorGroupSession(
                    tutor_id=tutor.id,
                    subject=subject,
                    scheduled_utc=scheduled_utc,
                    tutor_timezone=zone_name,
                    duration_minutes=duration,
                    capacity=capacity,
                    meeting_link=meeting_link,
                ))
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    flash("A group session is already scheduled at that time.", "error")
                    return redirect(url_for("tutor_studio"))
                flash("Your group tuition session is open for bookings.", "success")
                return redirect(url_for("tutor_studio"))
            if action == "payout":
                method = request.form.get("method", "")
                destination = request.form.get("destination", "").strip()
                try:
                    amount_usd = Decimal(request.form.get("amount_usd", "0") or "0")
                    amount_kes = Decimal(request.form.get("amount_kes", "0") or "0")
                    if amount_usd < 0 or amount_kes < 0 or not (amount_usd or amount_kes):
                        raise InvalidOperation
                except (InvalidOperation, ValueError):
                    flash("Enter a valid payout amount.", "error")
                    return redirect(url_for("tutor_studio"))
                if method not in {"M-Pesa", "Bank", "PayPal"} or not destination:
                    flash("Choose a payout method and provide its destination.", "error")
                    return redirect(url_for("tutor_studio"))
                earnings = _tutor_earnings(tutor)
                if amount_usd > earnings["available_usd"] or amount_kes > earnings["available_kes"]:
                    flash("The requested payout is greater than your available balance.", "error")
                    return redirect(url_for("tutor_studio"))
                tutor.payout_method = method
                tutor.payout_account = destination[:160]
                db.session.add(TutorPayout(
                    tutor_id=tutor.id,
                    amount_usd=amount_usd,
                    amount_kes=amount_kes,
                    method=method,
                    destination=destination[:160],
                ))
                db.session.commit()
                flash("Your payout request has been submitted for review.", "success")
                return redirect(url_for("tutor_studio"))

            title = request.form.get("title", "").strip()
            selected_lesson = None
            lesson_value = request.form.get("lesson_id", "").strip()
            if lesson_value:
                tutor_lessons = visible_tutor_lessons()
                selected_lesson = next(
                    (
                        lesson for lesson in tutor_lessons
                        if lesson.id == (int(lesson_value) if lesson_value.isdigit() else -1)
                    ),
                    None,
                )
                if not selected_lesson:
                    flash("Choose a lesson in the shared library or your own school.", "error")
                    return redirect(url_for("tutor_studio"))
                curriculum = selected_lesson.course.curriculum
                level = selected_lesson.course.level
                subject = selected_lesson.course.subject
            else:
                curriculum = request.form.get("curriculum", "")
                level = request.form.get("level", "").strip()
                subject = request.form.get("subject", "").strip()
            resource_type = request.form.get("resource_type", "")
            subjects = {
                item for band in CURRICULUM_TAXONOMY.get(curriculum, {}).values()
                for item in band
            }
            if (
                not title or not level or subject not in subjects
                or resource_type not in RESOURCE_TYPES
            ):
                flash("Enter a title, valid curriculum level, subject and material type.", "error")
                return redirect(url_for("tutor_studio"))

            content_html = ""
            video_url = None
            practice_json = None
            file_path = None
            pdf_filename = None
            preview_r2_key = None
            uploaded = request.files.get("material_file") or request.files.get("pdf_file")
            preview_upload = request.files.get("preview_file")

            if resource_type == "study_notes":
                notes = request.form.get("notes_html", "").strip()
                examples = request.form.get("worked_example", "").strip()
                if not notes:
                    flash("Study notes are required.", "error")
                    return redirect(url_for("tutor_studio"))
                content_html = sanitize_rich_text(notes)
                if examples:
                    content_html += f"<h3>Worked example</h3>{sanitize_rich_text(examples)}"
            elif resource_type == "video_tutorial":
                try:
                    video_url = normalize_video_embed_url(request.form.get("video_url", ""))
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("tutor_studio"))
                content_html = sanitize_rich_text(
                    request.form.get("video_context", "A tutor-selected video tutorial.")
                )
            elif resource_type == "topical_test":
                prompt = request.form.get("question_text", "").strip()
                options = [
                    request.form.get(f"option_{letter.lower()}", "").strip()
                    for letter in "ABCD"
                ]
                correct = request.form.get("correct_option", "")
                explanation = request.form.get("explanation", "").strip()
                if not prompt or not all(options) or correct not in {"A", "B", "C", "D"}:
                    flash("A topical test needs a question, four options and a correct answer.", "error")
                    return redirect(url_for("tutor_studio"))
                practice_json = {
                    "question": prompt,
                    "options": options,
                    "correct": correct,
                    "explanation": explanation,
                }
                content_html = sanitize_rich_text(
                    request.form.get("content_html", "Choose an answer to check your understanding.")
                )
            elif resource_type in {"pdf_notes", "past_paper"}:
                if not uploaded or not uploaded.filename:
                    flash("Upload a PDF, DOC or DOCX learning material.", "error")
                    return redirect(url_for("tutor_studio"))
                content_html = sanitize_rich_text(
                    request.form.get(
                        "past_paper_notes",
                        request.form.get("content_html", "Original revision material."),
                    )
                )

            if uploaded and uploaded.filename:
                try:
                    file_path, pdf_filename = save_resource_file(uploaded)
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("tutor_studio"))
            if preview_upload and preview_upload.filename:
                try:
                    preview_r2_key, _ = save_material_file(preview_upload)
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("tutor_studio"))

            access_mode = request.form.get("access_mode", "free")
            if access_mode not in {"free", "subscription", "paid_single"}:
                flash("Choose a valid resource access mode.", "error")
                return redirect(url_for("tutor_studio"))
            try:
                price_kes = int(request.form.get("price_kes", "0") or 0)
                price_usd = Decimal(request.form.get("price_usd", "0") or 0)
                max_downloads = int(
                    request.form.get("max_downloads_per_purchase", "5") or 5
                )
                if (
                    price_kes < 0
                    or price_usd < 0
                    or max_downloads < 0
                    or access_mode == "paid_single"
                    and not (price_kes or price_usd)
                ):
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                flash("Enter valid resource prices and download limits.", "error")
                return redirect(url_for("tutor_studio"))

            item = ResourceItem(
                author_id=current_user.id,
                curriculum=curriculum,
                level=level[:100],
                subject=subject,
                title=title[:180],
                resource_type=resource_type,
                description=request.form.get("description", "").strip()[:500],
                content_html=content_html,
                video_url=video_url,
                practice_json=practice_json,
                file_path=file_path,
                pdf_filename=pdf_filename,
                preview_r2_key=preview_r2_key,
                access_mode=access_mode,
                price_kes=price_kes,
                price_usd=price_usd,
                tutor_share_pct=current_app.config["RESOURCE_TUTOR_SHARE_PCT"],
                watermark_enabled=request.form.get("watermark_enabled") == "on",
                max_downloads_per_purchase=max_downloads,
                page_count=(
                    resource_page_count(fetch_resource_bytes(file_path))
                    if file_path
                    and mimetypes.guess_type(pdf_filename)[0] == "application/pdf"
                    else 0
                ),
                grade_level=level[:100],
                is_free=access_mode == "free",
                is_published=access_mode == "free",
                course_id=selected_lesson.course_id if selected_lesson else None,
                lesson_id=selected_lesson.id if selected_lesson else None,
            )
            db.session.add(item)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                delete_material_file(file_path)
                raise
            flash("Your learning material is now published in the free resource library.", "success")
            return redirect(url_for("tutor_studio"))

        tutor_lessons = visible_tutor_lessons()
        materials = ResourceItem.query.filter_by(
            author_id=tutor.user_id, is_published=True
        ).order_by(
            ResourceItem.created_at.desc()
        ).all()
        bookings = TuitionBooking.query.filter_by(tutor_id=tutor.id).order_by(
            TuitionBooking.scheduled_utc.desc()
        ).limit(50).all()
        group_sessions = TutorGroupSession.query.filter_by(tutor_id=tutor.id).order_by(
            TutorGroupSession.scheduled_utc.desc()
        ).limit(50).all()
        payouts = TutorPayout.query.filter_by(tutor_id=tutor.id).order_by(
            TutorPayout.requested_at.desc()
        ).limit(50).all()
        checklist = {
            "documents": bool(
                tutor.cv_object_key and tutor.certificate_object_key
            ),
            "fee": tutor.commitment_fee_status in {"pending", "paid"},
            "sample": bool(materials),
        }
        return render_template(
            "tutor_studio.html",
            tutor=tutor,
            materials=materials,
            tutor_lessons=tutor_lessons,
            bookings=bookings,
            group_sessions=group_sessions,
            payouts=payouts,
            earnings=_tutor_earnings(tutor),
            content_royalty_usd=current_app.config["CONTENT_ROYALTY_USD"],
            content_royalty_kes=current_app.config["CONTENT_ROYALTY_KES"],
            taxonomy=CURRICULUM_TAXONOMY,
            resource_types=RESOURCE_TYPES,
            checklist=checklist,
        )

    @app.route(
        "/tutor/studio/materials/<int:resource_id>/edit",
        methods=["GET", "POST"],
    )
    @roles_required("tutor")
    def edit_tutor_material(resource_id):
        resource = ResourceItem.query.filter_by(
            id=resource_id, author_id=current_user.id
        ).first_or_404()
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            tutor_lessons = visible_tutor_lessons()
            lesson_value = request.form.get("lesson_id", "").strip()
            selected_lesson = next(
                (
                    lesson for lesson in tutor_lessons
                    if lesson.id == (int(lesson_value) if lesson_value.isdigit() else -1)
                ),
                None,
            ) if lesson_value else None
            if lesson_value and not selected_lesson:
                flash("Choose a lesson in the shared library or your own school.", "error")
                return redirect(url_for("edit_tutor_material", resource_id=resource.id))
            if selected_lesson:
                curriculum = selected_lesson.course.curriculum
                level = selected_lesson.course.level
                subject = selected_lesson.course.subject
            else:
                curriculum = request.form.get("curriculum", "")
                level = request.form.get("level", "").strip()
                subject = request.form.get("subject", "").strip()
            resource_type = request.form.get("resource_type", "")
            valid_subjects = {
                item for band in CURRICULUM_TAXONOMY.get(curriculum, {}).values()
                for item in band
            }
            if (
                not title or len(title) > 180 or not level or len(level) > 100
                or subject not in valid_subjects or resource_type not in RESOURCE_TYPES
            ):
                flash("Enter a title, valid curriculum, grade, subject and material type.", "error")
                return redirect(url_for("edit_tutor_material", resource_id=resource.id))

            video_url = None
            practice_json = None
            if resource_type == "video_tutorial":
                try:
                    video_url = normalize_video_embed_url(request.form.get("video_url", ""))
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("edit_tutor_material", resource_id=resource.id))
            elif resource_type == "topical_test":
                question = request.form.get("question_text", "").strip()
                options = [
                    request.form.get(f"option_{letter.lower()}", "").strip()
                    for letter in "ABCD"
                ]
                correct = request.form.get("correct_option", "")
                if not question or not all(options) or correct not in {"A", "B", "C", "D"}:
                    flash("A practice quiz needs a question, four options and a correct answer.", "error")
                    return redirect(url_for("edit_tutor_material", resource_id=resource.id))
                practice_json = {
                    "question": question,
                    "options": options,
                    "correct": correct,
                    "explanation": request.form.get("explanation", "").strip(),
                }

            uploaded = request.files.get("material_file")
            preview_upload = request.files.get("preview_file")
            has_upload = bool(uploaded and uploaded.filename)
            if (
                resource_type in {"pdf_notes", "past_paper"}
                and not has_upload and not resource.file_path and not resource.pdf_data
            ):
                flash("Upload a PDF, DOC or DOCX learning material.", "error")
                return redirect(url_for("edit_tutor_material", resource_id=resource.id))

            old_file_path = resource.file_path
            old_preview_path = resource.preview_r2_key
            new_file_path = None
            new_preview_path = None
            clear_old_file = (
                resource_type not in {"pdf_notes", "past_paper"}
                and bool(old_file_path)
            )
            if has_upload:
                try:
                    new_file_path, new_filename = save_resource_file(uploaded)
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("edit_tutor_material", resource_id=resource.id))
                resource.file_path = new_file_path
                resource.pdf_filename = new_filename
                if (
                    mimetypes.guess_type(new_filename)[0] == "application/pdf"
                    and not current_app.config["R2_ENABLED"]
                ):
                    resource.page_count = resource_page_count(
                        fetch_resource_bytes(new_file_path)
                    )
            if preview_upload and preview_upload.filename:
                try:
                    new_preview_path, _ = save_resource_file(preview_upload)
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("edit_tutor_material", resource_id=resource.id))
                resource.preview_r2_key = new_preview_path

            resource.title = title
            resource.curriculum = curriculum
            resource.level = level
            resource.grade_level = level[:100]
            resource.subject = subject
            resource.resource_type = resource_type
            resource.course_id = selected_lesson.course_id if selected_lesson else None
            resource.lesson_id = selected_lesson.id if selected_lesson else None
            resource.description = request.form.get("description", "").strip()[:500]
            resource.video_url = video_url
            resource.practice_json = practice_json
            access_mode = request.form.get("access_mode", "free")
            if access_mode not in {"free", "subscription", "paid_single"}:
                flash("Choose a valid resource access mode.", "error")
                return redirect(url_for("edit_tutor_material", resource_id=resource.id))
            try:
                price_kes = int(request.form.get("price_kes", "0") or 0)
                price_usd = Decimal(request.form.get("price_usd", "0") or 0)
                max_downloads = int(
                    request.form.get("max_downloads_per_purchase", "5") or 5
                )
                if (
                    price_kes < 0
                    or price_usd < 0
                    or max_downloads < 0
                    or access_mode == "paid_single"
                    and not (price_kes or price_usd)
                ):
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                flash("Enter valid resource prices and download limits.", "error")
                return redirect(url_for("edit_tutor_material", resource_id=resource.id))
            resource.access_mode = access_mode
            resource.price_kes = price_kes
            resource.price_usd = price_usd
            resource.max_downloads_per_purchase = max_downloads
            resource.watermark_enabled = (
                request.form.get("watermark_enabled") == "on"
            )
            resource.is_free = access_mode == "free"
            resource.is_published = access_mode == "free"
            if clear_old_file:
                resource.file_path = None
                resource.pdf_filename = None
            if resource_type == "study_notes":
                resource.content_html = sanitize_rich_text(request.form.get("content_html", ""))
            elif resource_type == "video_tutorial":
                resource.content_html = sanitize_rich_text(request.form.get("content_html", ""))
            elif resource_type == "topical_test":
                resource.content_html = sanitize_rich_text(request.form.get("content_html", ""))
            else:
                resource.content_html = sanitize_rich_text(
                    request.form.get("content_html", "")
                )
            resource.is_free = request.form.get("is_free") == "on"
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                delete_material_file(new_file_path)
                delete_material_file(new_preview_path)
                raise
            if (has_upload or clear_old_file) and old_file_path:
                delete_material_file(old_file_path)
            if new_preview_path and old_preview_path:
                delete_material_file(old_preview_path)
            flash("Your learning material was updated.", "success")
            return redirect(url_for("tutor_studio"))

        return render_template(
            "tutor_material_edit.html",
            resource=resource,
            taxonomy=CURRICULUM_TAXONOMY,
            resource_types=RESOURCE_TYPES,
            tutor_lessons=visible_tutor_lessons(),
        )

    @app.post("/tutor/studio/materials/<int:resource_id>/delete")
    @roles_required("tutor")
    def delete_tutor_material(resource_id):
        resource = ResourceItem.query.filter_by(
            id=resource_id, author_id=current_user.id
        ).first_or_404()
        stored_path = resource.file_path
        preview_path = resource.preview_r2_key
        SchoolAssignment.query.filter_by(resource_id=resource.id).update(
            {SchoolAssignment.resource_id: None},
            synchronize_session=False,
        )
        ResourceSaleLedger.query.filter_by(
            resource_id=resource.id
        ).delete(synchronize_session=False)
        ResourcePurchase.query.filter_by(
            resource_id=resource.id
        ).delete(synchronize_session=False)
        ResourceUsage.query.filter_by(
            resource_id=resource.id
        ).delete(synchronize_session=False)
        db.session.delete(resource)
        db.session.commit()
        delete_material_file(stored_path)
        delete_material_file(preview_path)
        flash("Your material was deleted.", "success")
        return redirect(url_for("tutor_studio"))

    def _tutor_earnings(tutor):
        completed_usage = db.session.query(
            db.func.coalesce(db.func.sum(ResourceUsage.royalty_usd), 0),
            db.func.coalesce(db.func.sum(ResourceUsage.royalty_kes), 0),
        ).join(ResourceItem).filter(ResourceItem.author_id == tutor.user_id).first()
        completed_bookings = TuitionBooking.query.filter_by(
            tutor_id=tutor.id, status="completed"
        ).all()
        completed_group_bookings = GroupTuitionBooking.query.join(
            TutorGroupSession
        ).filter(
            TutorGroupSession.tutor_id == tutor.id,
            GroupTuitionBooking.status == "completed",
        ).all()
        booking_usd = sum(
            (tutor.hourly_rate_usd * Decimal(item.duration_minutes) / Decimal(60))
            for item in completed_bookings
        )
        booking_kes = sum(
            (tutor.hourly_rate_kes * Decimal(item.duration_minutes) / Decimal(60))
            for item in completed_bookings
        )
        group_usd = sum(
            (tutor.group_rate_usd * Decimal(item.group_session.duration_minutes) / Decimal(60))
            for item in completed_group_bookings
        )
        group_kes = sum(
            (tutor.group_rate_kes * Decimal(item.group_session.duration_minutes) / Decimal(60))
            for item in completed_group_bookings
        )
        payout_totals = db.session.query(
            db.func.coalesce(db.func.sum(TutorPayout.amount_usd), 0),
            db.func.coalesce(db.func.sum(TutorPayout.amount_kes), 0),
        ).filter(TutorPayout.tutor_id == tutor.id).first()
        direct_sales = ResourceSaleLedger.query.filter_by(
            tutor_id=tutor.id
        ).order_by(ResourceSaleLedger.created_at.desc()).all()
        direct_usd = sum(
            (Decimal(str(item.amount_usd)) for item in direct_sales),
            Decimal("0"),
        )
        direct_kes = sum(
            (Decimal(str(item.amount_kes)) for item in direct_sales),
            Decimal("0"),
        )
        total_usd = Decimal(str(completed_usage[0])) + booking_usd + group_usd
        total_kes = Decimal(str(completed_usage[1])) + booking_kes + group_kes
        total_usd += direct_usd
        total_kes += direct_kes
        return {
            "views": db.session.query(
                db.func.coalesce(db.func.sum(ResourceItem.view_count), 0)
            ).filter(ResourceItem.author_id == tutor.user_id).scalar(),
            "completions": db.session.query(
                db.func.coalesce(db.func.sum(ResourceItem.completion_count), 0)
            ).filter(ResourceItem.author_id == tutor.user_id).scalar(),
            "sessions": len(completed_bookings) + len(completed_group_bookings),
            "earned_usd": total_usd,
            "earned_kes": total_kes,
            "available_usd": max(Decimal("0"), total_usd - Decimal(str(payout_totals[0]))),
            "available_kes": max(Decimal("0"), total_kes - Decimal(str(payout_totals[1]))),
            "direct_sales": direct_sales,
            "direct_usd": direct_usd,
            "direct_kes": direct_kes,
        }

    @app.post("/tutor/studio/bookings/<int:booking_id>/complete")
    @roles_required("tutor")
    def complete_tuition_session(booking_id):
        tutor = Tutor.query.filter_by(user_id=current_user.id, verified=True).first()
        if not tutor:
            abort(403)
        booking = TuitionBooking.query.filter_by(
            id=booking_id, tutor_id=tutor.id
        ).first_or_404()
        if booking.status != "confirmed":
            abort(409)
        booking.status = "completed"
        db.session.commit()
        flash("Tuition session marked complete and added to your ledger.", "success")
        return redirect(url_for("tutor_studio"))

    @app.post("/tutor/studio/groups/<int:group_session_id>/complete")
    @roles_required("tutor")
    def complete_group_session(group_session_id):
        tutor = Tutor.query.filter_by(user_id=current_user.id, verified=True).first()
        if not tutor:
            abort(403)
        group_session = TutorGroupSession.query.filter_by(
            id=group_session_id, tutor_id=tutor.id
        ).first_or_404()
        if group_session.status != "open":
            abort(409)
        group_session.status = "completed"
        for booking in group_session.bookings:
            if booking.status == "confirmed":
                booking.status = "completed"
        db.session.commit()
        flash("Group tuition attendance and earnings added to your ledger.", "success")
        return redirect(url_for("tutor_studio"))

    def make_school_code():
        while True:
            code = secrets.token_urlsafe(7).replace("-", "").replace("_", "").upper()[:10]
            if not School.query.filter_by(code=code).first():
                return code

    @app.route("/schools", methods=["GET", "POST"])
    def schools():
        school = None
        if current_user.is_authenticated and current_user.role == "school_admin":
            school = db.session.get(School, current_user.school_id)
        if request.method == "POST":
            action = request.form.get("action", "create")
            if action == "create":
                if current_user.is_authenticated:
                    abort(403)
                name = request.form.get("school_name", "").strip()
                full_name = request.form.get("full_name", "").strip()
                email = request.form.get("email", "").strip().lower()
                password = request.form.get("password", "")
                curriculum_focus = request.form.get("curriculum_focus", "")
                country = request.form.get("country", "Kenya").strip()
                tier = request.form.get("subscription_tier", "Starter School")
                billing_period = request.form.get("billing_period", "termly")
                if (
                    not name or not full_name or not email
                    or len(password) < 8
                    or curriculum_focus not in {"Both", *CURRICULUM_TAXONOMY.keys()}
                    or tier not in SCHOOL_TIERS
                    or billing_period not in SCHOOL_BILLING_PERIODS
                ):
                    flash("Enter school and principal details, a valid curriculum and a password of at least 8 characters.", "error")
                    return redirect(url_for("schools"))
                if User.query.filter_by(email=email).first():
                    flash("That email already has an account. Sign in, then contact support to set up your school.", "error")
                    return redirect(url_for("schools"))
                principal = User(
                    full_name=full_name[:120],
                    email=email,
                    role="school_admin",
                    timezone="Africa/Nairobi",
                )
                principal.set_password(password)
                db.session.add(principal)
                db.session.flush()
                limits = SCHOOL_TIERS[tier]
                school = School(
                    name=name[:160],
                    code=make_school_code(),
                    curriculum_focus=curriculum_focus,
                    country=country[:80] or "Kenya",
                    subscription_tier=tier,
                    subscription_period=billing_period,
                    student_limit=limits["student_limit"],
                    is_active=tier == "Starter School",
                    created_by_id=principal.id,
                )
                db.session.add(school)
                db.session.flush()
                principal.school_id = school.id
                principal.class_stream = "School administrator"
                db.session.commit()
                login_user(principal)
                flash(
                    "Your school workspace is ready. Submit a subscription payment to activate a paid tier."
                    if not school.is_active
                    else "Your school workspace is ready.",
                    "success",
                )
                return redirect(url_for("school_admin"))

            if not current_user.is_authenticated or current_user.role != "school_admin":
                abort(403)
            school = db.session.get(School, current_user.school_id)
            if not school:
                abort(404)
            if action == "rotate_code":
                school.code = make_school_code()
                db.session.commit()
                flash("A new school join code is ready to share.", "success")
                return redirect(url_for("schools"))
            if action == "payment":
                tier = request.form.get("subscription_tier", "")
                billing_period = request.form.get(
                    "billing_period", school.subscription_period
                )
                method = request.form.get("method", "")
                transaction_code = request.form.get("transaction_code", "").strip().upper()
                if (
                    tier not in SCHOOL_TIERS or tier == "Starter School"
                    or billing_period not in SCHOOL_BILLING_PERIODS
                ):
                    flash("Choose a paid school tier.", "error")
                    return redirect(url_for("schools"))
                if method not in {"M-Pesa", "Card"}:
                    flash("Choose M-Pesa or card checkout.", "error")
                    return redirect(url_for("schools"))
                checkout_url = current_app.config.get("INTASEND_PAYMENT_LINK") if method == "Card" else None
                if method == "M-Pesa" and not re.fullmatch(r"[A-Z0-9]{8,16}", transaction_code):
                    flash("Enter the M-Pesa transaction code shown on your receipt.", "error")
                    return redirect(url_for("schools"))
                details = SCHOOL_TIERS[tier]
                months = SCHOOL_BILLING_PERIODS[billing_period]["months"]
                payment = SchoolPayment(
                    school_id=school.id,
                    subscription_tier=tier,
                    billing_period=billing_period,
                    amount_usd=Decimal(str(details["price_usd"])) * months,
                    amount_kes=Decimal(str(details["price_kes"])) * months,
                    method=method,
                    transaction_code=transaction_code or None,
                    checkout_url=checkout_url,
                    status="pending" if method == "M-Pesa" else "awaiting_checkout",
                )
                db.session.add(payment)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    flash("That transaction code has already been submitted.", "error")
                    return redirect(url_for("schools"))
                if method == "Card" and checkout_url:
                    return redirect(checkout_url)
                flash(
                    "Payment details submitted for admin approval. Paybill 522522 · Account 7971204."
                    if method == "M-Pesa"
                    else "Card checkout link is not configured. Contact support to complete payment.",
                    "success" if method == "M-Pesa" else "error",
                )
                return redirect(url_for("schools"))
            abort(400)
        payments = (
            SchoolPayment.query.filter_by(school_id=school.id).order_by(
                SchoolPayment.created_at.desc()
            ).all()
            if school else []
        )
        return render_template(
            "schools.html",
            school=school,
            payments=payments,
            school_tiers=SCHOOL_TIERS,
            curriculum_options=CURRICULUM_TAXONOMY,
            intasend_configured=bool(current_app.config.get("INTASEND_PAYMENT_LINK")),
            school_billing_periods=SCHOOL_BILLING_PERIODS,
        )

    @app.post("/schools/join")
    @roles_required("student", "tutor")
    def join_school():
        code = request.form.get("school_code", "").strip().upper()
        school = School.query.filter_by(code=code, is_active=True).first()
        if not school:
            flash("That school join code is invalid or the school is not active.", "error")
            return redirect(url_for("dashboard") if current_user.role == "student" else url_for("tutor_profile"))
        if current_user.school_id and current_user.school_id != school.id:
            flash("Your account is already linked to another school.", "error")
            return redirect(url_for("dashboard") if current_user.role == "student" else url_for("tutor_profile"))
        if current_user.role == "student":
            count = User.query.filter_by(school_id=school.id, role="student").count()
            if current_user.school_id is None and count >= school.student_limit:
                flash("This school has reached its current student limit.", "error")
                return redirect(url_for("dashboard"))
        class_id = request.form.get("class_id", "").strip()
        class_name = request.form.get("class_name", "").strip()
        school_class = None
        if class_id:
            school_class = SchoolClass.query.filter_by(
                id=int(class_id) if class_id.isdigit() else -1,
                school_id=school.id,
            ).first()
            if not school_class:
                abort(400)
        elif class_name:
            school_class = SchoolClass.query.filter_by(
                school_id=school.id, name=class_name
            ).first()
            if not school_class:
                flash("That class or stream was not found in your school.", "error")
                return redirect(url_for("dashboard") if current_user.role == "student" else url_for("tutor_profile"))
        current_user.school_id = school.id
        current_user.class_stream = school_class.name if school_class else None
        db.session.commit()
        flash(f"You joined {school.name}.", "success")
        return redirect(url_for("dashboard") if current_user.role == "student" else url_for("tutor_profile"))

    @app.route("/school-admin", methods=["GET", "POST"])
    @login_required
    @csrf_protected
    def school_admin():
        if current_user.role not in {
            "school_admin", "tutor", "school_teacher"
        } or not current_user.school_id:
            abort(403)
        school = db.session.get(School, current_user.school_id)
        if not school:
            abort(404)
        is_principal = current_user.role == "school_admin"
        is_teacher = current_user.role == "school_teacher"

        def school_class_or_404(class_id):
            school_class = db.session.get(SchoolClass, class_id)
            if (
                school_class is None
                or school_class.school_id != school.id
            ):
                abort(404)
            if is_teacher and school_class.teacher_id != current_user.id:
                abort(403)
            return school_class

        def school_learner_or_404(learner_id):
            learner = db.session.get(User, learner_id)
            if (
                learner is None
                or learner.school_id != school.id
                or learner.role != "student"
            ):
                abort(404)
            return learner

        if request.method == "POST":
            action = request.form.get("action", "")
            if action == "create_class":
                name = request.form.get("name", "").strip()
                grade = request.form.get("grade", "").strip()
                curriculum = request.form.get("curriculum", "")
                teacher_value = request.form.get("teacher_id", "")
                teacher = None
                if teacher_value:
                    if not is_principal:
                        abort(403)
                    teacher = User.query.filter(
                        User.id == (
                            int(teacher_value) if teacher_value.isdigit() else -1
                        ),
                        User.school_id == school.id,
                        User.role.in_(["tutor", "school_teacher"]),
                    ).first()
                    if not teacher:
                        abort(400)
                if not name or not grade or curriculum not in {"Cambridge International", "Kenya CBC"}:
                    flash("Enter a class name, grade and valid curriculum.", "error")
                    return redirect(url_for("school_admin"))
                db.session.add(SchoolClass(
                    school_id=school.id, name=name[:100], grade=grade[:40],
                    curriculum=curriculum,
                    teacher_id=(
                        teacher.id if teacher else
                        current_user.id if is_teacher else None
                    ),
                ))
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    flash("A class with that name already exists in this school.", "error")
                    return redirect(url_for("school_admin"))
                flash("Class or stream created.", "success")
                return redirect(url_for("school_admin"))
            if action == "edit_class":
                school_class = school_class_or_404(
                    request.form.get("class_id", type=int)
                )
                name = request.form.get("name", "").strip()
                grade = request.form.get("grade", "").strip()
                curriculum = request.form.get("curriculum", "")
                if not name or not grade or curriculum not in {
                    "Cambridge International", "Kenya CBC"
                }:
                    flash("Enter a valid class name, grade and curriculum.", "error")
                    return redirect(url_for("school_admin"))
                teacher_id = request.form.get("teacher_id", type=int)
                if is_principal and teacher_id:
                    teacher = User.query.filter(
                        User.id == teacher_id,
                        User.school_id == school.id,
                        User.role.in_(["tutor", "school_teacher"]),
                    ).first()
                    if teacher is None:
                        abort(404)
                    school_class.teacher_id = teacher.id
                school_class.name = name[:100]
                school_class.grade = grade[:40]
                school_class.curriculum = curriculum
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    flash("A class with that name already exists.", "error")
                    return redirect(url_for("school_admin"))
                flash("Class or stream updated.", "success")
                return redirect(url_for("school_admin"))
            if action == "delete_class":
                school_class = school_class_or_404(
                    request.form.get("class_id", type=int)
                )
                ClassMembership.query.filter_by(
                    class_id=school_class.id
                ).delete(synchronize_session=False)
                SchoolAssignment.query.filter_by(
                    class_id=school_class.id
                ).delete(synchronize_session=False)
                db.session.delete(school_class)
                db.session.commit()
                flash("Class or stream deleted.", "success")
                return redirect(url_for("school_admin"))
            if action == "create_teacher":
                if not is_principal:
                    abort(403)
                email = request.form.get("email", "").strip().lower()
                full_name = request.form.get("full_name", "").strip()
                password = request.form.get("password", "")
                if (
                    not email or not full_name
                    or len(password) < 8
                    or User.query.filter_by(email=email).first()
                ):
                    flash("Enter a unique teacher email, name and password of 8+ characters.", "error")
                    return redirect(url_for("school_admin"))
                teacher = User(
                    full_name=full_name[:120],
                    email=email,
                    role="school_teacher",
                    school_id=school.id,
                    subject_specialization=request.form.get(
                        "subject_specialization", ""
                    ).strip()[:160],
                )
                teacher.set_password(password)
                db.session.add(teacher)
                db.session.commit()
                flash("School teacher account created.", "success")
                return redirect(url_for("school_admin"))
            if action in {"edit_teacher", "deactivate_teacher"}:
                if not is_principal:
                    abort(403)
                teacher = db.session.get(
                    User, request.form.get("teacher_id", type=int)
                )
                if (
                    teacher is None
                    or teacher.school_id != school.id
                    or teacher.role != "school_teacher"
                ):
                    abort(404)
                if action == "deactivate_teacher":
                    teacher.is_active = False
                    db.session.commit()
                    flash("School teacher deactivated.", "success")
                    return redirect(url_for("school_admin"))
                teacher.full_name = request.form.get(
                    "full_name", ""
                ).strip()[:120]
                teacher.subject_specialization = request.form.get(
                    "subject_specialization", ""
                ).strip()[:160]
                if request.form.get("password"):
                    teacher.set_password(request.form["password"])
                db.session.commit()
                flash("School teacher updated.", "success")
                return redirect(url_for("school_admin"))
            if action == "enrol_learner":
                if not is_principal:
                    abort(403)
                learner_code = request.form.get("learner_code", "").strip()
                learner = User.query.filter_by(
                    student_link_code=learner_code,
                    role="student",
                ).first() if learner_code else None
                if learner_code and learner is None:
                    flash("That learner code was not found.", "error")
                    return redirect(url_for("school_admin"))
                if learner is None:
                    email = request.form.get("email", "").strip().lower()
                    password = request.form.get("password", "")
                    if (
                        not email or not request.form.get("full_name", "").strip()
                        or len(password) < 8
                        or User.query.filter_by(email=email).first()
                    ):
                        flash("Enter a unique learner email, name and password.", "error")
                        return redirect(url_for("school_admin"))
                    learner = User(
                        full_name=request.form["full_name"].strip()[:120],
                        email=email,
                        role="student",
                    )
                    learner.set_password(password)
                    db.session.add(learner)
                    db.session.flush()
                    learner.student_link_code = new_student_link_code()
                active_seats = User.query.filter_by(
                    school_id=school.id, role="student", is_active=True
                ).count()
                if learner.school_id != school.id and active_seats >= school.student_limit:
                    flash("This school has reached its active seat limit.", "error")
                    return redirect(url_for("school_admin"))
                learner.school_id = school.id
                learner.curriculum = request.form.get("curriculum", "") or None
                learner.grade_level = request.form.get("grade_level", "").strip() or None
                learner.exam_centre_access = (
                    request.form.get("exam_centre_access") == "on"
                )
                db.session.commit()
                flash("Learner enrolled.", "success")
                return redirect(url_for("school_admin"))
            if action in {"edit_learner", "remove_learner"}:
                learner = school_learner_or_404(
                    request.form.get("learner_id", type=int)
                )
                if action == "remove_learner":
                    if not is_principal:
                        abort(403)
                    learner.school_id = None
                    learner.class_stream = None
                    ClassMembership.query.filter_by(
                        learner_id=learner.id
                    ).delete(synchronize_session=False)
                    db.session.commit()
                    flash("Learner removed from the school.", "success")
                    return redirect(url_for("school_admin"))
                learner.full_name = request.form.get(
                    "full_name", learner.full_name
                ).strip()[:120]
                learner.curriculum = request.form.get(
                    "curriculum", ""
                ).strip() or learner.curriculum
                learner.grade_level = request.form.get(
                    "grade_level", ""
                ).strip() or learner.grade_level
                learner.exam_centre_access = (
                    request.form.get("exam_centre_access") == "on"
                )
                db.session.commit()
                flash("Learner details updated.", "success")
                return redirect(url_for("school_admin"))
            if action in {"add_to_class", "remove_from_class", "bulk_assign"}:
                class_id = request.form.get("class_id", type=int)
                school_class = school_class_or_404(class_id)
                learner_ids = [
                    int(value)
                    for value in request.form.getlist("learner_ids")
                    if value.isdigit()
                ]
                if action == "add_to_class":
                    learner_ids = [request.form.get("learner_id", type=int)]
                if action == "remove_from_class":
                    learner_ids = [request.form.get("learner_id", type=int)]
                for learner_id in learner_ids:
                    if learner_id is None:
                        continue
                    learner = school_learner_or_404(learner_id)
                    membership = ClassMembership.query.filter_by(
                        class_id=school_class.id,
                        learner_id=learner.id,
                    ).first()
                    if action == "remove_from_class":
                        if membership:
                            db.session.delete(membership)
                    elif membership is None:
                        db.session.add(ClassMembership(
                            class_id=school_class.id,
                            learner_id=learner.id,
                        ))
                db.session.commit()
                flash("Class roster updated.", "success")
                return redirect(url_for("school_admin"))
            if action == "assign":
                class_id = request.form.get("class_id", "")
                school_class = SchoolClass.query.filter_by(
                    id=int(class_id) if class_id.isdigit() else -1,
                    school_id=school.id,
                ).first_or_404()
                if is_teacher and school_class.teacher_id != current_user.id:
                    abort(403)
                course_id = request.form.get("course_id", "").strip()
                course = None
                if course_id:
                    course = Course.query.filter(
                        Course.id == (int(course_id) if course_id.isdigit() else -1),
                        or_(
                            Course.school_id == school.id,
                            and_(Course.school_id.is_(None), Course.is_published.is_(True)),
                        ),
                    ).first()
                    if not course:
                        abort(400)
                resource_id = request.form.get("resource_id", "").strip()
                resource = None
                if resource_id:
                    resource_query = ResourceItem.query.outerjoin(Course).filter(
                        ResourceItem.id == (
                            int(resource_id) if resource_id.isdigit() else -1
                        ),
                        ResourceItem.is_published.is_(True),
                        or_(
                            ResourceItem.course_id.is_(None),
                            and_(
                                Course.is_published.is_(True),
                                or_(
                                    Course.school_id.is_(None),
                                    Course.school_id == school.id,
                                ),
                            ),
                        ),
                    )
                    if not (
                        school.is_active
                        and school.subscription_tier in {"Campus Pro", "Enterprise"}
                    ):
                        resource_query = resource_query.filter(
                            ResourceItem.is_free.is_(True)
                        )
                    resource = resource_query.first()
                    if not resource:
                        abort(400)
                title = request.form.get("title", "").strip()
                question_text = request.form.get("question_text", "").strip()
                questions = []
                if question_text:
                    options = [
                        request.form.get(f"option_{letter.lower()}", "").strip()
                        for letter in "ABCD"
                    ]
                    correct = request.form.get("correct_option", "")
                    if not all(options) or correct not in {"A", "B", "C", "D"}:
                        flash("School-created assessments need four options and a correct answer.", "error")
                        return redirect(url_for("school_admin"))
                    questions.append({
                        "question": question_text,
                        "options": options,
                        "correct": correct,
                        "explanation": request.form.get("explanation", "").strip(),
                    })
                if (
                    not title
                    or sum(bool(item) for item in (course, resource, questions)) != 1
                ):
                    flash(
                        "Add a title and choose one course, library material or school-created test.",
                        "error",
                    )
                    return redirect(url_for("school_admin"))
                due_raw = request.form.get("due_at", "").strip()
                due_at = None
                if due_raw:
                    try:
                        due_at = datetime.fromisoformat(due_raw)
                    except ValueError:
                        flash("Enter a valid due date and time.", "error")
                        return redirect(url_for("school_admin"))
                db.session.add(SchoolAssignment(
                    school_id=school.id,
                    class_id=school_class.id,
                    course_id=course.id if course else None,
                    resource_id=resource.id if resource else None,
                    created_by_id=current_user.id,
                    title=title[:180],
                    instructions=request.form.get("instructions", "").strip(),
                    questions_json=questions,
                    due_at=due_at,
                ))
                db.session.commit()
                flash("Homework or CBT assessment assigned to the class.", "success")
                return redirect(url_for("school_admin"))
            if action in {"edit_assignment", "delete_assignment"}:
                assignment = db.session.get(
                    SchoolAssignment,
                    request.form.get("assignment_id", type=int),
                )
                if (
                    assignment is None
                    or assignment.school_id != school.id
                ):
                    abort(404)
                school_class_or_404(assignment.class_id)
                if action == "delete_assignment":
                    db.session.delete(assignment)
                    db.session.commit()
                    flash("Assignment deleted.", "success")
                    return redirect(url_for("school_admin"))
                assignment.title = request.form.get(
                    "title", assignment.title
                ).strip()[:180]
                assignment.instructions = request.form.get(
                    "instructions", ""
                ).strip()
                due_raw = request.form.get("due_at", "").strip()
                assignment.due_at = (
                    datetime.fromisoformat(due_raw) if due_raw else None
                )
                db.session.commit()
                flash("Assignment updated.", "success")
                return redirect(url_for("school_admin"))
            abort(400)

        class_query = SchoolClass.query.filter_by(school_id=school.id)
        if is_teacher:
            class_query = class_query.filter_by(teacher_id=current_user.id)
        classes = class_query.order_by(
            SchoolClass.grade, SchoolClass.name
        ).all()
        members = User.query.filter_by(school_id=school.id).order_by(
            User.role, User.full_name
        ).all()
        assignment_query = SchoolAssignment.query.filter_by(school_id=school.id)
        if is_teacher:
            assignment_query = assignment_query.filter(
                SchoolAssignment.class_id.in_([item.id for item in classes])
            )
        assignments = assignment_query.order_by(
            SchoolAssignment.created_at.desc()
        ).all()
        courses = Course.query.filter(
            or_(
                Course.school_id == school.id,
                and_(Course.school_id.is_(None), Course.is_published.is_(True)),
            )
        ).order_by(Course.curriculum, Course.level, Course.title).all()
        resources_query = ResourceItem.query.outerjoin(Course).filter(
            ResourceItem.is_published.is_(True),
            or_(
                ResourceItem.course_id.is_(None),
                and_(
                    Course.is_published.is_(True),
                    or_(Course.school_id.is_(None), Course.school_id == school.id),
                ),
            ),
        )
        if not (
            school.is_active
            and school.subscription_tier in {"Campus Pro", "Enterprise"}
        ):
            resources_query = resources_query.filter(ResourceItem.is_free.is_(True))
        resources = resources_query.order_by(
            ResourceItem.curriculum, ResourceItem.level, ResourceItem.subject,
            ResourceItem.title,
        ).all()
        teachers = [
            member for member in members
            if member.role in {"tutor", "school_teacher"}
        ]
        learners = [
            member for member in members if member.role == "student"
        ]
        memberships = {
            membership.learner_id: membership.school_class
            for membership in ClassMembership.query.join(SchoolClass).filter(
                SchoolClass.school_id == school.id
            ).all()
        }
        progress = {}
        recent_attempts = {}
        for learner in learners:
            completed_lessons = LessonProgress.query.filter_by(
                student_id=learner.id
            ).count()
            attempts = ExamAttempt.query.filter_by(student_id=learner.id).all()
            progress[learner.id] = {
                "completed_lessons": completed_lessons,
                "average": (
                    round(sum(attempt.score_percent for attempt in attempts)
                          / len(attempts), 1)
                    if attempts else 0
                ),
                "last_active": max(
                    (
                        attempt.completed_at for attempt in attempts
                    ),
                    default=None,
                ),
            }
            recent_attempts[learner.id] = attempts[-5:]
        markbook = {
            assignment.id: AssignmentSubmission.query.filter_by(
                assignment_id=assignment.id
            ).order_by(AssignmentSubmission.submitted_at.desc()).all()
            for assignment in assignments
        }
        return render_template(
            "school_admin.html",
            school=school,
            classes=classes,
            members=members,
            assignments=assignments,
            courses=courses,
            resources=resources,
            teachers=teachers,
            markbook=markbook,
            is_principal=is_principal,
            is_teacher=is_teacher,
            learners=learners,
            memberships=memberships,
            progress=progress,
            recent_attempts=recent_attempts,
        )

    @app.route("/school/assignments/<int:assignment_id>", methods=["GET", "POST"])
    @roles_required("student")
    def school_assignment(assignment_id):
        if not current_user.school_id or not current_user.class_stream:
            abort(403)
        assignment = SchoolAssignment.query.filter_by(
            id=assignment_id, school_id=current_user.school_id
        ).first_or_404()
        if assignment.school_class.name != current_user.class_stream:
            abort(403)
        if assignment.resource_id:
            resource = db.session.get(ResourceItem, assignment.resource_id)
            if (
                not resource or not resource.is_published
                or (
                    resource.course
                    and resource.course.school_id not in {None, current_user.school_id}
                )
            ):
                abort(404)
        submission = AssignmentSubmission.query.filter_by(
            assignment_id=assignment.id, student_id=current_user.id
        ).first()
        if request.method == "POST":
            if submission:
                flash("This assessment has already been submitted.", "info")
                return redirect(url_for("school_assignment", assignment_id=assignment.id))
            questions = assignment.questions_json or []
            if not questions:
                if assignment.course_id:
                    course = db.session.get(Course, assignment.course_id)
                    if not course or (course.school_id not in {None, current_user.school_id}):
                        abort(404)
                    first_lesson = course.lessons[0] if course.lessons else None
                    if first_lesson:
                        if not Enrollment.query.filter_by(
                            student_id=current_user.id, course_id=course.id
                        ).first():
                            db.session.add(Enrollment(
                                student_id=current_user.id, course_id=course.id
                            ))
                            db.session.commit()
                        return redirect(url_for(
                            "lesson", course_id=course.id, lesson_id=first_lesson.id
                        ))
                abort(400)
            correct_count = sum(
                1 for index, question in enumerate(questions)
                if request.form.get(f"answer_{index}") == question["correct"]
            )
            score = round(correct_count * 100 / len(questions), 1)
            db.session.add(AssignmentSubmission(
                assignment_id=assignment.id,
                student_id=current_user.id,
                score_percent=score,
            ))
            db.session.commit()
            flash(f"Assessment submitted: {score:g}%.", "success")
            return redirect(url_for("school_assignment", assignment_id=assignment.id))
        return render_template(
            "school_assignment.html", assignment=assignment, submission=submission
        )

    @app.get("/school-report/<int:student_id>")
    @login_required
    def school_report(student_id):
        learner = db.session.get(User, student_id)
        if not learner:
            abort(404)
        school = db.session.get(School, learner.school_id) if learner.school_id else None
        parent_access = current_user.role == "parent" and learner.parent_id == current_user.id
        learner_access = current_user.id == learner.id and current_user.role == "student"
        school_access = (
            current_user.role in {"school_admin", "tutor"}
            and current_user.school_id
            and current_user.school_id == learner.school_id
        )
        if not (parent_access or learner_access or school_access or current_user.role == "admin"):
            abort(403)
        period_start = request.args.get("start", "").strip()
        period_end = request.args.get("end", "").strip()
        report_format = request.args.get("format", "html")
        if report_format not in {"html", "pdf"}:
            abort(400)
        try:
            start_at = datetime.fromisoformat(f"{period_start}T00:00:00") if period_start else None
            end_before = (
                datetime.fromisoformat(f"{period_end}T00:00:00") + timedelta(days=1)
                if period_end else None
            )
        except ValueError:
            abort(400)
        if start_at and end_before and start_at >= end_before:
            abort(400)
        attempts_query = ExamAttempt.query.filter_by(student_id=learner.id)
        submissions_query = AssignmentSubmission.query.join(SchoolAssignment).filter(
            AssignmentSubmission.student_id == learner.id,
            SchoolAssignment.school_id == learner.school_id,
        )
        if start_at:
            attempts_query = attempts_query.filter(ExamAttempt.completed_at >= start_at)
            submissions_query = submissions_query.filter(
                AssignmentSubmission.submitted_at >= start_at
            )
        if end_before:
            attempts_query = attempts_query.filter(ExamAttempt.completed_at < end_before)
            submissions_query = submissions_query.filter(
                AssignmentSubmission.submitted_at < end_before
            )
        attempts = attempts_query.order_by(ExamAttempt.completed_at.desc()).all()
        submissions = submissions_query.order_by(
            AssignmentSubmission.submitted_at.desc()
        ).all()
        average_score = round(
            sum(attempt.score_percent for attempt in attempts) / len(attempts), 1
        ) if attempts else 0
        period_label = (
            f"{period_start or 'Beginning'} to {period_end or 'Present'}"
            if period_start or period_end else "All records"
        )
        if report_format == "pdf":
            return send_file(
                BytesIO(build_school_report_pdf(
                    learner, school, attempts, submissions, average_score, period_label
                )),
                mimetype="application/pdf",
                as_attachment=True,
                download_name=secure_filename(
                    f"{learner.full_name}-term-progress-report.pdf"
                ),
            )
        return render_template(
            "school_report.html",
            learner=learner,
            school=school,
            attempts=attempts,
            submissions=submissions,
            average_score=average_score,
            period_start=period_start,
            period_end=period_end,
            period_label=period_label,
        )

    @app.post("/admin/school-payments/<int:payment_id>/approve")
    @roles_required("admin")
    @csrf_protected
    def approve_school_payment(payment_id):
        payment = db.session.get(SchoolPayment, payment_id)
        if not payment:
            abort(404)
        if payment.status not in {"pending", "awaiting_checkout"}:
            abort(409)
        school = db.session.get(School, payment.school_id)
        if not school:
            abort(404)
        activate_school_subscription(payment)
        payment.status = "approved"
        payment.provider = "manual"
        payment.paid_at = datetime.now(timezone.utc)
        payment.reviewed_at = datetime.now(timezone.utc)
        payment.reviewer_id = current_user.id
        db.session.commit()
        flash(f"{school.name} is active on {school.subscription_tier}.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.post("/admin/school-payments/<int:payment_id>/edit")
    @roles_required("admin")
    @csrf_protected
    def edit_school_payment(payment_id):
        payment = db.session.get(SchoolPayment, payment_id)
        if payment is None:
            abort(404)
        status = request.form.get("status", "")
        currency = request.form.get("currency", "")
        try:
            amount = Decimal(request.form.get("amount", ""))
            if amount <= 0 or not amount.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            flash("Enter a positive payment amount.", "error")
            return redirect(url_for("admin_approvals"))
        if status not in {
            "pending", "awaiting_checkout", "approved", "rejected", "refunded"
        } or currency not in {"KES", "USD"}:
            flash("Choose a valid status and currency.", "error")
            return redirect(url_for("admin_approvals"))
        payment.amount_usd = amount if currency == "USD" else Decimal("0")
        payment.amount_kes = amount if currency == "KES" else Decimal("0")
        payment.transaction_code = (
            request.form.get("transaction_code", "").strip().upper() or None
        )
        payment.admin_notes = request.form.get("admin_notes", "").strip()[:2000]
        payment.status = status
        payment.reviewed_at = datetime.now(timezone.utc)
        payment.reviewer_id = current_user.id
        if status == "approved":
            activate_school_subscription(payment)
            payment.provider = "manual"
            payment.paid_at = datetime.now(timezone.utc)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That transaction reference already exists.", "error")
            return redirect(url_for("admin_approvals"))
        flash("The school payment was updated.", "success")
        return redirect(url_for("admin_approvals"))

    @app.post("/admin/school-payments/<int:payment_id>/delete")
    @roles_required("admin")
    @csrf_protected
    def delete_school_payment(payment_id):
        if current_user.role != "system_admin":
            abort(403)
        payment = db.session.get(SchoolPayment, payment_id)
        if payment is None:
            abort(404)
        if payment.status == "approved":
            flash("Approved school payments cannot be deleted.", "error")
            return redirect(url_for("admin_approvals"))
        db.session.delete(payment)
        db.session.commit()
        flash("The erroneous school payment was deleted.", "success")
        return redirect(url_for("admin_approvals"))

    @app.post("/admin/tutor-payouts/<int:payout_id>/approve")
    @roles_required("admin")
    @csrf_protected
    def approve_tutor_payout(payout_id):
        payout = db.session.get(TutorPayout, payout_id)
        if not payout:
            abort(404)
        if payout.status != "pending":
            abort(409)
        payout.status = "paid"
        payout.processed_at = datetime.now(timezone.utc)
        db.session.commit()
        flash("Tutor payout marked as paid.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.get("/admin")
    @roles_required("admin")
    def admin_dashboard():
        return redirect(url_for("admin_courses"))

    @app.route("/admin/users", methods=["GET", "POST"])
    @roles_required("admin")
    @csrf_protected
    def admin_users():
        valid_roles = {
            "student", "parent", "tutor", "school_admin",
            "school_teacher", "system_admin", "admin",
        }
        if request.method == "POST":
            action = request.form.get("action", "")
            email = request.form.get("email", "").strip().lower()
            full_name = request.form.get("full_name", "").strip()
            role = request.form.get("role", "")
            password = request.form.get("password", "")
            if (
                action not in {"create", "edit"}
                or not full_name or not email
                or role not in valid_roles
                or len(password) < 8 and action == "create"
            ):
                flash("Enter a valid name, email, role and password.", "error")
                return redirect(url_for("admin_users"))
            if action == "create":
                if User.query.filter_by(email=email).first():
                    flash("A user with that email already exists.", "error")
                    return redirect(url_for("admin_users"))
                user = User(
                    full_name=full_name[:120],
                    email=email,
                    role=role,
                    curriculum=request.form.get("curriculum", "").strip() or None,
                    grade_level=request.form.get("grade_level", "").strip() or None,
                    exam_centre_access=(
                        request.form.get("exam_centre_access") == "on"
                    ),
                    is_active=request.form.get("is_active", "on") == "on",
                )
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                flash(f"{user.full_name} was created.", "success")
                return redirect(url_for("admin_users"))

            user = db.session.get(
                User, request.form.get("user_id", type=int)
            )
            if user is None:
                abort(404)
            if User.query.filter(
                User.email == email, User.id != user.id
            ).first():
                flash("A user with that email already exists.", "error")
                return redirect(url_for("admin_users"))
            is_active = request.form.get("is_active") == "on"
            if user.id == current_user.id and not is_active:
                flash("You cannot suspend your own active administrator account.", "error")
                return redirect(url_for("admin_users"))
            user.full_name = full_name[:120]
            user.email = email
            user.role = role
            user.curriculum = request.form.get("curriculum", "").strip() or None
            user.grade_level = request.form.get("grade_level", "").strip() or None
            user.exam_centre_access = (
                request.form.get("exam_centre_access") == "on"
            )
            user.is_active = is_active
            if password:
                if len(password) < 8:
                    flash("A replacement password must contain at least 8 characters.", "error")
                    return redirect(url_for("admin_users"))
                user.set_password(password)
            db.session.commit()
            flash(f"{user.full_name} was updated.", "success")
            return redirect(url_for("admin_users"))

        query = User.query
        search = request.args.get("search", "").strip()
        role_filter = request.args.get("role", "")
        curriculum_filter = request.args.get("curriculum", "")
        status_filter = request.args.get("status", "")
        if search:
            query = query.filter(or_(
                User.full_name.ilike(f"%{search}%"),
                User.email.ilike(f"%{search}%"),
            ))
        if role_filter:
            query = query.filter_by(role=role_filter)
        if curriculum_filter:
            curriculum_values = {
                "Cambridge": ["Cambridge International", "CAMBRIDGE_IGCSE"],
                "Kenya CBC": ["Kenya CBC", "KENYA_CBC"],
            }.get(curriculum_filter, [curriculum_filter])
            query = query.filter(User.curriculum.in_(curriculum_values))
        if status_filter == "active":
            query = query.filter_by(is_active=True)
        elif status_filter == "suspended":
            query = query.filter_by(is_active=False)
        pagination = query.order_by(User.full_name).paginate(
            page=request.args.get("page", 1, type=int),
            per_page=25,
            error_out=False,
        )
        return render_template(
            "admin_users.html",
            users=pagination.items,
            pagination=pagination,
            role_filter=role_filter,
            curriculum_filter=curriculum_filter,
            status_filter=status_filter,
            search=search,
            roles=sorted(valid_roles),
        )

    @app.post("/admin/users/<int:user_id>/delete")
    @roles_required("admin")
    @csrf_protected
    def delete_admin_user(user_id):
        if current_user.role != "system_admin":
            abort(403)
        user = db.session.get(User, user_id)
        if user is None:
            abort(404)
        if user.id == current_user.id:
            flash("You cannot delete your own active administrator account.", "error")
            return redirect(url_for("admin_users"))

        tutor = Tutor.query.filter_by(user_id=user.id).first()
        linked_count = sum([
            Subscription.query.filter_by(student_id=user.id).count(),
            Enrollment.query.filter_by(student_id=user.id).count(),
            PaymentSubmission.query.filter_by(student_id=user.id).count(),
            TutorBooking.query.filter_by(tutor_id=user.id).count(),
            TutorBooking.query.filter_by(student_id=user.id).count(),
            Course.query.filter_by(created_by_id=user.id).count(),
            ResourceItem.query.filter_by(author_id=user.id).count(),
            User.query.filter_by(parent_id=user.id).count(),
            School.query.filter_by(created_by_id=user.id).count(),
            TuitionBooking.query.filter_by(student_id=user.id).count(),
            TutorPayout.query.filter_by(tutor_id=tutor.id).count() if tutor else 0,
        ])
        if linked_count:
            user.is_active = False
            db.session.commit()
            flash(
                "This user has linked records, so their account was suspended instead of deleted.",
                "error",
            )
            return redirect(url_for("admin_users"))
        db.session.delete(user)
        db.session.commit()
        flash(f"{user.full_name} was deleted.", "success")
        return redirect(url_for("admin_users"))

    @app.get("/admin/approvals")
    @roles_required("admin")
    def admin_approvals():
        school_payments = SchoolPayment.query.filter(
            SchoolPayment.status.in_(["pending", "awaiting_checkout"])
        ).order_by(SchoolPayment.created_at).all()
        tutor_payouts = TutorPayout.query.filter_by(status="pending").order_by(
            TutorPayout.requested_at
        ).all()
        return render_template(
            "admin_approvals.html",
            school_payments=school_payments,
            tutor_payouts=tutor_payouts,
        )

    @app.route("/examinations")
    @app.route("/exams")
    def examinations():
        courses = Course.query.filter_by(is_published=True).order_by(Course.id).all()
        return render_template("examinations.html", courses=courses)

    @app.route("/tutors")
    def tutors():
        available_tutors = Tutor.query.filter_by(verified=True, is_available=True).order_by(
            Tutor.full_name
        ).all()
        group_sessions = TutorGroupSession.query.join(Tutor).filter(
            TutorGroupSession.status == "open",
            Tutor.is_available.is_(True),
            Tutor.verified.is_(True),
            TutorGroupSession.scheduled_utc >= datetime.now(timezone.utc).replace(tzinfo=None),
        ).order_by(TutorGroupSession.scheduled_utc).all()
        group_sessions = [
            group for group in group_sessions
            if len([booking for booking in group.bookings if booking.status == "confirmed"])
            < group.capacity
        ]
        children = current_user.children if current_user.is_authenticated and current_user.role == "parent" else []
        upcoming_bookings = []
        upcoming_group_bookings = []
        completed_bookings = []
        reviewed_booking_ids = set()
        if current_user.is_authenticated:
            student_ids = [current_user.id, *[child.id for child in children]]
            upcoming_bookings = TuitionBooking.query.filter(
                TuitionBooking.student_id.in_(student_ids),
                TuitionBooking.status == "confirmed",
                TuitionBooking.scheduled_utc >= datetime.now(timezone.utc).replace(tzinfo=None),
            ).order_by(TuitionBooking.scheduled_utc).all()
            upcoming_group_bookings = GroupTuitionBooking.query.join(
                TutorGroupSession
            ).filter(
                GroupTuitionBooking.student_id.in_(student_ids),
                GroupTuitionBooking.status == "confirmed",
                TutorGroupSession.scheduled_utc >= datetime.now(timezone.utc).replace(tzinfo=None),
            ).order_by(TutorGroupSession.scheduled_utc).all()
            completed_bookings = TuitionBooking.query.filter(
                TuitionBooking.student_id.in_(student_ids),
                TuitionBooking.status == "completed",
            ).order_by(TuitionBooking.scheduled_utc.desc()).all()
            if completed_bookings:
                reviewed_booking_ids = {
                    review.booking_id
                    for review in TutorReview.query.filter(
                        TutorReview.booking_id.in_(
                            [booking.id for booking in completed_bookings]
                        )
                    ).all()
                }
        trust_stats = {}
        for tutor in available_tutors:
            trust_stats[tutor.id] = {
                "completed_sessions": TuitionBooking.query.filter_by(
                    tutor_id=tutor.id, status="completed"
                ).count(),
                "published_materials": (
                    ResourceItem.query.filter_by(
                        author_id=tutor.user_id, is_published=True
                    ).count()
                    if tutor.user_id else 0
                ),
            }
        return render_template(
            "tutors.html", tutors=available_tutors, children=children,
            upcoming_bookings=upcoming_bookings, group_sessions=group_sessions,
            upcoming_group_bookings=upcoming_group_bookings,
            completed_bookings=completed_bookings,
            reviewed_booking_ids=reviewed_booking_ids,
            trust_stats=trust_stats,
        )

    @app.post("/tutors/reviews")
    @roles_required("student", "parent")
    def submit_tutor_review():
        booking = db.session.get(
            TuitionBooking, request.form.get("booking_id", type=int)
        )
        if booking is None:
            abort(404)
        allowed_student_ids = [current_user.id]
        if current_user.role == "parent":
            allowed_student_ids.extend(child.id for child in current_user.children)
        if booking.student_id not in allowed_student_ids:
            abort(403)
        if booking.status != "completed" or not booking.tutor.verified:
            abort(
                409,
                description=(
                    "Booking is not completed by a verified tutor "
                    f"(status={booking.status}, verified={booking.tutor.verified})."
                ),
            )
        if TutorReview.query.filter_by(booking_id=booking.id).first():
            abort(409, description="A review already exists for this booking.")
        try:
            rating = int(request.form.get("rating", ""))
        except ValueError:
            flash("Choose a rating from 1 to 5.", "error")
            return redirect(url_for("tutors"))
        if rating not in range(1, 6):
            flash("Choose a rating from 1 to 5.", "error")
            return redirect(url_for("tutors"))
        comment = request.form.get("comment", "").strip()[:1000]
        db.session.add(TutorReview(
            tutor_id=booking.tutor_id,
            reviewer_id=current_user.id,
            booking_id=booking.id,
            rating=rating,
            comment=comment,
        ))
        db.session.flush()
        tutor = booking.tutor
        previous_count = tutor.review_count
        tutor.review_count = previous_count + 1
        tutor.rating = (
            (float(tutor.rating) * previous_count) + rating
        ) / tutor.review_count
        db.session.commit()
        flash("Your verified completed-session review was submitted.", "success")
        return redirect(url_for("tutors"))

    @app.route("/practice", methods=["GET", "POST"])
    def free_practice():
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

    @app.post("/tutors/group/<int:group_session_id>/book")
    @login_required
    def book_group_tuition(group_session_id):
        if current_user.role not in {"student", "parent"}:
            abort(403)
        group_session = db.session.execute(
            db.select(TutorGroupSession)
            .where(TutorGroupSession.id == group_session_id)
            .with_for_update()
        ).scalar_one_or_none()
        if not group_session or group_session.status != "open":
            abort(404)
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
        if zone_name not in STUDENT_TIMEZONES:
            flash("Choose a valid time zone.", "error")
            return redirect(url_for("tutors"))
        if group_session.scheduled_utc <= datetime.now(timezone.utc).replace(tzinfo=None):
            flash("This group session has already started.", "error")
            return redirect(url_for("tutors"))
        if GroupTuitionBooking.query.filter_by(
            group_session_id=group_session.id, student_id=student.id
        ).first():
            flash("This learner already has a place in that group session.", "info")
            return redirect(url_for("tutors"))
        booking_count = GroupTuitionBooking.query.filter_by(
            group_session_id=group_session.id, status="confirmed"
        ).count()
        if booking_count >= group_session.capacity:
            flash("This group session is full. Choose another available session.", "error")
            return redirect(url_for("tutors"))
        db.session.add(GroupTuitionBooking(
            group_session_id=group_session.id,
            student_id=student.id,
            student_timezone=zone_name,
        ))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That learner already has a place in this group session.", "error")
            return redirect(url_for("tutors"))
        flash(f"Your place in {group_session.subject} group tuition is confirmed.", "success")
        return redirect(url_for("tutors"))

    def save_course(form, creator, course=None):
        title = form.get("title", "").strip()
        curriculum = form.get("curriculum", "")
        level = form.get("level", "").strip()
        subject = form.get("subject", "").strip()
        if not title or not level or not subject:
            raise ValueError("Course title, level and subject are required.")
        if curriculum not in {"Cambridge International", "Kenya CBC"}:
            raise ValueError("Choose Cambridge International or Kenya CBC.")
        academic_band = form.get("academic_band", "").strip()
        if academic_band and academic_band not in CURRICULUM_TAXONOMY[curriculum]:
            raise ValueError("Choose an academic band that matches the selected curriculum.")
        academic_band = academic_band or infer_academic_band(curriculum, level) or level
        try:
            price_usd = Decimal(form.get("price_usd", "0"))
            price_kes = Decimal(form.get("price_kes", "0"))
            if price_usd < 0 or price_kes < 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            raise ValueError("Course prices must be valid, non-negative amounts.")
        slug = form.get("slug", "").strip().lower()
        if not slug:
            slug = secure_filename(title).lower()
        if course is None:
            course = Course(
                created_by_id=creator.id,
                school_id=creator.school_id if creator.role == "tutor" else None,
            )
            db.session.add(course)
        course.title = title[:160]
        course.slug = slug[:160] or None
        course.curriculum = curriculum
        course.level = level[:80]
        course.subject = subject[:80]
        course.summary = form.get("summary", "").strip()[:5000]
        course.exam_mode = form.get("exam_mode") == "on"
        course.price_usd = price_usd
        course.price_kes = price_kes
        course.is_published = (
            creator.role in {"admin", "system_admin"}
            and form.get("is_published") == "on"
        )
        course.academic_band = academic_band[:100]
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise ValueError("A course with that slug/code already exists.")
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
    @csrf_protected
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
        return render_template(
            "admin_courses.html", courses=courses,
            taxonomy=CURRICULUM_TAXONOMY,
        )

    @app.post("/admin/courses/<int:course_id>/publish")
    @roles_required("admin")
    @csrf_protected
    def publish_course(course_id):
        course = db.session.get(Course, course_id)
        if course is None:
            abort(404)
        course.is_published = not course.is_published
        db.session.commit()
        flash(f"{course.title} is now {'published' if course.is_published else 'a draft'}.", "success")
        return redirect(url_for("admin_courses"))

    @app.post("/admin/courses/<int:course_id>/edit")
    @roles_required("admin")
    @csrf_protected
    def edit_admin_course(course_id):
        course = managed_course_or_404(course_id)
        try:
            save_course(request.form, current_user, course)
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("admin_courses"))
        flash(f"{course.title} was updated.", "success")
        return redirect(url_for("admin_courses"))

    @app.post("/admin/courses/<int:course_id>/delete")
    @roles_required("admin")
    @csrf_protected
    def delete_admin_course(course_id):
        course = managed_course_or_404(course_id)
        has_progress = (
            Enrollment.query.filter_by(course_id=course.id).count()
            or ExamAttempt.query.filter_by(course_id=course.id).count()
            or LessonProgress.query.join(Lesson).filter(
                Lesson.course_id == course.id
            ).count()
        )
        if has_progress:
            course.is_archived = True
            course.is_published = False
            db.session.commit()
            flash(
                "Learners have progress in this course, so it was archived instead of deleted.",
                "success",
            )
            return redirect(url_for("admin_courses"))
        SchoolAssignment.query.filter_by(course_id=course.id).update(
            {SchoolAssignment.course_id: None},
            synchronize_session=False,
        )
        ResourceItem.query.filter_by(course_id=course.id).update(
            {ResourceItem.course_id: None},
            synchronize_session=False,
        )
        db.session.delete(course)
        db.session.commit()
        flash(f"{course.title} was deleted.", "success")
        return redirect(url_for("admin_courses"))

    @app.route("/admin/resources", methods=["GET", "POST"])
    @roles_required("admin")
    @csrf_protected
    def admin_resources():
        if request.method == "POST":
            action = request.form.get("action", "")
            if action == "reset_quota":
                resource = db.session.get(
                    ResourceItem, request.form.get("resource_id", type=int)
                )
                if resource is None:
                    abort(404)
                ResourcePurchase.query.filter_by(
                    resource_id=resource.id
                ).update(
                    {ResourcePurchase.download_count: 0},
                    synchronize_session=False,
                )
                db.session.commit()
                flash("Download quotas were reset.", "success")
                return redirect(url_for("admin_resources"))

            if action == "delete":
                resource = db.session.get(
                    ResourceItem, request.form.get("resource_id", type=int)
                )
                if resource is None:
                    abort(404)
                file_path = resource.file_path
                preview_path = resource.preview_r2_key
                ResourceSaleLedger.query.filter_by(
                    resource_id=resource.id
                ).delete(synchronize_session=False)
                ResourcePurchase.query.filter_by(
                    resource_id=resource.id
                ).delete(synchronize_session=False)
                ResourceUsage.query.filter_by(
                    resource_id=resource.id
                ).delete(synchronize_session=False)
                SchoolAssignment.query.filter_by(
                    resource_id=resource.id
                ).update(
                    {SchoolAssignment.resource_id: None},
                    synchronize_session=False,
                )
                db.session.delete(resource)
                db.session.commit()
                delete_material_file(file_path)
                delete_material_file(preview_path)
                flash("The resource was deleted.", "success")
                return redirect(url_for("admin_resources"))

            resource_id = request.form.get("resource_id", type=int)
            resource = (
                db.session.get(ResourceItem, resource_id)
                if action == "edit" else None
            )
            if action == "edit" and resource is None:
                abort(404)
            title = request.form.get("title", "").strip()
            curriculum = request.form.get("curriculum", "")
            level = request.form.get("level", "").strip()
            subject = request.form.get("subject", "").strip()
            access_mode = request.form.get("access_mode", "")
            resource_type = request.form.get("resource_type", "")
            try:
                price_kes = int(request.form.get("price_kes", "0") or 0)
                price_usd = Decimal(request.form.get("price_usd", "0") or 0)
                tutor_share_pct = int(
                    request.form.get("tutor_share_pct", "70") or 70
                )
                max_downloads = int(
                    request.form.get("max_downloads_per_purchase", "5") or 5
                )
                if (
                    not title or not level or not subject
                    or curriculum not in {"Cambridge International", "Kenya CBC"}
                    or access_mode not in {"free", "subscription", "paid_single"}
                    or resource_type not in RESOURCE_TYPES
                    or price_kes < 0
                    or price_usd < 0
                    or not 0 <= tutor_share_pct <= 100
                    or max_downloads < 0
                ):
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                flash("Enter valid resource metadata and prices.", "error")
                return redirect(url_for("admin_resources"))

            uploaded = request.files.get("resource_file")
            preview = request.files.get("preview_file")
            if (
                resource is None
                and resource_type in {"pdf_notes", "past_paper"}
                and (not uploaded or not uploaded.filename)
            ):
                flash("Upload the main resource file.", "error")
                return redirect(url_for("admin_resources"))
            if resource_type == "video_tutorial":
                try:
                    video_url = normalize_video_embed_url(
                        request.form.get("video_url", "")
                    )
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("admin_resources"))
            else:
                video_url = None
            practice_json = None
            if resource_type == "topical_test":
                options = [
                    request.form.get(f"option_{letter.lower()}", "").strip()
                    for letter in "ABCD"
                ]
                correct = request.form.get("correct_option", "")
                question = request.form.get("question_text", "").strip()
                if not question or not all(options) or correct not in {
                    "A", "B", "C", "D"
                }:
                    flash("Enter the quiz question, all four options and the correct answer.", "error")
                    return redirect(url_for("admin_resources"))
                practice_json = {
                    "question": question,
                    "options": options,
                    "correct": correct,
                    "explanation": request.form.get("explanation", "").strip(),
                }
            old_file_path = resource.file_path if resource else None
            old_preview_path = resource.preview_r2_key if resource else None
            new_file_path = None
            new_preview_path = None
            clear_old_file = bool(
                resource
                and resource_type not in {"pdf_notes", "past_paper"}
                and old_file_path
            )
            try:
                if uploaded and uploaded.filename:
                    new_file_path, pdf_filename = save_resource_file(uploaded)
                else:
                    pdf_filename = resource.pdf_filename if resource else None
                if preview and preview.filename:
                    new_preview_path, _ = save_material_file(preview)
                if resource is None:
                    resource = ResourceItem(
                        author_id=current_user.id,
                        resource_type="pdf_notes",
                        is_free=access_mode == "free",
                    )
                    db.session.add(resource)
                resource.title = title[:180]
                resource.curriculum = curriculum
                resource.level = level[:100]
                resource.grade_level = level[:100]
                resource.subject = subject[:100]
                resource.description = request.form.get(
                    "description", ""
                ).strip()[:500]
                resource.content_html = sanitize_rich_text(
                    request.form.get("content_html", "")
                )
                resource.video_url = video_url
                resource.practice_json = practice_json
                resource.access_mode = access_mode
                resource.price_kes = price_kes
                resource.price_usd = price_usd
                resource.tutor_share_pct = tutor_share_pct
                resource.watermark_enabled = (
                    request.form.get("watermark_enabled") == "on"
                )
                resource.max_downloads_per_purchase = max_downloads
                resource.is_free = access_mode == "free"
                resource.is_published = (
                    request.form.get("is_published") == "on"
                )
                resource.resource_type = resource_type
                if new_file_path:
                    resource.file_path = new_file_path
                    resource.pdf_filename = pdf_filename
                    if (
                        mimetypes.guess_type(pdf_filename)[0] == "application/pdf"
                        and not current_app.config["R2_ENABLED"]
                    ):
                        resource.page_count = resource_page_count(
                            fetch_resource_bytes(new_file_path)
                        )
                if new_preview_path:
                    resource.preview_r2_key = new_preview_path
                if clear_old_file:
                    resource.file_path = None
                    resource.pdf_filename = None
                db.session.commit()
            except (ValueError, SQLAlchemyError) as exc:
                db.session.rollback()
                if new_file_path:
                    delete_material_file(new_file_path)
                if new_preview_path:
                    delete_material_file(new_preview_path)
                flash(str(exc), "error")
                return redirect(url_for("admin_resources"))
            if (new_file_path or clear_old_file) and old_file_path:
                delete_material_file(old_file_path)
            if new_preview_path and old_preview_path:
                delete_material_file(old_preview_path)
            flash("Resource saved.", "success")
            return redirect(url_for("admin_resources"))

        search = request.args.get("search", "").strip()
        curriculum_filter = request.args.get("curriculum", "")
        level_filter = request.args.get("level", "")
        type_filter = request.args.get("type", "")
        status_filter = request.args.get("status", "")
        resources_query = ResourceItem.query
        if search:
            resources_query = resources_query.filter(or_(
                ResourceItem.title.ilike(f"%{search}%"),
                ResourceItem.description.ilike(f"%{search}%"),
            ))
        if curriculum_filter:
            resources_query = resources_query.filter_by(
                curriculum=curriculum_filter
            )
        if level_filter:
            resources_query = resources_query.filter_by(level=level_filter)
        if type_filter:
            resources_query = resources_query.filter_by(
                resource_type=type_filter
            )
        if status_filter == "published":
            resources_query = resources_query.filter_by(is_published=True)
        elif status_filter == "pending":
            resources_query = resources_query.filter_by(is_published=False)
        resources = resources_query.order_by(
            ResourceItem.created_at.desc()
        ).all()
        purchase_totals = {}
        for resource in resources:
            purchases = ResourcePurchase.query.filter_by(
                resource_id=resource.id
            ).all()
            purchase_totals[resource.id] = {
                "sales": len(purchases),
                "downloads": sum(item.download_count for item in purchases),
                "gross_kes": sum(
                    (item.amount_paid for item in purchases if item.currency == "KES"),
                    Decimal("0"),
                ),
                "gross_usd": sum(
                    (item.amount_paid for item in purchases if item.currency == "USD"),
                    Decimal("0"),
                ),
                "tutor_kes": sum(
                    (item.tutor_share_amount for item in purchases if item.currency == "KES"),
                    Decimal("0"),
                ),
                "tutor_usd": sum(
                    (item.tutor_share_amount for item in purchases if item.currency == "USD"),
                    Decimal("0"),
                ),
            }
        return render_template(
            "admin_resources.html",
            resources=resources,
            purchase_totals=purchase_totals,
            taxonomy=CURRICULUM_TAXONOMY,
            resource_types=RESOURCE_TYPES,
            search=search,
            curriculum_filter=curriculum_filter,
            level_filter=level_filter,
            type_filter=type_filter,
            status_filter=status_filter,
            levels=sorted(
                {
                    item[0]
                    for item in ResourceItem.query.with_entities(
                        ResourceItem.level
                    ).distinct().all()
                    if item[0]
                }
            ),
        )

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
            "course_builder.html", courses=query.all(), builder_role="tutor",
            taxonomy=CURRICULUM_TAXONOMY,
        )

    @app.route("/tutor/profile", methods=["GET", "POST"])
    @roles_required("tutor")
    def tutor_profile():
        profile = Tutor.query.filter_by(user_id=current_user.id).first_or_404()
        if request.method == "POST":
            action = request.form.get("action", "update_profile")
            if action == "upload_documents":
                cv_file = request.files.get("cv_file")
                certificate_file = request.files.get("certificate_file")
                if not (
                    cv_file and cv_file.filename
                    and certificate_file and certificate_file.filename
                ):
                    flash("Upload both your CV and academic/TSC credential document.", "error")
                    return redirect(url_for("tutor_profile"))
                old_cv_key = profile.cv_object_key
                old_certificate_key = profile.certificate_object_key
                new_cv_key = None
                new_certificate_key = None
                try:
                    new_cv_key = save_tutor_document(cv_file)
                    new_certificate_key = save_tutor_document(certificate_file)
                    profile.cv_object_key = new_cv_key
                    profile.certificate_object_key = new_certificate_key
                    profile.verified = False
                    profile.cv_screened = False
                    profile.tsc_academic_verified = False
                    db.session.commit()
                except ValueError as exc:
                    if new_cv_key:
                        delete_tutor_document(new_cv_key)
                    if new_certificate_key:
                        delete_tutor_document(new_certificate_key)
                    flash(str(exc), "error")
                    return redirect(url_for("tutor_profile"))
                except SQLAlchemyError:
                    db.session.rollback()
                    if new_cv_key:
                        delete_tutor_document(new_cv_key)
                    if new_certificate_key:
                        delete_tutor_document(new_certificate_key)
                    raise
                if old_cv_key:
                    delete_tutor_document(old_cv_key)
                if old_certificate_key:
                    delete_tutor_document(old_certificate_key)
                flash("Your CV and credential documents were uploaded.", "success")
                return redirect(url_for("tutor_profile"))

            if action == "submit_fee":
                reference = request.form.get("commitment_fee_reference", "").strip()
                try:
                    amount = Decimal(
                        request.form.get("commitment_fee_amount", "")
                    )
                    if not reference or not amount.is_finite() or amount <= 0:
                        raise InvalidOperation
                except (InvalidOperation, ValueError):
                    flash("Enter a valid commitment fee reference and positive amount.", "error")
                    return redirect(url_for("tutor_profile"))
                profile.commitment_fee_reference = reference[:120]
                profile.commitment_fee_amount = amount
                profile.commitment_fee_status = "pending"
                profile.fee_verified = False
                db.session.commit()
                flash("Your commitment fee is pending administrator approval.", "success")
                return redirect(url_for("tutor_profile"))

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
                group_rate_usd = Decimal(
                    request.form.get("group_rate_usd", str(profile.group_rate_usd))
                )
                group_rate_kes = Decimal(
                    request.form.get("group_rate_kes", str(profile.group_rate_kes))
                )
                if any(
                    not rate.is_finite() or rate < 0
                    for rate in (rate_usd, rate_kes, group_rate_usd, group_rate_kes)
                ):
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
            tsc_number = request.form.get("tsc_number", "").strip()[:80] or None
            credentials_changed = (
                profile.tsc_credentials != request.form.get("tsc_credentials", "").strip()
                or profile.cambridge_credentials != request.form.get("cambridge_credentials", "").strip()
                or profile.tsc_number != tsc_number
            )
            try:
                intro_video_url = normalize_intro_video_url(
                    request.form.get("intro_video_url", "")
                ) if request.form.get("intro_video_url", "").strip() else None
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("tutor_profile"))
            profile.bio = request.form.get("bio", "").strip()[:2000]
            profile.tsc_credentials = request.form.get("tsc_credentials", "").strip()[:255]
            profile.cambridge_credentials = request.form.get("cambridge_credentials", "").strip()[:255]
            profile.tsc_number = tsc_number
            profile.intro_video_url = intro_video_url
            profile.curriculum = curriculum
            profile.subjects = subjects
            profile.hourly_rate_usd = rate_usd
            profile.hourly_rate_kes = rate_kes
            profile.group_rate_usd = group_rate_usd
            profile.group_rate_kes = group_rate_kes
            profile.timezone = request.form.get("timezone", "Africa/Nairobi")
            if profile.timezone not in STUDENT_TIMEZONES:
                flash("Choose a valid tutor time zone.", "error")
                return redirect(url_for("tutor_profile"))
            profile.meeting_platform = platform
            profile.meeting_link = meeting_link[:500] or None
            profile.is_available = request.form.get("is_available") == "on"
            if credentials_changed:
                profile.verified = False
                profile.tsc_academic_verified = False
            db.session.commit()
            flash(
                "Your credentials changed and your profile needs admin re-verification."
                if credentials_changed else "Your tutor profile has been updated.",
                "success",
            )
            return redirect(url_for("tutor_profile"))
        material_count = ResourceItem.query.filter_by(
            author_id=current_user.id, is_published=True
        ).count()
        checklist = {
            "documents": bool(
                profile.cv_object_key and profile.certificate_object_key
            ),
            "fee": profile.commitment_fee_status in {"pending", "paid"},
            "sample": material_count > 0,
        }
        return render_template(
            "tutor_profile.html",
            tutor=profile,
            checklist=checklist,
            checklist_complete=sum(checklist.values()),
            intasend_payment_link=current_app.config["INTASEND_PAYMENT_LINK"],
            paypal_me_url=current_app.config["PAYPAL_ME_URL"],
        )

    @app.post("/content/course/<int:course_id>/lessons")
    @roles_required("admin", "tutor")
    @csrf_protected
    def create_lesson(course_id):
        course = managed_course_or_404(course_id)
        title = request.form.get("title", "").strip()
        if not title:
            flash("Add a lesson title.", "error")
            return redirect(url_for(
                "admin_courses"
                if current_user.role in {"admin", "system_admin"}
                else "tutor_materials"
            ))
        objectives = [
            item.strip()[:300] for item in request.form.get("objectives", "").splitlines()
            if item.strip()
        ]
        upload = request.files.get("pdf_file")
        pdf_data = upload.read() if upload and upload.filename else None
        if pdf_data and (len(pdf_data) > 8 * 1024 * 1024 or not pdf_data.startswith(b"%PDF-")):
            flash("Revision packs must be valid PDF files under 8 MB.", "error")
            return redirect(url_for(
                "admin_courses"
                if current_user.role in {"admin", "system_admin"}
                else "tutor_materials"
            ))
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
        return redirect(url_for(
            "admin_courses"
            if current_user.role in {"admin", "system_admin"}
            else "tutor_materials"
        ))

    @app.post("/content/lesson/<int:lesson_id>/edit")
    @roles_required("admin", "tutor")
    @csrf_protected
    def edit_lesson(lesson_id):
        lesson_obj = db.session.get(Lesson, lesson_id)
        if lesson_obj is None:
            abort(404)
        managed_course_or_404(lesson_obj.course_id)
        title = request.form.get("title", "").strip()
        if not title:
            flash("Add a lesson title.", "error")
            return redirect(url_for("admin_courses"))
        lesson_obj.title = title[:160]
        lesson_obj.objectives_json = [
            item.strip()[:300]
            for item in request.form.get("objectives", "").splitlines()
            if item.strip()
        ]
        lesson_obj.notes_html = sanitize_rich_text(
            request.form.get("notes_html", "")
        )
        lesson_obj.examples_html = sanitize_rich_text(
            request.form.get("examples_html", "")
        )
        lesson_obj.video_url = request.form.get("video_url", "").strip()[:1000] or None
        lesson_obj.pdf_url = request.form.get("pdf_url", "").strip()[:500] or None
        upload = request.files.get("pdf_file")
        if upload and upload.filename:
            pdf_data = upload.read()
            if len(pdf_data) > 8 * 1024 * 1024 or not pdf_data.startswith(b"%PDF-"):
                flash("Revision packs must be valid PDF files under 8 MB.", "error")
                return redirect(url_for("admin_courses"))
            lesson_obj.pdf_data = pdf_data
            lesson_obj.pdf_filename = secure_filename(upload.filename)[:255]
        elif request.form.get("remove_pdf") == "on":
            lesson_obj.pdf_data = None
            lesson_obj.pdf_filename = None
            lesson_obj.pdf_url = None
        db.session.commit()
        flash(f"Lesson “{lesson_obj.title}” was updated.", "success")
        return redirect(url_for("admin_courses"))

    @app.post("/content/lesson/<int:lesson_id>/delete")
    @roles_required("admin", "tutor")
    @csrf_protected
    def delete_lesson(lesson_id):
        lesson_obj = db.session.get(Lesson, lesson_id)
        if lesson_obj is None:
            abort(404)
        managed_course_or_404(lesson_obj.course_id)
        if (
            LessonProgress.query.filter_by(lesson_id=lesson_obj.id).count()
            or ExamAttempt.query.filter_by(lesson_id=lesson_obj.id).count()
        ):
            flash(
                "This lesson has learner progress or exam attempts and cannot be deleted.",
                "error",
            )
            return redirect(url_for("admin_courses"))
        ResourceItem.query.filter_by(lesson_id=lesson_obj.id).update(
            {ResourceItem.lesson_id: None},
            synchronize_session=False,
        )
        db.session.delete(lesson_obj)
        db.session.commit()
        flash("The lesson was deleted.", "success")
        return redirect(url_for("admin_courses"))

    @app.post("/content/course/<int:course_id>/lessons/reorder")
    @roles_required("admin", "tutor")
    @csrf_protected
    def reorder_lessons(course_id):
        course = managed_course_or_404(course_id)
        raw_ids = request.form.get("lesson_ids", "")
        lesson_ids = [
            int(item) for item in raw_ids.split(",") if item.strip().isdigit()
        ]
        lessons = {
            lesson.id: lesson
            for lesson in Lesson.query.filter_by(course_id=course.id).all()
        }
        if len(lesson_ids) != len(lessons) or set(lesson_ids) != set(lessons):
            flash("The lesson order was invalid.", "error")
            return redirect(url_for("admin_courses"))
        for index, lesson_id in enumerate(lesson_ids, start=1):
            lessons[lesson_id].order_index = index
        db.session.commit()
        flash("Lesson order was updated.", "success")
        return redirect(url_for("admin_courses"))

    @app.post("/content/lesson/<int:lesson_id>/questions")
    @roles_required("admin", "tutor")
    @csrf_protected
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
        return redirect(url_for(
            "admin_courses"
            if current_user.role in {"admin", "system_admin"}
            else "tutor_materials"
        ))

    @app.post("/content/question/<int:question_id>/edit")
    @roles_required("admin", "tutor")
    @csrf_protected
    def edit_question(question_id):
        question = db.session.get(QuizQuestion, question_id)
        if question is None:
            abort(404)
        managed_course_or_404(question.course_id)
        correct = request.form.get("correct_option", "").upper()
        values = {
            "question_text": request.form.get("question_text", "").strip(),
            "option_a": request.form.get("option_a", "").strip(),
            "option_b": request.form.get("option_b", "").strip(),
            "option_c": request.form.get("option_c", "").strip(),
            "option_d": request.form.get("option_d", "").strip(),
        }
        if not all(values.values()) or correct not in {"A", "B", "C", "D"}:
            flash("Enter the question, all four options and a valid correct answer.", "error")
            return redirect(url_for("admin_courses"))
        for key, value in values.items():
            setattr(question, key, value)
        question.correct_option = correct
        question.explanation = sanitize_rich_text(
            request.form.get("explanation", "")
        )
        db.session.commit()
        flash("The practice/exam question was updated.", "success")
        return redirect(url_for("admin_courses"))

    @app.post("/content/question/<int:question_id>/delete")
    @roles_required("admin", "tutor")
    @csrf_protected
    def delete_question(question_id):
        question = db.session.get(QuizQuestion, question_id)
        if question is None:
            abort(404)
        managed_course_or_404(question.course_id)
        db.session.delete(question)
        db.session.commit()
        flash("The practice/exam question was deleted.", "success")
        return redirect(url_for("admin_courses"))

    @app.get("/admin/tutors")
    @roles_required("admin")
    def admin_tutors():
        tutor_profiles = Tutor.query.order_by(Tutor.verified, Tutor.full_name).all()
        return render_template("admin_tutors.html", tutors=tutor_profiles)

    @app.post("/admin/tutors/<int:tutor_id>/verify")
    @roles_required("admin")
    @csrf_protected
    def verify_tutor(tutor_id):
        tutor = db.session.get(Tutor, tutor_id)
        if tutor is None:
            abort(404)
        if not (
            tutor.tsc_credentials
            or tutor.cambridge_credentials
            or tutor.cv_object_key
            or tutor.certificate_object_key
        ):
            flash("Add and review teaching credentials before verifying this tutor.", "error")
            return redirect(url_for("admin_tutors"))
        tutor.verified = request.form.get("is_verified", "on") == "on"
        tutor.verification_status = (
            "verified" if tutor.verified else "pending"
        )
        tutor.cv_screened = request.form.get("cv_screened") == "on"
        tutor.tsc_academic_verified = (
            request.form.get("tsc_academic_verified") == "on"
        )
        tutor.fee_verified = request.form.get("fee_verified") == "on"
        if tutor.fee_verified:
            tutor.commitment_fee_status = "paid"
        tutor.verification_notes = request.form.get("verification_notes", "").strip()[:1000]
        db.session.commit()
        flash(
            f"{tutor.full_name}'s tutor verification was updated.",
            "success",
        )
        return redirect(url_for("admin_tutors"))

    @app.post("/admin/tutors/<int:tutor_id>/edit")
    @roles_required("admin")
    @csrf_protected
    def edit_admin_tutor(tutor_id):
        tutor = db.session.get(Tutor, tutor_id)
        if tutor is None:
            abort(404)
        status = request.form.get("verification_status", "")
        try:
            hourly_rate_usd = Decimal(
                request.form.get("hourly_rate_usd", "")
            )
            hourly_rate_kes = Decimal(
                request.form.get("hourly_rate_kes", "")
            )
            if (
                status not in {"verified", "pending", "suspended"}
                or hourly_rate_usd < 0
                or hourly_rate_kes < 0
                or not hourly_rate_usd.is_finite()
                or not hourly_rate_kes.is_finite()
            ):
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            flash("Choose a valid verification status and non-negative rates.", "error")
            return redirect(url_for("admin_tutors"))
        tutor.verification_status = status
        tutor.verified = status == "verified"
        tutor.hourly_rate_usd = hourly_rate_usd
        tutor.hourly_rate_kes = hourly_rate_kes
        tutor.is_available = status == "verified"
        tutor.verification_notes = (
            request.form.get("verification_notes", "").strip()[:1000]
        )
        db.session.commit()
        flash(f"{tutor.full_name}'s verification and rates were updated.", "success")
        return redirect(url_for("admin_tutors"))

    @app.post("/admin/tutors/<int:tutor_id>/approve-fee")
    @roles_required("admin")
    @csrf_protected
    def approve_tutor_fee(tutor_id):
        tutor = db.session.get(Tutor, tutor_id)
        if tutor is None:
            abort(404)
        if not tutor.commitment_fee_reference:
            flash("A commitment fee reference is required before approval.", "error")
            return redirect(url_for("admin_tutors"))
        tutor.commitment_fee_status = "paid"
        tutor.fee_verified = True
        db.session.commit()
        flash(f"{tutor.full_name}'s commitment fee is approved.", "success")
        return redirect(url_for("admin_tutors"))

    @app.get("/admin/tutors/<int:tutor_id>/documents/<document_type>")
    @roles_required("admin")
    def download_tutor_document(tutor_id, document_type):
        tutor = db.session.get(Tutor, tutor_id)
        if tutor is None:
            abort(404)
        if document_type == "cv":
            file_path = tutor.cv_object_key
            filename = f"{secure_filename(tutor.full_name) or 'tutor'}-cv"
        elif document_type == "certificate":
            file_path = tutor.certificate_object_key
            filename = f"{secure_filename(tutor.full_name) or 'tutor'}-certificate"
        else:
            abort(404)
        if not file_path:
            abort(404)
        filename += os.path.splitext(file_path)[1]
        return serve_tutor_document(file_path, filename)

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
            if (
                user
                and user.is_active
                and role_matches
                and user.check_password(request.form.get("password", ""))
            ):
                login_user(user)
                if user.role == "parent":
                    return redirect(url_for("parent_report"))
                if user.role == "school_admin":
                    return redirect(url_for("school_admin"))
                if user.role == "school_teacher":
                    return redirect(url_for("school_admin"))
                if user.role == "tutor":
                    return redirect(url_for("tutor_studio") if Tutor.query.filter_by(
                        user_id=user.id, verified=True
                    ).first() else url_for("tutor_profile"))
                if user.role == "admin":
                    return redirect(url_for("admin_courses"))
                if user.role == "system_admin":
                    return redirect(url_for("admin_dashboard"))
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
        return render_template(
            "pricing.html",
            plans=PLANS,
            school_tiers=SCHOOL_TIERS,
            school_billing_periods=SCHOOL_BILLING_PERIODS,
        )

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
            school_tiers=SCHOOL_TIERS,
        )

    @app.post("/parent/checkout")
    @roles_required("parent")
    @csrf_protected
    def parent_checkout():
        student = User.query.filter_by(
            id=request.form.get("student_id", type=int),
            parent_id=current_user.id,
            role="student",
        ).first()
        if student is None:
            return jsonify({"error": "Choose a linked learner."}), 400
        plan_key = request.form.get("plan_key", "")
        billing_period = request.form.get("billing_period", "monthly")
        method = request.form.get("method", "")
        plan = PLANS.get(plan_key)
        if (
            plan_key not in {"standard", "diaspora"}
            or billing_period not in {"monthly", "termly", "annual"}
            or method not in {"mpesa", "card"}
        ):
            return jsonify({"error": "Choose a valid plan, period and payment method."}), 400
        months = {"monthly": 1, "termly": 3, "annual": 12}[billing_period]
        amount_kes = Decimal(str(plan["price_kes"])) * months
        amount_usd = Decimal(str(plan["price_usd"])) * months
        phone_number = None
        if method == "mpesa":
            try:
                phone_number = normalize_kenyan_phone(
                    request.form.get("phone_number", "")
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        api_ref = generate_api_ref("PAR", student.id)
        while (
            PaymentSubmission.query.filter_by(api_ref=api_ref).first()
            or SchoolPayment.query.filter_by(api_ref=api_ref).first()
        ):
            api_ref = generate_api_ref("PAR", student.id)
        payment = PaymentSubmission(
            student_id=student.id,
            plan_key=plan_key,
            plan_name=plan["name"],
            amount_usd=amount_usd,
            amount_kes=amount_kes,
            currency="KES",
            payment_method="M-Pesa" if method == "mpesa" else "Card",
            provider="intasend_mpesa" if method == "mpesa" else "intasend_card",
            api_ref=api_ref,
            phone_number=phone_number,
            billing_period=billing_period,
            status="pending",
        )
        db.session.add(payment)
        db.session.commit()

        if not intasend_api_configured():
            checkout_url = current_app.config.get("INTASEND_PAYMENT_LINK")
            if not checkout_url:
                payment.status = "failed"
                payment.failed_reason = "IntaSend API keys and hosted checkout link are not configured."
                db.session.commit()
                return jsonify({"error": payment.failed_reason}), 503
            payment.provider = "intasend_card"
            payment.checkout_url = checkout_url
            db.session.commit()
            return jsonify({
                "api_ref": api_ref,
                "status": "pending",
                "redirect_url": checkout_url,
            })

        try:
            if method == "mpesa":
                gateway = initiate_intasend_mpesa(
                    api_ref,
                    phone_number,
                    amount_kes,
                    f"Elite Revision - {plan['name']}",
                )
            else:
                gateway = initiate_intasend_card(
                    api_ref,
                    amount_kes,
                    f"Elite Revision - {plan['name']}",
                    url_for("parent_report", _external=True),
                    "KES",
                )
        except (requests.RequestException, ValueError) as exc:
            payment.status = "failed"
            payment.failed_reason = str(exc)
            db.session.commit()
            return jsonify({"error": str(exc)}), 502

        payment.invoice_id = gateway["invoice_id"]
        payment.checkout_request_id = gateway.get("checkout_request_id")
        payment.checkout_url = gateway.get("checkout_url")
        db.session.commit()
        response = {
            "api_ref": api_ref,
            "invoice_id": payment.invoice_id,
            "status": "pending",
        }
        if payment.checkout_url:
            response["redirect_url"] = payment.checkout_url
        return jsonify(response)

    @app.post("/school/checkout")
    @roles_required("school_admin")
    @csrf_protected
    def school_checkout():
        school = db.session.get(School, current_user.school_id)
        if school is None:
            abort(404)
        tier_name = request.form.get("subscription_tier", "")
        billing_period = request.form.get("billing_period", "termly")
        method = request.form.get("method", "")
        if (
            tier_name not in {"Campus Pro", "Enterprise"}
            or billing_period not in {"monthly", "termly", "annual"}
            or method not in {"mpesa", "card"}
        ):
            return jsonify({"error": "Choose a valid tier, period and payment method."}), 400
        months = {"monthly": 1, "termly": 3, "annual": 12}[billing_period]
        tier = SCHOOL_TIERS[tier_name]
        amount_kes = Decimal(str(tier["price_kes"])) * months
        amount_usd = Decimal(str(tier["price_usd"])) * months
        phone_number = None
        if method == "mpesa":
            try:
                phone_number = normalize_kenyan_phone(
                    request.form.get("phone_number", "")
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        api_ref = generate_api_ref("SCH", school.id)
        while (
            PaymentSubmission.query.filter_by(api_ref=api_ref).first()
            or SchoolPayment.query.filter_by(api_ref=api_ref).first()
        ):
            api_ref = generate_api_ref("SCH", school.id)
        payment = SchoolPayment(
            school_id=school.id,
            subscription_tier=tier_name,
            billing_period=billing_period,
            amount_usd=amount_usd,
            amount_kes=amount_kes,
            method="M-Pesa" if method == "mpesa" else "Card",
            provider="intasend_mpesa" if method == "mpesa" else "intasend_card",
            api_ref=api_ref,
            phone_number=phone_number,
            status="pending",
        )
        db.session.add(payment)
        db.session.commit()

        if not intasend_api_configured():
            checkout_url = current_app.config.get("INTASEND_PAYMENT_LINK")
            if not checkout_url:
                payment.status = "failed"
                payment.failed_reason = "IntaSend API keys and hosted checkout link are not configured."
                db.session.commit()
                return jsonify({"error": payment.failed_reason}), 503
            payment.provider = "intasend_card"
            payment.checkout_url = checkout_url
            db.session.commit()
            return jsonify({
                "api_ref": api_ref,
                "status": "pending",
                "redirect_url": checkout_url,
            })

        try:
            if method == "mpesa":
                gateway = initiate_intasend_mpesa(
                    api_ref,
                    phone_number,
                    amount_kes,
                    f"Elite Revision - {tier_name}",
                )
            else:
                gateway = initiate_intasend_card(
                    api_ref,
                    amount_kes,
                    f"Elite Revision - {tier_name}",
                    url_for("schools", _external=True),
                    "KES",
                )
        except (requests.RequestException, ValueError) as exc:
            payment.status = "failed"
            payment.failed_reason = str(exc)
            db.session.commit()
            return jsonify({"error": str(exc)}), 502

        payment.invoice_id = gateway["invoice_id"]
        payment.checkout_request_id = gateway.get("checkout_request_id")
        payment.checkout_url = gateway.get("checkout_url")
        db.session.commit()
        response = {
            "api_ref": api_ref,
            "invoice_id": payment.invoice_id,
            "status": "pending",
        }
        if payment.checkout_url:
            response["redirect_url"] = payment.checkout_url
        return jsonify(response)

    @app.get("/api/payments/status/<api_ref>")
    @login_required
    def payment_status(api_ref):
        payment = PaymentSubmission.query.filter_by(api_ref=api_ref).first()
        if payment is None:
            payment = SchoolPayment.query.filter_by(api_ref=api_ref).first()
        if payment is None:
            abort(404)
        authorized = current_user.role in {"admin", "system_admin"}
        if isinstance(payment, PaymentSubmission):
            authorized = authorized or (
                current_user.role == "student"
                and payment.student_id == current_user.id
            ) or (
                current_user.role == "parent"
                and payment.student.parent_id == current_user.id
            ) or (
                current_user.role in {"tutor", "school_teacher"}
                and payment.student_id == current_user.id
            )
        else:
            authorized = authorized or (
                current_user.role == "school_admin"
                and payment.school_id == current_user.school_id
            )
        if not authorized:
            abort(403)
        return jsonify({
            "api_ref": payment.api_ref,
            "status": payment.status,
            "provider": payment.provider,
            "invoice_id": payment.invoice_id,
            "mpesa_receipt": payment.mpesa_receipt,
            "failed_reason": payment.failed_reason,
        })

    @app.post("/webhooks/intasend")
    def intasend_webhook():
        raw_body = request.get_data(cache=True)
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            abort(400)
        expected_challenge = os.environ.get("INTASEND_WEBHOOK_CHALLENGE", "")
        challenge = str(payload.get("challenge", ""))
        if (
            not expected_challenge
            or not secrets.compare_digest(challenge, expected_challenge)
        ):
            abort(401)

        signature = (
            request.headers.get("X-IntaSend-Signature")
            or request.headers.get("X-Signature")
            or request.headers.get("X-Webhook-Signature")
        )
        if signature:
            secret = os.environ.get("INTASEND_SECRET_KEY", "")
            if not secret:
                abort(401)
            supplied = signature.removeprefix("sha256=")
            expected = hmac.new(
                secret.encode("utf-8"),
                raw_body,
                hashlib.sha256,
            ).hexdigest()
            if not hmac.compare_digest(supplied.lower(), expected):
                abort(401)

        invoice_payload = payload.get("invoice") or {}
        if not isinstance(invoice_payload, dict):
            invoice_payload = {}
        api_ref = (
            payload.get("api_ref")
            or invoice_payload.get("api_ref")
        )
        invoice_id = (
            payload.get("invoice_id")
            or invoice_payload.get("invoice_id")
            or invoice_payload.get("id")
        )
        payment = None
        if api_ref:
            payment = PaymentSubmission.query.filter_by(api_ref=api_ref).first()
            if payment is None:
                payment = SchoolPayment.query.filter_by(api_ref=api_ref).first()
        if payment is None and invoice_id:
            payment = PaymentSubmission.query.filter_by(
                invoice_id=str(invoice_id)
            ).first()
            if payment is None:
                payment = SchoolPayment.query.filter_by(
                    invoice_id=str(invoice_id)
                ).first()
        if payment is None:
            abort(404)
        if payment.status in {"approved", "completed"}:
            return jsonify({"status": "already_processed"})

        state = str(
            payload.get("state")
            or payload.get("status")
            or ""
        ).upper()
        if state not in {"COMPLETE", "FAILED"}:
            abort(400)

        payment.raw_payload = json.dumps(payload, sort_keys=True)
        payment.invoice_id = str(invoice_id) if invoice_id else payment.invoice_id
        payment.checkout_request_id = str(
            payload.get("checkout_request_id")
            or payload.get("checkout_request")
            or payment.checkout_request_id
            or ""
        ) or None
        phone_number = payload.get("phone_number")
        if phone_number:
            try:
                payment.phone_number = normalize_kenyan_phone(phone_number)
            except ValueError:
                pass

        if state == "COMPLETE":
            receipt = (
                payload.get("mpesa_reference")
                or payload.get("mpesa_receipt")
                or payload.get("receipt")
            )
            payment.status = "approved"
            payment.paid_at = datetime.now(timezone.utc)
            payment.reviewed_at = datetime.now(timezone.utc)
            payment.mpesa_receipt = str(receipt) if receipt else None
            payment.failed_reason = None
            if receipt:
                payment.transaction_code = str(receipt)
            if isinstance(payment, PaymentSubmission) and (
                payment.api_ref or ""
            ).startswith("ER-RES-"):
                fulfill_resource_purchase(payment)
            elif isinstance(payment, PaymentSubmission):
                activate_parent_subscription(payment)
            else:
                activate_school_subscription(payment)
        else:
            payment.status = "failed"
            payment.failed_reason = (
                payload.get("failed_reason")
                or payload.get("failure_reason")
                or payload.get("reason")
                or payload.get("message")
                or "Payment failed."
            )

        try:
            db.session.commit()
        except (SQLAlchemyError, RuntimeError):
            db.session.rollback()
            abort(500)
        return jsonify({"status": "processed" if state == "COMPLETE" else "failed"})

    @app.get("/admin/payments")
    @roles_required("admin")
    def admin_payments():
        payments = PaymentSubmission.query.order_by(
            PaymentSubmission.status != "pending",
            PaymentSubmission.created_at.desc(),
        ).all()
        school_payments = SchoolPayment.query.order_by(
            SchoolPayment.status != "pending",
            SchoolPayment.created_at.desc(),
        ).all()
        return render_template(
            "admin_payments.html",
            payments=payments,
            school_payments=school_payments,
            plans=PLANS,
        )

    def activate_payment_submission(payment):
        activate_parent_subscription(payment)

    @app.post("/admin/payments/manual")
    @roles_required("admin")
    @csrf_protected
    def manual_admin_payment():
        target_type = request.form.get("target_type", "")
        target_id = request.form.get("target_id", type=int)
        status = request.form.get("status", "pending")
        method = request.form.get("payment_method", "")
        currency = request.form.get("currency", "")
        reference = request.form.get("transaction_code", "").strip().upper()
        try:
            amount = Decimal(request.form.get("amount", ""))
            if amount <= 0 or not amount.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            flash("Enter a positive payment amount.", "error")
            return redirect(url_for("admin_payments"))
        if (
            target_type not in {"learner", "parent", "school"}
            or status not in {"pending", "approved"}
            or method not in {"M-Pesa", "IntaSend", "Bank", "PayPal"}
            or currency not in {"KES", "USD"}
        ):
            flash("Choose a valid target, payment method, currency and status.", "error")
            return redirect(url_for("admin_payments"))
        if method == "M-Pesa" and not reference:
            flash("Enter the M-Pesa transaction reference.", "error")
            return redirect(url_for("admin_payments"))

        if target_type == "school":
            school = db.session.get(School, target_id)
            if school is None:
                abort(404)
            tier = request.form.get("subscription_tier", "Campus Pro")
            if tier not in {"Campus Pro", "Enterprise"}:
                flash("Choose a valid paid school tier.", "error")
                return redirect(url_for("admin_payments"))
            payment = SchoolPayment(
                school_id=school.id,
                subscription_tier=tier,
                amount_usd=amount if currency == "USD" else Decimal("0"),
                amount_kes=amount if currency == "KES" else Decimal("0"),
                method=method,
                provider="manual",
                api_ref=generate_api_ref("MAN-SCH", school.id),
                transaction_code=reference or None,
                status="approved" if status == "approved" else "pending",
                billing_period=request.form.get("billing_period", "termly"),
                admin_notes=request.form.get("admin_notes", "").strip()[:2000],
            )
            db.session.add(payment)
            if status == "approved":
                school.subscription_tier = tier
                school.subscription_period = payment.billing_period
                school.student_limit = SCHOOL_TIERS[tier]["student_limit"]
                school.is_active = True
                payment.reviewed_at = datetime.now(timezone.utc)
                payment.reviewer_id = current_user.id
        else:
            target = db.session.get(User, target_id)
            if target is None or target.role != (
                "student" if target_type == "learner" else "parent"
            ):
                abort(404)
            plan_key = request.form.get("plan_key", "standard")
            if plan_key not in PLANS:
                flash("Choose a valid plan.", "error")
                return redirect(url_for("admin_payments"))
            payment = PaymentSubmission(
                student_id=target.id,
                plan_key=plan_key,
                plan_name=PLANS[plan_key]["name"],
                amount_usd=amount if currency == "USD" else Decimal("0"),
                amount_kes=amount if currency == "KES" else Decimal("0"),
                currency=currency,
                payment_method=method,
                provider="manual",
                api_ref=generate_api_ref("MAN-PAR", target.id),
                transaction_code=reference or None,
                status=status,
                billing_period=request.form.get(
                    "billing_period", "monthly"
                ),
                admin_notes=request.form.get("admin_notes", "").strip()[:2000],
            )
            db.session.add(payment)
            if status == "approved":
                activate_payment_submission(payment)
                payment.reviewed_at = datetime.now(timezone.utc)
                payment.reviewer_id = current_user.id
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That transaction reference already exists.", "error")
            return redirect(url_for("admin_payments"))
        flash("The manual payment record was created.", "success")
        return redirect(url_for("admin_payments"))

    @app.post("/admin/payments/<int:payment_id>/edit")
    @roles_required("admin")
    @csrf_protected
    def edit_admin_payment(payment_id):
        payment = db.session.get(PaymentSubmission, payment_id)
        if payment is None:
            abort(404)
        status = request.form.get("status", "")
        currency = request.form.get("currency", "")
        try:
            amount = Decimal(request.form.get("amount", ""))
            if amount <= 0 or not amount.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            flash("Enter a positive payment amount.", "error")
            return redirect(url_for("admin_payments"))
        if status not in {"pending", "approved", "rejected", "refunded"}:
            flash("Choose a valid payment status.", "error")
            return redirect(url_for("admin_payments"))
        if currency not in {"KES", "USD"}:
            flash("Choose KES or USD.", "error")
            return redirect(url_for("admin_payments"))
        payment.currency = currency
        payment.amount_usd = amount if currency == "USD" else Decimal("0")
        payment.amount_kes = amount if currency == "KES" else Decimal("0")
        payment.transaction_code = (
            request.form.get("transaction_code", "").strip().upper() or None
        )
        payment.admin_notes = request.form.get("admin_notes", "").strip()[:2000]
        payment.status = status
        payment.reviewed_at = datetime.now(timezone.utc)
        payment.reviewer_id = current_user.id
        if status == "approved":
            activate_payment_submission(payment)
            payment.provider = "manual"
            payment.paid_at = datetime.now(timezone.utc)
        elif status in {"rejected", "refunded"}:
            subscription = Subscription.query.filter_by(
                student_id=payment.student_id
            ).first()
            if subscription:
                subscription.status = "inactive"
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That transaction reference already exists.", "error")
            return redirect(url_for("admin_payments"))
        flash("The payment record was updated.", "success")
        return redirect(url_for("admin_payments"))

    @app.post("/admin/payments/<int:payment_id>/delete")
    @roles_required("admin")
    @csrf_protected
    def delete_admin_payment(payment_id):
        if current_user.role != "system_admin":
            abort(403)
        payment = db.session.get(PaymentSubmission, payment_id)
        if payment is None:
            abort(404)
        if payment.status == "approved":
            flash("Approved payment records cannot be deleted.", "error")
            return redirect(url_for("admin_payments"))
        db.session.delete(payment)
        db.session.commit()
        flash("The erroneous payment record was deleted.", "success")
        return redirect(url_for("admin_payments"))

    @app.post("/admin/payments/<int:payment_id>/approve")
    @roles_required("admin")
    @csrf_protected
    def approve_payment(payment_id):
        payment = db.session.get(PaymentSubmission, payment_id)
        if payment is None:
            abort(404)
        if payment.status != "pending":
            flash("This payment has already been reviewed.", "info")
            return redirect(url_for("admin_payments"))
        activate_payment_submission(payment)
        payment.status = "approved"
        payment.provider = "manual"
        payment.paid_at = datetime.now(timezone.utc)
        payment.reviewed_at = datetime.now(timezone.utc)
        payment.reviewer_id = current_user.id
        db.session.commit()
        flash(f"{payment.plan_name} is now active for {payment.student.full_name}.", "success")
        return redirect(url_for("admin_payments"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        if current_user.role != "student":
            destinations = {
                "parent": "parent_report",
                "tutor": "tutor_studio",
                "admin": "admin_courses",
                "system_admin": "admin_courses",
                "school_admin": "school_admin",
                "school_teacher": "school_admin",
            }
            destination = destinations.get(current_user.role)
            if destination:
                return redirect(url_for(destination))
            abort(403)
        if current_user.role == "student" and not current_user.student_link_code:
            current_user.student_link_code = new_student_link_code()
            db.session.commit()
        curriculum = request.args.get("curriculum", "").strip()
        if curriculum and curriculum not in CURRICULUM_TAXONOMY:
            abort(400)
        level = request.args.get("level", "").strip()
        subject = request.args.get("subject", "").strip()
        if len(level) > 100 or len(subject) > 100:
            abort(400)

        materials_query = ResourceItem.query.filter_by(is_published=True)
        if curriculum:
            materials_query = materials_query.filter_by(curriculum=curriculum)
        if level:
            materials_query = materials_query.filter_by(level=level)
        if subject:
            materials_query = materials_query.filter(ResourceItem.subject.ilike(f"%{subject}%"))
        materials = []
        for resource_type in RESOURCE_TYPES:
            materials.extend(
                materials_query.filter_by(resource_type=resource_type).order_by(
                    ResourceItem.is_free.desc(),
                    ResourceItem.created_at.desc(),
                    ResourceItem.title,
                ).limit(12).all()
            )
        materials.sort(
            key=lambda item: (
                item.curriculum, item.level, item.subject, item.title
            )
        )
        levels_query = db.session.query(ResourceItem.level).filter_by(is_published=True)
        if curriculum:
            levels_query = levels_query.filter_by(curriculum=curriculum)
        levels = [row[0] for row in levels_query.distinct().order_by(ResourceItem.level).all()]
        attempts = ExamAttempt.query.filter_by(student_id=current_user.id).order_by(
            ExamAttempt.completed_at.desc()
        ).limit(10).all()
        purchases = ResourcePurchase.query.filter_by(
            user_id=current_user.id
        ).order_by(ResourcePurchase.purchased_at.desc()).all()
        return render_template(
            "dashboard.html",
            learner=current_user,
            materials=materials,
            levels=levels,
            curriculum=curriculum,
            level=level,
            subject=subject,
            resource_types=RESOURCE_TYPES,
            attempts=attempts,
            purchases=purchases,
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

    def render_lesson_page(course, lesson_obj, preview=False, result=None):
        questions = QuizQuestion.query.filter_by(
            course_id=course.id, lesson_id=lesson_obj.id
        ).all()
        quick_questions = QuizQuestion.query.filter_by(
            course_id=course.id
        ).order_by(QuizQuestion.id).limit(5).all()
        candidates = ResourceItem.query.filter(
            ResourceItem.is_published.is_(True),
            ResourceItem.is_free.is_(True),
            ResourceItem.curriculum == course.curriculum,
            ResourceItem.subject == course.subject,
            or_(
                and_(
                    ResourceItem.course_id == course.id,
                    or_(
                        ResourceItem.lesson_id == lesson_obj.id,
                        ResourceItem.lesson_id.is_(None),
                    ),
                ),
                and_(
                    ResourceItem.course_id.is_(None),
                    ResourceItem.lesson_id.is_(None),
                    ResourceItem.level == course.level,
                ),
            ),
        ).order_by(ResourceItem.created_at.desc(), ResourceItem.id.desc()).all()
        sample_resources = {}
        for resource in candidates:
            sample_resources.setdefault(resource.resource_type, resource)
        lesson_materials = ResourceItem.query.filter_by(
            lesson_id=lesson_obj.id,
            is_published=True,
        ).order_by(ResourceItem.created_at.desc(), ResourceItem.id.desc()).all()
        completed = False
        if not preview and current_user.is_authenticated and current_user.role == "student":
            completed = LessonProgress.query.filter_by(
                student_id=current_user.id, lesson_id=lesson_obj.id
            ).first() is not None
        return render_template(
            "lesson.html", course=course, lesson=lesson_obj, questions=questions,
            quick_questions=quick_questions, sample_resources=sample_resources,
            lesson_materials=lesson_materials,
            resource_types=RESOURCE_TYPES,
            result=result, completed=completed, preview=preview,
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
        return render_lesson_page(course, lesson_obj, result=result)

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
                "purchases": ResourcePurchase.query.filter_by(
                    user_id=child.id
                ).order_by(ResourcePurchase.purchased_at.desc()).all(),
            })
        return render_template("parent.html", child_reports=child_reports)

    def apply_additive_schema_updates():
        db.create_all()
        inspector = sqlalchemy_inspect(db.engine)
        dialect_name = db.engine.dialect.name
        binary_type = "BYTEA" if dialect_name == "postgresql" else "BLOB"
        boolean_default = "FALSE" if dialect_name == "postgresql" else "0"
        additions = {
            "users": {
                "study_streak_days": "INTEGER NOT NULL DEFAULT 0",
                "is_active": "BOOLEAN NOT NULL DEFAULT TRUE",
                "curriculum": "VARCHAR(40)",
                "grade_level": "VARCHAR(80)",
                "exam_centre_access": "BOOLEAN NOT NULL DEFAULT FALSE",
                "subject_specialization": "VARCHAR(160)",
                "student_link_code": "VARCHAR(64)",
                "school_id": "INTEGER REFERENCES schools(id)",
                "class_stream": "VARCHAR(100)",
            },
            "exam_attempts": {"lesson_id": "INTEGER"},
            "courses": {
                "created_by_id": "INTEGER REFERENCES users(id)",
                "school_id": "INTEGER REFERENCES schools(id)",
                "academic_band": "VARCHAR(100)",
                "slug": "VARCHAR(160)",
                "summary": "TEXT NOT NULL DEFAULT ''",
                "exam_mode": "BOOLEAN NOT NULL DEFAULT FALSE",
                "is_archived": "BOOLEAN NOT NULL DEFAULT FALSE",
            },
            "lessons": {
                "pdf_data": binary_type,
                "pdf_filename": "VARCHAR(255)",
                "video_url": "VARCHAR(1000)",
            },
            "tutors": {
                "tsc_credentials": "VARCHAR(255) NOT NULL DEFAULT ''",
                "cambridge_credentials": "VARCHAR(255) NOT NULL DEFAULT ''",
                "verification_notes": "TEXT",
                "rating": "FLOAT NOT NULL DEFAULT 4.8",
                "review_count": "INTEGER NOT NULL DEFAULT 0",
                "availability_summary": "VARCHAR(255) NOT NULL DEFAULT ''",
                "payout_method": "VARCHAR(20) NOT NULL DEFAULT 'M-Pesa'",
                "payout_account": "VARCHAR(160)",
                "group_rate_usd": "NUMERIC(8, 2) NOT NULL DEFAULT 0",
                "group_rate_kes": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "cv_object_key": "VARCHAR(500)",
                "certificate_object_key": "VARCHAR(500)",
                "commitment_fee_status": "VARCHAR(20) NOT NULL DEFAULT 'unpaid'",
                "commitment_fee_reference": "VARCHAR(120)",
                "commitment_fee_amount": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "tsc_number": "VARCHAR(80)",
                "intro_video_url": "VARCHAR(500)",
                "cv_screened": f"BOOLEAN NOT NULL DEFAULT {boolean_default}",
                "tsc_academic_verified": (
                    f"BOOLEAN NOT NULL DEFAULT {boolean_default}"
                ),
                "fee_verified": f"BOOLEAN NOT NULL DEFAULT {boolean_default}",
                "verification_status": (
                    "VARCHAR(20) NOT NULL DEFAULT 'pending'"
                ),
            },
            "schools": {
                "subscription_period": "VARCHAR(20) NOT NULL DEFAULT 'termly'",
                "max_seats": "INTEGER NOT NULL DEFAULT 250",
                "subscription_expires_at": "DATETIME",
            },
            "subscriptions": {
                "plan_key": "VARCHAR(40) NOT NULL DEFAULT 'basic'",
                "amount_usd": "NUMERIC(8, 2) NOT NULL DEFAULT 0",
                "amount_kes": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "billing_period": (
                    "VARCHAR(20) NOT NULL DEFAULT 'monthly'"
                ),
            },
            "payment_submissions": {
                "admin_notes": "TEXT NOT NULL DEFAULT ''",
                "provider": "VARCHAR(40) NOT NULL DEFAULT 'manual'",
                "api_ref": "VARCHAR(80)",
                "invoice_id": "VARCHAR(160)",
                "checkout_request_id": "VARCHAR(160)",
                "mpesa_receipt": "VARCHAR(80)",
                "phone_number": "VARCHAR(15)",
                "raw_payload": "TEXT",
                "paid_at": "DATETIME",
                "failed_reason": "TEXT",
                "billing_period": (
                    "VARCHAR(20) NOT NULL DEFAULT 'monthly'"
                ),
            },
            "school_payments": {
                "billing_period": "VARCHAR(20) NOT NULL DEFAULT 'termly'",
                "admin_notes": "TEXT NOT NULL DEFAULT ''",
                "provider": "VARCHAR(40) NOT NULL DEFAULT 'manual'",
                "api_ref": "VARCHAR(80)",
                "invoice_id": "VARCHAR(160)",
                "checkout_request_id": "VARCHAR(160)",
                "mpesa_receipt": "VARCHAR(80)",
                "phone_number": "VARCHAR(15)",
                "raw_payload": "TEXT",
                "paid_at": "DATETIME",
                "failed_reason": "TEXT",
                "billing_period": (
                    "VARCHAR(20) NOT NULL DEFAULT 'termly'"
                ),
            },
            "resource_items": {
                "practice_json": "JSON",
                "file_path": "VARCHAR(500)",
                "access_mode": "VARCHAR(20) NOT NULL DEFAULT 'free'",
                "price_kes": "INTEGER NOT NULL DEFAULT 0",
                "price_usd": "NUMERIC(8, 2) NOT NULL DEFAULT 0",
                "tutor_share_pct": "INTEGER NOT NULL DEFAULT 70",
                "preview_r2_key": "VARCHAR(500)",
                "watermark_enabled": "BOOLEAN NOT NULL DEFAULT TRUE",
                "max_downloads_per_purchase": "INTEGER NOT NULL DEFAULT 5",
                "page_count": "INTEGER NOT NULL DEFAULT 0",
                "grade_level": "VARCHAR(100)",
                "sales_count": "INTEGER NOT NULL DEFAULT 0",
            },
            "school_assignments": {
                "questions_json": "JSON NOT NULL DEFAULT '[]'",
                "resource_id": "INTEGER REFERENCES resource_items(id) ON DELETE SET NULL",
            },
            "class_memberships": {
                "class_id": "INTEGER REFERENCES school_classes(id)",
                "learner_id": "INTEGER REFERENCES users(id)",
                "joined_at": "DATETIME",
            },
            "resource_purchases": {
                "user_id": "INTEGER REFERENCES users(id)",
                "resource_id": "INTEGER REFERENCES resource_items(id)",
                "billing_record_id": "INTEGER REFERENCES payment_submissions(id)",
                "amount_paid": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "currency": "VARCHAR(3) NOT NULL DEFAULT 'KES'",
                "tutor_share_amount": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "platform_fee_amount": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "download_count": "INTEGER NOT NULL DEFAULT 0",
                "max_downloads": "INTEGER NOT NULL DEFAULT 5",
                "last_downloaded_at": "DATETIME",
                "purchased_at": "DATETIME",
            },
            "resource_sale_ledgers": {
                "resource_id": "INTEGER REFERENCES resource_items(id)",
                "tutor_id": "INTEGER REFERENCES tutors(id)",
                "buyer_id": "INTEGER REFERENCES users(id)",
                "purchase_id": "INTEGER REFERENCES resource_purchases(id)",
                "amount_kes": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "amount_usd": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "platform_fee_kes": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "platform_fee_usd": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
                "status": "VARCHAR(20) NOT NULL DEFAULT 'accrued'",
                "created_at": "DATETIME",
            },
        }
        with db.engine.begin() as connection:
            for table, columns in additions.items():
                existing = {column["name"] for column in inspector.get_columns(table)}
                for column, definition in columns.items():
                    if column not in existing:
                        definition = additive_column_definition(
                            definition, dialect_name
                        )
                        connection.exec_driver_sql(
                            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                        )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_student_link_code "
                "ON users (student_link_code)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_school_assignments_resource_id "
                "ON school_assignments (resource_id)"
            )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_resource_purchase_user_resource "
                "ON resource_purchases (user_id, resource_id)"
            )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_resource_sale_ledger_purchase "
                "ON resource_sale_ledgers (purchase_id)"
            )
            connection.exec_driver_sql(
                "UPDATE resource_items SET access_mode = 'subscription' "
                "WHERE is_free = FALSE AND access_mode = 'free'"
            )
            connection.exec_driver_sql(
                "UPDATE resource_items SET watermark_enabled = FALSE "
                "WHERE is_free = TRUE"
            )
            for table in ("payment_submissions", "school_payments"):
                for column in ("api_ref", "invoice_id", "checkout_request_id"):
                    connection.exec_driver_sql(
                        f"CREATE UNIQUE INDEX IF NOT EXISTS "
                        f"ix_{table}_{column} ON {table} ({column})"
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
            print("Database ready. Demo data was not loaded (DEMO_MODE is disabled).")
        sync_configured_admin()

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

    if app.config["ADMIN_EMAIL"] or app.config["ADMIN_PASSWORD"]:
        with app.app_context():
            apply_additive_schema_updates()
            sync_configured_admin()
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
        "group_usd": 12,
        "group_kes": 1500,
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
        "group_usd": 10,
        "group_kes": 1300,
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
        "group_usd": 14,
        "group_kes": 1800,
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
        "group_usd": 11,
        "group_kes": 1450,
        "timezone": "Asia/Dubai",
        "availability": "Sun–Thu · 16:00–19:00 GST",
        "rating": 4.7,
        "reviews": 19,
    },
]


def seed_resource_library_data():
    """Create a broad, free-first resource shelf across the curriculum taxonomy."""
    if db.engine.dialect.name == "postgresql":
        db.session.execute(text("SELECT pg_advisory_xact_lock(734829105)"))
    existing_keys = {
        (
            row.curriculum, row.level, row.subject, row.resource_type, row.title,
            row.course_id, row.lesson_id,
        )
        for row in ResourceItem.query.with_entities(
            ResourceItem.curriculum, ResourceItem.level, ResourceItem.subject,
            ResourceItem.resource_type, ResourceItem.title, ResourceItem.course_id,
            ResourceItem.lesson_id,
        ).all()
    }
    new_items = []

    def add_resource(
        *, curriculum, level, subject, title, resource_type, description,
        content_html="", video_url=None, practice_json=None, course_id=None,
        lesson_id=None, is_free=True, pdf_filename=None,
    ):
        key = (
            curriculum, level, subject, resource_type, title, course_id, lesson_id,
        )
        if key in existing_keys:
            return
        existing_keys.add(key)
        new_items.append(ResourceItem(
            curriculum=curriculum,
            level=level,
            subject=subject,
            title=title,
            resource_type=resource_type,
            description=description,
            content_html=content_html,
            video_url=video_url,
            practice_json=practice_json,
            course_id=course_id,
            lesson_id=lesson_id,
            is_free=is_free,
            access_mode="free" if is_free else "subscription",
            watermark_enabled=not is_free,
            grade_level=level,
            is_published=True,
            pdf_filename=pdf_filename,
        ))

    for curriculum, bands in CURRICULUM_TAXONOMY.items():
        for level, subjects in bands.items():
            for subject in subjects:
                starter = RESOURCE_STARTERS[subject]
                example_html = f"<p><strong>Worked example:</strong> {escape(starter['example'])}</p>"
                notes_html = (
                    f"<p>{escape(starter['notes'])}</p>{example_html}"
                    f"<p><strong>Study habit:</strong> Write the key idea in your own words, "
                    "try the short drill, and explain why your answer fits the evidence.</p>"
                )
                search = quote_plus(f"{curriculum} {level} {subject} lesson")
                practice = {
                    "question": starter["question"][0],
                    "options": list(starter["question"][1]),
                    "correct": starter["question"][2],
                    "explanation": starter["question"][3],
                }
                add_resource(
                    curriculum=curriculum, level=level, subject=subject,
                    title=f"Free {subject} starter notes",
                    resource_type="study_notes",
                    description=f"Sample notes and a worked example for {level}.",
                    content_html=notes_html,
                )
                add_resource(
                    curriculum=curriculum, level=level, subject=subject,
                    title=f"{subject} video tutorial collection",
                    resource_type="video_tutorial",
                    description="Free teacher-led tutorial search for this curriculum and level.",
                    content_html=(
                        f"<p>Use this curated search to explore short {escape(subject)} "
                        f"tutorials for {escape(level)}. Check the teacher and topic before "
                        "using a video as revision.</p>"
                    ),
                    video_url=f"https://www.youtube.com/results?search_query={search}",
                )
                add_resource(
                    curriculum=curriculum, level=level, subject=subject,
                    title=f"{subject} 5-minute topical drill",
                    resource_type="topical_test",
                    description="A quick original multiple-choice practice question with instant feedback.",
                    content_html="<p>Choose an answer to check your understanding.</p>",
                    practice_json=practice,
                )
                add_resource(
                    curriculum=curriculum, level=level, subject=subject,
                    title=f"Original {subject} past-paper preview",
                    resource_type="past_paper",
                    description="An original exam-style sample with a worked marking note.",
                    content_html=(
                        f"<p><strong>Sample question:</strong> {escape(starter['question'][0])}</p>"
                        f"<p><strong>Marking note:</strong> {escape(starter['question'][3])}</p>"
                    ),
                    pdf_filename=secure_filename(f"{level}-{subject}-sample.pdf"),
                )
                add_resource(
                    curriculum=curriculum, level=level, subject=subject,
                    title=f"Full {subject} past-paper bundle & marking scheme",
                    resource_type="past_paper",
                    description="Full-length original practice papers and worked marking guides.",
                    content_html=(
                        "<p>Includes complete original practice papers, topic checklists "
                        "and step-by-step marking guidance.</p>"
                    ),
                    is_free=False,
                    pdf_filename=secure_filename(f"{level}-{subject}-full-pack.pdf"),
                )

    for course in Course.query.filter_by(is_published=True).all():
        for lesson in course.lessons:
            first_question = QuizQuestion.query.filter_by(
                course_id=course.id, lesson_id=lesson.id
            ).order_by(QuizQuestion.id).first()
            search = quote_plus(
                f"{course.curriculum} {course.level} {course.subject} {lesson.title}"
            )
            lesson_notes = lesson.notes_html + lesson.examples_html
            add_resource(
                curriculum=course.curriculum, level=course.level, subject=course.subject,
                title=f"{lesson.title} — study notes",
                resource_type="study_notes",
                description=f"Free sample notes and worked examples from {course.title}.",
                content_html=lesson_notes,
                course_id=course.id, lesson_id=lesson.id,
            )
            add_resource(
                curriculum=course.curriculum, level=course.level, subject=course.subject,
                title=f"{lesson.title} — PDF revision notes",
                resource_type="pdf_notes",
                description=f"Downloadable revision notes and worked examples from {course.title}.",
                content_html=lesson_notes,
                course_id=course.id,
                lesson_id=lesson.id,
                pdf_filename=secure_filename(f"{lesson.title}-revision-notes.pdf"),
            )
            add_resource(
                curriculum=course.curriculum, level=course.level, subject=course.subject,
                title=f"{lesson.title} — video tutorial",
                resource_type="video_tutorial",
                description="Free topic-specific video tutorials.",
                content_html="<p>Open the curated video search in a new tab.</p>",
                video_url=f"https://www.youtube.com/results?search_query={search}",
                course_id=course.id, lesson_id=lesson.id,
            )
            practice = None
            if first_question:
                practice = {
                    "question": first_question.question_text,
                    "options": [
                        first_question.option_a, first_question.option_b,
                        first_question.option_c, first_question.option_d,
                    ],
                    "correct": first_question.correct_option,
                    "explanation": first_question.explanation,
                }
            add_resource(
                curriculum=course.curriculum, level=course.level, subject=course.subject,
                title=f"{lesson.title} — topical test",
                resource_type="topical_test",
                description="Free short quiz with a worked explanation.",
                content_html="<p>Try a question and check your reasoning.</p>",
                practice_json=practice,
                course_id=course.id, lesson_id=lesson.id,
            )
            add_resource(
                curriculum=course.curriculum, level=course.level, subject=course.subject,
                title=f"{lesson.title} — past-paper preview",
                resource_type="past_paper",
                description="Free original exam-style sample and marking walkthrough.",
                content_html=lesson.examples_html,
                course_id=course.id, lesson_id=lesson.id,
                pdf_filename=secure_filename(f"{lesson.title}-preview.pdf"),
            )
        add_resource(
            curriculum=course.curriculum, level=course.level, subject=course.subject,
            title=f"{course.title} — complete past-paper bundle",
            resource_type="past_paper",
            description="Full mock-paper bank, printable answer booklets and worked marking schemes.",
            content_html="<p>Upgrade to unlock the full downloadable past-paper bundle.</p>",
            course_id=course.id,
            is_free=False,
            pdf_filename=secure_filename(f"{course.title}-full-past-papers.pdf"),
        )

    if new_items:
        db.session.add_all(new_items)
        db.session.commit()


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
                academic_band=infer_academic_band(spec["curriculum"], spec["level"]),
                subject=spec["subject"],
                price_usd=spec["price_usd"],
                price_kes=spec["price_kes"],
                is_published=True,
            )
            db.session.add(course)
            db.session.flush()
        course.level = spec["level"]
        course.academic_band = infer_academic_band(spec["curriculum"], spec["level"])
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
                verification_status="verified",
                curriculum=tutor_spec["curriculum"],
                subjects=tutor_spec["subjects"],
                hourly_rate_usd=tutor_spec["usd"],
                hourly_rate_kes=tutor_spec["kes"],
                group_rate_usd=tutor_spec["group_usd"],
                group_rate_kes=tutor_spec["group_kes"],
                timezone=tutor_spec["timezone"],
                rating=tutor_spec["rating"],
                review_count=tutor_spec["reviews"],
                availability_summary=tutor_spec["availability"],
                meeting_platform="Jitsi",
                is_available=True,
                commitment_fee_status="paid",
                cv_screened=True,
                tsc_academic_verified=True,
                fee_verified=True,
            )
            db.session.add(tutor)
        else:
            tutor.tsc_credentials = tutor.tsc_credentials or tutor_spec["tsc"]
            tutor.cambridge_credentials = (
                tutor.cambridge_credentials or tutor_spec["cambridge"]
            )
            tutor.rating = tutor.rating or tutor_spec["rating"]
            tutor.review_count = tutor.review_count or tutor_spec["reviews"]
            if tutor.verified:
                tutor.verification_status = "verified"
                tutor.cv_screened = True
                tutor.tsc_academic_verified = True
                tutor.fee_verified = True
                tutor.commitment_fee_status = "paid"
            tutor.group_rate_usd = tutor.group_rate_usd or tutor_spec["group_usd"]
            tutor.group_rate_kes = tutor.group_rate_kes or tutor_spec["group_kes"]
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
    seed_resource_library_data()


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
