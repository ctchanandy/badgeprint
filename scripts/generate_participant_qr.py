#!/usr/bin/env python3
"""Generate participant QR code images for an event.

The QR payload matches badgeprint check-in expectations:
- participant.code (preferred)
- participant.id (fallback when code is empty)
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path


VALID_STATUSES = {"Attending", "Attended"}
DEFAULT_BOX_SIZE = 14
DEFAULT_BORDER = 4


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate QR code PNG files for participants in an event."
    )
    parser.add_argument(
        "--settings",
        default="config.settings",
        help="Django settings module (default: config.settings)",
    )
    parser.add_argument(
        "--event-code",
        help="Event code to process (if omitted, script prompts interactively)",
    )
    parser.add_argument(
        "--event-id",
        help="Optional event UUID to disambiguate when multiple events share the same code",
    )
    parser.add_argument(
        "--status",
        choices=["Attending", "Attended", "all"],
        default="Attending",
        help="Participant status filter (default: Attending)",
    )
    parser.add_argument(
        "--participant-code",
        action="append",
        default=[],
        help="Generate only for one participant code (repeatable)",
    )
    parser.add_argument(
        "--participant-email",
        action="append",
        default=[],
        help="Generate only for one participant email (repeatable)",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Output directory (default: media/badgeprint/qrcodes/<event_code>)",
    )
    parser.add_argument(
        "--zip-only",
        action="store_true",
        help="Generate images in a temporary folder and produce only a ZIP archive",
    )
    parser.add_argument(
        "--zip-file",
        default="",
        help="ZIP file path (default: exports/participant_qr_<event_code>_<timestamp>.zip when --zip-only)",
    )
    parser.add_argument(
        "--manifest-csv",
        default="",
        help="Optional CSV manifest path to map participant to payload/file",
    )
    parser.add_argument(
        "--box-size",
        type=int,
        default=DEFAULT_BOX_SIZE,
        help=(
            "QR box size in pixels (default: 14). "
            "Use 18-24 for very large/high-res codes."
        ),
    )
    parser.add_argument(
        "--border",
        type=int,
        default=DEFAULT_BORDER,
        help="QR border thickness in boxes (default: 4)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing PNG files",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview files without writing output",
    )
    return parser.parse_args()


def setup_django(settings_module: str) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    os.environ["DJANGO_SETTINGS_MODULE"] = settings_module

    import django  # pylint: disable=import-outside-toplevel

    django.setup()


def ask_event_code_if_missing(args: argparse.Namespace) -> str:
    if args.event_code:
        return args.event_code.strip()
    code = input("Event code: ").strip()
    if not code:
        raise ValueError("Event code is required")
    return code


def sanitize_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return cleaned or "participant"


def resolve_event(event_model, event_code: str, event_id: str):
    query = event_model.objects.filter(code=event_code)
    if event_id:
        query = query.filter(id=event_id)

    count = query.count()
    if count == 0:
        raise ValueError(f"No event found with code '{event_code}'")
    if count > 1 and not event_id:
        events = event_model.objects.filter(code=event_code).order_by("create_time")
        rows = [f"{item.id}  {item.name}" for item in events]
        raise ValueError(
            "Multiple events share that code. Re-run with --event-id.\n"
            + "\n".join(rows)
        )
    return query.first()


def build_participant_queryset(participant_model, event, status_filter: str, codes, emails):
    queryset = participant_model.objects.filter(event=event)

    if status_filter in VALID_STATUSES:
        queryset = queryset.filter(status=status_filter)
    if codes:
        queryset = queryset.filter(code__in=codes)
    if emails:
        queryset = queryset.filter(email__in=emails)

    return queryset.order_by("first_name", "last_name", "email", "id")


def make_payload(participant) -> str:
    if participant.code:
        return participant.code
    return str(participant.id)


def make_filename(participant, payload: str) -> str:
    human = f"{participant.first_name}_{participant.last_name}".strip("_")
    slug = sanitize_filename(human if human else payload)
    return f"{slug}_{payload}.png"


def generate_png(path: Path, payload: str, box_size: int, border: int) -> None:
    import qrcode  # pylint: disable=import-outside-toplevel

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    image.save(path)


def make_default_zip_path(event_code: str) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path("exports") / f"participant_qr_{sanitize_filename(event_code)}_{timestamp}.zip"


def create_zip_from_dir(source_dir: Path, zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in sorted(source_dir.rglob("*")):
            if file_path.is_file():
                archive.write(file_path, arcname=file_path.relative_to(source_dir))


def main() -> int:
    args = parse_args()
    setup_django(args.settings)

    from badgeprint.models import Event, Participant  # pylint: disable=import-outside-toplevel

    try:
        event_code = ask_event_code_if_missing(args)
        event = resolve_event(Event, event_code, args.event_id)
    except ValueError as err:
        print(f"Error: {err}")
        return 1

    event_slug = sanitize_filename(event.code or str(event.id))
    zip_path = Path(args.zip_file) if args.zip_file else None

    if args.zip_only and not zip_path:
        zip_path = make_default_zip_path(event_slug)

    if args.zip_only:
        output_dir = None
        if args.output_dir:
            print("Warning: --output-dir is ignored when --zip-only is used")
    else:
        output_dir = (
            Path(args.output_dir)
            if args.output_dir
            else Path("media") / "badgeprint" / "qrcodes" / event_slug
        )

    participants = list(
        build_participant_queryset(
            Participant,
            event,
            args.status,
            args.participant_code,
            args.participant_email,
        )
    )

    if not participants:
        print(
            "No participants matched. "
            "Check event code, status filter, and participant filters."
        )
        return 1

    generated = 0
    skipped = 0
    manifest_rows = []

    with tempfile.TemporaryDirectory(prefix=f"badgeprint_qr_{event_slug}_") as temp_dir:
        write_dir = output_dir if output_dir is not None else Path(temp_dir)

        if not args.dry_run:
            write_dir.mkdir(parents=True, exist_ok=True)

        for participant in participants:
            payload = make_payload(participant)
            filename = make_filename(participant, payload)
            target = write_dir / filename

            manifest_rows.append(
                {
                    "event_id": str(event.id),
                    "event_code": event.code or "",
                    "participant_id": str(participant.id),
                    "participant_code": participant.code or "",
                    "email": participant.email or "",
                    "status": participant.status,
                    "qr_payload": payload,
                    "file_path": str(target),
                }
            )

            if target.exists() and not args.overwrite:
                skipped += 1
                continue

            if not args.dry_run:
                try:
                    generate_png(target, payload, args.box_size, args.border)
                except ModuleNotFoundError:
                    print("Error: Missing dependency 'qrcode'. Install it first.")
                    return 1

            generated += 1

        if args.zip_only and not args.dry_run:
            create_zip_from_dir(write_dir, zip_path)

    manifest_path = Path(args.manifest_csv) if args.manifest_csv else None
    if manifest_path:
        if not args.dry_run:
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            with manifest_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=[
                        "event_id",
                        "event_code",
                        "participant_id",
                        "participant_code",
                        "email",
                        "status",
                        "qr_payload",
                        "file_path",
                    ],
                )
                writer.writeheader()
                writer.writerows(manifest_rows)

    mode = "dry-run" if args.dry_run else "complete"
    resolved_output = zip_path if args.zip_only else output_dir
    print(
        f"QR generation {mode}: event={event.code} ({event.id}), "
        f"matched={len(participants)}, generated={generated}, skipped={skipped}, "
        f"output={resolved_output}"
    )
    if args.zip_only:
        print("Output mode: zip-only (temporary image folder is auto-cleaned)")
    if manifest_path:
        print(f"Manifest: {manifest_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
