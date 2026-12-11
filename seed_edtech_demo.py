#!/usr/bin/env python3
"""Idempotently seed mock EdTech accounts and billing records."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys

from app import (
    PaymentSubmission,
    School,
    SchoolPayment,
    Subscription,
    Tutor,
    User,
    create_app,
    db,
)


CONFIG_PATH = Path(__file__).with_name("mock_auth_config.json")


def load_mock_auth_config():
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Unable to load {CONFIG_PATH}: {exc}") from exc
    if not config.get("mock_auth", {}).get("enabled"):
        raise RuntimeError("Mock authentication is disabled in mock_auth_config.json.")
    return config


def upsert_user(account, app_role):
    user = User.query.filter_by(email=account["email"].lower()).first()
    if user is None:
        user = User(
            full_name=account["full_name"][:120],
            email=account["email"].lower(),
            role=app_role,
        )
        db.session.add(user)
    user.full_name = account["full_name"][:120]
    user.role = app_role
    user.curriculum = account.get("curriculum")
    user.grade_level = account.get("grade_level")
    user.exam_centre_access = bool(account.get("exam_centre_access", False))
    user.set_password(account["password"])
    db.session.flush()
    return user


def upsert_subscription(learner, subscription_config):
    subscription = Subscription.query.filter_by(student_id=learner.id).first()
    if subscription is None:
        subscription = Subscription(student_id=learner.id)
        db.session.add(subscription)
    subscription.status = subscription_config["status"]
    subscription.plan_key = subscription_config["plan_key"]
    subscription.plan_name = subscription_config["plan_name"]
    subscription.amount_usd = Decimal(subscription_config["amount_usd"])
    subscription.amount_kes = Decimal(subscription_config["amount_kes"])
    subscription.renews_at = datetime.now(timezone.utc) + timedelta(days=365)


def upsert_parent_payment(parent, learner, billing_profile):
    transaction_code = billing_profile["transaction_code"]
    payment = PaymentSubmission.query.filter_by(
        transaction_code=transaction_code
    ).first()
    if payment is None:
        payment = PaymentSubmission(
            student_id=learner.id,
            transaction_code=transaction_code,
        )
        db.session.add(payment)
    payment.student_id = learner.id
    payment.plan_key = "standard"
    payment.plan_name = "Standard"
    payment.amount_usd = Decimal("12")
    payment.amount_kes = Decimal("1500")
    payment.currency = "KES"
    payment.payment_method = billing_profile["method"]
    payment.provider = "intasend_mpesa"
    payment.api_ref = f"ER-DEMO-PAR-{learner.id}"
    payment.phone_number = "254712345678"
    payment.status = "approved"
    payment.reviewed_at = datetime.now(timezone.utc)
    payment.reviewer_id = None


def upsert_school_payment(school, billing_profile):
    payment = SchoolPayment.query.filter_by(
        school_id=school.id,
        method=billing_profile["method"],
    ).first()
    if payment is None:
        payment = SchoolPayment(
            school_id=school.id,
            method=billing_profile["method"],
        )
        db.session.add(payment)
    payment.subscription_tier = "Campus Pro"
    payment.billing_period = "annual"
    payment.amount_usd = Decimal("99") * 12
    payment.amount_kes = Decimal("12500") * 12
    payment.checkout_url = billing_profile.get("checkout_url")
    payment.provider = "intasend_card"
    payment.api_ref = f"ER-DEMO-SCH-{school.id}"
    payment.status = "approved"
    payment.reviewed_at = datetime.now(timezone.utc)
    payment.reviewer_id = None


def seed_edtech_demo_data(config=None):
    config = config or load_mock_auth_config()
    accounts = {
        account["email"].lower(): account
        for account in config["users"]
    }
    users = {}
    for account in config["users"]:
        app_role = config["roles"][account["role"]]["app_role"]
        users[account["email"].lower()] = upsert_user(account, app_role)

    baraka = users["baraka.cbc@demo-edu.co.ke"]
    maya = users["maya.igcse@demo-edu.co.ke"]
    grace = users["grace.parent@demo-edu.co.ke"]
    kelvin = users["kelvin.tutor@demo-edu.co.ke"]
    school_admin = users["admin@nyandarua-academy.ac.ke"]
    school_teacher = users["s.otieno@nyandarua-academy.ac.ke"]

    baraka.parent_id = grace.id
    grace.parent_id = None
    for learner in (baraka, maya):
        learner_account = accounts[learner.email]
        upsert_subscription(learner, learner_account["subscription"])

    parent_account = accounts[grace.email]
    upsert_parent_payment(
        grace,
        baraka,
        parent_account["billing_profile"],
    )

    school = School.query.filter_by(name="Nyandarua Academy").first()
    if school is None:
        school = School(
            name="Nyandarua Academy",
            code="NYANDARUA",
            curriculum_focus="Both",
            country="Kenya",
            subscription_tier="Campus Pro",
            subscription_period="annual",
            student_limit=250,
            is_active=True,
            created_by_id=school_admin.id,
        )
        db.session.add(school)
    school.curriculum_focus = "Both"
    school.country = "Kenya"
    school.subscription_tier = "Campus Pro"
    school.subscription_period = "annual"
    school.student_limit = 250
    school.is_active = True
    school.created_by_id = school_admin.id
    db.session.flush()

    school_admin.school_id = school.id
    school_admin.class_stream = "School administrator"
    school_teacher.school_id = school.id
    school_teacher.class_stream = "Nyandarua Academy"

    school_account = accounts[school_admin.email]
    upsert_school_payment(school, school_account["billing_profile"])

    tutor = Tutor.query.filter_by(user_id=kelvin.id).first()
    if tutor is None:
        tutor = Tutor(
            user_id=kelvin.id,
            full_name=kelvin.full_name,
            curriculum="Both",
            subjects=[],
            hourly_rate_usd=Decimal("25"),
            hourly_rate_kes=Decimal("3200"),
        )
        db.session.add(tutor)
    tutor.full_name = kelvin.full_name
    tutor.curriculum = "Both"
    tutor.subjects = ["Mathematics", "English", "Physics"]
    tutor.hourly_rate_usd = Decimal("25")
    tutor.hourly_rate_kes = Decimal("3200")
    tutor.verified = True
    tutor.verification_status = "verified"
    tutor.cv_screened = True
    tutor.tsc_academic_verified = True
    tutor.fee_verified = True
    tutor.commitment_fee_status = "paid"
    tutor.is_available = True

    db.session.commit()
    return {
        "users": users,
        "school": school,
        "tutor": tutor,
    }


def main():
    app = create_app()
    runner = app.test_cli_runner()
    result = runner.invoke(args=["init-db"])
    if result.exit_code != 0:
        print(
            f"Database initialization failed: {result.output}",
            file=sys.stderr,
        )
        return 1
    with app.app_context():
        try:
            seed_edtech_demo_data()
        except Exception as exc:
            db.session.rollback()
            print(f"Seed failed: {exc}", file=sys.stderr)
            return 1
    print("Mock EdTech accounts, subscriptions, and billing profiles seeded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
