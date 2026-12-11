#!/usr/bin/env python3
"""Upload legacy local tutor materials to Cloudflare R2."""

import mimetypes
import os
from pathlib import Path
import sys

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    import boto3
    from botocore.exceptions import ClientError
except ImportError:
    print(
        "Missing dependency: install boto3 with "
        "`pip install -r requirements.txt`."
    )
    sys.exit(1)


REQUIRED_ENV_VARS = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET_NAME",
)
MATERIALS_FOLDER = Path("static/uploads/materials")
MISSING_OBJECT_CODES = {"404", "NoSuchKey", "NoSuchObject", "NotFound"}


def load_environment():
    if load_dotenv is not None:
        load_dotenv()


def require_environment():
    values = {key: os.environ.get(key, "").strip() for key in REQUIRED_ENV_VARS}
    missing = [key for key, value in values.items() if not value]
    if missing:
        print(
            "Missing required R2 environment variables: "
            + ", ".join(missing)
        )
        sys.exit(1)
    return values


def create_r2_client(config):
    return boto3.client(
        "s3",
        endpoint_url=(
            f"https://{config['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com"
        ),
        aws_access_key_id=config["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=config["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
    )


def object_exists_with_size(client, bucket_name, object_key, local_size):
    try:
        response = client.head_object(Bucket=bucket_name, Key=object_key)
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code")
        if error_code in MISSING_OBJECT_CODES:
            return False
        raise
    return response.get("ContentLength") == local_size


def migrate_files(client, bucket_name):
    uploaded = 0
    skipped = 0
    failed = 0

    if not MATERIALS_FOLDER.is_dir():
        print(f"[WARN] Material folder not found: {MATERIALS_FOLDER}")
        return uploaded, skipped, failed

    files = sorted(
        path
        for path in MATERIALS_FOLDER.iterdir()
        if path.is_file() and not path.name.startswith(".")
    )
    for path in files:
        object_key = f"materials/{path.name}"
        try:
            local_size = path.stat().st_size
            if object_exists_with_size(
                client, bucket_name, object_key, local_size
            ):
                print(f"[SKIP] {path} -> {object_key} (same size)")
                skipped += 1
                continue

            content_type = (
                mimetypes.guess_type(path.name)[0]
                or "application/octet-stream"
            )
            with path.open("rb") as source:
                client.put_object(
                    Bucket=bucket_name,
                    Key=object_key,
                    Body=source,
                    ContentType=content_type,
                    ContentDisposition=(
                        f'inline; filename="{path.name}"'
                    ),
                )
            print(f"[OK] {path} -> {object_key}")
            uploaded += 1
        except Exception as exc:
            print(f"[FAIL] {path}: {exc}")
            failed += 1

    return uploaded, skipped, failed


def main():
    load_environment()
    config = require_environment()
    client = create_r2_client(config)
    uploaded, skipped, failed = migrate_files(
        client,
        config["R2_BUCKET_NAME"],
    )
    print(
        "Summary: "
        f"uploaded={uploaded}, skipped={skipped}, failed={failed}"
    )
    print(
        "[INFO] Legacy database paths "
        "'uploads/materials/<filename>' are mapped by app.py "
        "to R2 keys 'materials/<filename>'; no SQL updates are required."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
